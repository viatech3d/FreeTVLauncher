"""
Opens the on-screen keyboard (Menu held on the remote). Over an X11
application it is this process, typing into the focused window; otherwise the
Wayland keyboard is asked to open.

  arrows, OK   - choose and type
  Back         - close

It also closes when the focused window changes, and after a while unused.
"""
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

    def key(self, pressed, sym):
        """True if the keyboard must be drawn again."""
        if not pressed:
            # closing on release leaves nothing of the key for the application
            if sym in self.held and sym in BACK:
                self.close()
            self.held.discard(sym)
            return False
        self.held.add(sym)
        if sym in ARROWS:
            self.board.move(*ARROWS[sym])
        elif sym in OK:
            key = self.board.press()
            if key:
                self._type(key.action, key.value)
        elif sym == BACKSPACE:
            self._type('backspace')
        elif sym not in BACK and sym not in MENU:
            self.close()            # a real keyboard is being used
            return False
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
                self.close()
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
        for pressed, sym in display.events():
            idle.start(IDLE_MS)
            if session.key(pressed, sym):
                panel.update()

    notifier = QSocketNotifier(display.fileno(), QSocketNotifier.Type.Read)
    notifier.activated.connect(read)
    # sending a key can queue events without waking the notifier
    poll = QTimer()
    poll.timeout.connect(read)
    poll.start(30)
    watch = QTimer()
    watch.timeout.connect(lambda: display.focus() != focus and app.quit())
    watch.start(500)

    panel.show()
    app.exec()
    display.close()


if __name__ == '__main__':
    main()
