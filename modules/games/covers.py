"""Covers: an image beside the game, else GameTDB by game code (GameCube, Wii), else libretro-thumbnails by name."""
import json
import re
import time
import unicodedata
from pathlib import Path
from urllib.parse import quote, urljoin

import requests

from modules.games import discs, identify, paths

SIDE_NAMES = ('cover', 'folder', 'boxart', 'front')
IMAGES = ('.png', '.jpg', '.jpeg', '.webp')
LIBRETRO = 'https://raw.githubusercontent.com/libretro-thumbnails'
TREE = 'https://api.github.com/repos/libretro-thumbnails/{0}/git/trees/master?recursive=1'
GAMETDB = 'https://art.gametdb.com'
SYSTEMS = {'dolphin': 'Nintendo - GameCube', 'pcsx2': 'Sony - PlayStation 2',
           'duckstation': 'Sony - PlayStation', 'flycast': 'Sega - Dreamcast', 'rmg': 'Nintendo - Nintendo 64'}
ALSO_SEARCH = {'dolphin': ('Nintendo - Wii',)}     # one emulator, two consoles
RESULTS = 40
RETRY_S = 7 * 24 * 3600
HEADERS = {'User-Agent': 'FreeTVLauncher'}


def _is_image(data):
    return data[:8] == b'\x89PNG\r\n\x1a\n' or data[:3] == b'\xff\xd8\xff' or data[:4] == b'RIFF'


def _safe(name):
    return re.sub(r'[^\w.-]+', '_', name).strip('_')[:80] or 'game'


def libretro_name(name):
    return re.sub(r'[&*/:`<>?\\|"]', '_', name)


def _norm(name):
    return re.sub(r'[^a-z0-9]+', '', identify.title_of(name).lower())


def _words(name):
    return sorted(re.findall(r'[a-z0-9]+', identify.title_of(name).lower()))


def _flat(text):
    plain = unicodedata.normalize('NFKD', text.lower())
    return re.findall(r'[a-z0-9]+', ''.join(c for c in plain if not unicodedata.combining(c)))


def rank(names, text, region=''):
    """The names that match what was typed, best first. With none holding every word,
    those that hold some of them."""
    words = _flat(text)
    if not words:
        return []
    typed, region = ''.join(words), {'US': 'usa', 'EN': 'europe', 'JA': 'japan'}.get(region, '')
    found = []
    for name in names:
        whole = ''.join(_flat(name))
        hit = sum(len(w) for w in words if w in whole)
        if not hit:
            continue
        title = ''.join(_flat(identify.title_of(name)))
        low = name.lower()
        found.append(((len(typed) - hit, title != typed, any(t in low for t in ('(beta', '(proto', '(demo')),
                       bool(region) and region not in low, not title.startswith(typed), len(title), len(name), name),
                      name))
    found.sort()
    if found and found[0][0][0] == 0:
        found = [f for f in found if f[0][0] == 0]
    return [name for _, name in found]


def gametdb_urls(game):
    """Addresses of the cover in GameTDB for a game that has a code."""
    code = game.get('id') or ''
    if game['emu'] == 'dolphin' and len(code) == 6:
        region = {'E': 'US', 'P': 'EN', 'J': 'JA', 'K': 'KO', 'D': 'DE', 'F': 'FR', 'S': 'ES', 'I': 'IT'}.get(code[3], 'EN')
        return [f'{GAMETDB}/wii/cover/{r}/{code}.png' for r in dict.fromkeys((region, 'EN', 'US'))]
    return []


class Covers:
    def __init__(self, directory):
        self.dir = Path(directory) / 'games' / 'covers'
        self.misses_file = self.dir / 'misses.json'
        self._index = {}
        self._misses = None

    # ------------------------------------------------------------------ what is there
    @staticmethod
    def _key(game):
        return _safe(f"{game['emu']}_{game.get('id') or game['raw']}")

    def local(self, game):
        """A cover already on disk: the one the user chose, one beside the game or one
        downloaded earlier. Never touches the network."""
        key = self._key(game)
        for ext in IMAGES:
            f = self.dir / f'chosen_{key}{ext}'
            if f.is_file():
                return str(f)
        path = Path(game['path'])
        for name in dict.fromkeys((path.stem, discs.track(path)[0])):       # 'Game (Track 1)', 'Game'
            for ext in IMAGES:
                side = path.parent / f'{name}{ext}'
                if name and side.is_file():
                    return str(side)
        if game.get('solo'):
            for name in SIDE_NAMES:
                for ext in IMAGES:
                    f = path.parent / f'{name}{ext}'
                    if f.is_file():
                        return str(f)
        for ext in IMAGES:
            f = self.dir / f'{key}{ext}'
            if f.is_file():
                return str(f)
        return None

    def _chosen(self, key):
        """The cover the user picked: its file and when it was saved."""
        found = {}
        for ext in IMAGES:
            f = self.dir / f'chosen_{key}{ext}'
            try:
                found[f] = f.stat().st_mtime_ns
            except OSError:
                pass
        return found

    # ------------------------------------------------------------------ the network
    def _load_misses(self):
        if self._misses is None:
            try:
                self._misses = json.loads(self.misses_file.read_text())
            except (OSError, ValueError):
                self._misses = {}
        return self._misses

    def _missed(self, key, remember=None):
        misses = self._load_misses()
        if remember:
            misses[key] = time.time()
            try:
                self.dir.mkdir(parents=True, exist_ok=True)
                self.misses_file.write_text(json.dumps(misses))
            except OSError:
                pass
        return 0 <= time.time() - misses.get(key, 0) < RETRY_S     # below 0, the clock was ahead that day

    @staticmethod
    def _get(url):
        """The picture at an address, None when there is none. A server that cannot tell now
        (too many requests, down, a page of the network instead) raises requests.HTTPError."""
        for _ in range(3):
            r = requests.get(url, timeout=15, headers=HEADERS)
            if r.status_code == 429 or r.status_code >= 500 or r.content.lstrip()[:1] == b'<' and r.status_code == 200:
                raise requests.HTTPError(f'{r.status_code} and no picture')
            if r.status_code != 200:
                return None
            if _is_image(r.content):
                return r.content
            link = r.content.strip()            # some thumbnails only name another file
            if len(link) > 300 or not link.endswith(b'.png'):
                return None
            url = urljoin(url, quote(link.decode('utf-8', 'replace')))
        return None

    def _libretro_index(self, system):
        """The names in the thumbnails folder of a system, kept a month on disk."""
        if system in self._index:
            return self._index[system]
        cache = self.dir / f'index_{_safe(system)}.json'
        names = None
        try:
            if time.time() - cache.stat().st_mtime < 30 * 24 * 3600:
                names = json.loads(cache.read_text())
        except (OSError, ValueError):
            pass
        if names is None:
            r = requests.get(TREE.format(system.replace(' ', '_')), timeout=40, headers=HEADERS)
            r.raise_for_status()
            prefix = 'Named_Boxarts/'
            names = [n['path'][len(prefix):-4] for n in r.json().get('tree', [])
                     if n['path'].startswith(prefix) and n['path'].endswith('.png')]
            self.dir.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps(names))
        self._index[system] = names
        return names

    @staticmethod
    def _thumbnails(system):
        return f'{LIBRETRO}/{system.replace(" ", "_")}/master/Named_Boxarts/'

    def search(self, game, text):
        """[(name, address)] of the covers that match what was typed. Raises
        requests.RequestException when the list cannot be downloaded."""
        where = {}
        error = None
        for system in (SYSTEMS[game['emu']], *ALSO_SEARCH.get(game['emu'], ())):
            try:
                for name in self._libretro_index(system):
                    where.setdefault(name, system)
            except requests.RequestException as e:
                print(f'[games] cover list {system}: {e}')
                error = e
        if error and not where:
            raise error
        return [(name, self._thumbnails(where[name]) + quote(name) + '.png')
                for name in rank(where, text, game.get('region'))[:RESULTS]]

    def image(self, url):
        """The picture at an address, or None."""
        try:
            return self._get(url)
        except requests.RequestException:
            return None

    def _libretro_urls(self, game):
        system = SYSTEMS[game['emu']]
        base = self._thumbnails(system)
        urls = [base + quote(libretro_name(game['raw'])) + '.png']
        title = game.get('title') or game['raw']
        index = self._libretro_index(system)
        match = [n for n in index if _norm(n) == _norm(title)]
        if not match:                       # "007 - GoldenEye" is listed as "GoldenEye 007"
            match = [n for n in index if _words(n) == _words(title)]
        region = {'US': 'usa', 'EN': 'europe', 'JA': 'japan'}.get(game.get('region'), '')
        match.sort(key=lambda n: (region not in n.lower() if region else False, 'proto' in n.lower(),
                                  'beta' in n.lower(), len(n)))
        return urls + [base + quote(n) + '.png' for n in match[:3]]

    def fetch(self, game):
        """Download the cover of one game that has none. The path, or None when no source has
        it. With `again` in the game a new one is looked for, and only once it is here does it
        take the place of the one the user picked."""
        key = self._key(game)
        again = game.get('again')
        if not again and (self._missed(key) or self.local(game)):
            return None
        chosen = self._chosen(key) if again else {}
        urls = gametdb_urls(game)
        trouble = False
        for step in range(2):
            for url in urls:
                try:
                    data = self._get(url)
                except requests.HTTPError:
                    trouble = True          # another may have it
                    continue
                except requests.RequestException:
                    return None             # no network: try again later, do not remember it
                if data:
                    file = self._save(key, data, url)
                    now = self._chosen(key)
                    for f in (f for f in chosen if now.get(f) == chosen[f]):    # not one picked meanwhile
                        f.unlink(missing_ok=True)
                    return file
            if step == 0:
                try:
                    urls = self._libretro_urls(game)
                except requests.RequestException:
                    return None
        if not trouble:
            self._missed(key, remember=True)
        return None

    def _save(self, key, data, url):
        ext = '.jpg' if data[:3] == b'\xff\xd8\xff' else '.webp' if data[:4] == b'RIFF' else '.png'
        self.dir.mkdir(parents=True, exist_ok=True)
        dest = self.dir / f'{key}{ext}'
        paths.write_whole(dest, data)
        return str(dest)

    def import_image(self, game, source):
        """Use an image file the user chose as the cover."""
        return self.choose(game, Path(source).read_bytes())

    def choose(self, game, data):
        """Keep a picture the user picked; it wins over any other cover. Its path, or None."""
        if not _is_image(data):
            return None
        key = f'chosen_{self._key(game)}'
        file = self._save(key, data, '')
        for ext in IMAGES:                      # only now: a full disk leaves the one there was
            if str(self.dir / f'{key}{ext}') != file:
                (self.dir / f'{key}{ext}').unlink(missing_ok=True)
        return file
