"""Interface language and system country, for online content."""
import os
import re

from modules import i18n


def lang_country():
    for var in ('LC_ALL', 'LC_MESSAGES', 'LANG'):
        m = re.match(r'([a-z]{2,3})_([A-Z]{2})', os.environ.get(var, ''))
        if m:
            return i18n.LANGUAGE, m.group(2)
    return i18n.LANGUAGE, 'US'
