"""The notifications panel, opened from the bell of the home screen."""
import time

from modules.i18n import tr
from modules.atv.panel import Page, Item


def ago(when, now=None):
    seconds = (now or time.time()) - when
    if seconds < 60:
        return tr('Now')
    if seconds < 3600:
        return tr('{0} min ago').format(int(seconds // 60))
    if seconds < 86400:
        return tr('{0} h ago').format(int(seconds // 3600))
    return tr('{0} d ago').format(int(seconds // 86400))


def page(L):
    def build():
        items = [Item('notice', n['title'], n.get('text') or None, icon=n.get('icon') or 'info',
                      when=ago(n.get('time', 0)), on=lambda n=n: L.run_notice(n),
                      dismiss=lambda key=n['key']: L.dismiss_notice(key))
                 for n in L.notices.items]
        if not items:
            return [Item('note', tr('No notifications'))]
        return items + [Item('action', tr('Clear all'), icon='delete', on=L.clear_notices)]
    result = Page(tr('Notifications'), build=build)
    result.shows_notices = True
    return result
