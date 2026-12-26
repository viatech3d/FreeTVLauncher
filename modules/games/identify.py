"""What a game file is: its platform, its code and its title, read from the disc itself."""
import re
import struct
import zlib
from pathlib import Path

from modules.games import discs

_SEGA = b'SEGA SEGAKATANA'
GC_MAGIC, WII_MAGIC = 0xC2339F3D, 0x5D1C9EA3
_TAG = re.compile(r'\s*[\(\[][^\)\]]*[\)\]]')
_DISC = re.compile(r'\((dis[ck] \d+)\)', re.I)
REGIONS = {'usa': 'US', 'europe': 'EN', 'japan': 'JA', 'australia': 'EN', 'world': 'EN', 'korea': 'KO',
           'germany': 'DE', 'france': 'FR', 'spain': 'ES', 'italy': 'IT'}


def title_of(stem):
    """A file or folder name made readable: no region or version tags, no underscores."""
    name = _TAG.sub('', stem).replace('_', ' ').strip(' -')
    name = re.sub(r'\s+', ' ', name) or stem
    if (name == name.lower() or name == name.upper()) and ' ' in name:
        name = ' '.join(w[:1].upper() + w[1:].lower() for w in name.split())
    disc = _DISC.search(stem)
    return f'{name} ({disc.group(1).title()})' if disc else name


def region_of(stem):
    for tag in re.findall(r'\(([^)]*)\)', stem):
        for part in re.split(r'[,\s]+', tag.lower()):
            if part in REGIONS:
                return REGIONS[part]
    return ''


def sniff(path):
    """{'platform', 'id', 'name'} as far as the file says it; {} when it does not."""
    path = Path(path)
    suffix = path.suffix.lower()
    try:
        if suffix in discs.SHEETS:
            # a Dreamcast disc says what it is in its third track
            parts = (discs.find(path, name) for name in discs.names(path)[:3])
            return next((info for info in (sniff(f) for f in parts if f and f.suffix.lower() not in discs.SHEETS) if info), {})
        if suffix == '.m3u':
            first = next(iter(discs.names(path)), '')
            disc = discs.find(path, first) if first and not first.lower().endswith('.m3u') else None
            return sniff(disc) if disc else {}
        if suffix in _NINTENDO:
            with open(path, 'rb') as f:
                info = _nintendo(_NINTENDO[suffix](f))
            info.pop('name', None)              # these keep the name of the file
            return info
        if suffix == '.pbp':
            with open(path, 'rb') as f:
                return _pbp(f)
        if suffix in discs.IMAGES + ('.gcm',):
            with open(path, 'rb') as f:
                head = f.read(0x60)
                return _nintendo(head) or _dreamcast(head) or _sony(f)
    except (OSError, ValueError, IndexError, struct.error, zlib.error):
        pass
    return {}


def _nintendo(head):
    """What the first bytes of a GameCube or Wii disc say."""
    if len(head) < 0x60:
        return {}
    gc, wii = struct.unpack('>I', head[0x1C:0x20])[0], struct.unpack('>I', head[0x18:0x1C])[0]
    if gc != GC_MAGIC and wii != WII_MAGIC:
        return {}
    # the code names files of ours: a disc made at home may have anything there
    code = head[:6].decode('ascii') if re.fullmatch(rb'[A-Za-z0-9]{6}', head[:6]) else ''
    name = head[0x20:0x60].split(b'\0')[0]
    return {'platform': 'gc' if gc == GC_MAGIC else 'wii', 'id': code,
            'name': (name.decode('cp932', 'ignore') if code[3:4] == 'J' else name.decode('latin-1')).strip()}


def _dreamcast(head):
    return {'platform': 'dc'} if head.startswith(_SEGA) or head.startswith(_SEGA, 16) else {}


def _at(offset):
    def read(f):
        f.seek(offset)
        return f.read(0x60)
    return read


def _wbfs(f):
    return _at(1 << min(f.read(9)[8], 20))(f)       # after one sector of the disk it was made for


def _gcz(f):
    """Packed in blocks: the first one, where the disc begins."""
    f.seek(24)
    size, blocks = struct.unpack('<II', f.read(8))
    if not 0 < size <= 32 << 20 or not 0 < blocks <= 1 << 24:
        return b''
    first = struct.unpack('<Q', f.read(8))[0]
    f.seek(32 + blocks * 12 + (first & ~(1 << 63)))
    block = f.read(size)
    return block[:0x60] if first >> 63 else zlib.decompressobj().decompress(block, 0x60)


# where each kind of file has the start of the disc
_NINTENDO = {'.rvz': _at(0x58), '.wia': _at(0x58), '.ciso': _at(0x8000), '.wbfs': _wbfs, '.gcz': _gcz}


def _pbp(f):
    """A PlayStation game as the PSP has it: the code is written before the disc."""
    f.seek(0x24)
    start = struct.unpack('<I', f.read(4))[0]
    f.seek(start)
    data = f.read(0x8000)
    m = re.search(rb'_([A-Z]{4})_(\d{5})', data)
    return {'platform': 'ps1', 'id': f'{m.group(1).decode()}-{m.group(2).decode()}'} if m else {}


def _layout(f):
    """(sector size, offset of the data in it) of a disc image, or None."""
    for size, off in ((2048, 0), (2352, 16), (2352, 24)):
        f.seek(16 * size + off)
        if f.read(6)[1:6] == b'CD001':
            return size, off
    return None


def _sector(f, layout, lba, count=1):
    size, off = layout
    out = b''
    for i in range(count):
        f.seek((lba + i) * size + off)
        out += f.read(2048)
    return out


def _sony(f):
    layout = _layout(f)
    if not layout:
        return {}
    pvd = _sector(f, layout, 16)
    lba, length = struct.unpack('<I', pvd[158:162])[0], struct.unpack('<I', pvd[166:170])[0]
    root = _sector(f, layout, lba, max(1, min(8, (length + 2047) // 2048)))
    pos = 0
    while pos < len(root):
        n = root[pos]
        if not n:
            pos = (pos // 2048 + 1) * 2048
            continue
        name = root[pos + 33:pos + 33 + root[pos + 32]].decode('ascii', 'replace')
        if name.upper().startswith('SYSTEM.CNF'):
            at, size = struct.unpack('<I', root[pos + 2:pos + 6])[0], struct.unpack('<I', root[pos + 10:pos + 14])[0]
            return _system_cnf(_sector(f, layout, at)[:min(size, 2048)].decode('ascii', 'replace'))
        pos += n
    return {}


def _system_cnf(text):
    # the program may be inside folders: cdrom:\TEKKEN3\SCES_012.37;1
    m = re.search(r'^\s*BOOT(2?)\s*=\s*cdrom0?:(?:[^\\/;\r\n]*[\\/])*([A-Z]{4})[_-](\d{3})\.?(\d{2})', text, re.M | re.I)
    if not m:
        return {}
    return {'platform': 'ps2' if m.group(1) else 'ps1',
            'id': f'{m.group(2).upper()}-{m.group(3)}{m.group(4)}'}
