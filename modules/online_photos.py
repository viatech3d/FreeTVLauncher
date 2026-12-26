"""
online_photos.py

Downloads wallpaper photos from the Internet for the ambient mode, like the
Android TV / Google TV ambient screensaver does with its featured photos and
art gallery. Free sources, no API key needed:

    bing       Bing "photo of the day" (landscapes, ~15 recent days,
               titles localised in Spanish)
    wikimedia  Wikimedia Commons featured pictures of nature (landscapes,
               mountains, lakes, sunsets, clouds, beaches, waterfalls,
               forests, coasts, volcanoes; ~1,300 photos, originals of at
               least 3000 px); captions carry author and licence (CC BY-SA
               attribution)
    met        The Metropolitan Museum of Art Open Access: public-domain
               highlight paintings (the "art gallery")

Photos are fetched in a background thread, stored at 4K (3840x2160, or the
screen size if larger, +15 % for the Ken Burns motion) so they stay sharp if
the TV output is switched to 4K, and cached in
~/.cache/FreeTVLauncher/ambient/<source>/, one folder per source, so the
existing Playlist simply scans those folders. Each source keeps at most
MAX_FILES photos (oldest removed). Offline, the cache keeps being shown.
"""

import html
import json
import os
import re
import time
import random
import hashlib
import threading
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from modules.i18n import tr
from modules.locale_info import lang_country

from PyQt6.QtCore import QBuffer, QIODevice, QObject, pyqtSignal, Qt, QByteArray
from PyQt6.QtGui import QImage

# Wikimedia's API policy asks for a contact URL in the User-Agent; without it
# requests are throttled much harder (HTTP 429).
USER_AGENT = 'FreeTVLauncher (ambient wallpaper)'
TIMEOUT = 20

SOURCES = {
    'bing': {'label': tr('Bing photo of the day'), 'desc': tr('Landscapes, new every day'),
             'ttl_h': 6, 'max_files': 40},
    'wikimedia': {'label': tr('Nature (Wikimedia)'),
                  'desc': tr('Featured high-resolution photos'),
                  'ttl_h': 8, 'max_files': 300, 'batch': 24},
    'met': {'label': tr('Art gallery (The Met)'), 'desc': tr('Public domain paintings'),
            'ttl_h': 24, 'max_files': 100, 'batch': 12},
}
DEFAULT_SOURCES = ['bing', 'wikimedia']

# Commons categories "Featured_pictures_of_<topic>" (nature only), with rough
# sizes as weights so the big ones are not under-represented.
WIKIMEDIA_TOPICS = {'landscapes': 5, 'mountains': 3, 'lakes': 3, 'sunsets': 2, 'clouds': 2, 'beaches': 2,
                    'waterfalls': 2, 'forests': 2, 'coasts': 1, 'volcanoes': 1}
MIN_SOURCE_WIDTH = 3000
STORE_W, STORE_H = 3840, 2160
CACHE_FORMAT = 2      # 2: photos stored at 4K (1: screen size); older caches are re-downloaded
MET_QUERIES = ['landscape', 'seascape', 'river', 'mountains', 'garden', 'harbor', 'forest', 'sunset', 'lake', 'view']


def default_cache_dir():
    base = Path(os.environ.get('XDG_CACHE_HOME', Path.home() / '.cache'))
    return base / 'FreeTVLauncher' / 'ambient'


def _get(url, params=None, as_json=True):
    if params:
        url = url + ('&' if '?' in url else '?') + urlencode(params)
    req = Request(url, headers={'User-Agent': USER_AGENT, 'Accept': 'application/json' if as_json else 'image/*'})
    with urlopen(req, timeout=TIMEOUT) as r:
        data = r.read()
    return json.loads(data.decode('utf-8')) if as_json else data


def _strip_html(s):
    s = html.unescape(re.sub(r'<[^>]+>', '', s or ''))
    return re.sub(r'\s+', ' ', s).strip()


def _short(s, n):
    s = (s or '').strip()
    return s if len(s) <= n else s[:n - 1].rstrip() + '…'


# ====================================================================== sources: return candidate dicts
#   {'id', 'url', 'caption'}
def _bing_items(screen_w):
    suffix = '_UHD.jpg'          # ~4K, downscaled to the screen when cached
    out, seen = [], set()
    for idx in (0, 7):
        d = _get('https://www.bing.com/HPImageArchive.aspx', {'format': 'js', 'idx': idx, 'n': 8, 'mkt': '-'.join(lang_country())})
        for im in d.get('images', []):
            base = im.get('urlbase')
            if not base or base in seen:
                continue
            seen.add(base)
            title = im.get('title') or ''
            cr = im.get('copyright') or ''
            place = cr.split('(©')[0].strip()
            credit = ('©' + cr.split('(©', 1)[1].rstrip(')')) if '(©' in cr else ''
            cap = ' · '.join(x for x in (title, place) if x)
            if credit:
                cap = f'{cap}  ({credit.strip()})'
            out.append({'id': 'bing-' + re.sub(r'[^A-Za-z0-9_.-]', '', base.split('=')[-1]),
                        'url': 'https://www.bing.com' + base + suffix, 'caption': _short(cap, 140)})
    return out


def _wikimedia_items(screen_w, batch):
    width = int(max(STORE_W, screen_w) * 1.15)
    names, weights = list(WIKIMEDIA_TOPICS), list(WIKIMEDIA_TOPICS.values())
    topics = []
    while len(topics) < 4:
        t = random.choices(names, weights)[0]
        if t not in topics:
            topics.append(t)
    per = max(4, batch // len(topics) + 3)
    out = []
    for t in topics:
        d = _get('https://commons.wikimedia.org/w/api.php', {
            'action': 'query', 'format': 'json', 'generator': 'search', 'gsrnamespace': 6,
            'gsrsearch': f'incategory:"Featured_pictures_of_{t}" filew:>{MIN_SOURCE_WIDTH - 1}', 'gsrsort': 'random',
            'gsrlimit': per, 'prop': 'imageinfo', 'iiprop': 'url|size|extmetadata', 'iiurlwidth': width,
            'iiextmetadatafilter': 'ObjectName|Artist|LicenseShortName'})
        for p in (d.get('query') or {}).get('pages', {}).values():
            ii = (p.get('imageinfo') or [{}])[0]
            w, h = ii.get('width', 0), ii.get('height', 0)
            # big and TV-shaped: no portraits and no panoramas (they would be cropped and blurry)
            if not ii.get('thumburl') or w < MIN_SOURCE_WIDTH or not (1.3 <= w / max(h, 1) <= 2.1):
                continue
            m = ii.get('extmetadata') or {}
            name = _strip_html((m.get('ObjectName') or {}).get('value')) or \
                re.sub(r'\.\w+$', '', (p.get('title') or '').replace('File:', ''))
            artist = _short(_strip_html((m.get('Artist') or {}).get('value')), 40)
            lic = (m.get('LicenseShortName') or {}).get('value') or ''
            credit = ', '.join(x for x in (artist, lic) if x)
            cap = _short(name, 80) + (f'  ({credit} · Wikimedia Commons)' if credit else '')
            out.append({'id': 'wm-' + str(p.get('pageid')), 'url': ii['thumburl'], 'caption': cap})
    return out


def _met_items(batch):
    out = []
    queries = random.sample(MET_QUERIES, k=3)
    ids = []
    for q in queries:
        d = _get('https://collectionapi.metmuseum.org/public/collection/v1.1/search',
                 {'hasImages': 'true', 'isHighlight': 'true', 'medium': 'Paintings', 'q': q, 'limit': 60})
        ids += d.get('objectIDs') or []
    random.shuffle(ids)
    seen = set()
    for oid in ids:
        if len(out) >= batch * 2:
            break
        if oid in seen:             # found by two of the searches
            continue
        seen.add(oid)
        try:
            o = _get(f'https://collectionapi.metmuseum.org/public/collection/v1/objects/{oid}')
        except Exception:
            continue
        if not o.get('isPublicDomain') or not o.get('primaryImage'):
            continue
        artist = o.get('artistDisplayName') or ''
        date = o.get('objectDate') or ''
        credit = ', '.join(x for x in (artist, date) if x)
        cap = _short(o.get('title') or '', 80) + (f' · {credit}' if credit else '') + '  (The Met)'
        out.append({'id': f'met-{oid}', 'url': o['primaryImage'], 'caption': cap})
    return out


# ====================================================================== feed
class OnlinePhotoFeed(QObject):
    """Background downloader + cache. `updated(n)` is emitted (GUI thread)
    whenever new photos are available (n = new photos so far)."""

    updated = pyqtSignal(int)

    def __init__(self, cache_dir=None, screen_size=(1920, 1080)):
        super().__init__()
        self.cache_dir = Path(cache_dir or default_cache_dir())
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            print(f"[online-photos] cache: {e}")
        self.screen_w, self.screen_h = screen_size
        self._lock = threading.Lock()
        self._busy = False
        self.last_error = None
        self.offline = False        # the last refresh could not reach a source
        self._index_file = self.cache_dir / 'index.json'
        self.index = self._load_index()
        if self.index.get('format') != CACHE_FORMAT:
            # cached at the old (screen) size: start over so photos come back in 4K
            self.clear()

    # ------------------------------------------------------------------ index
    def _load_index(self):
        try:
            data = json.loads(self._index_file.read_text())
            if all(isinstance(data.setdefault(k, {}), dict) for k in ('photos', 'refreshed')):
                return data
        except FileNotFoundError:
            return {'photos': {}, 'refreshed': {}}
        except Exception as e:
            print(f"[online-photos] index: {e}")
        # damaged: only the titles are lost, the photos are still good
        return {'photos': {}, 'refreshed': {}, 'format': CACHE_FORMAT}

    def _save_index(self):
        tmp = self._index_file.with_suffix('.tmp')
        with self._lock:
            try:
                tmp.write_text(json.dumps(self.index, ensure_ascii=False, indent=1))
                os.replace(tmp, self._index_file)
            except OSError as e:            # a full disk
                print(f"[online-photos] index: {e}")

    def captions(self):
        """{absolute path: caption} for the cached photos."""
        with self._lock:
            known = {str(self.cache_dir / rel): v.get('caption', '') for rel, v in self.index['photos'].items()}
        # a photo without its title has a code for a name: no caption
        return {**{str(f): '' for s in SOURCES for f in (self.cache_dir / s).glob('*.jpg')}, **known}

    def source_dirs(self, sources):
        return [str(self.cache_dir / s) for s in sources if s in SOURCES]

    def count(self, sources=None):
        n = 0
        for s in (sources or SOURCES):
            d = self.cache_dir / s
            if d.is_dir():
                n += sum(1 for f in d.iterdir() if f.suffix == '.jpg')
        return n

    def size_mb(self):
        total = 0
        for f in self.cache_dir.rglob('*.jpg'):
            try:
                total += f.stat().st_size
            except OSError:
                pass
        return total / (1024 * 1024)

    def clear(self):
        for s in SOURCES:
            d = self.cache_dir / s
            if d.is_dir():
                for f in d.iterdir():
                    try:
                        f.unlink()
                    except OSError:
                        pass
        with self._lock:
            self.index = {'photos': {}, 'refreshed': {}, 'format': CACHE_FORMAT}
        self._save_index()

    @property
    def busy(self):
        return self._busy

    # ------------------------------------------------------------------ refresh
    def refresh(self, sources, force=False):
        """Starts a background refresh of the sources that are due (or all,
        with force). Returns False if one is already running."""
        if self._busy:
            return False
        now = time.time()
        due = []
        for s in sources:
            if s not in SOURCES:
                continue
            last = self.index['refreshed'].get(s, 0)
            if force or now - last > SOURCES[s]['ttl_h'] * 3600 or self.count([s]) < 5:
                due.append(s)
        if not due:
            return True
        self._busy = True
        threading.Thread(target=self._work, args=(due,), daemon=True, name='online-photos').start()
        return True

    def _work(self, sources):
        new = 0
        self.last_error, self.offline = None, False
        try:
            for s in sources:
                try:
                    if s == 'bing':
                        items = _bing_items(self.screen_w)
                    elif s == 'wikimedia':
                        items = _wikimedia_items(self.screen_w, SOURCES[s]['batch'])
                    else:
                        items = _met_items(SOURCES[s]['batch'])
                except Exception as e:
                    self.last_error, self.offline = f'{s}: {e}', True
                    print(f"[online-photos] {s} list failed: {e}")
                    continue
                d = self.cache_dir / s
                limit = SOURCES[s].get('batch', len(items))
                got = 0
                try:
                    d.mkdir(parents=True, exist_ok=True)
                    for f in d.glob('*.part'):       # cut short by a shutdown
                        f.unlink()
                    for it in items:
                        if got >= limit:
                            break
                        rel = f"{s}/{hashlib.sha1(it['id'].encode()).hexdigest()[:16]}.jpg"
                        there = (self.cache_dir / rel).exists()
                        if there and rel in self.index['photos']:
                            continue
                        if there or self._download(it['url'], self.cache_dir / rel):
                            with self._lock:
                                self.index['photos'][rel] = {'caption': it['caption'], 'source': s,
                                                             'added': time.time(), 'url': it['url']}
                            self._save_index()       # a shutdown would lose the titles
                            if there:
                                continue
                            got += 1
                            new += 1
                            if new in (1, 5):        # show the first photos as soon as possible
                                self.updated.emit(new)
                    with self._lock:
                        self.index['refreshed'][s] = time.time()
                    self._prune(s)
                except OSError as e:                 # a full disk: the rest would not fit either
                    self.last_error = f'{s}: {e}'
                    print(f"[online-photos] {s}: {e}")
                self._save_index()
            if new:
                self.last_error = None
        finally:
            self._busy = False
            self.updated.emit(new)

    def _download(self, url, dest):
        try:
            data = _get(url, as_json=False)
        except Exception as e:
            print(f"[online-photos] download failed {url}: {e}")
            return False
        if data[:2] == b'\xff\xd8' and b'\xff\xd9' not in data[-4096:]:
            print(f"[online-photos] incomplete {url}")       # Qt would take it, half grey
            return False
        img = QImage.fromData(QByteArray(data))
        if img.isNull() or img.width() < 1000:
            return False
        # downscale to 4K (or the screen, if larger) +15 % margin for the Ken Burns zoom
        tw, th = max(STORE_W, self.screen_w) * 1.15, max(STORE_H, self.screen_h) * 1.15
        scale = max(tw / img.width(), th / img.height())
        if scale < 1.0:
            img = img.scaled(int(img.width() * scale), int(img.height() * scale),
                             Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
        tmp = dest.with_suffix('.part')
        out = QBuffer()
        out.open(QIODevice.OpenModeFlag.WriteOnly)
        if not img.save(out, 'JPG', 92):
            return False
        try:                        # QImage.save() to a file does not always notice a full disk
            tmp.write_bytes(bytes(out.data()))
            os.replace(tmp, dest)
        except OSError:
            tmp.unlink(missing_ok=True)
            raise
        return True

    def _prune(self, source):
        d = self.cache_dir / source
        files = sorted((f for f in d.glob('*.jpg')), key=lambda f: f.stat().st_mtime, reverse=True)
        for f in files[SOURCES[source]['max_files']:]:
            try:
                f.unlink()
            except OSError:
                pass
            with self._lock:
                self.index['photos'].pop(f'{source}/{f.name}', None)
