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
        return {action: self._custom.get(action, default) for action, default in DEFAULTS.items()}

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
