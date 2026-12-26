"""
Opens the on-screen keyboard (Menu held on the remote). Over an X11
application it is this process, typing into the focused window; otherwise the
Wayland keyboard is asked to open.

  arrows, OK   - choose and type
  Back         - close

It also closes when the focused window changes, and after a while unused.
"""
import signal
import sys

from modules.keyboard import request
from modules.keyboard.xlib import keysym

# keysyms of the remote
ARROWS = {0xff51: (-1, 0), 0xff52: (0, -1), 0xff53: (1, 0), 0xff54: (0, 1)}
OK = {0xff0d, 0xff8d, 0xff60, 0x10081160}       # Return, keypad Enter, Select, OK
BACK = {0xff1b, 0x1008ff26}                     # Escape, XF86Back
MENU = {0xff67, 0x1008ff65}                     # ignored: still held when it opens
BACKSPACE = 0xff08
SENT = {'backspace': BACKSPACE, 'enter': 0xff0d, 'left': 0xff51, 'right': 0xff53}
IDLE_MS = 60000


class Session:
    """What each key of the remote does. `display` types, `close` ends."""

    def __init__(self, display, board, close):
        self.display, self.board, self.close = display, board, close
        self.typed, self.cursor = '', 0
        self.held = set()
        self.entered = False        # Enter was sent: only its release is awaited
        self.leaving = False        # a real keyboard is being used

    def key(self, pressed, sym, raw=None):
        """True if the keyboard must be drawn again. `raw` is the key as it came."""
        if not pressed:
            # closing on release leaves nothing of the key for the application
            if sym in self.held and (sym in BACK or self.entered and sym in OK):
                self.close()
            self.held.discard(sym)
            return False
        repeated = sym in self.held
        self.held.add(sym)
        if self.entered:
            return False
        if self.leaving or not (sym in ARROWS or sym in OK or sym in BACK or sym in MENU or sym == BACKSPACE):
            self.leaving = True
            self.display.pass_on(raw)
            self.close()
            return False
        if sym in ARROWS:
            self.board.move(*ARROWS[sym])
        elif sym in OK:
            # held, OK only repeats the keys that move or delete
            if repeated and self.board.focused().action not in ('backspace', 'left', 'right'):
                return False
            key = self.board.press()
            if key:
                self._type(key.action, key.value)
        elif sym == BACKSPACE:
            self._type('backspace')
        return True

    def _type(self, action, value=''):
        t, c = self.typed, self.cursor
        if action == 'text':
            for char in value:
                self.display.send(keysym(char))
            self.typed, self.cursor = t[:c] + value + t[c:], c + len(value)
        else:
            self.display.send(SENT[action])
            if action == 'backspace':
                self.typed, self.cursor = t[:max(0, c - 1)] + t[c:], max(0, c - 1)
            elif action == 'left':
                self.cursor = max(0, c - 1)
            elif action == 'right':
                self.cursor = min(len(t), c + 1)
            else:
                self.entered = True
        self.board.preview = (self.typed[:self.cursor], self.typed[self.cursor:])


def main():
    import os
    os.environ['QT_QPA_PLATFORM'] = 'xcb'

    from PyQt6.QtCore import QLockFile, QSocketNotifier, Qt, QTimer
    from PyQt6.QtGui import QPainter
    from PyQt6.QtWidgets import QApplication, QWidget

    from modules import i18n
    from modules.atv import theme
    from modules.keyboard.board import Board
    from modules.keyboard.xlib import Display

    app = QApplication(sys.argv[:1])
    lock = QLockFile(os.path.join(os.environ.get('XDG_RUNTIME_DIR', '/tmp'), 'freetvlauncher-keyboard.lock'))
    if not lock.tryLock(0):
        return
    display = Display()
    focus = display.focus()
    if not focus:
        if not request.send():
            print('[keyboard] off for Wayland applications', flush=True)
        return
    theme.load_fonts()
    screen = app.primaryScreen().geometry()
    scale = theme.Scale(screen.width(), screen.height())
    board = Board(i18n.LANGUAGE)

    class Panel(QWidget):
        def paintEvent(self, ev):
            p = QPainter(self)
            board.paint(p, self.width(), self.height(), scale)
            p.end()

    panel = Panel(None, Qt.WindowType.X11BypassWindowManagerHint | Qt.WindowType.FramelessWindowHint
                  | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus)
    panel.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    height = scale(440)
    panel.setGeometry(screen.left(), screen.bottom() + 1 - height, screen.width(), height)

    if not display.grab():
        print('[keyboard] the keys are taken by another program', flush=True)
        return
    session = Session(display, board, app.quit)

    idle = QTimer()
    idle.setSingleShot(True)
    idle.timeout.connect(app.quit)
    idle.start(IDLE_MS)

    def read():
        for pressed, sym, raw in display.events():
            idle.start(IDLE_MS)
            if session.key(pressed, sym, raw):
                panel.update()

    notifier = QSocketNotifier(display.fileno(), QSocketNotifier.Type.Read)
    notifier.activated.connect(read)
    # sending a key can queue events without waking the notifier
    poll = QTimer()
    poll.timeout.connect(read)
    poll.start(30)
    watch = QTimer()
    # not with a key down: the new window would receive it, repeating
    watch.timeout.connect(lambda: display.focus() != focus and not session.held and app.quit())
    watch.start(500)

    # However it ends, the key map has to be given back. The launcher ends it with
    # SIGTERM; PyQt would abort at an error in a timer.
    def failed(*error):
        sys.__excepthook__(*error)
        app.quit()
    sys.excepthook = failed
    for number in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(number, lambda *_: app.quit())
    try:
        panel.show()
        app.exec()
        panel.hide()
        app.processEvents()
    finally:
        display.close()


if __name__ == '__main__':
    main()
