"""Bringing the launcher back on top of an app."""
from PyQt6.QtCore import Qt, QTimer


def bring_back(win, retries=(150, 600)):
    """Full screen, on top and focused. The compositor may ignore the first
    request while the app's window is closing, so ask again shortly after."""
    def front():
        if getattr(win, 'desktop_open', False):     # left for the desktop meanwhile
            return
        if win.isMinimized() or not win.isFullScreen():
            win.setWindowState((win.windowState() & ~Qt.WindowState.WindowMinimized)
                               | Qt.WindowState.WindowFullScreen)
            win.show()
        if not win.isActiveWindow():
            win.raise_()
            win.activateWindow()

    front()
    for ms in retries:
        QTimer.singleShot(ms, front)
