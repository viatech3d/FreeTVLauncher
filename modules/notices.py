"""
Important notifications: kept until dismissed, shown behind the bell of the
home screen. The ordinary ones are only a toast and never come here.

Each one has a key, so a newer one takes the place of the older, and an action
by name, so it still works after a restart.
"""
import json
import os
import time
from pathlib import Path

LIMIT = 30


class Notices:
    def __init__(self, path):
        self.path = Path(path)
        try:
            data = json.loads(self.path.read_text(encoding='utf-8'))
            self.items = [n for n in data['items'] if isinstance(n, dict) and n.get('key') and n.get('title')]
            self.dismissed = dict(data.get('dismissed') or {})
        except (OSError, ValueError, KeyError, TypeError):
            self.items, self.dismissed = [], {}

    def save(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(self.path.name + '.new')
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump({'items': self.items, 'dismissed': self.dismissed}, f, ensure_ascii=False, indent=1)
                f.flush()
                os.fsync(f.fileno())    # before the rename: a power cut could leave it empty
            os.replace(tmp, self.path)
        except OSError as e:
            print(f'[notices] not saved: {e}')

    def find(self, key):
        return next((n for n in self.items if n['key'] == key), None)

    def add(self, key, title, text='', icon='info', action='', arg='', tag=None):
        """True if it is news. `tag` names what it is about, for the ones that are
        raised again and again (updates): once dismissed, or while it is still
        there, the same tag is not news."""
        old = self.find(key)
        if tag is not None:
            if self.dismissed.get(key) == tag:
                return False
            if old and old.get('tag') == tag:
                old.update(title=title, text=text, icon=icon, action=action, arg=arg)
                self.save()
                return False
        if old:
            self.items.remove(old)
        self.items.insert(0, {'key': key, 'title': title, 'text': text, 'icon': icon, 'action': action,
                              'arg': arg, 'tag': tag, 'time': time.time(), 'read': False})
        del self.items[LIMIT:]
        self.save()
        return True

    def remove(self, key):
        """It no longer applies."""
        old = self.find(key)
        if old:
            self.items.remove(old)
            self.save()

    def dismiss(self, key):
        """The user threw it away."""
        old = self.find(key)
        if old:
            if old.get('tag') is not None:
                self.dismissed[key] = old['tag']
            self.remove(key)

    def clear(self):
        for n in list(self.items):
            self.dismiss(n['key'])

    def unread(self):
        return sum(not n.get('read') for n in self.items)

    def mark_read(self):
        if self.unread():
            for n in self.items:
                n['read'] = True
            self.save()
