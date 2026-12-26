"""The notifications panel, opened from the bell of the home screen."""
import time

from modules.i18n import tr
from modules.atv.panel import Page, Item

CLEAR = '@clear'          # the key of the last item


def ago(when, now=None):
    seconds = (now or time.time()) - when
    if seconds < 60:
        return tr('Now')
    if seconds < 3600:
        return tr('{0} min ago').format(int(seconds // 60))
    if seconds < 86400:
        return tr('{0} h ago').format(int(seconds // 3600))
    return tr('{0} d ago').format(int(seconds // 86400))


class NoticesPage(Page):
    shows_notices = True

    def __init__(self, L, *args, **kwargs):
        self.L = L
        super().__init__(*args, **kwargs)

    def refresh(self):
        # the focused one is gone: to the next one, else to the one before
        around = self.items[self.idx + 1:] + self.items[:self.idx][::-1]
        left = {n['key'] for n in self.L.notices.items} | {CLEAR}
        self.home_key = next((it.key for it in around if it.key in left), None)
        super().refresh()


def page(L):
    def build():
        items = [Item('notice', n['title'], n.get('text') or None, icon=n.get('icon') or 'info',
                      when=ago(n.get('time', 0)), on=lambda n=n: L.run_notice(n),
                      dismiss=lambda key=n['key']: L.dismiss_notice(key), key=n['key'])
                 for n in L.notices.items]
        if not items:
            return [Item('note', tr('No notifications'))]
        return items + [Item('action', tr('Clear all'), icon='delete', on=L.clear_notices, key=CLEAR)]
    return NoticesPage(L, tr('Notifications'), build=build)
