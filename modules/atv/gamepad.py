"""
Gamepad support: translates pad input into the same key events the remote
produces, so every screen (home, panel, search, dialogs) works with it.
Only active while the launcher window is focused, so playing a game never
moves the launcher behind it.

  D-pad / left stick  -> arrows (with key repeat)
  A / Cross           -> OK (hold for options, like the remote)
  B / Circle          -> Back
  X / Square          -> Options menu
  Y / Triangle        -> Search
  Start / Guide       -> Quick settings
  Start + Select      -> pause menu over a game (can be changed in the games settings)
  LB / RB             -> previous / next tab
  LT / RT             -> volume down / up; previous / next letter in the games
"""
import os
import time

os.environ.setdefault('PYGAME_HIDE_SUPPORT_PROMPT', '1')
# SDL would otherwise swallow SIGTERM/SIGINT (systemd stop would hang)
os.environ.setdefault('SDL_NO_SIGNAL_HANDLERS', '1')
# and would keep the computer awake for as long as the launcher runs
os.environ.setdefault('SDL_VIDEO_ALLOW_SCREENSAVER', '1')
# so the pause combo works while a game has the focus
os.environ.setdefault('SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS', '1')

from PyQt6.QtCore import QObject, QTimer, Qt, QCoreApplication
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtWidgets import QApplication
from modules.i18n import tr
from modules.atv import glyphs

try:
    import pygame
    from pygame._sdl2 import controller as sdl
    AVAILABLE = True
except Exception:
    AVAILABLE = False
    sdl = None

# by what a button is (SDL's own layout), not by its number, which differs from pad to pad
SDL_KEYS = {
    'a': Qt.Key.Key_Return, 'b': Qt.Key.Key_Escape, 'x': Qt.Key.Key_Menu, 'y': Qt.Key.Key_F,
    'leftshoulder': Qt.Key.Key_Backtab, 'rightshoulder': Qt.Key.Key_Tab,
    'start': Qt.Key.Key_S, 'guide': Qt.Key.Key_HomePage,
}

BUTTON_KEYS = {
    0: Qt.Key.Key_Return,
    1: Qt.Key.Key_Escape,
    2: Qt.Key.Key_Menu,
    3: Qt.Key.Key_F,
    4: Qt.Key.Key_Tab,
    5: Qt.Key.Key_Tab,
    7: Qt.Key.Key_S,
    8: Qt.Key.Key_HomePage,
    9: Qt.Key.Key_S,
}
DPAD_KEYS = {'UP': Qt.Key.Key_Up, 'DOWN': Qt.Key.Key_Down, 'LEFT': Qt.Key.Key_Left, 'RIGHT': Qt.Key.Key_Right}
REPEAT_DELAY = 0.40
REPEAT_RATE = 0.11
DEADZONE = 0.5


class Gamepad(QObject):
    def __init__(self, launcher, on_connect=None, on_volume=None):
        super().__init__(launcher)
        self.L = launcher
        self.on_connect = on_connect
        self.on_volume = on_volume
        self._trig_last = 0.0
        self.js = None
        self._opened = {}               # other pads, kept open to read their names
        self.gc = None                  # the same pad as an SDL game controller, when SDL knows it
        self._combo_since = None
        self._held_buttons = set()
        self._dir = None
        self._dir_since = 0.0
        self._dir_last = 0.0
        if not AVAILABLE:
            return
        try:
            pygame.display.init()       # for the events; not all of pygame, which holds a sound stream open
            pygame.joystick.init()
        except Exception as e:
            print(f"[gamepad] pygame init failed: {e}")
            return
        self._poll = QTimer(self)
        self._poll.timeout.connect(self._tick)
        self._poll.start(16)
        self._detect = QTimer(self)
        self._detect.timeout.connect(self._detect_pad)
        self._detect.start(3000)
        self._detect_pad()

    @property
    def name(self):
        try:
            return self.js.get_name() if self.js else None
        except Exception:
            return None

    def _names(self):
        """Names of every connected pad as SDL calls them (the emulators use the same ones)."""
        out = []
        for i in range(pygame.joystick.get_count()):
            try:
                if sdl.is_controller(i):
                    if i == 0 and self.gc:
                        out.append(self.gc.name)
                    else:
                        pad = self._opened.get(i) or self._opened.setdefault(i, sdl.Controller(i))
                        out.append(pad.name)
                else:
                    out.append(pygame.joystick.Joystick(i).get_name())
            except Exception as e:
                print(f"[gamepad] name of pad {i}: {e}")
        return out

    def _detect_pad(self):
        try:
            if self.js is None:
                self._opened.clear()
                pygame.joystick.quit()
                pygame.joystick.init()
                if pygame.joystick.get_count() > 0:
                    self.js = pygame.joystick.Joystick(0)
                    self.js.init()
                    self.gc = None
                    try:
                        sdl.init()
                        if sdl.is_controller(0):
                            self.gc = sdl.Controller(0)
                    except Exception as e:
                        print(f"[gamepad] no SDL mapping: {e}")
                    print(f"[gamepad] connected: {self.js.get_name()} ({'SDL layout' if self.gc else 'raw buttons'})")
                    if self.on_connect:
                        self.on_connect(self.js.get_name(), True)
            from modules.games import controllers
            controllers.set_pads(self._names())
            glyphs.apply(self.L.gstore.layout, controllers.pads())
        except Exception as e:
            print(f"[gamepad] detect error: {e}")

    def _held(self):
        """Names of the buttons held now (SDL layout), or None for a pad SDL does not know."""
        if not self.gc:
            return None
        out = set()
        for name in ('a', 'b', 'x', 'y', 'back', 'guide', 'start', 'leftshoulder', 'rightshoulder',
                     'leftstick', 'rightstick'):
            if self.gc.get_button(getattr(pygame, f'CONTROLLER_BUTTON_{name.upper()}')):
                out.add(name)
        return out

    def _post(self, key, press=True, repeat=False):
        target = QApplication.focusWidget() or QApplication.activeWindow()
        if target is None:
            return
        t = QKeyEvent.Type.KeyPress if press else QKeyEvent.Type.KeyRelease
        QCoreApplication.postEvent(target, QKeyEvent(t, key, Qt.KeyboardModifier.NoModifier, '', repeat))

    def _tick(self):
        if self.js is None:
            return
        try:
            for ev in pygame.event.get():
                if ev.type == getattr(pygame, 'JOYDEVICEREMOVED', -1):
                    if ev.instance_id == self.js.get_instance_id():
                        raise pygame.error('device removed')
                    self._opened.clear()        # another pad: the numbers of the rest change
            active = QApplication.activeWindow() is not None and (self.L.inputs_enabled or self.L.game_menu.isVisible())
            # buttons: press/release edges
            semantic = self._held()
            names = semantic if semantic is not None else {b for b in range(self.js.get_numbuttons())
                                                           if self.js.get_button(b)}
            keys = SDL_KEYS if semantic is not None else BUTTON_KEYS
            if semantic is not None and glyphs.layout() == 'nintendo':      # A is the right-hand button there
                keys = dict(keys, a=keys['b'], b=keys['a'])
            for b in names - self._held_buttons:
                if active and b in keys:
                    self._post(keys[b], True)
            for b in self._held_buttons - names:
                if active and b in keys:
                    self._post(keys[b], False)
            self._held_buttons = set(names)
            self._combo(semantic, time.monotonic())
            # direction: d-pad (buttons in some pads, a hat in others) or left stick
            d = None
            if self.gc:
                d = next((key for name, key in DPAD_KEYS.items()
                          if self.gc.get_button(getattr(pygame, f'CONTROLLER_BUTTON_DPAD_{name}'))), None)
            if d is None and self.js.get_numhats() > 0:
                hx, hy = self.js.get_hat(0)
                if hx:
                    d = Qt.Key.Key_Right if hx > 0 else Qt.Key.Key_Left
                elif hy:
                    d = Qt.Key.Key_Up if hy > 0 else Qt.Key.Key_Down
            if d is None and self.js.get_numaxes() >= 2:
                ax, ay = self.js.get_axis(0), self.js.get_axis(1)
                if abs(ax) > DEADZONE or abs(ay) > DEADZONE:
                    if abs(ax) > abs(ay):
                        d = Qt.Key.Key_Right if ax > 0 else Qt.Key.Key_Left
                    else:
                        d = Qt.Key.Key_Down if ay > 0 else Qt.Key.Key_Up
            now = time.monotonic()
            # triggers (LT / RT), with repeat: letters in the games, volume elsewhere
            if active:
                if self.gc:
                    lt = self.gc.get_axis(pygame.CONTROLLER_AXIS_TRIGGERLEFT) / 32767
                    rt = self.gc.get_axis(pygame.CONTROLLER_AXIS_TRIGGERRIGHT) / 32767
                elif self.js.get_numaxes() >= 6:
                    lt, rt = self.js.get_axis(2), self.js.get_axis(5)
                else:
                    lt = rt = 0
                if lt > 0.5 or rt > 0.5:
                    self._trigger(1 if rt > 0.5 else -1, now)
            if d != self._dir:
                self._dir = d
                self._dir_since = now
                self._dir_last = now
                if d is not None and active:
                    self._post(d, True)
                    self._post(d, False)
            elif d is not None and active and now - self._dir_since > REPEAT_DELAY and now - self._dir_last > REPEAT_RATE:
                self._dir_last = now
                self._post(d, True, repeat=True)
        except Exception as e:
            print(f"[gamepad] disconnected: {e}")
            name = self.name
            self.js = None
            self._held_buttons.clear()
            self._dir = None
            if self.on_connect:
                self.on_connect(name or tr('Gamepad'), False)

    def _trigger(self, step, now):
        games = getattr(self.L, 'games', None)
        in_games = games is not None and QApplication.focusWidget() is games and not (games.picker.isVisible() or games.prompt.isVisible())
        if now - self._trig_last <= (0.35 if in_games else 0.18):
            return
        self._trig_last = now
        if in_games:
            key = Qt.Key.Key_BracketRight if step > 0 else Qt.Key.Key_BracketLeft
            self._post(key, True)
            self._post(key, False)
        elif self.on_volume:
            self.on_volume(5 * step)

    def _combo(self, held, now):
        """The buttons the user chose, held a moment: the pause menu of the game on screen."""
        from modules.games.controllers import PAUSE_BUTTONS
        buttons, hold = PAUSE_BUTTONS[self.L.gstore.pause_button]
        if held is None or not set(buttons) <= held:
            self._combo_since = None
        elif self._combo_since is None:
            self._combo_since = now
        elif self._combo_since and now - self._combo_since >= hold:
            self._combo_since = 0           # once per press
            try:
                self.L.open_game_menu()
            except Exception as e:
                print(f"[gamepad] pause: {e}")

    def cleanup(self):
        # nothing may read the pad from here on: once pygame is closed, asking
        # for its name brings the whole launcher down
        for name in ('_poll', '_detect'):
            timer = getattr(self, name, None)
            if timer:
                timer.stop()
        self.js = self.gc = None
        self._opened.clear()
        try:
            if AVAILABLE:
                pygame.quit()
        except Exception:
            pass
