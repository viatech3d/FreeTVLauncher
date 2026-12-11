"""
The console photos are kept scrambled, so they do not open as pictures outside
the app. It is no secret: the key is right here.

To add one:  python -m modules.games.sealed photo.webp assets/games/<uuid>.dat
"""
import hashlib
import sys
from pathlib import Path

MARK = b'FTVL1'
KEY = b'retroteca console photos'


def _mix(data, name):
    stream = hashlib.shake_256(KEY + name.encode()).digest(len(data))
    return (int.from_bytes(data, 'big') ^ int.from_bytes(stream, 'big')).to_bytes(len(data), 'big')


def seal(data, name):
    """`name` is the file it will be saved as, without extension."""
    return MARK + _mix(data, name)


def read(file):
    """What was sealed in `file`; b'' if it cannot be read."""
    file = Path(file)
    try:
        data = file.read_bytes()
    except OSError:
        return b''
    return _mix(data[len(MARK):], file.stem) if data.startswith(MARK) else b''


if __name__ == '__main__':
    source, target = map(Path, sys.argv[1:3])
    target.write_bytes(seal(source.read_bytes(), target.stem))
