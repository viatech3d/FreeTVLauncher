"""Key presses for the window in front, from a virtual keyboard (/dev/uinput)."""
import fcntl
import os
import struct
import time

SHIFT, F8 = 42, 66
_EV_KEY, _EVENT = 1, 'llHHi'
_fd = None


def available():
    return os.access('/dev/uinput', os.W_OK)


def _device():
    global _fd
    if _fd is None:
        fd = os.open('/dev/uinput', os.O_WRONLY | os.O_NONBLOCK)
        fcntl.ioctl(fd, 0x40045564, _EV_KEY)            # UI_SET_EVBIT
        for code in range(1, 128):
            fcntl.ioctl(fd, 0x40045565, code)           # UI_SET_KEYBIT
        fcntl.ioctl(fd, 0x405c5503, struct.pack('HHHH80sI', 6, 1, 1, 1, b'FreeTVLauncher keys', 0))
        fcntl.ioctl(fd, 0x5501)                         # UI_DEV_CREATE
        _fd = fd
        time.sleep(0.5)                                 # for the desktop to notice it
    return _fd


def prepare():
    if available():
        _device()


def send(*codes):
    """Press the keys together, long enough for a game to see them."""
    fd = _device()

    def emit(kind, code, value):
        os.write(fd, struct.pack(_EVENT, 0, 0, kind, code, value))
    for value, order in ((1, codes), (0, codes[::-1])):
        for code in order:
            emit(_EV_KEY, code, value)
        emit(0, 0, 0)
        time.sleep(0.15)
