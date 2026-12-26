"""
Detects every installed desktop application (system packages, Flatpak,
Snap, user .desktop entries such as Steam games) by parsing the XDG
.desktop files, honouring localisation (Name[es]), NoDisplay/Hidden,
and guessing a launcher category from the freedesktop Categories.
"""
import os
import re
import shlex
import shutil
from pathlib import Path
from modules import i18n
from modules.locale_info import lang_country

FIELD_CODES = re.compile(r'%([fFuUdDnNickvm%])')


def _data_dirs():
    dirs = []
    home_data = os.environ.get('XDG_DATA_HOME') or str(Path.home() / '.local/share')
    dirs.append(home_data)
    for d in (os.environ.get('XDG_DATA_DIRS') or '/usr/local/share:/usr/share').split(':'):
        if d:
            dirs.append(d)
    for extra in ('/var/lib/flatpak/exports/share', str(Path.home() / '.local/share/flatpak/exports/share'),
                  '/var/lib/snapd/desktop', '/usr/share', '/usr/local/share'):
        dirs.append(extra)
    seen, out = set(), []
    for d in dirs:
        rp = os.path.realpath(d)
        if rp not in seen:
            seen.add(rp)
            out.append(d)
    return out


def _lang_keys():
    lang = '_'.join(lang_country()) if lang_country()[0] == i18n.LANGUAGE else i18n.LANGUAGE
    keys = []
    if lang:
        keys.append(lang)                 # es_ES
        keys.append(lang.split('_')[0])   # es
    return keys


# What guess_category can tell apart
CATEGORIES = ('Media', 'Games', 'Internet', 'Sistema', 'Other')


def guess_category(categories, exec_line='', name=''):
    cats = set(c.strip() for c in categories.split(';') if c.strip())
    low = (exec_line + ' ' + name).lower()
    if 'Game' in cats or 'steam://rungameid' in low:
        return 'Games'
    if cats & {'AudioVideo', 'Audio', 'Video', 'Player', 'Music', 'TV'}:
        return 'Media'
    if cats & {'System', 'Settings', 'Utility', 'Monitor', 'TerminalEmulator', 'FileManager'}:
        return 'Sistema'
    if cats & {'Network', 'WebBrowser'}:
        return 'Internet'
    return 'Other'


def parse_desktop(path, lang_keys):
    try:
        with open(path, 'r', encoding='utf-8', errors='replace') as f:
            lines = f.read().splitlines()
    except OSError:
        return None
    in_entry = False
    data = {}
    for line in lines:
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        if line.startswith('['):
            in_entry = (line == '[Desktop Entry]')
            continue
        if not in_entry or '=' not in line:
            continue
        k, v = line.split('=', 1)
        data[k.strip()] = v.strip()
    if data.get('Type', 'Application') != 'Application':
        return None
    if data.get('NoDisplay', '').lower() == 'true' or data.get('Hidden', '').lower() == 'true':
        return None
    if data.get('Terminal', '').lower() == 'true':
        return None
    exec_line = data.get('Exec', '')
    if not exec_line:
        return None
    name = None
    for lk in lang_keys:
        name = data.get(f'Name[{lk}]')
        if name:
            break
    name = name or data.get('Name')
    if not name:
        return None
    try_exec = data.get('TryExec')
    if try_exec and not (os.path.isabs(try_exec) and os.path.exists(try_exec)) and not shutil.which(try_exec):
        return None
    cmd = FIELD_CODES.sub(lambda m: '%' if m.group(1) == '%' else '', exec_line)
    cmd = re.sub(r'@@[uf]?\s*@@', '', cmd)
    cmd = ' '.join(cmd.split())
    try:
        first = shlex.split(cmd)[0]
    except Exception:
        first = cmd.split(' ')[0]
    if not os.path.isabs(first) and not shutil.which(first):
        return None
    desc = None
    for lk in lang_keys:
        desc = data.get(f'Comment[{lk}]') or data.get(f'GenericName[{lk}]')
        if desc:
            break
    desc = desc or data.get('Comment') or data.get('GenericName') or ''
    return {
        'name': name,
        'path': cmd,
        'desktop_file': str(path),
        'desktop_id': Path(path).name,
        'sys_icon': data.get('Icon', ''),
        'category': guess_category(data.get('Categories', ''), cmd, name),
        'comment': desc,
        'source': 'flatpak' if '/flatpak/' in str(path) else ('snap' if '/snapd/' in str(path) else 'system'),
    }


def shown_name(name, command):
    """VacuumTube is shown as YouTube, which is what it opens. A name the user gave stays."""
    return 'YouTube' if name == 'VacuumTube' and 'vacuumtube' in command.lower() else name


def scan_installed():
    """Return a list of installed apps sorted by name (deduplicated by desktop id)."""
    lang_keys = _lang_keys()
    found = {}
    for d in _data_dirs():
        app_dir = Path(d) / 'applications'
        if not app_dir.is_dir():
            continue
        for f in sorted(app_dir.rglob('*.desktop')):
            did = f.name
            if did in found:
                continue           # first match wins (XDG precedence)
            info = parse_desktop(f, lang_keys)
            if info:
                found[did] = info
            else:
                found[did] = None  # a hidden override must also shadow later dirs
    apps = [a for a in found.values() if a]
    # same visible name from several sources -> keep the first one
    seen, out = set(), []
    for a in sorted(apps, key=lambda a: a['name'].lower()):
        k = a['name'].lower()
        if k in seen:
            continue
        seen.add(k)
        out.append(a)
    # after the duplicates: another app called YouTube must not hide it
    for a in out:
        a['name'] = shown_name(a['name'], a['path'])
    return sorted(out, key=lambda a: a['name'].lower())


def find_installed(desktop_id):
    """The installed app of that .desktop file, or None. Unlike the list above, also
    when another app has the same visible name."""
    for d in _data_dirs():
        path = Path(d) / 'applications' / desktop_id
        if path.is_file():
            info = parse_desktop(path, _lang_keys())
            if info:
                info['name'] = shown_name(info['name'], info['path'])
            return info
    return None


def is_same_app(launcher_app, installed):
    """Match an existing launcher entry with a detected installed app."""
    if launcher_app.get('desktop_id') and launcher_app.get('desktop_id') == installed.get('desktop_id'):
        return True
    p1 = ' '.join(str(launcher_app.get('path', '')).split())
    p2 = installed.get('path', '')
    if p1 and p1 == p2:
        return True
    # flatpak entries: compare application id
    m1 = re.search(r'flatpak run\s(?:.*?\s)?([a-zA-Z0-9_.-]+\.[a-zA-Z0-9_-]+\.[a-zA-Z0-9_.-]+)', p1)
    m2 = re.search(r'flatpak run\s(?:.*?\s)?([a-zA-Z0-9_.-]+\.[a-zA-Z0-9_-]+\.[a-zA-Z0-9_.-]+)', p2)
    if m1 and m2 and m1.group(1) == m2.group(1):
        return True
    return False
