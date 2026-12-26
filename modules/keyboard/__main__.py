"""
On-screen keyboard as KWin's input method (zwp_input_method_v1), for Wayland
applications.

KWin starts this process and says when a text field has the focus. The keys are
then grabbed and passed on untouched, except Menu: held, it opens the keyboard
and the application never sees it (it would open its context menu and drop the
field). With the keyboard open they move over it, and the application keeps the
focus.

  arrows, OK   - choose and type
  Back         - hide
  other keys   - a real keyboard is being used: hide and pass them on

Without KWIN_IM_SHOW_ALWAYS (before signing in again) the panel could not be
seen, so it is not opened.
"""
import mmap
import os
import signal
import subprocess
import sys

from modules import i18n
from modules.keyboard import request, wire
from modules.keyboard.wire import i, s, u

# evdev key codes
ARROWS = {103: (0, -1), 108: (0, 1), 105: (-1, 0), 106: (1, 0)}
OK = {28, 96, 352, 353}             # Enter, keypad Enter, OK, Select
BACK = {1, 158, 174}                # Esc, Back, Exit
BACKSPACE = 14
MENU = {127, 139}
HOLD_MS = 600
# volume, media, Menu and Home of the remote: they go on to the application
REMOTE = {113, 114, 115, 127, 139, 163, 164, 165, 166, 172}
# keysyms sent to the application
KEYSYMS = {'backspace': 0xff08, 'enter': 0xff0d, 'left': 0xff51, 'right': 0xff53}


class InputMethod:
    def __init__(self, conn, board, scale_class, qt):
        self.conn, self.board, self.qt = conn, board, qt
        self.screen = (1920, 1080)  # in pixels
        self.logical = None         # the same in the units of the desktop, smaller if it is scaled
        self.factor = 1             # pixels drawn for each unit
        self.context = self.grab = None
        self.serial = 0
        self.visible = False
        self.can_show = os.environ.get('KWIN_IM_SHOW_ALWAYS') == '1'
        self.held = {}              # key code -> True if we kept it
        self.repeating = None
        self.buffer = None

        for name in ('wl_compositor', 'wl_shm', 'wl_output', 'zwp_input_panel_v1', 'zwp_input_method_v1'):
            if name not in conn.globals:
                raise SystemExit(f'[keyboard] the compositor does not offer {name}')
        self.compositor = conn.bind('wl_compositor', 4)
        self.shm = conn.bind('wl_shm', 1)
        self.output = conn.bind('wl_output', 2, self._on_output)
        panel = conn.bind('zwp_input_panel_v1', 1)
        if 'zxdg_output_manager_v1' in conn.globals:
            manager = conn.bind('zxdg_output_manager_v1', 1)
            conn.send(manager, 1, u(conn.new_id(self._on_logical)) + u(self.output))
        conn.roundtrip()                # the screen size

        self.scale_class = scale_class
        self.surface = conn.new_id()
        conn.send(self.compositor, 0, u(self.surface))
        panel_surface = conn.new_id()
        conn.send(panel, 0, u(panel_surface) + u(self.surface))
        conn.send(panel_surface, 0, u(self.output) + u(0))      # bottom, centred
        self.fitted = None
        self._fit()

        self.timer = qt.QTimer()
        self.timer.timeout.connect(self._repeat)
        self.menu = None            # Menu press not passed on yet
        self.menu_timer = qt.QTimer()
        self.menu_timer.setSingleShot(True)
        self.menu_timer.timeout.connect(self._menu_held)
        # last: a field may already have the focus and activate at once
        conn.bind('zwp_input_method_v1', 1, self._on_method)

    def _on_output(self, opcode, r):
        if opcode == 1:                                 # mode
            flags, width, height = r.u(), r.i(), r.i()
            if flags & 1:
                self.screen = (width, height)
        elif opcode == 3:                               # scale
            self.factor = max(1, r.i())

    def _on_logical(self, opcode, r):
        if opcode == 1:                                 # logical size
            self.logical = (r.i(), r.i())

    def _fit(self):
        """Buffers for the screen as it is now: its mode and scale may change."""
        n = self.factor
        width, height = self.logical or (self.screen[0] // n, self.screen[1] // n)
        if self.fitted == (width, height, n):
            return
        if self.fitted:
            self.conn.send(self.buffer, 0)
            self.conn.send(self.blank, 0)
        self.fitted = (width, height, n)
        self.scale = self.scale_class(width * n, height * n)
        self._make_buffer(width * n, -(-self.scale(440) // n) * n)
        self.conn.send(self.surface, 8, i(n))           # the sides must be multiples of it

    def _new_buffer(self, width, height):
        """A transparent shared memory buffer: (object, pixels)."""
        size = width * height * 4
        fd = os.memfd_create('freetvlauncher-keyboard')
        os.ftruncate(fd, size)
        pixels = mmap.mmap(fd, size)
        pool, buffer = self.conn.new_id(), self.conn.new_id()
        self.conn.send(self.shm, 0, u(pool) + i(size), fds=[fd])
        self.conn.send(pool, 0, u(buffer) + i(0) + i(width) + i(height) + i(width * 4) + u(0))
        self.conn.send(pool, 1)
        os.close(fd)
        return buffer, pixels

    def _make_buffer(self, width, height):
        self.buffer, self.pixels = self._new_buffer(width, height)
        self.blank = self._new_buffer(self.factor, self.factor)[0]
        self.size = (width, height)

    def _attach(self, buffer, width, height):
        self.conn.send(self.surface, 1, u(buffer) + i(0) + i(0))
        self.conn.send(self.surface, 2, i(0) + i(0) + i(width) + i(height))
        self.conn.send(self.surface, 6)

    # ------------------------------------------------------------------ panel
    def draw(self):
        if not self.visible:
            return
        self._fit()
        width, height = self.size
        image = self.qt.QImage(width, height, self.qt.QImage.Format.Format_ARGB32_Premultiplied)
        painter = self.qt.QPainter(image)
        self.board.paint(painter, width, height, self.scale)
        painter.end()
        bits = image.constBits()
        bits.setsize(image.sizeInBytes())
        self.pixels[:] = bytes(bits)
        self._attach(self.buffer, width, height)

    def show(self):
        self.visible = True
        self.draw()

    def hide(self):
        self.timer.stop()
        if self.visible:
            self.visible = False
            self._attach(self.blank, 1, 1)

    # ------------------------------------------------------------------ text field
    def _on_method(self, opcode, r):
        if opcode == 0:                                 # activate
            self._leave()
            self.context = r.u()
            self.conn.handlers[self.context] = self._on_context
            self.board.preview = ('', '')
            self.board.reset()
            if self.can_show:
                self._grab()
            # KWin only shows a panel that is there when the field activates
            self._attach(self.blank, 1, 1)
        elif opcode == 1:                               # deactivate
            self._leave()

    def _leave(self):
        self.hide()
        self.held.clear()
        self.menu_timer.stop()
        self.menu = None
        if self.context:
            self.conn.send(self.context, 0)
            self.conn.handlers.pop(self.context, None)
            if self.grab:
                # its keymap may still be on the way, with a file to close
                self.conn.handlers[self.grab] = self._on_old_grab
            self.context = self.grab = None

    def _on_old_grab(self, opcode, r):
        if opcode == 0:
            self._on_keyboard(opcode, r)

    def _grab(self):
        self.grab = self.conn.new_id(self._on_keyboard)
        self.conn.send(self.context, 9, u(self.grab))

    def _menu_held(self):
        self.menu = None            # used here: the application does not get it
        self.open()

    def open(self):
        """Asked for by the user."""
        if not self.context or not self.can_show:
            return
        # it may have been changed in the launcher since the session started
        self.board.set_language(i18n.configured() or i18n.system_language())
        self.show()
        self.reveal()

    def reveal(self):
        """KWin does not show by itself a panel drawn after the field was focused."""
        try:
            subprocess.run(['dbus-send', '--session', '--type=method_call', '--dest=org.kde.KWin',
                            '/VirtualKeyboard', 'org.kde.kwin.VirtualKeyboard.forceActivate'], timeout=2)
        except (OSError, subprocess.SubprocessError) as e:
            print(f'[keyboard] panel: {e}', file=sys.stderr)

    def _on_context(self, opcode, r):
        if opcode == 0:                                 # surrounding text
            raw = r.s().encode()
            cursor = r.u()
            self.board.preview = (raw[:cursor].decode('utf-8', 'ignore'), raw[cursor:].decode('utf-8', 'ignore'))
            self.draw()
        elif opcode == 2:                               # content type
            self.board.set_content(r.u(), r.u())
            self.draw()
        elif opcode == 4:                               # commit state
            self.serial = r.u()

    def _type(self, key):
        if key.action == 'text':
            self.conn.send(self.context, 1, u(self.serial) + s(key.value))
        else:
            for state in (1, 0):
                self.conn.send(self.context, 8, u(self.serial) + u(0) + u(KEYSYMS[key.action]) + u(state) + u(0))

    # ------------------------------------------------------------------ remote
    def _on_keyboard(self, opcode, r):
        if opcode == 0:                                 # keymap: not needed
            if self.conn.fds:
                os.close(self.conn.fds.pop(0))
        elif opcode == 3:                               # key
            serial, time, code, state = r.u(), r.u(), r.u(), r.u()
            if code in MENU and self._menu_key(serial, time, code, state):
                return
            if state:
                self.held[code] = self._press(code)
                if not self.held[code]:
                    self._forward(serial, time, code, state)
            else:
                if code == self.repeating:
                    self.timer.stop()
                # releases of keys pressed before the grab go to the application
                if not self.held.pop(code, False):
                    self._forward(serial, time, code, state)
        elif opcode == 4:                               # modifiers
            self.conn.send(self.context, 11, u(r.u()) + u(r.u()) + u(r.u()) + u(r.u()) + u(r.u()))

    def _menu_key(self, serial, time, code, state):
        """True if the event needs nothing else."""
        if state:
            self.menu = (serial, time, code)
            self.held[code] = True
            self.menu_timer.start(HOLD_MS)
            return True
        if not self.held.pop(code, False):
            return False            # pressed before the grab
        if self.menu:               # a short press: now it goes on
            self.menu_timer.stop()
            self._forward(*self.menu, 1)
            self._forward(serial, time, code, 0)
            self.menu = None
        return True

    def _forward(self, serial, time, code, state):
        self.conn.send(self.context, 10, u(serial) + u(time) + u(code) + u(state))

    def _press(self, code):
        """True if the key was used by the keyboard."""
        if not self.visible or code in REMOTE:
            return False
        if code in BACK:
            self.hide()
            return True
        if code not in ARROWS and code not in OK and code != BACKSPACE:
            self.hide()
            return False
        self._act(code)
        if code in ARROWS or code == BACKSPACE:
            self.repeating = code
            self.timer.start(400)
        return True

    def _act(self, code):
        if code in ARROWS:
            self.board.move(*ARROWS[code])
        elif code == BACKSPACE:
            self._type(type('K', (), {'action': 'backspace'}))
        else:
            key = self.board.press()
            if key:
                self._type(key)
        self.draw()

    def _repeat(self):
        self.timer.setInterval(90)
        if self.context and self.visible:
            self._act(self.repeating)


def main():
    conn = wire.Connection()        # takes the socket before Qt starts
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'

    from PyQt6.QtCore import QSocketNotifier, QTimer
    from PyQt6.QtGui import QGuiApplication, QImage, QPainter
    from modules.atv import theme
    from modules.keyboard.board import Board

    app = QGuiApplication(sys.argv[:1])
    theme.load_fonts()
    qt = type('Qt', (), {'QTimer': QTimer, 'QImage': QImage, 'QPainter': QPainter})
    method = InputMethod(conn, Board(i18n.LANGUAGE), theme.Scale, qt)

    def read():
        if not conn.dispatch():
            app.quit()

    notifier = QSocketNotifier(conn.fileno(), QSocketNotifier.Type.Read)
    notifier.activated.connect(read)
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    asked = request.listen()

    def on_request():
        os.read(asked, 64)
        method.open()

    requests = QSocketNotifier(asked, QSocketNotifier.Type.Read)
    requests.activated.connect(on_request)
    print(f'[keyboard] ready, screen {method.screen[0]}x{method.screen[1]}', flush=True)
    sys.exit(app.exec())


if __name__ == '__main__':
    main()
