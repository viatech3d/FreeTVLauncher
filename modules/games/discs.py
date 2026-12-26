"""Discs kept in several files: the ones that make up each game, and what to give its emulator.

A CD image may be one file per track, and a sheet (.cue, .gdi, .ccd, .mds) that names them.
The sheet is often missing, or names files that were renamed later. Then one is written in
the launcher's own folder: the folder of the games is never touched."""
import hashlib
import os
import re
from pathlib import Path

SHEETS = ('.cue', '.gdi', '.ccd', '.mds')          # when two describe the same files, the first one is used
IMAGES = ('.bin', '.img', '.iso', '.mdf', '.raw')
SONGS = ('.wav', '.mp3', '.flac', '.ogg', '.aiff')
SECTOR = 2352
SYNC = b'\x00' + b'\xff' * 10 + b'\x00'            # how every raw sector of data starts
NO_NAME = ('', 'game', 'disc1', 'disc', 'default')     # files that do not say which game they are
GAP = 150                                        # sectors of silence before a song: two seconds
_TAGGED = re.compile(r'\s*[(\[]\s*track[\s._-]*(\d{1,2})\b[^)\]]*[)\]]', re.I)
_ENDING = re.compile(r'[\s._-]*(?<![a-z])track[\s._-]*(\d{1,2})$', re.I)
_CUE_FILE = re.compile(r'^(\s*FILE\s+)(?:"([^"]+)"|(.+?))((?:\s+(?:BINARY|MOTOROLA|WAVE|MP3|AIFF|FLAC|OGG))?\s*)$', re.I)
_GDI_FILE = re.compile(r'\s*\d+\s+\d+\s+\d+\s+\d+\s+(?:"([^"]+)"|(\S+))')


def base(path):
    """The name of a file without its extension, or both of them: 'Game.bin.ecm'."""
    path = Path(path)
    stem = path.stem
    if path.suffix.lower() == '.ecm' and Path(stem).suffix.lower() in IMAGES:
        stem = Path(stem).stem
    return stem


def track(path):
    """(name of the disc, number of the track) as the name of the file says, or (name, None)."""
    name = base(path)
    if Path(path).suffix.lower() not in IMAGES + SONGS + SHEETS + ('.ecm',):
        return name, None
    m = _TAGGED.search(name) or _ENDING.search(name)
    return ((name[:m.start()] + name[m.end():]).strip(), int(m.group(1))) if m else (name, None)


def read_text(path):
    data = Path(path).read_bytes()
    try:
        return data.decode('utf-8-sig')
    except UnicodeDecodeError:
        return data.decode('latin-1')


def names(sheet):
    """The files a sheet or a list of discs (.m3u) says it has, in order."""
    sheet = Path(sheet)
    suffix = sheet.suffix.lower()
    if suffix in ('.ccd', '.mds'):
        return [sheet.stem + ('.img' if suffix == '.ccd' else '.mdf')]
    # one full of zeros, as a power cut leaves it, names nothing
    lines = [line for line in read_text(sheet).splitlines() if '\0' not in line]
    if suffix == '.m3u':
        return [line.strip() for line in lines if line.strip() and not line.startswith('#')]
    if suffix == '.gdi':
        return [m.group(1) or m.group(2) for m in map(_GDI_FILE.match, lines[1:]) if m]
    return list(dict.fromkeys(m.group(2) or m.group(3) for m in map(_CUE_FILE.match, lines) if m))


def find(sheet, name):
    """The file a sheet names, also when the case is another or it was renamed along with
    the sheet. None when it is not there."""
    sheet = Path(sheet)
    name = name.replace('\\', '/')
    exact = sheet.parent / name
    if exact.is_file():
        return exact
    try:
        near = sorted(f for f in (exact.parent if exact.parent.is_dir() else sheet.parent).iterdir() if f.is_file())
    except OSError:
        return None
    wanted = Path(name).name
    for f in near:
        if f.name.lower() == wanted.lower():
            return f
    if sheet.suffix.lower() != '.cue':
        return None                             # the only kind that can be mended
    number = track(wanted)[1]
    kinds = IMAGES if Path(wanted).suffix.lower() in IMAGES else (Path(wanted).suffix.lower(),)
    for f in near:
        disc, n = track(f)
        if f.suffix.lower() in kinds and disc.lower() == sheet.stem.lower() and n == number:
            return f
    return None


def tracks(path):
    """[(number, file)] of the disc a track belongs to, in order, when there is no sheet."""
    path = Path(path)
    disc, number = track(path)
    if number is None:
        return []
    found = {}
    for f in sorted(path.parent.iterdir()):
        if f.suffix.lower() in IMAGES and f.is_file():
            other, n = track(f)
            if n is not None and other.lower() == disc.lower():
                found.setdefault(n, f)
    return sorted(found.items())


def _kind(file):
    """How a cue sheet calls what a track holds, or None when it cannot be told."""
    size = os.path.getsize(file)
    with open(file, 'rb') as f:
        head = f.read(16)
    if head[:12] == SYNC and head[15] in (1, 2):
        return f'MODE{head[15]}/{SECTOR}' if size % SECTOR == 0 else None
    if size and size % SECTOR == 0:
        return 'AUDIO'
    return 'MODE1/2048' if size and size % 2048 == 0 else None


def _starts_silent(file):
    with open(file, 'rb') as f:
        head = f.read(GAP * SECTOR)
    return len(head) == GAP * SECTOR and not any(head)


def _sheet_of(files):
    """(text of a cue sheet, its files) for the tracks of a disc."""
    text, used = '', []
    for number, file in files:
        kind = _kind(file)
        if number != len(used) + 1 or not kind or (number == 1 and kind == 'AUDIO'):
            break                               # what comes after a missing track would be out of place
        used.append(file)
        text += f'FILE "{_link(number, file)}" BINARY\n  TRACK {number:02d} {kind}\n'
        if kind == 'AUDIO' and _starts_silent(file):
            text += '    INDEX 00 00:00:00\n    INDEX 01 00:02:00\n'
        else:
            text += '    INDEX 01 00:00:00\n'
    return text, used


def _link(number, file):
    return f'track{number:02d}{Path(file).suffix.lower()}'


def _mended(cue):
    """The same for a sheet that does not name its files as they are, or None if it is right."""
    plain = True
    try:
        cue.read_bytes().decode('utf-8')
    except UnicodeDecodeError:
        plain = False                           # old letters with accents
    files = {name: find(cue, name) for name in names(cue)}
    if None in files.values() or (plain and all(f == cue.parent / name for name, f in files.items())):
        return None
    links = {name: _link(i, f) for i, (name, f) in enumerate(files.items(), 1)}
    lines = []
    for line in read_text(cue).splitlines():
        m = _CUE_FILE.match(line)
        lines.append(f'{m.group(1)}"{links[m.group(2) or m.group(3)]}"{m.group(4)}' if m else line)
    return '\n'.join(lines) + '\n', list(files.values())


def playable(path, emu, folder):
    """(file to give the emulator, folders it must read). Sheets that are missing or wrong are
    written in `folder`, beside links to the files of the game."""
    path = Path(path)
    suffix = path.suffix.lower()
    made = None
    if '.cue' in emu.extensions:
        if suffix == '.cue':
            made = _mended(path)
        elif suffix in IMAGES:
            files = tracks(path)
            if len(files) < 2:
                # alone, this kind is only opened through a sheet
                files = [(1, path)] if suffix == '.mdf' else []
            made = _sheet_of(files)
    if not made or not made[1]:
        return path, _folders([path] + _parts_of(path))
    text, files = made
    place = Path(folder) / hashlib.sha1(os.fsencode(path)).hexdigest()[:16]
    place.mkdir(parents=True, exist_ok=True)
    for number, file in enumerate(files, 1):
        link, target = place / _link(number, file), os.path.abspath(file)
        if not (link.is_symlink() and os.readlink(link) == target):
            link.unlink(missing_ok=True)
            link.symlink_to(target)
    sheet = place / f'{track(path)[0] or path.parent.name}.cue'         # the emulator may show or use this name
    sheet.write_text(text, encoding='utf-8')
    return sheet, _folders([sheet] + files)


def _parts_of(path):
    if path.suffix.lower() not in SHEETS:
        return []
    return [f for f in (find(path, name) for name in names(path)) if f]


def _folders(files):
    """Where the files are, and where they really are if those are links."""
    return {os.path.dirname(os.path.abspath(f)) for f in files} | {os.path.dirname(os.path.realpath(f)) for f in files}


def extra(files, extensions, is_game):
    """The files in `files` that are not a game of their own, for an emulator that opens `extensions`."""
    real = {f: os.path.realpath(f) for f in files}
    here = {r: f for f, r in real.items()}
    hidden, taken = set(), set()
    for suffix in SHEETS:
        for sheet in sorted(f for f in files if f.suffix.lower() == suffix):
            try:
                wanted = names(sheet)
                parts = [find(sheet, name) for name in wanted]
            except OSError:
                continue
            found = [os.path.realpath(f) for f in parts if f]
            if not found:
                # nothing of it is here, but its disc may be, packed: 'Game.bin.ecm'
                if any(os.path.realpath(sheet.parent / (Path(n).name + '.ecm')) in here for n in wanted):
                    hidden.add(real[sheet])
                continue
            if suffix not in extensions:
                hidden |= set(found[1:])        # the first one holds the game
            elif found[0] in taken:
                hidden.add(real[sheet])         # another sheet of the same disc
            else:
                hidden |= set(found)
            taken |= set(found)
    discs = {}
    for f in files:
        disc, number = track(f)
        if number is not None and f.suffix.lower() in IMAGES + ('.ecm',) and real[f] not in taken:
            discs.setdefault((f.parent, disc.lower()), []).append((number, f.name, f))
    for found in discs.values():
        hidden |= {real[f] for _, _, f in sorted(found)[1:] if not is_game(f)}
    return hidden
