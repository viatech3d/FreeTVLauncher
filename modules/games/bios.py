"""
BIOS files are never shipped: the user brings them, as a folder, a loose file or a .zip.
They are kept in the user's own config, never in the project.

PlayStation and PS2 ones are recognised by what is inside them, whatever they
are called; a zip is searched through, zips inside it too.
"""
import io
import re
import zipfile
import zlib
from pathlib import Path

from modules.games import paths

MAX_BYTES = 16 << 20
MAX_INNER_ZIP = 128 << 20
MAKER = b'Sony Computer Entertainment'          # near the start of both
PS1_SIZE = 512 << 10
PS2_SIZES = (1 << 20, 8 << 20)
PS2_EXTRAS = ('.rom1', '.rom2', '.erom', '.nvm', '.mec')    # files that go with a PS2 BIOS
RECOGNISED = ('duckstation', 'pcsx2')


def own_dir(store, emu):
    return paths.bios_dir(store.home, emu)


def has_bios(store, emu, found=None):
    """Whether a usable BIOS is in the folder the user chose or the imported ones."""
    folders = [store.setting(emu.id, 'bios'), own_dir(store, emu)]
    return any(f and any(x.suffix.lower() == '.bin' for x in emu.bios_files(f)) for f in folders)


def kind_of(data):
    """The emulator a BIOS is for, told by its contents, or None."""
    if MAKER not in data[:0x1000]:
        return None
    # the PS2 one is a little file system, with a directory and a version file
    if PS2_SIZES[0] <= len(data) <= PS2_SIZES[1] and b'RESET\0\0\0\0\0' in data and b'ROMVER' in data:
        return 'pcsx2'
    if len(data) == PS1_SIZE:
        return 'duckstation'
    return None


def version(file):
    """The version a PS2 BIOS says it is (230 for 2.30), 0 if it says none."""
    try:
        found = re.search(rb'(\d{4})[A-Z][CDZ]\d{8}', Path(file).read_bytes())
    except OSError:
        return 0
    return int(found.group(1)) if found else 0


def may_be(emu, name, size):
    """Worth reading (or downloading) to see whether it is a BIOS for `emu`."""
    if emu.id == 'duckstation':
        return size == PS1_SIZE
    if emu.id == 'pcsx2':
        return PS2_SIZES[0] <= size <= PS2_SIZES[1] or (Path(name).suffix.lower() in PS2_EXTRAS and size <= MAX_BYTES)
    return size <= MAX_BYTES and emu.is_bios(name, size)


def keep(store, emu, name, data):
    """Save `data` if it is a BIOS for `emu`. The name it got, or None."""
    name = Path(name).name                      # only the name: nothing can leave the folder
    if emu.id in RECOGNISED:
        if kind_of(data) == emu.id:
            stem = Path(name).stem
            name = stem if stem.lower().endswith('.bin') else f'{stem}.bin'     # emulators look for .bin
        elif not (emu.id == 'pcsx2' and Path(name).suffix.lower() in PS2_EXTRAS):
            return None
    elif not emu.is_bios(name, len(data)):
        return None
    if not name or name.startswith('.'):
        return None
    return place(own_dir(store, emu), name, data)


def place(dest, name, data):
    """Save a BIOS in a folder without replacing another of the same name. The name it got."""
    dest.mkdir(parents=True, exist_ok=True)
    target, n = dest / name, 1
    # same name, another BIOS (not this one cut short by a full disk)
    while target.exists() and not data.startswith(target.read_bytes()):
        n += 1
        target = dest / f'{Path(name).stem}-{n}{Path(name).suffix}'
    if not target.exists() or target.stat().st_size != len(data):
        paths.write_whole(target, data)
    return target.name


def _from_zip(store, emu, z, nested=False):
    kept = []
    for info in z.infolist():
        name = Path(info.filename).name
        if info.is_dir() or not name:
            continue
        try:
            if name.lower().endswith('.zip') and not nested and info.file_size <= MAX_INNER_ZIP:
                with zipfile.ZipFile(io.BytesIO(z.read(info))) as inner:
                    kept += _from_zip(store, emu, inner, True)
            elif may_be(emu, name, info.file_size):
                saved = keep(store, emu, name, z.read(info))
                if saved:
                    kept.append(saved)
        except (zipfile.BadZipFile, RuntimeError, NotImplementedError, zlib.error, EOFError) as e:
            print(f'[games] BIOS, {name} in zip: {e}')          # damaged or with a password
    return kept


def import_bios(store, emu, source):
    """Take BIOS files from a .zip or one file. The names kept; [] when there was none to use."""
    source = Path(source)
    kept = []
    if zipfile.is_zipfile(source):
        with zipfile.ZipFile(source) as z:
            kept = _from_zip(store, emu, z)
    elif source.is_file() and may_be(emu, source.name, source.stat().st_size):
        saved = keep(store, emu, source.name, source.read_bytes())
        kept = [saved] if saved else []
    return list(dict.fromkeys(kept))
