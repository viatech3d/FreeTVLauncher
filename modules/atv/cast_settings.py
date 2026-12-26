"""Settings > Cast from the phone."""
from modules.atv.panel import Item, Page
from modules.atv.system_settings import PageReading, _bg
from modules.cast import firewall, player, ssdp
from modules.i18n import tr

NAME_MAX = 40


def status(L):
    """(icon, title, detail) of how it is going."""
    if L.cast.error:
        return 'info', tr('Not available'), tr('Another program is using its port')
    if not L.cast.active:
        return 'cast', tr('Off'), tr('Turn on what you want to receive')
    if not ssdp.addresses():
        return 'wifi', tr('No network'), tr('Connect the TV to your home network')
    return 'check_circle', tr('Visible as {0}').format(L.cast_name()), tr('The phone has to be on the same network')


def summary(L):
    return status(L)[1]


def cast_page(L):
    walled = PageReading(firewall.on)
    asking = False

    def switch(key):
        from modules.atv.settings import pin_page

        def go():
            L.set_option(key, not L.config_data.get(key, False))
            L.panel.refresh()
        if L.parental_control.is_enabled:
            L.panel.push(pin_page(L, tr('Required to change what phones can send.'), go))
        else:
            go()

    def rename(value):
        L.set_option('cast_name', ' '.join(value.split())[:NAME_MAX])
        L.panel.refresh()

    def allow():
        nonlocal asking

        def done(ok):
            nonlocal asking
            asking = False
            if ok:
                L.set_option('firewall_cast', True)
            L.toast(tr('Phones are allowed now') if ok else tr('The firewall was not changed'),
                    'security', 4000)
            L.panel.refresh()
        if not asking:
            asking = True
            _bg(firewall.allow, done)

    def build():
        c = L.config_data
        icon, title, detail = status(L)
        items = [
            Item('info', title, detail, icon=icon),
            Item('toggle', 'YouTube', tr('From the YouTube app of the phone'), icon='smart_display',
                 value=lambda: c.get('cast_youtube', False), on=lambda: switch('cast_youtube')),
        ]
        if c.get('cast_youtube') and L.youtube_app() is None:
            items.append(Item('action', tr('Install the YouTube app'), tr('It plays what the phone sends'),
                              icon='download', on=lambda: (L.panel.close(silent=True), L.open_store())))
        if player.available() or c.get('cast_media'):       # on, it can always be turned off
            items.append(Item('toggle', tr('Videos, photos and music'), tr('From apps that send by DLNA'),
                              icon='photo_library', value=lambda: c.get('cast_media', False),
                              on=lambda: switch('cast_media')))
        items.append(Item('action', tr('Name of the TV'), L.cast_name(), icon='label',
                          on=lambda: L.panel.text_input(tr('Name of the TV'), L.cast_name(), rename)))
        if L.cast.active and walled.get(L):
            items.append(Item('action', tr('Allow it in the firewall'),
                              tr('Done. Press OK to repeat it') if c.get('firewall_cast') else tr('Asks for the password'),
                              icon='security', on=allow))
        items.append(Item('note', tr('On the phone, open a video and tap the cast icon. Netflix, Disney+ and the '
                                     'screen of the phone cannot be received.')))
        return items

    walled.page = Page(tr('Cast from the phone'), build=build)
    return walled.page
