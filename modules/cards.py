"""
The launcher's own cards for the apps it knows: the emulators and YouTube.
They are kept scrambled in assets/cards, so they do not open as pictures
outside the app. It is no secret: the key is right here.

To add one:  python -m modules.cards card.png <app id> [<app id> ...]
"""
import hashlib
import sys
from pathlib import Path

DIR = Path(__file__).resolve().parents[1] / 'assets' / 'cards'
MARK = b'FTVC1'
KEY = b'freetvlauncher app cards'

# app ids, as they appear in the command or the desktop entry (lower case)
IDS = ('org.dolphinemu.dolphin-emu', 'net.pcsx2.pcsx2', 'org.duckstation.duckstation',
       'org.flycast.flycast', 'com.github.rosalie241.rmg', 'rocks.shy.vacuumtube')


def stem(app_id):
    return hashlib.sha256(app_id.lower().encode()).hexdigest()[:16]


def _mix(data, name):
    stream = hashlib.shake_256(KEY + name.encode()).digest(len(data))
    return (int.from_bytes(data, 'big') ^ int.from_bytes(stream, 'big')).to_bytes(len(data), 'big')


def seal(data, name):
    """`name` is the file it will be saved as, without extension."""
    return MARK + _mix(data, name)


def app_id(app):
    """The id of a known app, from its desktop entry or command; '' if it has none."""
    text = f"{app.get('desktop_id', '')} {app.get('path', '')}".lower()
    return next((i for i in IDS if i in text), '')


def has(app, folder=DIR):
    """Whether a card was made for `app`."""
    ident = '' if app.get('builtin') else app_id(app)
    return bool(ident) and (Path(folder) / f'{stem(ident)}.dat').is_file()


def card(app, folder=DIR):
    """The image bytes of the card made for `app`; b'' if there is none."""
    if app.get('builtin'):
        return b''
    ident = app_id(app)
    if not ident:
        return b''
    file = Path(folder) / f'{stem(ident)}.dat'
    try:
        data = file.read_bytes()
    except OSError:
        return b''
    return _mix(data[len(MARK):], file.stem) if data.startswith(MARK) else b''


if __name__ == '__main__':
    source, ids = Path(sys.argv[1]), sys.argv[2:]
    DIR.mkdir(parents=True, exist_ok=True)
    for ident in ids:
        target = DIR / f'{stem(ident)}.dat'
        target.write_bytes(seal(source.read_bytes(), target.stem))
        print(target)
