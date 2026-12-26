"""Everything needed to start one game: the command, the emulator's files and the checks before."""
import os
import shlex
from pathlib import Path

from modules.games import bios, check, controllers, detect, discs, inifile
from modules.games.emulators import EMULATORS


class LaunchError(Exception):
    """A problem the user can fix: a short English text with {0} for the name, translated when shown."""

    def __init__(self, text, *args):
        super().__init__(text)
        self.text, self.args_ = text, args


def sync_bios(emu, store):
    """Gather the BIOS files in the launcher's bios folder, which the emulator reads. The BIOS file name.

    They come from the folder the user chose and from the ones imported or downloaded."""
    target = bios.own_dir(store, emu)
    chosen = store.setting(emu.id, 'bios')
    if chosen and Path(chosen).is_dir() and Path(chosen).resolve() != target.resolve():
        target.mkdir(parents=True, exist_ok=True)
        for f in emu.bios_files(chosen):
            try:
                # the files that go with a BIOS are written by the emulator: only the first time
                if f.suffix.lower() == '.bin' or not (target / f.name).exists():
                    bios.place(target, f.name, f.read_bytes())
            except OSError as e:                # there may be another that works
                print(f'[games] BIOS {f.name}: {e}')
    main = [f for f in emu.bios_files(target) if f.suffix.lower() == '.bin'] if target.is_dir() else []
    if not main:
        raise LaunchError('{0} BIOS missing', emu.platform)
    # PCSX2 is told which one to use: the newest. DuckStation picks by the game's region
    main.sort(key=lambda f: (-bios.version(f) if emu.id == 'pcsx2' else 0,
                             not f.name.lower().startswith('scph'), f.name.lower()))
    return main[0].name


def setup_controllers(emu, store):
    """Write the controller bindings now. The number of controllers set up (0 when none is connected)."""
    found = detect.find(emu, store.emulator(emu.id).get('command'))
    pads = controllers.pads()
    if not found or not pads:
        return 0
    for name, vals in emu.controller_files(pads, controllers.options(store, emu.id)).items():
        inifile.update(emu.files_dir(store.home, found.sandboxed) / name, vals)
    return emu.pads_used(pads)


def plan(game, store, resume=None):
    """argv to start `game`, on the save state `resume` (slot, file) when given.
    Raises LaunchError when it cannot be started."""
    emu = EMULATORS[game['emu']]
    path = Path(game['path'])
    if not path.exists():
        raise LaunchError('Game file not found')
    wrong = check.problem(path, emu.id)
    if wrong:
        raise LaunchError(*wrong)
    found = detect.find(emu, store.emulator(emu.id).get('command'))
    if not found:
        raise LaunchError('{0} not installed', emu.name)
    stored = dict(store.emulator(emu.id)['settings'])
    stored.update(store.game_settings(game['path']))
    values = emu.values(stored)
    bios_name = sync_bios(emu, store) if emu.needs_bios else None
    storage = emu.storage(store.home)
    files = emu.files_dir(store.home, found.sandboxed)
    opts = controllers.options(store, emu.id)
    pads = controllers.pads() if opts['pad_auto'] else []
    updates = {}
    if emu.ini:
        updates[emu.ini] = emu.ini_values(values, found.sandboxed, bios_name)
        updates[emu.ini].update(storage['ini'])
        ini = emu.ini_path(found.sandboxed)
        new = {k: v for k, v in emu.first_values.items() if inifile.read(ini, *k) is None}
        clashing = emu.other_hotkeys(inifile.section(ini, emu.hotkey_section))
        updates[emu.ini] = {**new, **clashing, **updates[emu.ini]}
    for files_to_set in (storage.get('files', {}), emu.setting_files(values, found.sandboxed),
                         emu.controller_files(pads, opts) if pads else {}):
        for name, vals in files_to_set.items():
            updates.setdefault(name, {}).update(vals)
    try:
        for folder in storage['rw'] + storage['ro'] + storage['make']:
            Path(folder).mkdir(parents=True, exist_ok=True)
        state_args = emu.own_states(store.home, path)
        for name, text in emu.extra_files().items():
            inifile.write_keeping_backup(emu.config_dir(found.sandboxed) / name, text)
        for name, vals in updates.items():
            inifile.update(emu.ini_path(found.sandboxed) if name == emu.ini else files / name, vals)
    except OSError:
        raise LaunchError('Could not set up {0}', emu.name)
    try:
        disc, disc_folders = discs.playable(path, emu, store.dir / 'games' / 'discs')
    except OSError:
        raise LaunchError('Could not set up {0}', emu.name)
    mappings = ''
    if pads and (emu.own_menu or emu.needs_mappings):
        # one with a menu of its own does not get the buttons that open it
        mappings = '\n'.join(controllers.sdl_mappings() if emu.own_menu else controllers.sdl_mappings(drop=()))
    argv = list(found.argv)
    if found.sandboxed:
        folders = {str(path.parent)} | disc_folders
        folder = store.setting(emu.id, 'bios')
        if folder:
            folders.add(str(folder))
        folders |= {str(f) for f in storage['ro']}
        argv += [f'--filesystem={f}:ro' for f in sorted(folders)]      # only what it must read
        argv += [f'--filesystem={f}:rw' for f in sorted(str(f) for f in storage['rw'])]
        # the sandbox may lack the user's locale: some emulators (Dolphin, writing the date of a
        # save state) then abort. This one is in every runtime
        argv.append('--env=LC_ALL=C.UTF-8')
        if mappings:
            argv.append('--env=SDL_GAMECONTROLLERCONFIG=' + mappings)
        argv.append(found.flatpak)
    elif mappings:
        argv = ['env', 'SDL_GAMECONTROLLERCONFIG=' + mappings] + argv
    slot = resume[0] if resume else store.slot(game['path'])
    extra = (storage['args'] + state_args + (emu.controller_args(pads, opts) if pads else []) + emu.slot_args(slot)
             + emu.resume_args(resume))
    return argv + emu.command(emu.args(str(disc), values), extra)


def entry(game, store, cover=None, resume=None):
    """The launcher entry that runs a game. 'game' marks it as one of ours."""
    argv = plan(game, store, resume)
    return {'name': game['title'], 'path': ' '.join(shlex.quote(a) for a in argv), 'category': 'Games',
            'cover': cover or '', 'platform': game['platform'], 'game': {'emu': game['emu'], 'path': game['path'],
                     'slot': resume[0] if resume else store.slot(game['path']), 'id': game.get('id', '')}}
