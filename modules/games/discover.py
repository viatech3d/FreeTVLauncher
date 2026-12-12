"""Looking for game folders and BIOS files so the user does not have to."""
import os
import time
from pathlib import Path

from modules.games import discs, identify
from modules.games.emulators import EMULATORS

ROOT_NAMES = ('Games', 'games', 'Juegos', 'juegos', 'Jeux', 'Spiele', 'Giochi', 'ROMs', 'roms', 'Roms', 'Emulation',
              'emulation', 'Emulators', 'Downloads', 'Documents', 'Desktop', 'Public')
GENERIC = ('.iso', '.bin', '.img', '.mdf', '.mds', '.ccd', '.gz', '.cue', '.zip', '.7z')       # many things use these
LIMIT_S = 10
DEPTH = 5


def roots():
    home = Path.home()
    out = [home / n for n in ROOT_NAMES]
    user = os.environ.get('USER') or home.name
    for base in (Path('/mnt'), Path('/media') / user, Path('/run/media') / user, Path('/media')):
        try:
            out += [base / n for n in sorted(os.listdir(base))]
        except OSError:
            pass
    seen, uniq = set(), []
    for r in out:
        if r.is_dir() and os.path.realpath(r) not in seen:
            seen.add(os.path.realpath(r))
            uniq.append(r)
    return uniq


def _walk(root, deadline):
    stack = [(Path(root), 0)]
    while stack and time.monotonic() < deadline:
        folder, depth = stack.pop()
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for e in entries:
            try:
                if e.is_dir(follow_symlinks=False):
                    if depth < DEPTH and not e.name.startswith('.'):
                        stack.append((Path(e.path), depth + 1))
                elif e.is_file():
                    yield Path(e.path)
            except OSError:
                pass


def _which(path):
    """The emulator a file belongs to, if the disc or the folder names say so."""
    suffix = path.suffix.lower()
    options = [e for e in EMULATORS.values() if suffix in e.extensions]
    kind = identify.sniff(path).get('platform') if suffix in ('.gcm',) + discs.IMAGES + discs.SHEETS else None
    if kind:
        options = [e for e in options if kind in e.accepts]
    if len(options) == 1 and (suffix not in GENERIC or kind):
        return options[0]
    parts = [p.lower() for p in path.parent.parts]
    hinted = [e for e in options if any(h in part for h in e.folder_hints for part in parts)]
    return hinted[0] if len(hinted) == 1 else None


def find_games(extra_roots=(), defaults=False):
    """[(emulator id, folder)]: where games of each emulator were found."""
    deadline = time.monotonic() + LIMIT_S
    found = {}
    for root in list(extra_roots) + (roots() if defaults else []):
        for f in _walk(root, deadline):
            if time.monotonic() > deadline:
                break
            if f.suffix.lower() not in {x for e in EMULATORS.values() for x in e.extensions}:
                continue
            emu = _which(f)
            if not emu:
                continue
            found.setdefault(emu.id, set()).add(_container(f, emu))
    out = []
    for eid, folders in found.items():
        for folder in sorted(folders):
            if not any(o != folder and folder.is_relative_to(o) for o in folders):
                out.append((eid, folder))
    return out


def _container(f, emu):
    """The folder to add: the one named for the platform, else the game's own."""
    for parent in f.parents:
        if parent == Path.home() or parent == parent.parent:
            break
        if any(h == parent.name.lower() or parent.name.lower().startswith(h) for h in emu.folder_hints):
            return parent
    return f.parent


def find_bios(emu, extra_roots=()):
    """A folder with BIOS files the emulator can use."""
    deadline = time.monotonic() + LIMIT_S
    for root in list(extra_roots):
        for f in _walk(root, deadline):
            if f.parent.name.lower() in ('bios', 'bioses') or 'bios' in f.name.lower() or f.name.lower().startswith('scph'):
                if emu.bios_files(f.parent):
                    return f.parent
    return None
