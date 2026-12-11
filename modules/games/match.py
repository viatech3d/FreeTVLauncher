"""Telling which emulator a launcher entry is."""
import os
import shlex

from modules.games.emulators import EMULATORS


def emulator_of(app):
    """The emulator an app entry starts (its tile, or one of our game entries), or None."""
    game = app.get('game')
    if game:
        return EMULATORS.get(game.get('emu'))
    command = app.get('path', '')
    try:
        parts = shlex.split(command)
    except ValueError:
        parts = command.split()
    names = {os.path.basename(p).lower() for p in parts[:1]}
    names |= {p.split('=', 1)[1].lower() for p in parts if p.startswith('--command=')}
    for emu in EMULATORS.values():
        if emu.flatpak in command or names & {b.lower() for b in emu.binaries}:
            return emu
    return None
