"""
Button remapping. Every action has a built-in key that always works; the user
can give it one extra key, saved as {action: key code}.
"""
import json
from pathlib import Path

from PyQt6.QtCore import Qt

DEFAULTS = {
    'navigate_left': Qt.Key.Key_Left, 'navigate_right': Qt.Key.Key_Right,
    'navigate_up': Qt.Key.Key_Up, 'navigate_down': Qt.Key.Key_Down,
    'launch': Qt.Key.Key_Return, 'back': Qt.Key.Key_Escape, 'edit': Qt.Key.Key_E,
    'delete': Qt.Key.Key_Delete, 'quick_search': Qt.Key.Key_F, 'reorder_mode': Qt.Key.Key_R,
    'settings': Qt.Key.Key_S, 'change_category': Qt.Key.Key_Tab,
}


# built-in keys beyond the defaults, and the actions that move around: taking one of theirs
# away would leave no way to reach Reset
ALIASES = {Qt.Key.Key_Menu: 'edit'}
FIXED = ('navigate_left', 'navigate_right', 'navigate_up', 'navigate_down', 'launch', 'back')

HOMEPAGE = 172

# Buttons many TV remotes have that Qt has no key for, by evdev code (a key
# event's scan code minus 8): what each does on the home screen
REMOTE_ACTIONS = {
    65: 'settings',         # the settings button (reported as F7)
    66: 'options',          # the options button (reported as F8)
    362: 'home',            # the TV / guide button
    402: 'tab', 403: 'tab',                         # channel up, down
    168: 'previous', 208: 'next',                   # rewind, fast forward
}


def remote_action(scan_code):
    """What a remote button does on the home screen, or None."""
    return REMOTE_ACTIONS.get(scan_code - 8)
# evdev codes that move around the launcher or switch off: never Home
NEEDED = {1, 14, 28, 96, 103, 105, 106, 108, 116, 158, 353}


class HomeChoice:
    """A button that works as Home over any app, for remotes whose own is
    missing or awkward. The input service reads the file."""

    def __init__(self, path):
        self.path = Path(path)

    def _read(self, field, kind):
        try:
            return kind(json.loads(self.path.read_text(encoding='utf-8'))[field])
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def name(self):
        """What was chosen, or None."""
        return self._read('name', str)

    def key(self):
        """The Qt key of what was chosen, or None."""
        return self._read('key', int)

    @staticmethod
    def usable(scan_code):
        """`scan_code` of a key event: the evdev code plus 8."""
        code = scan_code - 8
        return code > 0 and code not in NEEDED

    def assign(self, scan_code, name, key=0):
        """False if that button cannot be Home."""
        if not self.usable(scan_code):
            return False
        if scan_code - 8 != HOMEPAGE:   # the chosen button itself reads as Home: keep it
            data = {'code': scan_code - 8, 'name': name, 'key': int(key)}
            self.path.write_text(json.dumps(data), encoding='utf-8')
        return True

    def clear(self):
        """Home is only the remote's own again."""
        self.path.unlink(missing_ok=True)

    def hold_ok(self):
        """Whether OK held in an app does what holding Menu does."""
        return self.path.with_name('hold_ok_menu').exists()

    def toggle_hold_ok(self):
        flag = self.path.with_name('hold_ok_menu')
        if flag.exists():
            flag.unlink()
        else:
            flag.touch()

    def reset(self):
        self.clear()
        self.path.with_name('hold_ok_menu').unlink(missing_ok=True)


class KeyMap:
    def __init__(self, path):
        self.path = Path(path)
        self._custom = {}
        self.load()

    def load(self):
        try:
            data = json.loads(self.path.read_text(encoding='utf-8'))
            self._custom = {a: int(k) for a, k in data.items() if a in DEFAULTS}
        except (OSError, ValueError, TypeError, AttributeError):
            self._custom = {}

    def _save(self):
        self.path.write_text(json.dumps(self._custom, indent=2), encoding='utf-8')

    def translate(self, key):
        """The built-in key of the action bound to `key`, else `key` itself."""
        for action, code in self._custom.items():
            if code == key:
                return DEFAULTS[action]
        return key

    def current(self):
        """The key of each action, None for one whose key was given to another."""
        taken = set(self._custom.values())
        return {action: self._custom.get(action, None if default.value in taken else default)
                for action, default in DEFAULTS.items()}

    def owner(self, key, action=None):
        """The action, other than `action`, that `key` does now, else None."""
        key = int(getattr(key, 'value', key))
        for other, code in self._custom.items():
            if code == key:
                return None if other == action else other
        holders = [a for a, d in DEFAULTS.items() if d.value == key]
        holders += [a for k, a in ALIASES.items() if k.value == key]
        return next((a for a in holders if a != action), None)

    def protected(self, key, action=None):
        """Whether `key` is needed to move around, so `action` cannot have it."""
        key = int(getattr(key, 'value', key))
        return any(DEFAULTS[a].value == key for a in FIXED if a != action)

    def unassign(self, key):
        key = int(getattr(key, 'value', key))
        self._custom = {a: k for a, k in self._custom.items() if k != key}
        self._save()

    def assign(self, action, key):
        key = int(getattr(key, 'value', key))
        # one action per key
        self._custom = {a: k for a, k in self._custom.items() if k != key}
        if key != DEFAULTS[action].value:
            self._custom[action] = key
        else:
            self._custom.pop(action, None)
        self._save()

    def reset(self):
        self._custom = {}
        self._save()
