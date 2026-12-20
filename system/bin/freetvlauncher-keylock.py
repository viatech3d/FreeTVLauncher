"""
Keyboard shortcuts that would leave the launcher, kept from the desktop.

Used by the input service. While the launcher asks for it, each keyboard is
grabbed and its events are repeated on a virtual one, all but the shortcuts,
and with a remote's Back turned into Esc and its Select into Enter.
Nothing is stored or logged. The grab ends by itself if this process dies, and
within seconds if the launcher stops asking.
"""
import fcntl
import json
import os
import struct
import threading
import time

EVENT_FORMAT = 'llHHi'
EVENT_SIZE = struct.calcsize(EVENT_FORMAT)
EV_SYN, EV_KEY, EV_REL, EV_MSC, EV_LED = 0, 1, 2, 4, 0x11

ESC, TAB, GRAVE, LEFTCTRL, LEFTALT, SPACE = 1, 15, 41, 29, 56, 57
F1, F2, F3, F4, F10, F11, F12 = 59, 60, 61, 62, 68, 87, 88
RIGHTCTRL, SYSRQ, RIGHTALT, LEFTMETA, RIGHTMETA = 97, 99, 100, 125, 126
CTRL = {LEFTCTRL, RIGHTCTRL}
META = {LEFTMETA, RIGHTMETA}
MODIFIERS = CTRL | META | {LEFTALT, RIGHTALT, 42, 54}           # and both Shift
FUNCTION_KEYS = set(range(F1, F10 + 1)) | {F11, F12}
# keys of their own that open a program: calculator, files, browser, mail,
# computer, settings
LAUNCH_KEYS = {140, 144, 150, 155, 157, 171}
BACK = 158                  # a remote's Back: apps only go back with Esc
HOMEPAGE = 172
ENTER, SELECT = 28, 353     # a remote's OK is often Select, which apps do not know

ASK_SECONDS = 8             # the launcher renews its request every 2
ESCAPE_SECONDS = 5          # Ctrl+Alt+Esc held: the way out

EVIOCGRAB = 0x40044590
UI_SET_EVBIT, UI_SET_KEYBIT, UI_SET_RELBIT = 0x40045564, 0x40045565, 0x40045566
UI_SET_MSCBIT, UI_SET_LEDBIT, UI_SET_PROPBIT = 0x40045568, 0x40045569, 0x4004556e
UI_DEV_SETUP, UI_DEV_CREATE = 0x405c5503, 0x5501

PREFIX = 'FreeTVLauncher'           # our own virtual keyboards: never filtered
VIRTUAL = PREFIX + ' filtered'


def runtime_dir():
    return os.environ.get('XDG_RUNTIME_DIR') or f'/run/user/{os.getuid()}'


def asked(path=None):
    """The launcher wants the keyboard locked, and said so just now."""
    try:
        age = time.time() - os.stat(path or os.path.join(runtime_dir(), 'freetvlauncher-keylock')).st_mtime
    except OSError:
        return False
    return -ASK_SECONDS < age < ASK_SECONDS


def home_file():
    config = os.environ.get('XDG_CONFIG_HOME') or os.path.expanduser('~/.config')
    return os.path.join(config, 'FreeTVLauncher', 'home_button.json')


def home_code(path=None):
    """The button the user chose to work as Home too, or None."""
    try:
        with open(path or home_file()) as f:
            return int(json.load(f)['code'])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def ok_is_menu(path=None):
    """Whether the user wants holding OK in an app to do what holding Menu does."""
    return os.path.exists(path or os.path.join(os.path.dirname(home_file()), 'hold_ok_menu'))


def write_status(path=None):
    """Tells the launcher whether the keyboard can be locked here."""
    path = path or os.path.join(runtime_dir(), 'freetvlauncher-keylock-status')
    try:
        with open(path, 'w') as f:
            f.write('ok\n' if os.access('/dev/uinput', os.W_OK) else 'no-uinput\n')
    except OSError:
        pass            # nobody logged in yet


def blocked(code, held, own=None):
    """`code` was pressed while the keys in `held` are down, on any keyboard;
    `own`, the ones down on the keyboard it came from."""
    # the desktop never gets the Windows key, so it only matters where it is held: one
    # left stuck by a wireless keyboard does not silence the other remotes
    if code in META or (held if own is None else own) & META:
        return True
    if code == SYSRQ or code in LAUNCH_KEYS:
        return True
    if code in MODIFIERS:
        return False
    ctrl = bool(held & CTRL)
    if ctrl and LEFTALT in held:
        return True
    if ctrl and (code == ESC or code in FUNCTION_KEYS):
        return True
    if LEFTALT in held and code in (TAB, F2, F3, F4, SPACE, GRAVE, ESC):
        return True
    # the right one is AltGr on many layouts, so it still types
    return RIGHTALT in held and code in (TAB, F2, F3, F4, ESC)


class Filter:
    """Which key events go through. One for all keyboards: Alt may be held on
    one and Tab pressed on another."""

    def __init__(self, on_escape=None):
        self.lock = threading.Lock()
        self.down = {}              # device -> keys held on it
        self.passed = {}            # device -> keys whose press went through
        self.on_escape = on_escape
        self._timer = None
        self.readers = {}           # device -> the keys its kernel says are down

    def watch(self, device, keys_down):
        """A release can be lost (asleep, out of range, events dropped): what the kernel
        says is down is asked before each press, so no key stays held here for ever."""
        with self.lock:
            self.readers[device] = keys_down

    def _settle(self):
        for device, keys_down in list(self.readers.items()):
            try:
                really = keys_down()
            except OSError:
                continue
            if device in self.down:
                self.down[device] &= really

    def key(self, device, code, value):
        """True if this event may reach the desktop."""
        with self.lock:
            down = self.down.setdefault(device, set())
            passed = self.passed.setdefault(device, set())
            if value == 1:
                self._settle()
                held = set().union(*self.down.values())
                down.add(code)
                ok = not blocked(code, held, down - {code})
                if ok:
                    passed.add(code)
            elif value == 0:
                down.discard(code)
                ok = code in passed
                passed.discard(code)
            else:
                ok = code in passed
            self._watch_escape()
            return ok

    def forget(self, device):
        with self.lock:
            self.down.pop(device, None)
            self.passed.pop(device, None)
            self.readers.pop(device, None)
            self._watch_escape()

    def passed_keys(self, device):
        with self.lock:
            return set(self.passed.get(device, ()))

    def _watch_escape(self):
        held = set().union(*self.down.values()) if self.down else set()
        wanted = ESC in held and LEFTALT in held and bool(held & CTRL)
        if wanted and not self._timer and self.on_escape:
            self._timer = threading.Timer(ESCAPE_SECONDS, self.on_escape)
            self._timer.daemon = True
            self._timer.start()
        elif not wanted and self._timer:
            self._timer.cancel()
            self._timer = None


def _sysfs(path, name):
    try:
        with open(f'/sys/class/input/{os.path.basename(path)}/device/{name}') as f:
            return f.read().strip()
    except OSError:
        return ''


def bits(text):
    """The numbers set in a sysfs capability bitmap."""
    value = 0
    for i, word in enumerate(reversed(text.split())):
        value |= int(word, 16) << (struct.calcsize('l') * 8 * i)
    return [n for n in range(value.bit_length()) if value >> n & 1]


def name_of(path):
    return _sysfs(path, 'name')


def is_keyboard(keys, axes, name):
    """Can press a shortcut, and is nothing we could not repeat faithfully
    (touchpads and tablets report absolute positions)."""
    if name.startswith(PREFIX) or {0, 1} & set(axes):
        return False
    # or has a Back to translate: many remotes send it from a part of its own
    return bool(set(keys) & {TAB, LEFTCTRL, LEFTALT, LEFTMETA, SYSRQ, BACK})


def keyboard(path):
    return is_keyboard(bits(_sysfs(path, 'capabilities/key')), bits(_sysfs(path, 'capabilities/abs')),
                       name_of(path))


class VirtualKeyboard:
    """A copy of a device, mouse included if it has one (many TV keyboards do)."""

    def __init__(self, path):
        self.fd = os.open('/dev/uinput', os.O_RDWR | os.O_NONBLOCK)
        for kind, request, name in ((EV_KEY, UI_SET_KEYBIT, 'key'), (EV_REL, UI_SET_RELBIT, 'rel'),
                                    (EV_MSC, UI_SET_MSCBIT, 'msc'), (EV_LED, UI_SET_LEDBIT, 'led')):
            codes = bits(_sysfs(path, f'capabilities/{name}'))
            if kind == EV_KEY and codes:                # and what some keys are repeated as
                codes = sorted({*codes, HOMEPAGE, *((ESC,) if BACK in codes else ()),
                                *((ENTER,) if SELECT in codes else ())})
            if codes:
                fcntl.ioctl(self.fd, UI_SET_EVBIT, kind)
                for code in codes:
                    fcntl.ioctl(self.fd, request, code)
        for prop in bits(_sysfs(path, 'properties')):
            fcntl.ioctl(self.fd, UI_SET_PROPBIT, prop)
        ids = [int(_sysfs(path, f'id/{n}') or '0', 16) for n in ('bustype', 'vendor', 'product', 'version')]
        name = f'{VIRTUAL} {name_of(path)}'.encode()[:79]
        fcntl.ioctl(self.fd, UI_DEV_SETUP, struct.pack('HHHH80sI', *ids, name, 0))
        fcntl.ioctl(self.fd, UI_DEV_CREATE)

    def write(self, data):
        os.write(self.fd, data)

    def emit(self, kind, code, value):
        self.write(struct.pack(EVENT_FORMAT, 0, 0, kind, code, value))

    def close(self):
        os.close(self.fd)


class Grab:
    """The lock of one keyboard, whose open file the service reads."""

    def __init__(self, path, device, filter_, make=VirtualKeyboard, wanted=asked, ioctl=fcntl.ioctl):
        self.path, self.device, self.filter = path, device, filter_
        self.make, self.wanted, self.ioctl = make, wanted, ioctl
        self.out = None
        self.grabbed = False
        self.failed = False
        self.sent = {}              # key held -> what it was repeated as
        filter_.watch(path, self.keys_down)

    def repeated_as(self, code, value):
        """A remote's Back as Esc, its Select as Enter and the chosen button as Home. The release
        goes as the press did, even if the choice changed in between."""
        if value == 1:
            self.sent[code] = (ESC if code == BACK else ENTER if code == SELECT
                               else HOMEPAGE if code == home_code() else code)
        return self.sent.pop(code, code) if value == 0 else self.sent.get(code, code)

    def update(self):
        """Grab or let go, as the launcher asks."""
        want = self.wanted()
        if want and not self.grabbed and not self.failed:
            try:
                if self.out is None:
                    self.out = self.make(self.path)
                    time.sleep(0.5)             # for the desktop to notice it
                # a key held now would never be seen released by the desktop
                if not self._keys_held():
                    self.ioctl(self.device, EVIOCGRAB, 1)
                    self.grabbed = True
            except OSError as e:
                print(f'keyboard lock: {e}', flush=True)
                self.failed = True
        elif not want:
            self.failed = False
            if self.grabbed:
                self.release()

    def _keys_held(self):
        return bool(self.keys_down())

    def keys_down(self):
        """The keys down on the device, as they are repeated."""
        buf = bytearray(96)
        self.ioctl(self.device, (2 << 30) | (len(buf) << 16) | (ord('E') << 8) | 0x18, buf, True)
        return {self.sent.get(code, code) for code in
                (i * 8 + b for i, byte in enumerate(buf) if byte for b in range(8) if byte >> b & 1)}

    def release(self):
        for code in self.filter.passed_keys(self.path):         # nothing left stuck down
            self.out.emit(EV_KEY, code, 0)
        self.out.emit(EV_SYN, 0, 0)
        self.ioctl(self.device, EVIOCGRAB, 0)
        self.grabbed = False

    def event(self, data, kind, code, value):
        """Every event read from the keyboard."""
        new = self.repeated_as(code, value) if kind == EV_KEY else code
        if new != code:                                 # only while locked: the desktop keeps its keys
            code = new
            data = struct.pack(EVENT_FORMAT, *struct.unpack(EVENT_FORMAT, data)[:2], kind, code, value)
        ok = self.filter.key(self.path, code, value) if kind == EV_KEY else True
        if self.grabbed and ok:
            self.out.write(data)

    def close(self):
        self.filter.forget(self.path)
        if self.out:
            self.out.close()
            self.out = None
        self.grabbed = False
