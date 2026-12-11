"""
A BIOS from an address the user types. None is built in: nothing is looked for
or downloaded unless asked.

The address can be a file, a zip, or a GitHub repository, folder or file. What
arrives is only kept if it is a BIOS for the emulator.
"""
import re
import tempfile
from pathlib import Path
from urllib.parse import quote, unquote, urlparse

import requests

from modules.games import bios

HEADERS = {'User-Agent': 'FreeTVLauncher'}
MAX_BYTES = 600 << 20           # of a zip
MAX_FILES = 24                  # taken from a GitHub folder
# words in a path that tell the console, to look there first in a big repository
HINTS = {'duckstation': re.compile(r'playstation(?![ _-]*[2-5])|ps1|psx', re.I),
         'pcsx2': re.compile(r'playstation[ _-]*2|ps2', re.I)}
# the models that run the most games, taken first when there are more than MAX_FILES
PREFERRED = {'duckstation': re.compile(r'550[0-2]|700[1-3]'),
             'pcsx2': re.compile(r'0230|0220|39001|70004')}


def valid(url):
    parts = urlparse(url.strip())
    return parts.scheme in ('http', 'https') and bool(parts.netloc)


def github(url):
    """(owner, repository, ref, path, is a file) of a GitHub page, or None for any
    other address, downloads from GitHub included."""
    parts = urlparse(url.strip())
    if parts.netloc.lower() not in ('github.com', 'www.github.com'):
        return None
    bits = [unquote(b) for b in parts.path.split('/') if b]
    if len(bits) == 2:
        return bits[0], bits[1].removesuffix('.git'), 'HEAD', '', False
    if len(bits) >= 4 and bits[2] in ('tree', 'blob'):
        return bits[0], bits[1], bits[3], '/'.join(bits[4:]), bits[2] == 'blob'
    return None


def _raw(owner, repo, ref, path):
    return f'https://raw.githubusercontent.com/{owner}/{repo}/{quote(ref)}/{quote(path)}'


def _download(url, folder):
    """The file at `url`, saved in `folder`; None if it is too big."""
    with requests.get(url, stream=True, timeout=60, headers=HEADERS) as r:
        r.raise_for_status()
        name = Path(unquote(urlparse(r.url).path)).name
        target = Path(folder) / (name if name not in ('', '.', '..') else 'download')
        size = 0
        with open(target, 'wb') as out:
            for chunk in r.iter_content(1 << 16):
                size += len(chunk)
                if size > MAX_BYTES:
                    return None
                out.write(chunk)
    return target


def candidates(emu, tree, folder=''):
    """The files of a GitHub listing that could be a BIOS for `emu`, as paths
    from the top of the repository."""
    found = []
    for item in tree:
        path = f"{folder}/{item['path']}" if folder else item['path']
        if item['type'] == 'blob' and bios.may_be(emu, path, item.get('size', 0)):
            found.append(path)
    hint = HINTS.get(emu.id)
    likely = [p for p in found if hint and hint.search(p)]
    best = PREFERRED.get(emu.id)

    def order(path):
        name = path.rsplit('/', 1)[-1]
        # then .bin: others of the same size are rarely a BIOS
        return not (best and best.search(name)), not name.lower().endswith('.bin'), path
    return sorted(likely or found, key=order)[:MAX_FILES]


def _from_folder(store, emu, owner, repo, ref, folder):
    tree = quote(f'{ref}:{folder}' if folder else ref, safe=':')
    r = requests.get(f'https://api.github.com/repos/{owner}/{repo}/git/trees/{tree}?recursive=1',
                     timeout=60, headers=HEADERS)
    r.raise_for_status()
    kept = []
    for path in candidates(emu, r.json().get('tree', []), folder):
        try:
            with tempfile.TemporaryDirectory() as tmp:
                file = _download(_raw(owner, repo, ref, path), tmp)
                if file:
                    kept += bios.import_bios(store, emu, file)
        except requests.RequestException as e:          # one missing file does not stop the rest
            print(f'[games] BIOS download, {path}: {e}')
    return list(dict.fromkeys(kept))


def fetch(store, emu, url):
    """Download what is at `url`. The names saved; [] when there was no BIOS in it."""
    if not valid(url):
        return []
    url = url.strip()
    page = github(url)
    if page:
        owner, repo, ref, path, is_file = page
        if not is_file:
            return _from_folder(store, emu, owner, repo, ref, path)
        url = _raw(owner, repo, ref, path)
    with tempfile.TemporaryDirectory() as tmp:
        file = _download(url, tmp)
        return bios.import_bios(store, emu, file) if file else []
