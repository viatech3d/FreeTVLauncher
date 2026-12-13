"""Bringing the launcher back on top of an app."""
from PyQt6.QtCore import Qt, QTimer

from modules import app_window


def bring_back(win, retries=(150, 600)):
    """Full screen, on top and focused. The compositor may ignore the first
    request while the app's window is closing, so ask again shortly after."""
    def front():
        if win.isMinimized() or not win.isFullScreen():
            win.setWindowState((win.windowState() & ~Qt.WindowState.WindowMinimized)
                               | Qt.WindowState.WindowFullScreen)
            win.show()
        if win.isActiveWindow():
            return True
        win.raise_()
        win.activateWindow()
        # Wayland refuses the focus to a window that takes it by itself from the one
        # the user was pressing keys in: KWin gives it when a script of its own asks
        return app_window.raise_launcher()

    def again(last):
        # left for the desktop, or an app was opened meanwhile: it keeps the screen
        if win.desktop_open or not win.inputs_enabled or win.isActiveWindow():
            return
        if not front() and last:
            show_again(win)

    if win.desktop_open:
        return
    front()
    for ms in retries:
        QTimer.singleShot(ms, lambda last=ms == retries[-1]: again(last))


def show_again(win):
    """For the compositors that can be asked in no other way: a window that has just
    opened does get the focus."""
    win.hide()
    win.showFullScreen()
    win.raise_()
    win.activateWindow()
