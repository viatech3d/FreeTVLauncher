"""
Asks the running Wayland keyboard to open (SIGUSR1).
"""
import os
import signal
from pathlib import Path


def pid_file():
    return Path(os.environ.get('XDG_RUNTIME_DIR') or f'/run/user/{os.getuid()}') / 'freetvlauncher-keyboard.pid'


def listen():
    """In the keyboard: returns a file descriptor readable on every request."""
    read, write = os.pipe()
    os.set_blocking(write, False)
    signal.set_wakeup_fd(write)
    signal.signal(signal.SIGUSR1, lambda *_: None)
    pid_file().write_text(str(os.getpid()))
    return read


def send():
    try:
        pid = int(pid_file().read_text())
        # the file may be old and the number reused
        if b'modules.keyboard' in Path(f'/proc/{pid}/cmdline').read_bytes():
            os.kill(pid, signal.SIGUSR1)
            return True
    except (OSError, ValueError):
        pass
    return False
