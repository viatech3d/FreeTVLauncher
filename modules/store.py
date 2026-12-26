"""
Flathub catalogue and the commands behind the store.

Names, texts and icons come from the AppStream data flatpak keeps on disk; the
order from Flathub's own ranking (alphabetical without it). Apps are installed
for the current user only, so no password is ever asked. VacuumTube comes from
its own releases when Flathub does not offer it.
"""
import ctypes.util
import gzip
import hashlib
import json
import os
import platform
import shutil
import subprocess
import time
import urllib.request
import zlib
import xml.etree.ElementTree as ET
from pathlib import Path

from modules import update_progress
from modules.games.emulators import EMULATORS

REMOTE = 'flathub'
REMOTE_URL = 'https://dl.flathub.org/repo/flathub.flatpakrepo'
RANKING_URL = 'https://flathub.org/api/v2/collection/category/{0}?page=1&per_page=250'
MAX_AGE_S = 24 * 3600

VACUUMTUBE = 'rocks.shy.VacuumTube'
VACUUMTUBE_RELEASE = 'https://api.github.com/repos/shy1132/VacuumTube/releases/latest'
_APPIMAGES = {'x86_64': 'VacuumTube-x86_64.AppImage', 'aarch64': 'VacuumTube-arm64.AppImage'}

SECTIONS = ('video', 'music', 'games')
# apps the launcher does more with than open: YouTube on Home, the emulators in Retroteca
INTEGRATED = (VACUUMTUBE, *(e.flatpak for e in EMULATORS.values() if e.flatpak))
_XML_LANG = '{http://www.w3.org/XML/1998/namespace}lang'


def available():
    return shutil.which('flatpak') is not None


def _data_home():
    return Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local/share')


def _flatpak(*args, timeout=120, **options):
    return subprocess.run(['flatpak', *args], capture_output=True, text=True, timeout=timeout,
                          stdin=subprocess.DEVNULL, **options)


def _open(url, timeout=15):
    request = urllib.request.Request(url, headers={'User-Agent': 'FreeTVLauncher'})
    return urllib.request.urlopen(request, timeout=timeout)


# ---------------------------------------------------------------- catalogue
def appstream_dir():
    user = os.environ.get('FLATPAK_USER_DIR') or _data_home() / 'flatpak'
    found = sorted((Path(user) / 'appstream' / REMOTE).glob('*/active'))
    return found[0] if found else None


def refresh_appstream():
    """Add Flathub for this user if needed and fetch its catalogue when old.
    True when it was asked for."""
    folder = appstream_dir()
    stamp = folder / 'appstream.xml.gz' if folder else None
    if stamp and stamp.exists() and time.time() - stamp.stat().st_mtime < MAX_AGE_S:
        return False
    _flatpak('remote-add', '--user', '--if-not-exists', REMOTE, REMOTE_URL)
    _flatpak('update', '--user', '--appstream', REMOTE, timeout=300)
    return True


def section_of(categories):
    cats = set(categories)
    if 'Game' in cats:
        return 'games'
    if cats & {'Audio', 'Music'} and not cats & {'Video', 'TV'}:
        return 'music'
    if cats & {'Video', 'TV', 'AudioVideo'}:
        return 'video'
    return None


def _text(node, tag, lang):
    """The translation of `tag` for `lang`, else the untranslated one."""
    fallback = ''
    for child in node.findall(tag):
        code = child.get(_XML_LANG)
        if code is None:
            fallback = child.text or ''
        elif code == lang:
            return child.text or ''
    return fallback


def parse_catalog(stream, lang):
    """{app id: entry} of the desktop apps that belong to a section."""
    apps = {}
    for _, node in ET.iterparse(stream):
        if node.tag != 'component':
            continue
        if node.get('type') in ('desktop', 'desktop-application'):
            section = section_of(c.text for c in node.findall('categories/category'))
            # app/<id>/<arch>/<branch>
            ref = (node.findtext("bundle[@type='flatpak']") or '').split('/')
            if section and len(ref) == 4:
                app_id = ref[1]
                developer = node.find('developer')
                apps[app_id] = {
                    'id': app_id,
                    'name': _text(node, 'name', lang) or app_id,
                    'summary': _text(node, 'summary', lang),
                    'developer': _text(developer, 'name', lang) if developer is not None else '',
                    'section': section,
                    'source': REMOTE,
                }
        node.clear()
    return apps


def with_vacuumtube(apps, arch=None):
    """Offer VacuumTube from its own releases when the catalogue lacks it."""
    if VACUUMTUBE not in apps and (arch or platform.machine()) in _APPIMAGES:
        apps[VACUUMTUBE] = {'id': VACUUMTUBE, 'name': 'VacuumTube', 'summary': 'VacuumTube',
                            'developer': 'shy1132', 'section': 'video', 'source': 'release'}
    if VACUUMTUBE in apps:
        apps[VACUUMTUBE]['name'] = 'YouTube'        # as on Home
    return apps


def load_catalog(lang):
    apps = {}
    folder = appstream_dir()
    if folder:
        try:
            with gzip.open(folder / 'appstream.xml.gz') as stream:
                apps = parse_catalog(stream, lang)
        except (OSError, EOFError, zlib.error, ET.ParseError) as e:
            print(f'[store] catalogue: {e}')
    return with_vacuumtube(apps)


def icon_path(app_id):
    folder = appstream_dir()
    if folder:
        for size in ('128x128', '64x64'):
            path = folder / 'icons' / size / f'{app_id}.png'
            if path.exists():
                return str(path)
    return None


def saved_ranking(cache_dir):
    """(ranking, age in seconds) of the last one fetched, or ({}, ...)."""
    cache = Path(cache_dir) / 'store_ranking.json'
    try:
        saved = json.loads(cache.read_text(encoding='utf-8'))
        age = time.time() - cache.stat().st_mtime
    except (OSError, ValueError):
        return {}, MAX_AGE_S
    if not isinstance(saved, dict):
        return {}, MAX_AGE_S
    return {k: v for k, v in saved.items() if isinstance(v, int)}, age


def ranking(cache_dir):
    """{app id: installs last month} from Flathub, cached for a day."""
    saved, age = saved_ranking(cache_dir)
    if saved and age < MAX_AGE_S:
        return saved
    ranks = {}
    try:
        for category in ('audiovideo', 'game'):
            with _open(RANKING_URL.format(category)) as response:
                for hit in json.load(response)['hits']:
                    ranks[hit['app_id']] = int(hit.get('installs_last_month') or 0)
    except Exception as e:
        print(f'[store] ranking: {e}')
        return saved
    try:
        (Path(cache_dir) / 'store_ranking.json').write_text(json.dumps(ranks), encoding='utf-8')
    except OSError as e:
        print(f'[store] ranking not saved: {e}')
    return ranks


def ordered(apps, ranks, section=None):
    """Apps of a section (all of them if None), most installed first."""
    chosen = [a for a in apps.values() if section is None or a['section'] == section]
    return sorted(chosen, key=lambda a: (-ranks.get(a['id'], 0), a['name'].casefold()))


def integrated(apps):
    """The apps of the catalogue that work with the launcher, always in the same order."""
    return [apps[i] for i in INTEGRATED if i in apps]


def download_size(app_id):
    """Download size as flatpak writes it, or ''."""
    out = _flatpak('remote-info', '--user', REMOTE, app_id, timeout=60, env=update_progress.flatpak_env()).stdout
    for line in out.splitlines():
        key, _, value = line.partition(':')
        if key.strip() == 'Download':
            return value.strip().replace('\xa0', ' ')
    return ''


# ---------------------------------------------------------------- installing
def appimage_path():
    return _data_home() / 'FreeTVLauncher' / 'apps' / f'{VACUUMTUBE}.AppImage'


def desktop_path():
    return _data_home() / 'applications' / f'{VACUUMTUBE}.desktop'


def installed():
    """{app id: 'user' | 'system' | 'release'}. Raises when flatpak cannot tell."""
    found = {}
    listed = _flatpak('list', '--app', '--columns=application,installation', timeout=30)
    if listed.returncode != 0:
        raise OSError(f'flatpak list: {listed.stderr.strip()[-200:]}')
    for line in listed.stdout.splitlines():
        parts = line.split('\t')
        if len(parts) == 2 and found.get(parts[0]) != 'user':
            found[parts[0]] = parts[1]
    if appimage_path().exists():
        found.setdefault(VACUUMTUBE, 'release')
    return found


def _transaction(args, on_percent):
    def read(output):
        percent = update_progress.parse_flatpak(output)
        if percent is not None:
            on_percent(percent)
    # English, and on a terminal: only there it tells how far it is
    env = dict(update_progress.flatpak_env(), TERM='xterm', COLUMNS='120')
    code, output = update_progress.run(['flatpak', *args], read, timeout=3600, env=env, terminal=True)
    if code != 0:
        print(f'[store] flatpak {args[0]} failed:\n{output[-600:]}')
    return code == 0


def _write_desktop():
    # without libfuse2 an AppImage only runs unpacked
    flag = '' if ctypes.util.find_library('fuse') else ' --appimage-extract-and-run'
    path = desktop_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('[Desktop Entry]\nType=Application\nName=VacuumTube\n'
                    f'Exec="{appimage_path()}"{flag}\nCategories=AudioVideo;\n', encoding='utf-8')


def _install_release(on_percent, arch=None):
    """Download the AppImage of the last release, checked against its SHA-256."""
    name = _APPIMAGES[arch or platform.machine()]
    target = appimage_path()
    part = target.with_suffix('.part')
    try:
        with _open(VACUUMTUBE_RELEASE) as response:
            asset = next(a for a in json.load(response)['assets'] if a['name'] == name)
        target.parent.mkdir(parents=True, exist_ok=True)
        digest, done = hashlib.sha256(), 0
        with _open(asset['browser_download_url'], timeout=60) as response, open(part, 'wb') as f:
            while chunk := response.read(1 << 18):
                f.write(chunk)
                digest.update(chunk)
                done += len(chunk)
                on_percent(99 * done // max(asset['size'], 1))
        if asset.get('digest') != f'sha256:{digest.hexdigest()}':
            raise ValueError('checksum mismatch')
        part.chmod(0o755)
        _write_desktop()            # before: without it the app would be there and could not be opened
        os.replace(part, target)
        return True
    except Exception as e:
        print(f'[store] {name}: {e}')
        part.unlink(missing_ok=True)
        if not target.exists():
            desktop_path().unlink(missing_ok=True)
        return False


def install(app, on_percent):
    if app['source'] == 'release':
        return _install_release(on_percent)
    return _transaction(['install', '--user', '-y', REMOTE, app['id']], on_percent)


def uninstall(app_id, where, on_percent):
    if where == 'release':
        appimage_path().unlink(missing_ok=True)
        desktop_path().unlink(missing_ok=True)
        return True
    return _transaction(['uninstall', '--user', '-y', app_id], on_percent)
