"""
Volume indicator above other apps.

Runs as its own process on X11 (XWayland under Wayland): a window the window
manager does not manage stays above full screen apps on any desktop, never
takes the focus and lets the input through.

  VolumeOverlay  - used by the launcher: starts the process and sends levels
  main()         - the process: reads "<percent> <muted 0|1>" lines from stdin
"""
import os
import sys

from PyQt6.QtCore import QObject, QProcess, QProcessEnvironment, QSocketNotifier, Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import QApplication, QWidget


class VolumeOverlay(QObject):
    stopped = pyqtSignal()

    def __init__(self, parent, app_dir):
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
        self.proc.finished.connect(lambda *_: self.stopped.emit())
        self.proc.start(sys.executable, ['-m', 'modules.atv.osd_overlay'])
        if not self.proc.waitForStarted(2000):
            self.proc = None

    @property
    def available(self):
        return self.proc is not None and self.proc.state() == QProcess.ProcessState.Running

    def show_level(self, level, muted):
        if self.available:
            self.proc.write(f'{level} {int(muted)}\n'.encode())

    def stop(self):
        if self.available:
            self.proc.blockSignals(True)
            self.proc.closeWriteChannel()
            if not self.proc.waitForFinished(1000):
                self.proc.kill()


def main():
    from modules.atv import theme
    from modules.atv.overlays import VolumeOSD

    app = QApplication(sys.argv)
    theme.load_fonts()
    screen = app.primaryScreen().geometry()
    s = theme.Scale(screen.width(), screen.height())

    flags = (Qt.WindowType.X11BypassWindowManagerHint | Qt.WindowType.FramelessWindowHint
             | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus
             | Qt.WindowType.WindowTransparentForInput)
    host = QWidget(None, flags)
    host.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    host.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    width, height = s(180), s(400)
    host.setGeometry(screen.right() + 1 - width, screen.center().y() - height // 2, width, height)
    osd = VolumeOSD(host, s)

    # the host goes away with the indicator
    watch = QTimer()
    watch.timeout.connect(lambda: None if osd.isVisible() else (host.hide(), watch.stop()))

    pending = bytearray()

    def read():
        data = os.read(0, 4096)
        if not data:            # the launcher is gone
            app.quit()
            return
        pending.extend(data)
        *lines, rest = bytes(pending).split(b'\n')
        pending[:] = rest
        if lines:
            level, muted = lines[-1].split()
            host.show()
            host.raise_()
            osd.show_level(int(level), muted == b'1')
            watch.start(500)

    notifier = QSocketNotifier(0, QSocketNotifier.Type.Read)
    notifier.activated.connect(read)
    sys.exit(app.exec())


if __name__ == '__main__':
    main()
