"""
Rows from other apps on the home screen.

An app leaves a JSON file in the sources folder (~/.config/FreeTVLauncher/sources/)
and its rows show up as cards, like the YouTube ones. Nothing here knows any app
by name: the file says what to show and which command opens each card.

    {"schema": "ftvl.rows/1", "id": "app", "name": "App", "updated": <ms>,
     "app": {"play": [exe, ..., "{target}"], "open": [...], "refresh": [exe, ...]},
     "rows": [{"id": "continue", "title": "...", "items": [
         {"id", "title", "card", "action": "play|open", "target",
          "subtitle", "meta", "overview", "backdrop", "logo",
          "progress": 0..1, "duration", "badge"}]}]}

A file that is broken or has another schema is ignored.
"""
import hashlib
import json
import os
import re
import subprocess
import threading
import urllib.error
import urllib.request
from pathlib import Path

from PyQt6.QtCore import QBuffer, QFileSystemWatcher, QIODevice, QObject, QTimer, pyqtSignal
from PyQt6.QtGui import QImageReader

SCHEMA = 'ftvl.rows/1'
MAX_FILES = 20
MAX_BYTES = 2_000_000
MAX_ROWS = 8
MAX_ITEMS = 30
MAX_IMAGE = 5_000_000
KEEP_IMAGES = 400
REFRESH_HOURS = 3
REFRESH_TIMEOUT = 150
IMAGE_TRIES = 10            # one a minute while the network does not answer
ID = re.compile(r'^[a-z0-9][a-z0-9_.-]{0,40}$')
TEXT = ('subtitle', 'meta', 'overview', 'duration', 'badge')
IMAGES = ('card', 'backdrop', 'logo')
UA = 'Mozilla/5.0 (X11; Linux x86_64) FreeTVLauncher'


def _text(value, limit=400):
    # without lone surrogates, which JSON allows and nothing else does
    return value.strip()[:limit].encode('utf-8', 'replace').decode() if isinstance(value, str) else ''


def _list(value):
    return value if isinstance(value, list) else []


def _command(value):
    """A list of strings whose first is an absolute path, else None."""
    if not (isinstance(value, list) and value and all(isinstance(a, str) and a for a in value)):
        return None
    return value if os.path.isabs(value[0]) else None


def parse(data):
    """The source in a decoded file, or None if it is not one we understand."""
    if not isinstance(data, dict) or data.get('schema') != SCHEMA:
        return None
    sid = data.get('id')
    if not (isinstance(sid, str) and ID.match(sid)):
        return None
    app = data.get('app') if isinstance(data.get('app'), dict) else {}
    commands = {k: _command(app.get(k)) for k in ('play', 'open', 'refresh')}
    rows = []
    for r in _list(data.get('rows'))[:MAX_ROWS]:
        if not (isinstance(r, dict) and isinstance(r.get('id'), str) and ID.match(r['id'])):
            continue
        items = []
        for it in _list(r.get('items'))[:MAX_ITEMS]:
            if not isinstance(it, dict):
                continue
            item_id, title = _text(it.get('id'), 120), _text(it.get('title'), 200)
            action, target = it.get('action'), _text(it.get('target'), 200)
            if not (item_id and title and action in ('play', 'open') and target and commands.get(action)):
                continue
            item = {'id': f'{sid}:{item_id}', 'src': sid, 'title': title, 'action': action, 'target': target}
            item.update({k: _text(it.get(k)) for k in TEXT})
            item.update({k: _text(it.get(k), 600) for k in IMAGES})
            item['card'] = item['card'] or item['backdrop']
            try:
                p = float(it.get('progress'))
                item['progress'] = min(1.0, max(0.0, p)) if p > 0 else 0.0
            except (TypeError, ValueError, OverflowError):
                item['progress'] = 0.0
            items.append(item)
        title = _text(r.get('title'), 80)
        if items and title:
            rows.append({'id': r['id'], 'title': title, 'items': items})
    return {'id': sid, 'name': _text(data.get('name'), 60) or sid, 'commands': commands, 'rows': rows}


def installed(source):
    """Whether the app that wrote a source is still on this computer."""
    exes = [c[0] for c in source['commands'].values() if c]
    return bool(exes) and all(os.access(e, os.X_OK) for e in exes)


def argv(source, item):
    """The command that opens a card, or None."""
    cmd = (source or {}).get('commands', {}).get(item.get('action'))
    return [a.replace('{target}', item['target']) for a in cmd] if cmd else None


def save_image(path, data):
    """Keep a downloaded picture, whole or not at all. False if it is not one."""
    buffer = QBuffer()
    buffer.setData(data)
    buffer.open(QIODevice.OpenModeFlag.ReadOnly)
    if not QImageReader(buffer).canRead():
        return False
    part = path.with_name(f'{path.name}.{threading.get_ident()}.part')
    try:
        part.write_bytes(data)
        os.replace(part, path)
    except OSError:
        part.unlink(missing_ok=True)
        raise
    return True


class SourceFeed(QObject):
    updated = pyqtSignal()
    image_ready = pyqtSignal()
    _refreshed = pyqtSignal()

    def __init__(self, parent, folder, cache_dir):
        super().__init__(parent)
        self.folder = Path(folder)
        self.image_dir = Path(cache_dir) / 'sources'
        self.sources = {}           # id -> parsed source
        self._seen = None
        self._read = []             # the sources in the files, installed or not
        self._more = False          # something changed while downloading pictures
        self._failed = {}           # picture address -> times the network did not answer
        self._busy = False
        self._fetching = False
        self._refreshed.connect(self.load)
        try:
            self.folder.mkdir(parents=True, exist_ok=True)      # so apps know the launcher is here
            self.image_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        self.watcher = QFileSystemWatcher([str(self.folder)], self)
        self.watcher.directoryChanged.connect(self._soon)
        self.watcher.fileChanged.connect(self._soon)
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(600)
        self._debounce.timeout.connect(self.load)
        self._poll = QTimer(self)               # in case the watcher misses a rename
        self._poll.timeout.connect(self.load)
        self._poll.start(60_000)
        self._refresher = QTimer(self)
        self._refresher.timeout.connect(self.refresh)
        self._refresher.start(REFRESH_HOURS * 3600 * 1000)
        self.load()
        QTimer.singleShot(8000, self.refresh)

    def _soon(self, *_):
        self._debounce.start()

    # ------------------------------------------------------------------ files
    def load(self):
        try:
            files = sorted(self.folder.glob('*.json'))[:MAX_FILES]
        except OSError:
            files = []
        stamp = []
        for f in files:
            try:
                st = f.stat()
                stamp.append((f.name, st.st_mtime_ns, st.st_size))
            except OSError:         # gone meanwhile
                pass
        changed = stamp != self._seen
        if changed:
            self._seen = stamp
            self._read = [s for s in map(self._parsed, files) if s]
        # the apps come and go without touching their files
        sources = {s['id']: s for s in self._read if installed(s)}
        if changed or list(sources) != list(self.sources):
            changed = True
            self.sources = sources
            self.updated.emit()
        if self._fetching:
            self._more = self._more or changed
        elif changed or self._more or any(n < IMAGE_TRIES for n in self._failed.values()):
            self._fetching = True
            threading.Thread(target=self._fetch_images, daemon=True).start()

    @staticmethod
    def _parsed(path):
        """The source in a file, or None. Another app wrote it: anything may be in there."""
        try:
            if path.stat().st_size > MAX_BYTES:
                return None
            src = parse(json.loads(path.read_text(encoding='utf-8')))
            if src and src['rows']:
                installed(src)          # a path no system accepts raises here
                return src
        except Exception as e:
            print(f'[sources] {path.name}: {type(e).__name__}')
        return None

    def rows(self):
        """[(key, source, row)] in file order; the key is what Home orders rows by."""
        return [(f"@src:{s['id']}:{r['id']}", s, r) for s in self.sources.values() for r in s['rows']]

    def keys(self):
        return [k for k, _, _ in self.rows()]

    def command(self, item):
        return argv(self.sources.get(item.get('src')), item)

    # ------------------------------------------------------------------ images
    def image_path(self, item, kind='card'):
        url = item.get(kind) or item.get('card')
        if not url:
            return None
        if url.startswith('/'):
            return url if os.path.isfile(url) else None
        p = self._file(url)
        return str(p) if p.is_file() and p.stat().st_size > 0 else None

    def _file(self, url):
        return self.image_dir / (hashlib.sha1(url.encode()).hexdigest()[:20] + '.img')

    def _fetch_images(self):
        try:
            while True:
                self._more = False
                self._download()
                if not self._more:
                    break
        finally:
            self._fetching = False

    def _download(self):
        wanted = {u for s in self.sources.values() for r in s['rows'] for it in r['items']
                  for u in (it['card'], it['backdrop']) if u.startswith(('https://', 'http://'))}
        failed = {u: n for u, n in self._failed.items() if u in wanted}
        for url in sorted(wanted):
            if failed.get(url, 0) >= IMAGE_TRIES:
                continue
            dst = self._file(url)
            if dst.is_file() and dst.stat().st_size > 0:
                continue
            try:
                req = urllib.request.Request(url, headers={'User-Agent': UA})
                with urllib.request.urlopen(req, timeout=10) as r:
                    data = r.read(MAX_IMAGE + 1)
                failed.pop(url, None)
                if 1000 < len(data) <= MAX_IMAGE and save_image(dst, data):
                    self.image_ready.emit()
            except urllib.error.HTTPError as e:     # it answered: there is no such picture
                failed.pop(url, None)
                print(f'[sources] image: {e}')
            except Exception as e:
                if url not in failed:
                    print(f'[sources] image: {e}')
                failed[url] = failed.get(url, 0) + 1
        self._failed = failed
        keep = {self._file(u).name for u in wanted}
        old = sorted(self.image_dir.glob('*.img'), key=lambda p: p.stat().st_mtime)
        for p in old[:-KEEP_IMAGES]:
            if p.name not in keep:
                p.unlink(missing_ok=True)

    # ------------------------------------------------------------------ refresh
    def refresh(self):
        """Ask each app to update its file, when it can do that without opening."""
        if self._busy:
            return
        cmds = [s['commands']['refresh'] for s in self.sources.values()
                if s['commands'].get('refresh') and os.access(s['commands']['refresh'][0], os.X_OK)]
        if not cmds:
            return
        self._busy = True
        threading.Thread(target=self._refresh, args=(cmds,), daemon=True).start()

    def _refresh(self, cmds):
        try:
            for cmd in cmds:
                try:
                    subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, timeout=REFRESH_TIMEOUT, check=False)
                except (OSError, subprocess.SubprocessError) as e:
                    print(f'[sources] refresh: {e}')
        finally:
            self._busy = False
        self._refreshed.emit()
