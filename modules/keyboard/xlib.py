"""
The little of Xlib the keyboard needs, through ctypes: take the remote's keys
and type into the X11 application that has the focus.

Keys are sent to the window itself (XSendEvent). Faking them with XTEST makes
Wayland desktops ask for remote control permission.
"""
import ctypes
import ctypes.util
import time
from ctypes import byref, c_char_p, c_int, c_uint, c_ulong, c_void_p

KEY_PRESS = 2
SHIFT_MASK = 1
LOOKUP_S = 1.0


def keysym(char):
    """The X keysym of a character (Latin-1 as is, the rest as Unicode)."""
    code = ord(char)
    return code if 0x20 <= code <= 0x7e or 0xa0 <= code <= 0xff else 0x01000000 | code


class _KeyEvent(ctypes.Structure):
    _fields_ = [('type', c_int), ('serial', c_ulong), ('send_event', c_int), ('display', c_void_p),
                ('window', c_ulong), ('root', c_ulong), ('subwindow', c_ulong), ('time', c_ulong),
                ('x', c_int), ('y', c_int), ('x_root', c_int), ('y_root', c_int),
                ('state', c_uint), ('keycode', c_uint), ('same_screen', c_int)]


class _Event(ctypes.Union):
    _fields_ = [('type', c_int), ('key', _KeyEvent), ('pad', ctypes.c_long * 24)]


class _ClassHint(ctypes.Structure):
    _fields_ = [('name', c_void_p), ('cls', c_void_p)]


def _load(name, soname):
    return ctypes.CDLL(ctypes.util.find_library(name) or soname)


class Display:
    def __init__(self):
        x = self.x = _load('X11', 'libX11.so.6')
        x.XOpenDisplay.restype = c_void_p
        x.XOpenDisplay.argtypes = [c_char_p]
        x.XDefaultRootWindow.restype = c_ulong
        x.XKeysymToKeycode.restype = ctypes.c_ubyte
        x.XKeysymToKeycode.argtypes = [c_void_p, c_ulong]
        x.XkbKeycodeToKeysym.restype = c_ulong
        x.XkbKeycodeToKeysym.argtypes = [c_void_p, ctypes.c_ubyte, c_int, c_int]
        x.XGetKeyboardMapping.restype = ctypes.POINTER(c_ulong)
        x.XGetKeyboardMapping.argtypes = [c_void_p, ctypes.c_ubyte, c_int, ctypes.POINTER(c_int)]
        x.XChangeKeyboardMapping.argtypes = [c_void_p, c_int, c_int, ctypes.POINTER(c_ulong), c_int]
        x.XGrabKeyboard.argtypes = [c_void_p, c_ulong, c_int, c_int, c_int, c_ulong]
        x.XSendEvent.argtypes = [c_void_p, c_ulong, c_int, ctypes.c_long, ctypes.POINTER(_Event)]
        x.XGetClassHint.argtypes = [c_void_p, c_ulong, ctypes.POINTER(_ClassHint)]
        x.XQueryTree.argtypes = [c_void_p, c_ulong, ctypes.POINTER(c_ulong), ctypes.POINTER(c_ulong),
                                 ctypes.POINTER(c_void_p), ctypes.POINTER(c_uint)]
        for name, args in (('XDefaultRootWindow', []), ('XUngrabKeyboard', [c_ulong]), ('XSync', [c_int]),
                           ('XFlush', []), ('XPending', []), ('XFree', None), ('XConnectionNumber', []),
                           ('XNextEvent', [ctypes.POINTER(_Event)]), ('XCloseDisplay', []),
                           ('XGetInputFocus', [ctypes.POINTER(c_ulong), ctypes.POINTER(c_int)]),
                           ('XDisplayKeycodes', [ctypes.POINTER(c_int), ctypes.POINTER(c_int)])):
            getattr(x, name).argtypes = [c_void_p] + args if args is not None else [c_void_p]
        self.d = x.XOpenDisplay(None)
        if not self.d:
            raise OSError('no X display')
        self.root = x.XDefaultRootWindow(self.d)
        x.XkbSetDetectableAutoRepeat.argtypes = [c_void_p, c_int, c_void_p]
        x.XkbSetDetectableAutoRepeat(self.d, 1, None)
        self._spare = None
        self._mapped = {}           # spare key code -> the keysym we gave it
        self._used = 0.0

    def fileno(self):
        return self.x.XConnectionNumber(self.d)

    def focus(self):
        """The window of an X11 application with the focus, 0 if none. With a
        Wayland window in front the focus is on a window without a class."""
        window, revert = c_ulong(), c_int()
        self.x.XGetInputFocus(self.d, byref(window), byref(revert))
        return window.value if window.value > 1 and self._has_class(window.value) else 0

    def _has_class(self, window):
        """The window or one of its parents belongs to an application."""
        while window and window != self.root:
            hint = _ClassHint()
            if self.x.XGetClassHint(self.d, window, byref(hint)):
                for text in (hint.name, hint.cls):
                    if text:
                        self.x.XFree(text)
                return True
            window = self._parent(window)
        return False

    def _parent(self, window):
        root, parent, count = c_ulong(), c_ulong(), c_uint()
        children = c_void_p()
        if not self.x.XQueryTree(self.d, window, byref(root), byref(parent), byref(children), byref(count)):
            return 0
        if children:
            self.x.XFree(children)
        return parent.value

    def grab(self):
        got = self.x.XGrabKeyboard(self.d, self.root, 0, 1, 1, 0) == 0
        self.x.XFlush(self.d)
        return got

    def ungrab(self):
        self.x.XUngrabKeyboard(self.d, 0)
        self.x.XFlush(self.d)

    def events(self):
        """[(pressed, keysym, (key code, modifiers))] of the grabbed keys that have
        arrived. A key held down is pressed again and again, and released once."""
        out, event = [], _Event()
        while self.x.XPending(self.d):
            self.x.XNextEvent(self.d, byref(event))
            if event.type in (KEY_PRESS, KEY_PRESS + 1):
                sym = self.x.XkbKeycodeToKeysym(self.d, event.key.keycode, 0, 0)
                out.append((event.type == KEY_PRESS, sym, (event.key.keycode, event.key.state)))
        return out

    def _spare_code(self):
        """A key code without symbols, to type what the layout lacks. A different one
        each time, while there are: a slow application looks up the key later."""
        if self._spare is None:
            self._spare = []
            low, high, per = c_int(), c_int(), c_int()
            self.x.XDisplayKeycodes(self.d, byref(low), byref(high))
            for code in range(high.value, low.value - 1, -1):
                syms = self.x.XGetKeyboardMapping(self.d, code, 1, byref(per))
                if not any(syms[n] for n in range(per.value)):
                    self._spare.append(code)
                self.x.XFree(syms)
        if not self._spare:
            return None
        self._spare.append(self._spare.pop(0))
        return self._spare[-1]

    def _map(self, code, sym):
        self.x.XChangeKeyboardMapping(self.d, code, 2, (c_ulong * 2)(sym, sym), 1)
        self.x.XSync(self.d, 0)

    def code_for(self, sym):
        """(key code, needs shift) that produces the keysym."""
        code = self.x.XKeysymToKeycode(self.d, sym)
        if code:
            for level in (0, 1):
                if self.x.XkbKeycodeToKeysym(self.d, code, 0, level) == sym:
                    return code, bool(level)
        code = self._spare_code()
        if code is None:
            return 0, False
        self._map(code, sym)
        self._mapped[code] = sym
        return code, False

    def send(self, sym):
        """Presses and releases the keysym in the focused window."""
        code, shift = self.code_for(sym)
        self._send(code, SHIFT_MASK if shift else 0)
        if code in self._mapped:
            self._used = time.monotonic()

    def pass_on(self, raw):
        """The same with a grabbed key, as it came."""
        self._send(*raw)

    def _send(self, code, state):
        window = self.focus()
        if not code or not window:
            return
        for kind in (KEY_PRESS, KEY_PRESS + 1):
            event = _Event()
            event.key = _KeyEvent(type=kind, display=self.d, window=window, root=self.root, same_screen=1,
                                  keycode=code, state=state)
            self.x.XSendEvent(self.d, window, 1, 1 << (kind - 2), byref(event))
        self.x.XSync(self.d, 0)

    def close(self):
        self.ungrab()
        if self._mapped:
            # the application may not have looked up the last key yet
            time.sleep(max(0, self._used + LOOKUP_S - time.monotonic()))
            self.x.XSync(self.d, 0)
            for code, sym in self._mapped.items():
                if self.x.XkbKeycodeToKeysym(self.d, code, 0, 0) == sym:    # still ours
                    self._map(code, 0)
        self.x.XCloseDisplay(self.d)
