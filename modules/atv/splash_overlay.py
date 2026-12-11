"""
Launch splash above the app while it opens, so its window never shows half way.

Like the volume indicator, it is its own process on X11 (XWayland under
Wayland): a window the window manager does not manage stays above full screen
apps, never takes the focus and lets the input through.

  SplashOverlay  - used by the launcher: starts the process and sends orders
  main()         - the process: reads one JSON line per order from stdin,
                   the app to show or null to fade out
"""
import json
import os
import sys

from PyQt6.QtCore import QObject, QProcess, QProcessEnvironment, QSocketNotifier, Qt, QTimer
from PyQt6.QtWidgets import QApplication, QWidget

MAX_MS = 45000          # never left on screen
FADE_MS = 600


class SplashOverlay(QObject):
    def __init__(self, parent, app_dir, tiles_dir):
        super().__init__(parent)
        self.proc = None
        if not os.environ.get('DISPLAY'):
            return
        env = QProcessEnvironment.systemEnvironment()
        env.insert('QT_QPA_PLATFORM', 'xcb')
        self.proc = QProcess(self)
        self.proc.setProcessEnvironment(env)
        self.proc.setWorkingDirectory(str(app_dir))
        self.proc.setProcessChannelMode(QProcess.ProcessChannelMode.ForwardedChannels)
        self.proc.start(sys.executable, ['-m', 'modules.atv.splash_overlay', str(tiles_dir)])
        if not self.proc.waitForStarted(2000):
            self.proc = None

    def _send(self, order):
        if self.proc is not None and self.proc.state() == QProcess.ProcessState.Running:
            self.proc.write((json.dumps(order) + '\n').encode())

    def show_app(self, app):
        self._send({k: v for k, v in app.items() if isinstance(v, (str, int, float, bool))})

    def fade_out(self):
        self._send(None)

    def stop(self):
        if self.proc is not None and self.proc.state() == QProcess.ProcessState.Running:
            self.proc.closeWriteChannel()
            if not self.proc.waitForFinished(1000):
                self.proc.kill()


def main():
    from pathlib import Path
    from modules.atv import theme
    from modules.atv.art import ArtCache
    from modules.atv.overlays import LaunchSplash

    app = QApplication(sys.argv)
    theme.load_fonts()
    screen = app.primaryScreen().geometry()
    flags = (Qt.WindowType.X11BypassWindowManagerHint | Qt.WindowType.FramelessWindowHint
             | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus
             | Qt.WindowType.WindowTransparentForInput)
    host = QWidget(None, flags)
    host.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    host.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    host.setGeometry(screen)
    splash = LaunchSplash(host, theme.Scale(screen.width(), screen.height()), ArtCache(Path(sys.argv[1])))

    gone = QTimer()
    gone.setSingleShot(True)
    gone.timeout.connect(lambda: (splash.stop(), host.hide()))
    limit = QTimer()
    limit.setSingleShot(True)

    def fade():
        if host.isVisible() and not gone.isActive():
            splash.a.set('o', 0.0, speed=8.0)
            gone.start(FADE_MS)
    limit.timeout.connect(fade)

    pending = bytearray()

    def read():
        data = os.read(0, 65536)
        if not data:            # the launcher is gone
            app.quit()
            return
        pending.extend(data)
        *lines, rest = bytes(pending).split(b'\n')
        pending[:] = rest
        for line in lines:
            order = json.loads(line)
            if order is None:
                fade()
                continue
            gone.stop()
            host.show()
            host.raise_()
            splash.start(order)
            limit.start(MAX_MS)

    notifier = QSocketNotifier(0, QSocketNotifier.Type.Read)
    notifier.activated.connect(read)
    sys.exit(app.exec())


if __name__ == '__main__':
    main()
