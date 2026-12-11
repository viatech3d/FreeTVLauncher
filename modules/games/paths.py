"""Where the games frontend keeps things: all of it inside the launcher's own folder.

    roms/<system>/      games, which the user drops here
    bios/<emulator>/    BIOS files, imported or downloaded
    saves/<emulator>/   saves, memory cards and save states
"""
import os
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
    try:
        for emu in emulators:
            for system in emu.systems:
                roms(home, system).mkdir(parents=True, exist_ok=True)
            if emu.needs_bios:
                bios_dir(home, emu).mkdir(parents=True, exist_ok=True)
            saves_dir(home, emu).mkdir(parents=True, exist_ok=True)
    except OSError as e:
        print(f'[games] could not create folders: {e}')
