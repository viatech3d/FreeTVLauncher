"""What a game file is: its platform, its code and its title, read from the disc itself."""
import re
import struct
from pathlib import Path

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
        if suffix == '.cue':
            first = re.search(r'FILE\s+"?([^"\r\n]+?)"?\s+(?:BINARY|WAVE|MOTOROLA)', path.read_text(errors='replace'))
            return sniff(path.parent / first.group(1)) if first else {}
        if suffix in ('.iso', '.gcm', '.bin', '.img', '.mdf'):
            with open(path, 'rb') as f:
                head = f.read(0x60)
                if len(head) >= 0x60:
                    gc, wii = struct.unpack('>I', head[0x1C:0x20])[0], struct.unpack('>I', head[0x18:0x1C])[0]
                    if gc == GC_MAGIC or wii == WII_MAGIC:
                        return {'platform': 'gc' if gc == GC_MAGIC else 'wii',
                                'id': head[:6].decode('ascii', 'replace'),
                                'name': head[0x20:0x60].split(b'\0')[0].decode('latin-1').strip()}
                return _sony(f)
    except (OSError, ValueError, struct.error):
        pass
    return {}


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
