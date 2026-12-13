"""
Interface translations.

The texts in the code are English; locales/<code>.json maps each of them to
another language ("_name" is the language's own name). The language is the one
chosen in Settings ("language" in the config file), else the system's, else
English. It is fixed when the process starts: changing it restarts the launcher.
Dropping a new JSON file in locales/ adds a language.
"""
import json
import os
import re
from pathlib import Path

LOCALES_DIR = Path(__file__).resolve().parent.parent / 'locales'
CONFIG_FILE = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config') / 'FreeTVLauncher' / 'launcher_apps.json'


def _read(path):
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def available():
    """{code: native name} of every language that can be chosen."""
    langs = {'en': 'English'}
    for f in sorted(LOCALES_DIR.glob('*.json')):
        langs[f.stem] = _read(f).get('_name', f.stem)
    return langs


def system_language():
    for var in ('LANGUAGE', 'LC_ALL', 'LC_MESSAGES', 'LANG'):
        m = re.match(r'([a-z]{2,3})([_.:]|$)', os.environ.get(var, ''))
        if m:
            return m.group(1)
    return 'en'


def configured():
    """The language chosen by the user, or None to follow the system."""
    code = _read(CONFIG_FILE).get('language')
    return code if code in available() else None


LANGUAGE = configured() or system_language()
if LANGUAGE not in available():
    LANGUAGE = 'en'
_CATALOG = _read(LOCALES_DIR / f'{LANGUAGE}.json')


def tr(text):
    return _CATALOG.get(text) or text
