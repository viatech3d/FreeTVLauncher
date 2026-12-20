#!/usr/bin/env python3
"""
Remote control buttons that must work even while another app is in front.

Devices are auto-detected: every /dev/input/event* that can send
KEY_HOMEPAGE (Home) or KEY_COMPOSE (Menu) is watched, so it works with any
remote / multimedia keyboard (hot-plug rescanned every 10 s).

  Home, short press  - launcher in front: back to Inicio (first app)
                     - an app in front: show the launcher, the app keeps running
  Home, long press   - launcher in front: quick settings
                     - an app in front: close it and return
  Menu, short press  - launcher in front: nothing here (the launcher shows app options)
                     - an app in front: Play/Pause on any MPRIS player
  Menu, long press   - an app in front: game menu, or on-screen keyboard (X11 apps)
  Input (a remote's  - to the desktop, and back from it
  source button)

While the launcher asks for it, the shortcuts that would leave it are kept
from the desktop (freetvlauncher-keylock.py). Ctrl+Alt+Esc held 5 s asks for
the desktop.

It also notes when any keyboard, mouse or gamepad was last used, for the
launcher's auto sleep. Only that time is written, never what was pressed.
"""
import fcntl
import glob
import importlib.util
import os
import queue
import select
import struct
import subprocess
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.expanduser('~/.local/bin')


def _tool(name):
    for d in (BIN, HERE):
        p = os.path.join(d, name)
        if os.path.exists(p):
            return p
    return name


MEDIAKEY = _tool('freetvlauncher-mediakey.sh')
CTL = _tool('freetvlauncher-ctl')

EVENT_FORMAT = 'llHHi'
EVENT_SIZE = struct.calcsize(EVENT_FORMAT)
EV_KEY = 1
EV_REL = 2
EV_ABS = 3
ACCELEROMETER = 0x40        # device property bit: moves on its own
ABS_NOISE = 0.15            # of the axis range: less is a stick at rest
KEY_HOMEPAGE = 172
KEY_COMPOSE = 127
KEY_UNKNOWN = 240       # what a remote's input-select button is reported as
OK_CODES = (28, 96, 353)        # Enter, keypad Enter, Select
LONG_PRESS = 0.7
SCAN_SECONDS = 2


def _load_keylock():
    spec = importlib.util.spec_from_file_location('keylock', os.path.join(HERE, 'freetvlauncher-keylock.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


try:
    keylock = _load_keylock()
except OSError as e:                # the buttons still work without it
    print(f'keyboard lock: {e}', flush=True)
    keylock = None


def eviocgbit(ev, length):
    return (2 << 30) | (length << 16) | (ord('E') << 8) | (0x20 + ev)


def key_caps(path):
    """Home/Menu support of an input device, read from sysfs (no open needed)."""
    sysf = f"/sys/class/input/{os.path.basename(path)}/device/capabilities/key"
    try:
        words = open(sysf).read().split()
        bits = 0
        for i, w in enumerate(reversed(words)):
            bits |= int(w, 16) << (64 * i)
        return {code for code in (KEY_HOMEPAGE, KEY_COMPOSE, KEY_UNKNOWN) if bits >> code & 1}
    except (OSError, ValueError):
        pass
    try:
        with open(path, 'rb', buffering=0) as f:
            buf = bytearray(96)
            fcntl.ioctl(f, eviocgbit(EV_KEY, len(buf)), buf, True)
    except OSError:
        return set()
    return {code for code in (KEY_HOMEPAGE, KEY_COMPOSE, KEY_UNKNOWN) if buf[code // 8] & (1 << (code % 8))}


def activity_file():
    return os.path.join(os.environ.get('XDG_RUNTIME_DIR') or f'/run/user/{os.getuid()}',
                        'freetvlauncher-activity')


class Activity:
    """The time (monotonic) of the last input. The file is rewritten on every
    rescan too, so its age tells whether this service is running."""

    def __init__(self):
        self.lock = threading.Lock()
        self.last = time.monotonic()
        self.written = 0.0

    def seen(self):
        with self.lock:
            self.last = time.monotonic()
            if self.last - self.written >= 1:
                self._write()

    def flush(self):
        with self.lock:
            self._write()

    def _write(self):
        path = activity_file()
        try:
            with open(path + '.new', 'w') as f:
                f.write(f'{self.last:.1f}\n')
            os.replace(path + '.new', path)
            self.written = time.monotonic()
        except OSError:
            pass            # nobody logged in yet


activity = Activity()


def is_accelerometer(path):
    try:
        with open(f'/sys/class/input/{os.path.basename(path)}/device/properties') as f:
            return bool(int(f.read().split()[-1], 16) & ACCELEROMETER)
    except (OSError, ValueError, IndexError):
        return False


def abs_info(f, code):
    """(value, minimum, maximum) of an absolute axis."""
    buf = bytearray(24)
    try:
        fcntl.ioctl(f, (2 << 30) | (len(buf) << 16) | (ord('E') << 8) | (0x40 + code), buf, True)
    except OSError:
        return None
    return struct.unpack('6i', buf)[:3]


class Axes:
    """Tells a moved stick or finger from the jitter of one left alone."""

    def __init__(self, info):
        self.info = info            # code -> (value, minimum, maximum) or None
        self.axes = {}              # code -> [reference, threshold]

    def moved(self, code, value):
        if code not in self.axes:
            now, low, high = self.info(code) or (value, 0, 0)
            self.axes[code] = [now, (high - low) * ABS_NOISE]
        axis = self.axes[code]
        if abs(value - axis[0]) <= axis[1]:
            return False
        axis[0] = value
        return True


def is_activity(ev_type, code, value, axes):
    if ev_type == EV_KEY:
        return True
    if ev_type == EV_REL:
        return value != 0
    return ev_type == EV_ABS and axes.moved(code, value)


def state():
    try:
        out = subprocess.run([CTL, 'state'], capture_output=True, text=True, timeout=3).stdout.strip()
        return out or 'not-running'
    except Exception:
        return 'not-running'


def ctl(cmd):
    subprocess.run([CTL, cmd], capture_output=True, timeout=3)


jobs = queue.SimpleQueue()


def work():
    """What the buttons do, one after another and away from the threads that read the
    devices: one that waited for the launcher would hold back every key of its keyboard."""
    while True:
        job = jobs.get()
        try:
            job()
        except Exception as e:
            print(f'button: {e}', flush=True)


def still_down(path, code):
    """Whether a key is down right now, however late its events are being read.

    Asked through a descriptor of its own: the kernel drops the events still to be
    read from the one that asks, and with them the release."""
    buf = bytearray(96)
    try:
        with open(path, 'rb', buffering=0) as f:
            fcntl.ioctl(f, (2 << 30) | (len(buf) << 16) | (ord('E') << 8) | 0x18, buf, True)   # EVIOCGKEY
    except (OSError, ValueError):
        return True
    return bool(buf[code // 8] >> (code % 8) & 1)


class Button:
    """Does one thing when pressed and another when held. Held is told by the key itself:
    on a busy computer the release may be read long after it happened."""

    def __init__(self):
        self.lock = threading.Lock()
        self.timer = None
        self.long_done = False

    def press(self, down=lambda: True):
        with self.lock:
            if self.timer:              # its release never came
                self.timer.cancel()
            self.long_done = False
            self.timer = threading.Timer(LONG_PRESS, self._held, (down,))
            self.timer.daemon = True
            self.timer.start()

    def _held(self, down):
        if not down():
            return                      # its release is on the way: a short one
        with self.lock:
            if self.timer is not threading.current_thread():
                return
            self.long_done = True
        jobs.put(self.long)

    def release(self):
        with self.lock:
            timer, self.timer = self.timer, None
            if timer is None:
                return
            timer.cancel()
            if self.long_done:
                return
        jobs.put(self.short)

    def cancel(self):
        with self.lock:
            timer, self.timer = self.timer, None
            if timer:
                timer.cancel()

    def short(self):
        pass

    def long(self):
        pass


class HomeButton(Button):
    def short(self):
        ctl('home' if state() == 'foreground' else 'show')

    def long(self):
        st = state()
        if st in ('app', 'background'):
            ctl('close')
        elif st == 'foreground':
            ctl('quick')


class HeldOk(Button):
    """OK held in an app, for remotes left without a Menu button. A short press
    is the app's own."""

    def long(self):
        if state() != 'foreground':
            ctl('keyboard')


class DesktopButton(Button):
    """A remote's input button: the desktop, and back from it. The launcher decides
    which, and asks for the PIN when parental control is on."""

    def short(self):
        ctl('desktop-toggle')


class MenuButton(HeldOk):
    def short(self):
        if state() != 'foreground':
            subprocess.run([MEDIAKEY, 'PlayPause'], check=False, timeout=10)


home, menu, held_ok, desktop = HomeButton(), MenuButton(), HeldOk(), DesktopButton()
key_filter = keylock.Filter(on_escape=lambda: ctl('desktop-ask')) if keylock else None


def open_device(path):
    try:
        return open(path, 'r+b', buffering=0)       # writable for the keyboard lights
    except PermissionError:
        return open(path, 'rb', buffering=0)


def read_events(f, grab):
    """Each event of a device, tending its lock in between."""
    if not grab:
        while True:
            yield f.read(EVENT_SIZE)
    while True:
        grab.update()
        out = grab.out.fd if grab.out else None
        ready = select.select([f] + ([out] if out else []), [], [], 0.5)[0]
        if out in ready:
            light = os.read(out, EVENT_SIZE)        # Caps Lock and the like
            if f.writable() and struct.unpack(EVENT_FORMAT, light)[2] == keylock.EV_LED:
                f.write(light)
        if f in ready:
            yield f.read(EVENT_SIZE)


def button_of(code, caps):
    if keylock and code == keylock.home_code():
        return home                         # the button chosen in Settings
    if keylock and code in OK_CODES:
        return held_ok if keylock.ok_is_menu() else None
    if code == KEY_UNKNOWN:
        # laptops report their unmapped Fn keys this way too: only a remote, which has Home
        return desktop if KEY_HOMEPAGE in caps and KEY_UNKNOWN in caps else None
    return {KEY_HOMEPAGE: home, KEY_COMPOSE: menu}.get(code) if code in caps else None


def watch(path, caps, active):
    grab = None
    pressed = {}            # key down -> its button: the choice may change before it is released
    try:
        with open_device(path) as f:
            axes = Axes(lambda code: abs_info(f, code))
            if keylock and keylock.keyboard(path):
                grab = keylock.Grab(path, f, key_filter)
            for data in read_events(f, grab):
                if not data or len(data) < EVENT_SIZE:
                    break
                _, _, ev_type, code, value = struct.unpack(EVENT_FORMAT, data)
                if grab:
                    grab.event(data, ev_type, code, value)
                if is_activity(ev_type, code, value, axes):
                    activity.seen()
                if ev_type != EV_KEY:
                    continue
                if value == 1:
                    button = button_of(code, caps)
                    if button:
                        pressed[code] = button
                        button.press(lambda code=code: still_down(path, code))
                elif value == 0 and code in pressed:
                    pressed.pop(code).release()
    except OSError:
        pass
    finally:
        for button in pressed.values():         # unplugged, or asleep, with a button down
            button.cancel()
        if grab:
            grab.close()            # the file is closed: the grab went with it
        active.discard(path)


def main():
    active = set()
    threading.Thread(target=work, daemon=True).start()
    while True:
        for path in sorted(glob.glob('/dev/input/event*')):
            if path in active or is_accelerometer(path):
                continue
            if keylock and keylock.name_of(path).startswith(keylock.VIRTUAL):
                continue            # the copy of a keyboard already watched
            active.add(path)
            threading.Thread(target=watch, args=(path, key_caps(path), active), daemon=True).start()
        activity.flush()
        if keylock:
            keylock.write_status()
        time.sleep(SCAN_SECONDS)


if __name__ == '__main__':
    main()
