"""Where the games frontend keeps things: all of it inside the launcher's own folder.

    roms/<system>/      games, which the user drops here
    bios/<emulator>/    BIOS files, imported or downloaded
    saves/<emulator>/   saves, memory cards and save states
"""
import contextlib
import hashlib
import os
import shutil
import stat
from pathlib import Path

LAUNCHER_DIR = Path(__file__).resolve().parents[2]


def launcher_home(config_dir):
    """The launcher folder, or a folder in the user's config when this one is read-only."""
    if os.access(LAUNCHER_DIR, os.W_OK):
        return LAUNCHER_DIR
    return Path(config_dir) / 'launcher'


def roms(home, system=None):
    return (Path(home) / 'roms' / system if system else Path(home) / 'roms').resolve()


def bios_dir(home, emu):
    return (Path(home) / 'bios' / emu.id).resolve()


def saves_dir(home, emu):
    return (Path(home) / 'saves' / emu.id).resolve()


def prepare(home, emulators):
    """Create the folders, so the user sees where to put things."""
    for emu in emulators:
        wanted = [roms(home, system) for system in emu.systems] + [saves_dir(home, emu)]
        if emu.needs_bios:
            wanted.append(bios_dir(home, emu))
        for folder in wanted:
            try:
                folder.mkdir(parents=True, exist_ok=True)
            except OSError as e:                # one may be a link to a disk that is not there
                print(f'[games] could not create folders: {e}')


def write_whole(path, data, like=None):
    """Write a file at once: a full disk or a power cut leaves the one before, never half of
    the new one, which keeps its permissions. like: a file whose date and permissions it gets."""
    path = Path(os.path.realpath(path))         # a link goes on being one
    tmp = path.with_name(f'.ftvl-{hashlib.sha1(os.fsencode(path.name)).hexdigest()[:12]}.tmp')
    try:
        mode = stat.S_IMODE(os.stat(like or path).st_mode)
    except OSError:
        mode = None
    try:
        tmp.unlink(missing_ok=True)             # left by a power cut: it may be read-only
        with open(tmp, 'wb') as f:
            if mode is not None:                # before there is anything to read in it
                with contextlib.suppress(OSError):      # some disks have no permissions
                    os.fchmod(f.fileno(), mode)
            f.write(data)
            f.flush()
            os.fsync(f.fileno())                # before the rename: a power cut could leave it empty
        if like:
            shutil.copystat(like, tmp)
        os.replace(tmp, path)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise
