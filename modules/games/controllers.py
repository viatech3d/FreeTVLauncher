"""Controllers: which are plugged in, and the bindings each emulator needs to use them."""
import struct
from pathlib import Path

BTN_LEFT = 0x110        # of a mouse, in the kernel's numbers
_pads = None            # set by the launcher, which knows the names SDL gives


def set_pads(names):
    global _pads
    _pads = list(names)


def _is_mouse(device):
    """Some mice with many buttons are listed as joysticks: they have the left button of a mouse."""
    try:
        words = (device / 'capabilities/key').read_text().split()[::-1]     # the lowest keys last
        word, bit = divmod(BTN_LEFT, 8 * struct.calcsize('l'))
        return word < len(words) and bool(int(words[word], 16) >> bit & 1)
    except (OSError, ValueError):
        return False


def pads():
    """Names of the connected controllers, in the order SDL lists them."""
    if _pads is not None:
        return list(_pads)
    names = []
    for js in sorted(Path('/sys/class/input').glob('js[0-9]*'), key=lambda p: int(p.name[2:])):
        try:
            if _is_mouse(js / 'device'):
                continue
            names.append((js / 'device/name').read_text().strip())
        except OSError:
            pass
    return names


def sdl_mappings(drop=('back', 'guide')):
    """SDL mapping lines of the connected pads without the given buttons (empty when SDL is not loaded here)."""
    try:
        import ctypes
        lib = next(l.split()[-1] for l in open('/proc/self/maps') if 'libSDL2' in l)
        sdl = ctypes.CDLL(lib)
        sdl.SDL_NumJoysticks.restype = ctypes.c_int
        sdl.SDL_GameControllerMappingForDeviceIndex.restype = ctypes.c_void_p
        sdl.SDL_free.argtypes = [ctypes.c_void_p]
        out = []
        for i in range(sdl.SDL_NumJoysticks()):
            ptr = sdl.SDL_GameControllerMappingForDeviceIndex(i)
            if not ptr:
                continue
            line = ctypes.string_at(ptr).decode()
            sdl.SDL_free(ptr)
            out.append(','.join(f for f in line.split(',') if f.split(':')[0] not in drop))
        return out
    except Exception:
        return []


OPTIONS = (('pad_auto', True), ('pad_rumble', True), ('pad_swap', False))

# what opens the pause menu: (buttons in SDL's names, seconds they must be held)
PAUSE_BUTTONS = {
    'start+select': (('start', 'back'), 0.35),
    'l3+r3': (('leftstick', 'rightstick'), 0.35),
    'select': (('back',), 1.0),
    'start': (('start',), 1.0),
    'guide': (('guide',), 0.0),
}


def options(store, eid):
    return {**{k: store.setting(eid, k, d) for k, d in OPTIONS}, 'pause_button': store.pause_button}


def sony_pad(index, swap=False, rumble=True, analog=True, ds2=False):
    """Bindings of a PlayStation pad (PCSX2 and DuckStation write them alike) for SDL pad `index`."""
    p = f'SDL-{index}/'
    cross, circle = ('B', 'A') if swap else ('A', 'B')
    out = {
        'Up': p + 'DPadUp', 'Right': p + 'DPadRight', 'Down': p + 'DPadDown', 'Left': p + 'DPadLeft',
        'Triangle': p + 'Y', 'Circle': p + circle, 'Cross': p + cross, 'Square': p + 'X',
        'Select': p + 'Back', 'Start': p + 'Start',
        'L1': p + 'LeftShoulder', 'L2': p + '+LeftTrigger', 'R1': p + 'RightShoulder', 'R2': p + '+RightTrigger',
        'L3': p + 'LeftStick', 'R3': p + 'RightStick',
        'LUp': p + '-LeftY', 'LRight': p + '+LeftX', 'LDown': p + '+LeftY', 'LLeft': p + '-LeftX',
        'RUp': p + '-RightY', 'RRight': p + '+RightX', 'RDown': p + '+RightY', 'RLeft': p + '-RightX',
        'Analog': p + 'Guide',
    }
    if rumble:
        out['LargeMotor'] = p + 'LargeMotor'
        out['SmallMotor'] = p + 'SmallMotor'
    return out


def n64_pad(swap=False):
    """RMG's profile of an N64 controller on whichever pad is plugged in."""
    button, axis = 0, 1                 # kinds of input; the numbers are SDL's
    a, b = (2, 0) if swap else (0, 2)
    maps = {
        'A': (button, a, 0), 'B': (button, b, 0), 'Start': (button, 6, 0),
        'DpadUp': (button, 11, 0), 'DpadDown': (button, 12, 0),
        'DpadLeft': (button, 13, 0), 'DpadRight': (button, 14, 0),
        'LeftTrigger': (button, 9, 0), 'RightTrigger': (button, 10, 0), 'ZTrigger': (axis, 4, 1),
        'CButtonUp': (axis, 3, 0), 'CButtonDown': (axis, 3, 1),
        'CButtonLeft': (axis, 2, 0), 'CButtonRight': (axis, 2, 1),
        'AnalogStickUp': (axis, 1, 0), 'AnalogStickDown': (axis, 1, 1),
        'AnalogStickLeft': (axis, 0, 0), 'AnalogStickRight': (axis, 0, 1),
    }
    # DeviceType 2: the pad is picked by RMG. Without the sensitivity the stick does not move.
    out = {'PluggedIn': True, 'DeviceType': 2, 'Deadzone': 9, 'Sensitivity': 100}
    for key, (kind, data, extra) in maps.items():
        out.update({f'{key}_InputType': f'"{kind}"', f'{key}_Name': f'"{key}"',
                    f'{key}_Data': f'"{data}"', f'{key}_ExtraData': f'"{extra}"'})
    return out


def gamecube_pad(index, name, swap=False, rumble=True):
    """Dolphin's GCPad section for the SDL pad called `name`; `index` counts the pads of that name."""
    a, b = ('Button B', 'Button A') if swap else ('Button A', 'Button B')
    out = {
        'Device': f'SDL/{index}/{name}',
        'Buttons/A': f'`{a}`', 'Buttons/B': f'`{b}`', 'Buttons/X': '`Button X`', 'Buttons/Y': '`Button Y`',
        'Buttons/Z': '`Shoulder R`', 'Buttons/Start': '`Start`',
        'Main Stick/Up': '`Left Y+`', 'Main Stick/Down': '`Left Y-`',
        'Main Stick/Left': '`Left X-`', 'Main Stick/Right': '`Left X+`',
        'C-Stick/Up': '`Right Y+`', 'C-Stick/Down': '`Right Y-`',
        'C-Stick/Left': '`Right X-`', 'C-Stick/Right': '`Right X+`',
        'Triggers/L': '`Trigger L`', 'Triggers/R': '`Trigger R`',
        'Triggers/L-Analog': '`Trigger L`', 'Triggers/R-Analog': '`Trigger R`',
        'D-Pad/Up': '`Pad N`', 'D-Pad/Down': '`Pad S`', 'D-Pad/Left': '`Pad W`', 'D-Pad/Right': '`Pad E`',
    }
    if rumble:
        out['Rumble/Motor'] = '`Motor L` | `Motor R`'
    return out
