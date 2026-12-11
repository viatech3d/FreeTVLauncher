"""A look at a game file before starting it: an emulator given a broken one stops at a
box of its own, or at the console's start screen."""
import re
from pathlib import Path

from modules.games.identify import GC_MAGIC, WII_MAGIC

# what each kind of file starts with
STARTS = {
    '.z64': (b'\x80\x37\x12\x40', b'\x37\x80\x40\x12', b'\x40\x12\x37\x80'),
    '.chd': (b'MComprHD',), '.rvz': (b'RVZ\x01',), '.wia': (b'WIA\x01',), '.wbfs': (b'WBFS',),
    '.ciso': (b'CISO',), '.cso': (b'CISO',), '.zso': (b'ZISO',), '.gcz': (b'\x01\xc0\x0b\xb1',),
    '.pbp': (b'\x00PBP',), '.zip': (b'PK',), '.7z': (b'7z\xbc\xaf',),
}
STARTS['.n64'] = STARTS['.v64'] = STARTS['.z64']
# where a CD or DVD image says what it is: plain sectors, then the two kinds of raw ones
DISC_MARKS = (0x8001, 0x9311, 0x9319)
DISC_NAMES = (b'CD001', b'BEA01', b'NSR02', b'NSR03')


def problem(path, emu_id):
    """None when the file looks right, else (text, argument) of what is wrong."""
    path = Path(path)
    try:
        if path.stat().st_size == 0:
            return ('Damaged or unsupported file', None)
        suffix = path.suffix.lower()
        if suffix in ('.cue', '.gdi', '.m3u'):
            return _parts(path, suffix, emu_id)
        with open(path, 'rb') as f:
            head = f.read(32)
            if suffix in STARTS:
                return None if head.startswith(STARTS[suffix]) else ('Damaged or unsupported file', None)
            if emu_id == 'dolphin' and suffix in ('.iso', '.gcm'):
                right = head[0x1c:0x20] == GC_MAGIC.to_bytes(4, 'big') or head[0x18:0x1c] == WII_MAGIC.to_bytes(4, 'big')
                return None if right else ('Damaged or unsupported file', None)
            if emu_id in ('pcsx2', 'duckstation') and suffix == '.iso':
                for at in DISC_MARKS:
                    f.seek(at)
                    if f.read(5) in DISC_NAMES:
                        return None
                return ('Damaged or unsupported file', None)
    except OSError:
        return ('Damaged or unsupported file', None)
    return None


def _parts(path, suffix, emu_id):
    """A list of files: every one of them must be there."""
    lines = path.read_text(encoding='utf-8', errors='replace').lstrip('﻿').splitlines()
    if suffix == '.cue':
        found = (re.match(r'\s*FILE\s+(?:"([^"]+)"|(\S+))', line, re.I) for line in lines)
        names = [m.group(1) or m.group(2) for m in found if m]
    elif suffix == '.gdi':
        found = (re.match(r'\s*\d+\s+\d+\s+\d+\s+\d+\s+(?:"([^"]+)"|(\S+))', line) for line in lines[1:])
        names = [m.group(1) or m.group(2) for m in found if m]
    else:
        names = [line.strip() for line in lines if line.strip() and not line.startswith('#')]
    if not names:
        return ('Damaged or unsupported file', None)
    for name in names:
        part = path.parent / name.replace('\\', '/')
        if not part.is_file():
            near = part.parent.is_dir() and any(f.name.lower() == part.name.lower() for f in part.parent.iterdir())
            if not near:
                return ('Missing file: {0}', part.name)
        elif suffix == '.m3u':
            wrong = problem(part, emu_id)
            if wrong:
                return wrong
    return None
