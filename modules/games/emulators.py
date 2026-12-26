"""
What is known of each emulator: where it lives, what it plays, how it starts
a game without its window and which basic settings the launcher offers.

A new emulator is one more entry in EMULATORS.
"""
import ctypes
import ctypes.util
import gzip
import hashlib
import os
import re
import shlex
import struct
import zipfile
import zlib
from pathlib import Path

from modules.i18n import tr
from modules.games import discs, paths

# Keys for the save states, as (key code, name). One key does one thing: with a
# combo such as Shift+F1 some emulators also see F1 alone, and load while saving.
LOAD_KEYS = tuple((58 + n, f'F{n}') for n in range(1, 9))
SAVE_KEYS = ((67, 'F9'), (68, 'F10'), (87, 'F11'), (88, 'F12'),
             (110, 'Insert'), (102, 'Home'), (107, 'End'), (111, 'Delete'))


PICTURE_LIMIT = 16 << 20        # bytes of a picture taken out of a save state


class Setting:
    """kind: 'choice' (options: [(value, label)]) or 'folder' (a path the user picks)."""

    def __init__(self, key, label, options=None, default=None, kind='choice', target=None, hint=None):
        self.key, self.label, self.options = key, label, options or []
        self.default, self.kind, self.hint = default, kind, hint
        self.target = target or {}      # how it is applied: {'arg': ...} or {'ini': (section, key)}

    def label_of(self, value):
        return next((label for v, label in self.options if v == value), str(value))


def _toggle(key, label, default, **target):
    return Setting(key, label, [(True, tr('On')), (False, tr('Off'))], default, target=target)


def _scale(key, label, default, **target):
    return Setting(key, label, [(n, f'{n}x') for n in (1, 2, 3, 4, 5, 6)], default, target=target)


LANGS = [('', tr('Auto')), ('en', 'English'), ('es', 'Español'), ('fr', 'Français'), ('de', 'Deutsch'), ('it', 'Italiano')]


def system_language():
    from modules import i18n
    return i18n.LANGUAGE if i18n.LANGUAGE in ('en', 'es', 'fr', 'de', 'it') else 'en'


class Emulator:
    id = ''
    photo = ''                      # its console, a file in assets/games
    name = ''
    platform = ''
    extensions = ()
    sure_extensions = ()            # of those, the ones listed only if the disc itself says its console
    flatpak = ''
    flatpak_command = None
    binaries = ()
    appimage = ''                   # start of the AppImage file name
    players = 0   # controller ports of the console that the emulator handles
    cover_size = (210, 290)     # a cover in the list of this console, shaped like its boxes
    config_name = ''                # folder of its config, under XDG_CONFIG_HOME
    ini = ''                        # settings file inside it, for the ini settings
    slots = 8                       # save state slots offered in the pause menu
    own_menu = False                # opens its own menu on Select: hidden so ours comes first
    needs_bios = False
    bios_dir = ''                   # where the emulator wants its BIOS, inside its data folder
    folder_hints = ()               # words that tell a folder of games of this platform
    accepts = ()                    # what a disc can say it is: 'gc', 'wii', 'ps1', 'ps2', 'dc'
    settings = ()
    fixed_args = ()                 # always passed
    first_values = {}               # written to its .ini only when it does not have them
    systems = ()                    # folder names under roms/ that hold its games
    reserved_keys = ()              # key names its .ini may only use for our save and load
    hotkey_section = 'Hotkeys'
    key_value = 'Keyboard/{0}'      # how a key is written in that section
    vibration_toggle = True         # False when vibration is one of its own options
    needs_mappings = False          # True to give it the launcher's names and layout of the pads
    unbound = ''                    # the value of a hotkey with no key
    boot_error = None               # a pattern in its output: the game did not start
    needs_code = False              # its save states can only be found by the code of the game
    boot_code = None                # a pattern in its output: the code it names the save states after
    boot_steps = None               # (output when it starts loading, when it has, seconds between)
    shot_key = None                 # key code of its screenshot, when its states carry no picture

    # ------------------------------------------------------------ files of the emulator
    def config_dir(self, flatpak):
        if flatpak:
            return Path.home() / '.var/app' / self.flatpak / 'config' / self.config_name
        base = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config')
        return base / self.config_name

    def data_dir(self, flatpak):
        """Where it keeps its BIOS and saves."""
        if flatpak:
            return self.config_dir(True)
        base = Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local/share')
        return base / self.config_name

    def files_dir(self, home, flatpak):
        """Where the files we write for it go (its settings file, controller files)."""
        return self.config_dir(flatpak)

    def setting_files(self, values, flatpak):
        """Options kept outside its main .ini: {file name: {(section, key): value}}."""
        return {}

    def storage(self, home):
        """Keep its saves inside the launcher: {'ini': {(section, key): value}, 'args': [...],
        'rw': [folders it writes], 'ro': [folders it reads]}."""
        return {'ini': {}, 'args': [], 'rw': [], 'ro': [], 'make': []}

    def ini_path(self, flatpak):
        return self.config_dir(flatpak) / self.ini if self.ini else None

    # ------------------------------------------------------------ the command line
    def values(self, stored):
        """The setting values to use: the user's, else the defaults."""
        stored = stored or {}
        return {s.key: stored.get(s.key, s.default) for s in self.settings if s.kind == 'choice'}

    def args(self, path, values):
        """Arguments that start `path` full screen, with the settings that go on the command line."""
        raise NotImplementedError

    def ini_values(self, values, flatpak, bios=None):
        """{(section, key): value} to write into the emulator's own file before starting."""
        return {}

    def state_keys(self, kind, slot):
        """Key codes to press for 'save' or 'load' on a slot."""
        return ((SAVE_KEYS if kind == 'save' else LOAD_KEYS)[slot - 1][0],)

    def state_script(self, kind, slot, current):
        """Key presses, one tuple at a time, that save or load. Most emulators take one key."""
        return [self.state_keys(kind, slot)]

    def extra_files(self):
        """{path in the config folder: text} the emulator needs written before it starts."""
        return {}

    def slot_args(self, slot):
        """Command line arguments that start the game on a state slot."""
        return []

    def own_states(self, home, path):
        """Command line arguments for a game whose save states need a folder of their own, made here."""
        return []

    def states_to_copy(self, home, path):
        """[(file, its copy)] that own_states has yet to make: they take a while."""
        return []

    def state_file(self, home, game, slot):
        """The save state of the game in a slot, or None when the slot is empty."""
        return None

    def state_whole(self, file):
        """Whether a save state just written has its end too."""
        return True

    def resume_args(self, state):
        """Command line arguments that start the game on `state`, a (slot, file), or fresh with None."""
        return []

    def command(self, args, extra):
        """Where the extra arguments go among those of args()."""
        return args + extra

    def state_picture(self, file):
        """The picture inside a save state: PNG bytes, (width, height, RGBA bytes) or None."""
        return None

    def shots_dir(self, home):
        """Where its screenshots land, for the ones with a shot_key."""
        return None

    def hotkeys(self):
        """{(section, key): value} that bind the state keys above in the emulator's own file."""
        return {}

    def other_hotkeys(self, section):
        """{(section, key): ''} for the hotkeys of its .ini, given as {key: value}, that would
        also fire when we press ours."""
        ours = {k for _, k in self.hotkeys()}
        taken = {self.key_value.format(name) for name in self.reserved_keys}
        return {(self.hotkey_section, k): self.unbound for k, v in section.items()
                if k not in ours and v.split('&')[-1].strip() in taken}

    def pads_used(self, pads):
        """How many of the connected controllers get a port."""
        return min(self.players, len(pads))

    def controller_files(self, pads, opts):
        """{file name in its config folder: {(section, key): value}}: a controller in each port
        that has a pad, the other ports empty."""
        return {}

    def controller_args(self, pads, opts):
        """The same, for what goes on the command line."""
        return []

    def is_bios(self, name, size):
        """Whether a file of this name and size is a BIOS this emulator can use."""
        return False

    def bios_files(self, folder):
        """The BIOS files in `folder` the emulator can use."""
        return [f for f in _files(folder) if self.is_bios(f.name, _size(f))]


def _aniso(key, label, **target):
    return Setting(key, label, [(0, tr('Off')), (2, '2x'), (4, '4x'), (8, '8x'), (16, '16x')], 0, target=target)


class Dolphin(Emulator):
    id, name, platform = 'dolphin', 'Dolphin', 'GameCube / Wii'
    photo = 'ced97c61-ed7a-4dca-b933-a5fd570f4e11'
    extensions = ('.iso', '.rvz', '.gcm', '.wbfs', '.gcz', '.ciso', '.wia')
    flatpak = 'org.DolphinEmu.dolphin-emu'
    flatpak_command = '/app/bin/dolphin-emu-wrapper'
    binaries = ('dolphin-emu',)
    appimage = 'dolphin'
    config_name = 'dolphin-emu'
    accepts = ('gc', 'wii')
    folder_hints = ('gamecube', 'game cube', 'gc', 'wii', 'ngc', 'dolphin', 'nintendo')
    GC_LANG = {'en': 0, 'de': 1, 'fr': 2, 'es': 3, 'it': 4}
    WII_LANG = {'en': 1, 'de': 2, 'fr': 3, 'es': 4, 'it': 5}
    systems = ('gamecube', 'wii')
    players = 4
    needs_mappings = True           # finds each pad by name: its SDL must use ours
    shot_key = 104                  # Page Up
    needs_code = True

    def shots_dir(self, home):
        return paths.saves_dir(home, self) / 'ScreenShots'

    def files_dir(self, home, flatpak):
        return paths.saves_dir(home, self) / 'Config'

    def storage(self, home):
        user = paths.saves_dir(home, self)           # its whole user folder: config, cards, states
        # a new user folder would ask about usage statistics over the game
        answered = {('Analytics', 'PermissionAsked'): True, ('Analytics', 'Enabled'): False}
        return {'ini': {}, 'args': ['-u', str(user)], 'rw': [user], 'ro': [], 'make': [],
                'files': {'Dolphin.ini': answered, 'Hotkeys.ini': self.hotkeys()}}

    def state_file(self, home, game, slot):
        if not game.get('id'):
            return None
        return _existing(paths.saves_dir(home, self) / 'StateSaves' / f"{game['id']}.s{slot:02d}")

    def resume_args(self, state):
        return [f'--save_state={state[1]}'] if state else []

    def hotkeys(self):
        # a Hotkeys.ini of its own leaves every other hotkey unbound
        out = {('Hotkeys', 'Device'): 'XInput2/0/Virtual core pointer',
               ('Hotkeys', 'General/Take Screenshot'): '`Prior`'}
        for n in range(1, self.slots + 1):
            out[('Hotkeys', f'Load State/Load State Slot {n}')] = f'`{LOAD_KEYS[n - 1][1]}`'
            out[('Hotkeys', f'Save State/Save State Slot {n}')] = f'`{SAVE_KEYS[n - 1][1]}`'
        return out

    def __init__(self):
        self.settings = (
            Setting('backend', tr('Video'), [('', tr('Auto')), ('Vulkan', 'Vulkan'), ('OGL', 'OpenGL')], '',
                    target={'arg': 'Dolphin.Core.GFXBackend'}),
            _scale('scale', tr('Resolution'), 2, arg='Graphics.Settings.InternalResolution'),
            Setting('aspect', tr('Screen shape'), [(0, tr('Auto')), (1, '16:9'), (2, '4:3'), (3, tr('Stretch'))], 0,
                    target={'arg': 'Graphics.Settings.AspectRatio'}),
            Setting('aniso', tr('Texture filtering'), [(0, tr('Off')), (1, '2x'), (2, '4x'), (3, '8x'), (4, '16x')], 0,
                    target={'arg': 'Graphics.Enhancements.MaxAnisotropy'}),
            _toggle('vsync', tr('Vertical sync'), True, arg='Graphics.Hardware.VSync'),
            _toggle('fps', tr('Show FPS'), False, arg='Graphics.Settings.ShowFPS'),
            Setting('language', tr('Game language'), LANGS, ''),
        )

    def args(self, path, values):
        out = ['--batch', f'--exec={path}']
        forced = {'Dolphin.Display.Fullscreen': 'True', 'Dolphin.Interface.ConfirmStop': 'False',
                  # its error boxes would wait on screen: with them off it just leaves
                  'Dolphin.Interface.UsePanicHandlers': 'False',
                  # nor its notes over the game, such as the one for each screenshot
                  'Dolphin.Interface.OnScreenDisplayMessages': 'False'}
        for s in self.settings:
            v = values.get(s.key)
            if v in ('', None) or 'arg' not in s.target:
                continue
            forced[s.target['arg']] = ('True' if v else 'False') if isinstance(v, bool) else str(v)
        lang = values.get('language') or system_language()
        forced['Dolphin.Core.SelectedLanguage'] = self.GC_LANG.get(lang, 0)
        forced['SYSCONF.IPL.LNG'] = self.WII_LANG.get(lang, 1)
        for k, v in forced.items():
            out += ['-C', f'{k}={v}']
        return out

    def controller_files(self, pads, opts):
        from modules.games import controllers
        out = {}
        for i, name in enumerate(pads[:self.players]):
            same = pads[:i].count(name)            # it numbers the pads of each name apart
            for k, v in controllers.gamecube_pad(same, name, opts['pad_swap'], opts['pad_rumble']).items():
                out.setdefault('GCPadNew.ini', {})[(f'GCPad{i + 1}', k)] = v
        return out

    def controller_args(self, pads, opts):
        out = []
        for i in range(self.players):
            device = 6 if i < self.pads_used(pads) else 0           # a standard controller, or nothing
            out += ['-C', f'Dolphin.Core.SIDevice{i}={device}']
        return out


class Flycast(Emulator):
    id, name, platform = 'flycast', 'Flycast', 'Dreamcast'
    photo = '9f005ed7-b5a3-4ffb-bd2b-1fe0c0e14104'
    extensions = ('.chd', '.gdi', '.cdi', '.cue')
    flatpak = 'org.flycast.Flycast'
    binaries = ('flycast',)
    appimage = 'flycast'
    config_name = 'flycast'
    accepts = ('dc',)
    folder_hints = ('dreamcast', 'dc', 'sega', 'naomi')
    LANG = {'en': 1, 'de': 2, 'fr': 3, 'es': 4, 'it': 5}
    own_menu = True                 # opens its own menu on Select: hidden so ours comes first

    systems = ('dreamcast',)
    players = 4
    cover_size = (240, 240)
    CONTROLLER, VMU, NOTHING = 0, 1, 10

    def controller_args(self, pads, opts):
        out = []
        for i in range(self.players):
            plugged = i < self.pads_used(pads)
            devices = {f'device{i + 1}': self.CONTROLLER if plugged else self.NOTHING,
                       f'device{i + 1}.1': self.VMU if plugged else self.NOTHING,
                       f'device{i + 1}.2': self.VMU if plugged else self.NOTHING}
            if plugged:
                devices[f'maple_sdl_joystick_{i}'] = i
            for k, v in devices.items():
                out += ['-config', f'input:{k}={v}']
        return out

    def storage(self, home):
        saves = paths.saves_dir(home, self)
        args = []
        for key, sub in (('SavePath', 'saves'), ('VMUPath', 'vmu'), ('SavestatePath', 'states')):
            args += ['-config', f'config:Dreamcast.{key}={saves / sub}']
        return {'ini': {}, 'args': args, 'rw': [saves], 'ro': [], 'make': [saves / s for s in ('saves', 'vmu', 'states')]}

    def _states_dir(self, home, path):
        """It names the states after the file, and many games are in one called disc.gdi: those
        have a folder each, called as the one of the game and told apart by where it is."""
        states, folder = paths.saves_dir(home, self) / 'states', Path(path).parent
        if discs.track(path)[0].lower() not in discs.NO_NAME:
            return states
        place = hashlib.sha1(os.fsencode(folder)).hexdigest()[:10]
        return states / f'{folder.name[:50]}-{place}'

    def _older_dirs(self, home, path):
        """Where the states of a game may be from before it had that folder, the latest first."""
        states, folder = paths.saves_dir(home, self) / 'states', Path(path).parent
        name = folder.name
        if re.fullmatch(r'(dis[ck]|cd)[ _-]*\d+', name, re.I):          # Game/Disc 1/disc.gdi
            name = f'{folder.parent.name} - {name}'
        return [states / name, states] if name else [states]

    def _state_names(self, path):
        # it counts the slots from 0
        return [f"{Path(path).stem}{f'_{n}' if n else ''}.state" for n in range(self.slots)]

    def states_to_copy(self, home, path):
        shared, own = paths.saves_dir(home, self) / 'states', self._states_dir(home, path)
        if own == shared:
            return []
        out = []
        for name in self._state_names(path):
            if not (own / name).exists():
                old = next((d / name for d in self._older_dirs(home, path) if (d / name).is_file()), None)
                if old:
                    out.append((old, own / name))
        return out

    def own_states(self, home, path):
        own = self._states_dir(home, path)
        if own == paths.saves_dir(home, self) / 'states':
            return []
        own.mkdir(parents=True, exist_ok=True)
        for old, new in self.states_to_copy(home, path):
            paths.write_whole(new, old.read_bytes(), like=old)
        return ['-config', f'config:Dreamcast.SavestatePath={own}']

    def slot_args(self, slot):
        return ['-config', f'config:Dreamcast.SavestateSlot={slot - 1}']

    def state_file(self, home, game, slot):
        name = self._state_names(game['path'])[slot - 1]
        own = self._states_dir(home, game['path'])
        older = [] if own == paths.saves_dir(home, self) / 'states' else self._older_dirs(home, game['path'])
        return next(filter(None, (_existing(d / name) for d in [own, *older])), None)

    def resume_args(self, state):
        return ['-config', f"config:Dreamcast.AutoLoadState={'yes' if state else 'no'}"]

    def state_picture(self, file):
        with open(file, 'rb') as f:
            head = f.read(24)                                   # magic, date, version, picture size
            if head[:8] != b'FLYSAVE1':
                return None
            length = struct.unpack_from('<I', head, 20)[0]
            return f.read(length) if 0 < length < PICTURE_LIMIT else None

    def command(self, args, extra):
        return args[:-1] + extra + args[-1:]                    # the game is always last

    # Flycast reads this keyboard map. Without a menu key, its own menu cannot open over ours.
    KEYMAP = """[emulator]
mapping_name = Keyboard
version = 3

[digital]
bind0 = 62:btn_quick_save
bind1 = 63:btn_jump_state
bind2 = 64:btn_next_slot
bind3 = 65:btn_prev_slot
bind4 = 29:btn_a
bind5 = 27:btn_b
bind6 = 6:btn_x
bind7 = 25:btn_y
bind8 = 40:btn_start
bind9 = 82:btn_dpad1_up
bind10 = 81:btn_dpad1_down
bind11 = 80:btn_dpad1_left
bind12 = 79:btn_dpad1_right
"""

    def extra_files(self):
        return {'mappings/SDL_Keyboard.cfg': self.KEYMAP}

    def state_script(self, kind, slot, current):
        """F7/F8 move to the next or previous slot, then F5 saves or F6 loads."""
        F5, F6, F7, F8 = 63, 64, 65, 66
        d = slot - current
        keys = [(F7,)] * d if d > 0 else [(F8,)] * -d
        return keys + [(F5,) if kind == 'save' else (F6,)]

    def __init__(self):
        self.settings = (
            Setting('backend', tr('Video'), [('', tr('Auto')), (0, 'OpenGL'), (4, 'Vulkan')], '',
                    target={'arg': 'config:pvr.rend'}),
            Setting('scale', tr('Resolution'), [(480 * n, f'{n}x') for n in (1, 2, 3, 4)], 960,
                    target={'arg': 'config:rend.Resolution'}),
            Setting('wide', tr('Screen shape'), [(False, '4:3'), (True, '16:9')], False,
                    target={'arg': 'config:rend.WideScreen'}),
            Setting('aniso', tr('Texture filtering'), [(1, tr('Off')), (2, '2x'), (4, '4x'), (8, '8x'), (16, '16x')], 1,
                    target={'arg': 'config:rend.AnisotropicFiltering'}),
            _toggle('vsync', tr('Vertical sync'), True, arg='config:rend.vsync'),
            _toggle('fps', tr('Show FPS'), False, arg='config:rend.ShowFPS'),
            Setting('region', tr('Region'), [('', tr('Auto')), (0, 'Japan'), (1, 'USA'), (2, 'Europe')], '',
                    target={'arg': 'config:Dreamcast.Region'}),
            Setting('language', tr('Game language'), LANGS, ''),
        )

    def args(self, path, values):
        out = ['-config', 'window:fullscreen=yes']
        for s in self.settings:
            v = values.get(s.key)
            if v in ('', None) or 'arg' not in s.target:
                continue
            text = ('yes' if v else 'no') if isinstance(v, bool) else str(v)
            out += ['-config', f"{s.target['arg']}={text}"]
        lang = values.get('language') or system_language()
        out += ['-config', f'config:Dreamcast.Language={self.LANG.get(lang, 1)}']
        return out + [path]



class _Sony(Emulator):
    """PCSX2 and DuckStation take the same command line and keep their settings in an .ini."""
    needs_bios = True
    pad_section = 'Pad{0}'
    bios_key = ('Folders', 'Bios')              # where each folder is set in its .ini
    states_key = ('Folders', 'Savestates')
    cards_key = ('Folders', 'MemoryCards')

    def storage(self, home):
        saves, bios = paths.saves_dir(home, self), paths.bios_dir(home, self)
        ini = {self.bios_key: str(bios), self.states_key: str(saves / 'states'),
               self.cards_key: str(saves / 'memcards')}
        # PCSX2 writes small files next to the BIOS, so that folder must be writable
        return {'ini': ini, 'args': [], 'rw': [saves, bios], 'ro': [], 'make': [saves / 'states', saves / 'memcards']}

    def args(self, path, values):
        return ['-batch', '-nogui', '-fullscreen', '--', path]

    def resume_args(self, state):
        return ['-statefile', str(state[1])] if state else []

    def command(self, args, extra):
        i = args.index('--')                                    # after it comes only the game
        return args[:i] + extra + args[i:]

    def ini_values(self, values, flatpak, bios=None):
        out = dict(self.always)
        for s in self.settings:
            v = values.get(s.key)
            if v is not None and 'ini' in s.target:
                out[s.target['ini']] = v
        out.update(self.hotkeys())
        return out

    def controller_files(self, pads, opts):
        from modules.games import controllers
        out = {('InputSources', 'SDL'): True}
        for i in range(self.players):
            if i < self.pads_used(pads):
                binds = controllers.sony_pad(i, opts['pad_swap'], opts['pad_rumble'])
                binds['Type'] = self.pad_type
                if opts.get('pause_button') == 'guide':
                    binds['Analog'] = ''
            else:
                binds = {'Type': 'None'}
            for k, v in binds.items():
                out[(self.pad_section.format(i + 1), k)] = v
        return {self.ini: out}


class Pcsx2(_Sony):
    id, name, platform = 'pcsx2', 'PCSX2', 'PlayStation 2'
    photo = 'ea11e7a1-0dfb-4993-9adb-b7bed2ca2d5e'
    extensions = ('.iso', '.chd', '.cso', '.zso', '.gz', '.isz', '.bin', '.img', '.mdf')
    sure_extensions = ('.bin', '.img', '.mdf')      # its CDs: the same kinds a PlayStation has
    flatpak = 'net.pcsx2.PCSX2'
    flatpak_command = 'pcsx2-qt'
    binaries = ('pcsx2-qt', 'pcsx2')
    appimage = 'pcsx2'
    config_name = 'PCSX2'
    systems = ('ps2',)
    players = 2
    first_values = {('UI', 'SettingsVersion'): 1}      # without it, it asks to reset a new file
    reserved_keys = tuple(name for _, name in LOAD_KEYS + SAVE_KEYS)
    ini = 'inis/PCSX2.ini'
    bios_dir = 'bios'
    pad_type = 'DualShock2'
    needs_code = True
    accepts = ('ps2',)
    folder_hints = ('ps2', 'playstation 2', 'playstation2', 'sony')
    always = {('AutoUpdater', 'CheckAtStartup'): False, ('UI', 'SetupWizardIncomplete'): False, ('UI', 'StartFullscreen'): True,
              ('UI', 'ConfirmShutdown'): False, ('Folders', 'Bios'): 'bios',
              ('Logging', 'EnableSystemConsole'): True}      # we read it to know a game started
    boot_code = r'Serial: ([A-Z]{4}-\d{5})\s'
    boot_error = r'Failed to open CHD|ReportErrorAsync: [^\n]*(CDVD|ELF)'

    def __init__(self):
        gs = 'EmuCore/GS'
        self.settings = (
            Setting('backend', tr('Video'), [(-1, tr('Auto')), (14, 'Vulkan'), (12, 'OpenGL'), (13, tr('Software'))], -1,
                    target={'ini': (gs, 'Renderer')}),
            _scale('scale', tr('Resolution'), 2, ini=(gs, 'upscale_multiplier')),
            Setting('aspect', tr('Screen shape'), [('Auto 4:3/3:2', tr('Auto')), ('16:9', '16:9'), ('4:3', '4:3'),
                                                    ('Stretch', tr('Stretch'))], 'Auto 4:3/3:2',
                    target={'ini': (gs, 'AspectRatio')}),
            _aniso('aniso', tr('Texture filtering'), ini=(gs, 'MaxAnisotropy')),
            _toggle('vsync', tr('Vertical sync'), True, ini=(gs, 'VsyncEnable')),
            _toggle('wide', tr('Widescreen patches'), False, ini=('EmuCore', 'EnableWideScreenPatches')),
            _toggle('fast', tr('Skip the intro'), True, ini=('EmuCore', 'EnableFastBoot')),
            _toggle('fps', tr('Show FPS'), False, ini=(gs, 'OsdShowFPS')),
            Setting('bios', tr('BIOS folder'), kind='folder', hint=tr('Where the PS2 BIOS file is')),
        )

    def hotkeys(self):
        # its own shortcuts on some of these keys are cleared
        out = {('Hotkeys', k): '' for k in (
            'SaveStateToSlot', 'LoadStateFromSlot', 'NextSaveStateSlot', 'PreviousSaveStateSlot',
            'ToggleFrameLimit', 'CycleInterlaceMode', 'CycleAspectRatio', 'Screenshot', 'GSDumpSingleFrame',
            'GSDumpMultiFrame', 'ToggleSoftwareRendering', 'ToggleMipmapMode')}
        for n in range(1, self.slots + 1):
            out[('Hotkeys', f'LoadStateFromSlot{n}')] = f'Keyboard/{LOAD_KEYS[n - 1][1]}'
            out[('Hotkeys', f'SaveStateToSlot{n}')] = f'Keyboard/{SAVE_KEYS[n - 1][1]}'
        return out

    def data_dir(self, flatpak):
        return self.config_dir(flatpak)         # it keeps everything in one folder

    def state_picture(self, file):
        with zipfile.ZipFile(file) as z:                        # a zip with the picture stored as it is
            info = z.getinfo('Screenshot.png')
            return z.read(info) if info.file_size < PICTURE_LIMIT else None

    def state_whole(self, file):
        return zipfile.is_zipfile(file)                         # its index comes last

    def state_file(self, home, game, slot):
        if not game.get('id'):
            return None
        # named after the disc and its checksum, which we do not know
        found = sorted((paths.saves_dir(home, self) / 'states').glob(f"{game['id']} (*).{slot:02d}.p2s"))
        return max(found, key=lambda f: f.stat().st_mtime) if found else None

    def is_bios(self, name, size):
        ext = Path(name).suffix.lower()
        return (ext == '.bin' and 1 << 20 <= size <= 8 << 20) or ext in ('.rom1', '.rom2', '.erom', '.nvm', '.mec')

    def ini_values(self, values, flatpak, bios=None):
        out = super().ini_values(values, flatpak)
        if bios:
            out[('Filenames', 'BIOS')] = bios
        return out


class DuckStation(_Sony):
    id, name, platform = 'duckstation', 'DuckStation', 'PlayStation'
    photo = '81a2035d-e330-4603-8f82-8c84bb0b179c'
    extensions = ('.cue', '.ccd', '.mds', '.chd', '.pbp', '.m3u', '.iso', '.img', '.mdf', '.ecm', '.bin')
    flatpak = 'org.duckstation.DuckStation'
    binaries = ('duckstation-qt', 'duckstation')
    appimage = 'duckstation'
    config_name = 'duckstation'
    systems = ('ps1',)
    players = 2
    cover_size = (240, 240)
    bios_key = ('BIOS', 'SearchDirectory')
    states_key = ('Folders', 'SaveStates')
    cards_key = ('MemoryCards', 'Directory')
    ini = 'settings.ini'
    bios_dir = 'bios'
    pad_type = 'AnalogController'
    reserved_keys = tuple(name for _, name in LOAD_KEYS + SAVE_KEYS)
    accepts = ('ps1',)
    folder_hints = ('ps1', 'psx', 'playstation', 'psone', 'sony')
    always = {('AutoUpdater', 'CheckAtStartup'): False, ('Main', 'SetupWizardIncomplete'): False, ('Main', 'StartFullscreen'): True,
              ('Main', 'ConfirmPowerOff'): False,
              ('Main', 'StartFullscreenUI'): False,
              # we read its output to know a game started
              ('Logging', 'LogToConsole'): True, ('Logging', 'LogLevel'): 'Info'}
    boot_code = r'System: Game: [^\n]* \| ([A-Z]{4}-\d{5}) \|'
    # a disc it cannot read leaves a box on screen and not a word in the output
    boot_steps = (r'Loading CD image', r'Console Region:', 12)

    def __init__(self):
        self.settings = (
            Setting('backend', tr('Video'), [('Automatic', tr('Auto')), ('Vulkan', 'Vulkan'), ('OpenGL', 'OpenGL'),
                                             ('Software', tr('Software'))], 'Automatic',
                    target={'ini': ('GPU', 'Renderer')}),
            _scale('scale', tr('Resolution'), 2, ini=('GPU', 'ResolutionScale')),
            Setting('aspect', tr('Screen shape'), [('Auto (Game Native)', tr('Auto')), ('16:9', '16:9'), ('4:3', '4:3')],
                    'Auto (Game Native)', target={'ini': ('Display', 'AspectRatio')}),
            Setting('filter', tr('Textures'), [('Nearest', tr('Sharp')), ('Bilinear', tr('Smooth'))], 'Nearest',
                    target={'ini': ('GPU', 'TextureFilter')}),
            _toggle('pgxp', tr('Straight polygons'), False, ini=('GPU', 'PGXPEnable')),
            _toggle('wide', tr('Widescreen patches'), False, ini=('GPU', 'WidescreenHack')),
            _toggle('vsync', tr('Vertical sync'), True, ini=('Display', 'VSync')),
            _toggle('fast', tr('Skip the intro'), True, ini=('BIOS', 'PatchFastBoot')),
            _toggle('fps', tr('Show FPS'), False, ini=('Display', 'ShowFPS')),
            Setting('bios', tr('BIOS folder'), kind='folder', hint=tr('Where the PlayStation BIOS file is')),
        )

    # Its numbered hotkeys save and load without showing anything; stepping through slots
    # opens its slot picker over the game. Their names are swapped in DuckStation:
    # "SaveGlobalState1" is slot 1 of the game, "SaveGameState1" the one all games share.
    def hotkeys(self):
        out = {('Hotkeys', k): '' for k in (
            'LoadSelectedSaveState', 'SaveSelectedSaveState', 'SelectPreviousSaveStateSlot',
            'SelectNextSaveStateSlot', 'Screenshot', 'ToggleFullscreen')}
        for n in range(1, self.slots + 1):
            out[('Hotkeys', f'LoadGameState{n}')] = ''
            out[('Hotkeys', f'SaveGameState{n}')] = ''
            out[('Hotkeys', f'LoadGlobalState{n}')] = f'Keyboard/{LOAD_KEYS[n - 1][1]}'
            out[('Hotkeys', f'SaveGlobalState{n}')] = f'Keyboard/{SAVE_KEYS[n - 1][1]}'
        return out

    def config_dir(self, flatpak):
        if flatpak:
            return super().config_dir(True)
        return self.data_dir(False)             # native: its settings live with its data

    def state_file(self, home, game, slot):
        folder = paths.saves_dir(home, self) / 'states'
        if game.get('id'):
            return _existing(folder / f"{game['id']}_{slot}.sav")
        # a disc whose code we cannot read: each state says which file it was playing
        return next((f for f in folder.glob(f'*_{slot}.sav') if self._played(f) == str(game['path'])), None)

    @staticmethod
    def _played(file):
        with open(file, 'rb') as f:
            head = f.read(176)
            if head[:4] != b'DUCC' or len(head) < 176:
                return None
            length, offset = struct.unpack_from('<II', head, 168)
            f.seek(offset)
            return f.read(length).decode('utf-8', 'replace') if length < 4096 else None

    def state_picture(self, file):
        with open(file, 'rb') as f:
            head = f.read(200)
            if head[:4] != b'DUCC':
                return None
            # after the title and the serial: how the picture is packed, its size and where it is
            packing, width, height, length, offset = struct.unpack_from('<5I', head, 180)
            if packing != 2 or not (0 < width <= 1024 and 0 < height <= 1024) or length > PICTURE_LIMIT:
                return None
            f.seek(offset)
            pixels = _unzstd(f.read(length), width * height * 4)
        return (width, height, pixels) if pixels and len(pixels) == width * height * 4 else None

    def is_bios(self, name, size):
        return Path(name).suffix.lower() == '.bin' and size == 512 * 1024


# the video plugin only looks for its font where Debian keeps it
_SANDBOX_FONT = '/usr/share/fonts/gnu-free/FreeSans.ttf'
_FONTS = ('/usr/share/fonts/truetype/freefont/FreeSans.ttf', _SANDBOX_FONT,
          '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf', '/usr/share/fonts/dejavu/DejaVuSans.ttf',
          '/usr/share/fonts/dejavu-sans-fonts/DejaVuSans.ttf', '/usr/share/fonts/TTF/DejaVuSans.ttf')
_GUI = "Rosalie's Mupen GUI"
_KEYS = f'{_GUI} KeyBindings'
_PAD = f'{_GUI} - Input Plugin Profile {{0}}'


def quoted(value):
    """A text value in a Mupen64Plus settings file."""
    return f'"{value}"'


class RMG(Emulator):
    """Rosalie's Mupen GUI: Mupen64Plus."""
    id, name, platform = 'rmg', 'RMG', 'Nintendo 64'
    photo = 'f06e267f-72f7-41dc-b07c-bb7d9bee6da5'
    extensions = ('.z64', '.n64', '.v64', '.zip', '.7z')
    flatpak = 'com.github.Rosalie241.RMG'
    binaries = ('RMG',)
    appimage = 'rmg'
    config_name = 'RMG'
    ini = 'mupen64plus.cfg'
    accepts = ('n64',)
    folder_hints = ('n64', 'nintendo 64', 'nintendo64', 'mupen')
    systems = ('n64',)
    players = 4
    cover_size = (330, 234)
    vibration_toggle = False        # the pad holds a memory pak or a rumble pak, never both
    needs_mappings = True
    # without a version it erases its [Core] section, and our folders with it
    first_values = {('Core', 'Version'): '1.010000'}
    always = {(_GUI, 'CheckForUpdates'): False, (_GUI, 'ConfirmExitWhileInGame'): False,
              (_GUI, 'OnScreenDisplayEnabled'): False,       # its notes over the game
              # else its first start puts the save folders back to its own
              (f'{_GUI} Core Settings', 'HasForceUsedSetOnce'): True}
    hotkey_section = _KEYS
    key_value = '"{0}"'
    unbound = '""'
    SAVE, LOAD = (67, 'F9'), (68, 'F10')
    shot_key = 88                   # F12
    boot_error = r'open_rom\(\): not a valid ROM image'
    reserved_keys = tuple(name for _, name in LOAD_KEYS) + ('F9', 'F10', 'F12')

    def __init__(self):
        self.settings = (
            _scale('scale', tr('Resolution'), 2, video='frameBufferEmulation\\nativeResFactor'),
            Setting('aspect', tr('Screen shape'), [(1, '4:3'), (2, '16:9'), (0, tr('Stretch'))], 1,
                    target={'video': 'frameBufferEmulation\\aspect'}),
            _aniso('aniso', tr('Texture filtering'), video='texture\\anisotropy'),
            _toggle('vsync', tr('Vertical sync'), True, video='video\\verticalSync'),
            _toggle('fps', tr('Show FPS'), False, video='onScreenDisplay\\showFPS'),
            Setting('pak', tr('Controller accessory'), [(0, 'Memory Pak'), (1, 'Rumble Pak')], 0),
        )

    def storage(self, home):
        saves = paths.saves_dir(home, self)
        # Cartridge saves and save states share a folder: where the decimal mark is a comma,
        # Mupen64Plus misreads its version and moves the first ones next to the second.
        folders = {'SaveStatePath': saves / 'saves', 'SaveSRAMPath': saves / 'saves',
                   'ScreenshotPath': saves / 'screenshots'}
        return {'ini': {('Core', k): quoted(v) for k, v in folders.items()}, 'args': [], 'rw': [saves], 'ro': [],
                'make': list(dict.fromkeys(folders.values()))}

    def args(self, path, values):
        return ['--debug-messages', '--fullscreen', '--nogui', '--quit-after-emulation', path]

    def ini_values(self, values, flatpak, bios=None):
        out = dict(self.always)
        for i in range(self.players):
            out[(_PAD.format(i), 'Pak')] = values.get('pak', 0)
        out.update(self.hotkeys())
        return out

    def setting_files(self, values, flatpak):
        """The video plugin reads its own file, not the emulator's."""
        out = {('General', 'version'): 29, ('General', 'profile'): 'User', ('User', 'version'): 29}
        for s in self.settings:
            v = values.get(s.key)
            if v is not None and 'video' in s.target:
                out[('User', s.target['video'])] = int(v)
        font = _SANDBOX_FONT if flatpak else next((f for f in _FONTS if os.path.isfile(f)), None)
        if font:
            out[('User', 'font\\name')] = font       # without it no FPS counter is drawn
        return {'GLideN64.ini': out}

    def hotkeys(self):
        # its own shortcuts on these keys are cleared
        out = {(_KEYS, k): self.unbound for k in (
            'SoftReset', 'Resume', 'LimitFPS', 'RefreshROMList', 'GSButton', 'Shutdown',
            'SaveStateSlot0', 'SaveStateSlot9')}
        for n in range(1, self.slots + 1):
            out[(_KEYS, f'SaveStateSlot{n}')] = quoted(LOAD_KEYS[n - 1][1])
        out[(_KEYS, 'SaveState')] = quoted(self.SAVE[1])
        out[(_KEYS, 'LoadState')] = quoted(self.LOAD[1])
        out[(_KEYS, 'Screenshot')] = quoted('F12')
        return out

    def state_file(self, home, game, slot):
        code = n64_checksum(game['path'])
        if not code:
            return None
        found = list((paths.saves_dir(home, self) / 'saves').glob(f'*-{code}.st{slot}'))
        return max(found, key=lambda f: f.stat().st_mtime) if found else None

    def state_whole(self, file):
        with open(file, 'rb') as f:
            if f.read(2) != b'\x1f\x8b':
                return True
        try:
            with gzip.open(file) as f:
                while f.read(1 << 20):
                    pass
            return True
        except (EOFError, zlib.error):
            return False

    def resume_args(self, state):
        return ['--load-state-slot', str(state[0])] if state else []

    def shots_dir(self, home):
        return paths.saves_dir(home, self) / 'screenshots'

    def state_script(self, kind, slot, current):
        """F1-F8 choose the slot, then F9 saves or F10 loads."""
        return [(LOAD_KEYS[slot - 1][0],), (self.SAVE[0] if kind == 'save' else self.LOAD[0],)]

    def controller_files(self, pads, opts):
        from modules.games import controllers
        out = {}
        for i in range(self.players):
            binds = controllers.n64_pad(opts['pad_swap']) if i < self.pads_used(pads) else {'PluggedIn': False}
            for k, v in binds.items():
                out[(_PAD.format(i), k)] = v
        return {self.ini: out}


# how the first bytes of a cartridge image tell the order of the rest
_N64_ORDERS = {b'\x80\x37\x12\x40': 1, b'\x37\x80\x40\x12': 2, b'\x40\x12\x37\x80': 4}
_checksums = {}


def n64_checksum(path):
    """The start of the MD5 that Mupen64Plus puts in the names of its saves, or ''."""
    try:
        st = os.stat(path)
        key = (str(path), st.st_size, st.st_mtime_ns)
        if key not in _checksums:
            _checksums[key] = _n64_md5(_read_rom(Path(path)))
        return _checksums[key]
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, zlib.error, EOFError, RuntimeError):
        return ''                               # a zip that is damaged or has a password, too


def _read_rom(path):
    if path.suffix.lower() != '.zip':
        if path.stat().st_size > 128 << 20:
            raise ValueError('too large')
        return path.read_bytes()
    with zipfile.ZipFile(path) as z:
        rom = next((i for i in z.infolist() if Path(i.filename).suffix.lower() in ('.z64', '.n64', '.v64')), None)
        if rom is None or rom.file_size > 128 << 20:
            raise ValueError('no cartridge inside')
        return z.read(rom)


def _n64_md5(data):
    """Of the image in its original order, whichever way the file has it."""
    word = _N64_ORDERS.get(data[:4])
    if not word:
        return ''
    if word > 1:
        swapped = bytearray(data[:len(data) // word * word])
        for i in range(word):
            swapped[i::word] = data[word - 1 - i::word][:len(swapped) // word]
        data = bytes(swapped)
    return hashlib.md5(data).hexdigest()[:8].upper()


def _unzstd(data, size):
    """zstd data of a known size, with Python's module or the system library."""
    try:
        from compression import zstd                           # Python 3.14
        return zstd.decompress(data)
    except ImportError:
        pass
    except Exception:
        return None
    name = ctypes.util.find_library('zstd')
    if not name:
        return None
    lib = ctypes.CDLL(name)
    lib.ZSTD_decompress.restype = ctypes.c_size_t
    lib.ZSTD_decompress.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.c_char_p, ctypes.c_size_t]
    out = ctypes.create_string_buffer(size)
    n = lib.ZSTD_decompress(out, size, data, len(data))
    return out.raw if n == size else None


def _existing(path):
    return path if path.is_file() else None


def _files(folder):
    try:
        return sorted(f for f in Path(folder).iterdir() if f.is_file())
    except OSError:
        return []


def _size(path):
    try:
        return path.stat().st_size
    except OSError:
        return 0


EMULATORS = {e.id: e for e in (Dolphin(), Pcsx2(), DuckStation(), Flycast(), RMG())}


def command_text(argv):
    return ' '.join(shlex.quote(a) for a in argv)
