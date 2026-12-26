"""Set keys in an emulator's .ini file, leaving the rest of the file as it is."""
import re
from pathlib import Path

from modules.games import paths


def read(path, section, key, default=None):
    section_now = None
    try:
        lines = Path(path).read_text(encoding='utf-8', errors='replace').splitlines()
    except OSError:
        return default
    for line in lines:
        m = re.match(r'\s*\[(.+?)\]\s*$', line)
        if m:
            section_now = m.group(1)
        elif section_now == section:
            k, sep, v = line.partition('=')
            if sep and k.strip() == key:
                return v.strip()
    return default


def section(path, name):
    """{key: value} of one section."""
    out, section_now = {}, None
    try:
        lines = Path(path).read_text(encoding='utf-8', errors='replace').splitlines()
    except OSError:
        return out
    for line in lines:
        m = re.match(r'\s*\[(.+?)\]\s*$', line)
        if m:
            section_now = m.group(1)
        elif section_now == name:
            k, sep, v = line.partition('=')
            if sep:
                out[k.strip()] = v.strip()
    return out


def update(path, values):
    """values: {(section, key): value}. Creates the file and sections when missing.

    The first change keeps a copy of the original next to it (.ftvl-backup)."""
    path = Path(path)
    try:
        # letters in another encoding go back as they were
        lines = path.read_text(encoding='utf-8', errors='surrogateescape').splitlines()
    except FileNotFoundError:           # one that is there but cannot be read is not replaced
        lines = []
    backup = path.with_name(path.name + '.ftvl-backup')
    if lines and not backup.exists():
        try:
            paths.write_whole(backup, path.read_bytes(), like=path)
        except OSError:
            pass
    pending = {(s, k): _text(v) for (s, k), v in values.items()}
    out, section, last_in, done = [], None, {}, set()
    for line in lines:
        m = re.match(r'\s*\[(.+?)\]\s*$', line)
        if m:
            _flush(out, section, pending, last_in)
            section = m.group(1)
            out.append(line)
            last_in[section] = len(out)
            continue
        k, sep, _ = line.partition('=')
        if sep and (section, k.strip()) in done:
            continue                    # a second value of a key we set (a second hotkey)
        if sep and (section, k.strip()) in pending:
            done.add((section, k.strip()))
            out.append(f'{k.rstrip()} = {pending.pop((section, k.strip()))}')
        else:
            out.append(line)
        if line.strip():
            last_in[section] = len(out)
    _flush(out, section, pending, last_in)
    for sec in dict.fromkeys(s for s, _ in pending):         # sections not in the file
        out += ['', f'[{sec}]'] + [f'{k} = {v}' for (s, k), v in pending.items() if s == sec]
    path.parent.mkdir(parents=True, exist_ok=True)
    paths.write_whole(path, ('\n'.join(out) + '\n').encode('utf-8', 'surrogateescape'))


def _flush(out, section, pending, last_in):
    """Keys of the section that was just read and were not in it go at its end."""
    mine = [(k, v) for (s, k), v in pending.items() if s == section]
    if not mine or section is None:
        return
    at = last_in.get(section, len(out))
    out[at:at] = [f'{k} = {v}' for k, v in mine]
    for k, _ in mine:
        del pending[(section, k)]


def _text(v):
    if isinstance(v, bool):
        return 'true' if v else 'false'
    return str(v)


def write_keeping_backup(path, text):
    """Write a whole file of ours. One that was not ours is copied aside first, once."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    backup = path.with_name(path.name + '.ftvl-backup')
    try:
        old = path.read_text(encoding='utf-8', errors='replace')
    except FileNotFoundError:
        old = None
    if old is not None and old != text and not backup.exists():
        paths.write_whole(backup, path.read_bytes(), like=path)
    if old != text:
        paths.write_whole(path, text.encode('utf-8'))
