"""The games found in the folders of each emulator."""
import os
import re
import threading
import unicodedata
from pathlib import Path

from modules.games import detect, discs, identify
from modules.games.emulators import EMULATORS

MAX_FILES = 60000
SKIP_DIRS = {'bios', 'saves', 'savestates', 'screenshots', 'covers', 'cache', 'node_modules'}
_LATER_DISC = re.compile(r'^dis[ck][ _-]?[2-9]$|\(dis[ck] [2-9]\)', re.I)


def _walk(root, recursive):
    """Files under root (symbolic loops and hidden folders left out)."""
    seen, stack, count = set(), [Path(root)], 0
    while stack and count < MAX_FILES:
        folder = stack.pop()
        try:
            real = os.path.realpath(folder)
            if real in seen:
                continue
            seen.add(real)
            entries = sorted(os.scandir(folder), key=lambda e: e.name.lower())
        except OSError:
            continue
        for e in entries:
            try:
                if e.is_dir():
                    if recursive and not e.name.startswith('.') and e.name.lower() not in SKIP_DIRS:
                        stack.append(Path(e.path))
                elif e.is_file() and not e.name.startswith('.'):
                    count += 1
                    yield Path(e.path)
            except OSError:
                continue


def scan(emu, paths, known=None):
    """[game] for one emulator. paths: [(folder, recursive)]; known: earlier results by path."""
    known = known or {}
    files, seen = {}, {}
    for root, recursive in paths:
        for f in _walk(root, recursive):
            if f.suffix.lower() in emu.extensions + discs.SHEETS:
                seen[os.path.realpath(f)] = f
            if f.suffix.lower() in emu.extensions:
                files[os.path.realpath(f)] = f
    # tracks and discs that belong to another entry
    hidden = discs.extra(list(seen.values()), emu.extensions, lambda f: bool(identify.sniff(f)))
    for f in files.values():
        suffix = f.suffix.lower()
        try:
            if suffix == '.m3u':
                hidden |= {os.path.realpath(disc) for disc in (discs.find(f, name) for name in discs.names(f)) if disc}
        except OSError:
            pass
    out = []
    for real, f in sorted(files.items(), key=lambda kv: kv[1].name.lower()):
        if real in hidden:
            continue
        if emu.id == 'dolphin' and _LATER_DISC.search(f.stem):
            continue
        try:
            st = f.stat()
        except OSError:
            continue
        stamp = [st.st_mtime_ns, st.st_size]
        old = known.get(str(f))
        info = old['info'] if old and old.get('stamp') == stamp and (
            old['info'] or f.suffix.lower() not in discs.SHEETS) else identify.sniff(f)
        if info.get('platform') and emu.accepts and info['platform'] not in emu.accepts:
            continue
        if f.suffix.lower() in emu.sure_extensions and not info.get('platform'):
            continue
        stem = discs.track(f)[0]
        if stem.lower() in discs.NO_NAME:
            stem = f.parent.name
        title = identify.title_of(info['name']) if info.get('name') else identify.title_of(stem)
        out.append({'emu': emu.id, 'path': str(f), 'title': title, 'raw': stem,
                    'id': info.get('id', ''), 'region': identify.region_of(f.stem), 'platform': emu.platform,
                    'info': info, 'stamp': stamp})
    per_folder = {}
    for g in out:
        per_folder[os.path.dirname(g['path'])] = per_folder.get(os.path.dirname(g['path']), 0) + 1
    for g in out:
        g['solo'] = per_folder[os.path.dirname(g['path'])] == 1
    return out


class Library:
    """The games of the installed emulators, scanned in the background so the screen never waits."""

    def __init__(self, store):
        self.store = store
        self.games = []
        self.busy = False
        self._known = {}
        self._waiting = []          # refreshes asked for during a scan
        self._lock = threading.Lock()

    def refresh(self, done=None, before=None):
        """Scan in the background. `before` runs first, in that thread; its result goes to `done`.
        Asked for during a scan, which may have missed what changed, it comes after it."""
        with self._lock:
            if self.busy:
                if (done, before) not in self._waiting:
                    self._waiting.append((done, before))
                return
            self.busy = True

        def work():
            result = None
            try:
                result = before() if before else None
                games = []
                for emu in detect.installed(self.store, EMULATORS.values()):
                    found = scan(emu, self.store.paths(emu.id), self._known)
                    games += found
                self._known = {g['path']: g for g in games}
                with self._lock:
                    self.games = games
            except Exception as e:
                print(f'[games] scan error: {e}')
            finally:
                with self._lock:
                    self.busy = False
                    again = self._waiting.pop(0) if self._waiting else None
                if again:
                    self.refresh(*again)
                if done:
                    done(result) if before else done()
        threading.Thread(target=work, daemon=True).start()

    def snapshot(self):
        with self._lock:
            return list(self.games)


def initial(title):
    """The letter a title is filed under: accents dropped, '#' for digits and the rest."""
    for c in unicodedata.normalize('NFD', title.casefold()):
        if c.isalnum():
            return c.upper() if c.isalpha() else '#'
    return '#'


def letter_jump(titles, index, step):
    """Where to go in a sorted list: the first title of the next (step 1) or
    previous (step -1) letter, going round at the ends. Going back from the middle
    of a letter stops at its first title."""
    if not titles:
        return 0
    letters = [initial(t) for t in titles]
    starts = [i for i, c in enumerate(letters) if i == 0 or c != letters[i - 1]]
    if step > 0:
        return next((i for i in starts if i > index), starts[0])
    return next((i for i in reversed(starts) if i < index), starts[-1])
