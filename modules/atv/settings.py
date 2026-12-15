"""
Settings tree for the Android TV side panel. Every page is built from the
launcher state, so the panel always reflects the live configuration.
"""
import json
import os
import shutil
import socket
import subprocess
from datetime import datetime
from pathlib import Path

import time

from PyQt6.QtCore import QTimer, Qt
from PyQt6.QtWidgets import QApplication

from modules import i18n
from modules import updater
from modules.i18n import tr
from modules.auto_sleep import CHOICES, DEFAULT
from modules.atv.panel import Page, Item, PinInput, KeyCapture
from modules.keys import HomeChoice
from modules import kiosk
from modules.atv.services import Volume
from modules.keyboard import setup as keyboard
from modules.atv import system_settings as sysset
from modules.atv.home import spanish_date
from modules.atv import cast_settings, installed_apps
from modules.atv.games_settings import LAYOUT_NAMES, layout_page
from modules.atv.art import IMAGE_EXT, ART_DIR

ART_DIRS = [ART_DIR]

KEY_ACTION_LABELS = {
    'navigate_left': tr('Left'), 'navigate_right': tr('Right'), 'navigate_up': tr('Up'), 'navigate_down': tr('Down'),
    'launch': tr('OK / Open'), 'back': tr('Back'), 'edit': tr('App options'), 'delete': tr('Remove app'),
    'quick_search': tr('Search'), 'reorder_mode': tr('Move app'), 'settings': tr('Quick settings'),
    'change_category': tr('Switch tab'),
}

SECURITY_QUESTIONS = [
    tr('What was the name of your first pet?'),
    tr('What city were you born in?'),
    tr("What is your mother's maiden name?"),
    tr('What was the name of your primary school?'),
    tr("What was your childhood best friend's name?"),
    tr('What is your favourite childhood movie?'),
]

_pc_state = {'fails': 0, 'until': 0.0}



def _run(cmd, timeout=4):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout
    except Exception:
        return ''


def _legacy(L, fn):
    """Close the panel and run a legacy (dialog based) function afterwards."""
    L.panel.close(silent=True)

    def go():
        try:
            fn()
        finally:
            L._refocus_home()
    QTimer.singleShot(250, go)


# ====================================================================== quick
def quick_settings(L):

    bm = L.background_manager

    def timer_sub():
        left = L.sleep_timer_left()
        return tr('{0} min left').format(left) if left else tr('Off')

    def cycle_timer():
        steps = [0, 15, 30, 60, 90, 120]
        left = L.sleep_timer_left() or 0
        nxt = next((m for m in steps if m > left + 1), 0)
        L.set_sleep_timer(nxt)

    items = [
        Item('tile', tr('Settings'), tr('All settings'), icon='settings', on=lambda: L.panel.push(root(L))),
        Item('tile', tr('Network'), network_summary, icon='wifi', on=lambda: L.panel.push(network_page(L))),
        Item('tile', 'Bluetooth', sysset.Bluetooth.summary, icon='bluetooth',
             value=lambda: sysset.Bluetooth.state['powered'], on=lambda: L.panel.push(sysset.bluetooth_page(L))),
        Item('tile', tr('Volume'), lambda: f"{Volume.get()[0]} %", icon='volume', on=lambda: L.panel.push(volume_page(L))),
        Item('tile', tr('Background'), lambda: bm.summary(), icon='wallpaper',
             on=lambda: L.panel.push(wallpaper_page(L))),
        Item('tile', tr('Saver'), tr('Start now'), icon='night',
             on=lambda: (L.panel.close(silent=True), L.start_ambient_now())),
        Item('tile', 'YouTube', lambda: tr('Your account') if L.yt.source == 'account' else (tr('Channels') if L.yt.source else tr('No data')),
             icon='smart_display', on=lambda: L.panel.push(youtube_page(L))),
        Item('tile', tr('Timer'), timer_sub, icon='timer', value=lambda: bool(L.sleep_deadline), on=cycle_timer),
        Item('tile', tr('Power'), tr('Shut down, restart…'), icon='power', on=lambda: L.panel.push(power_page(L))),
    ]
    return Page(tr('Quick settings'), items=items,
                desc=lambda: f"{datetime.now().strftime('%H:%M')}  ·  {spanish_date().capitalize()}")


# ====================================================================== root
def root(L):
    """Android TV order: network, accounts, apps, looks, display and sound, accessories, system."""
    return Page(tr('Settings'), build=lambda: [
        Item('page', tr('Network & Internet'), network_summary(), icon='wifi', page=lambda: network_page(L)),
        Item('page', 'YouTube', tr('Recommendations and subscriptions on Home'), icon='smart_display',
             page=lambda: youtube_page(L)),
        Item('page', tr('Cast from the phone'), lambda: cast_settings.summary(L), icon='cast',
             page=lambda: cast_settings.cast_page(L)),
        Item('page', tr('Apps'), tr('{0} on the home screen').format(len(L.apps)), icon='apps', page=lambda: apps_page(L)),
        Item('page', tr('Home screen'), tr('Rows, clock, sounds'), icon='home', page=lambda: home_prefs_page(L)),
        Item('page', tr('Wallpaper'), L.background_manager.summary(), icon='wallpaper',
             page=lambda: wallpaper_page(L)),
        Item('page', tr('Screensaver'), ambient_summary(L), icon='night', page=lambda: ambient_page(L)),
        Item('page', tr('Display and sound'), tr('Volume {0}% · {1}').format(Volume.get()[0], sysset.output_summary()),
             icon='display', page=lambda: display_sound_page(L)),
        Item('page', tr('Remotes and accessories'), sysset.Bluetooth.summary, icon='remote', page=lambda: input_page(L)),
        Item('page', tr('System'), lambda: f'FreeTVLauncher {L.version} · {sysset.Updates.summary()}', icon='info',
             page=lambda: system_page(L)),
        Item('action', tr('Enter desktop mode'), icon='desktop', on=L.request_desktop),
    ])


def display_sound_page(L):
    return Page(tr('Display and sound'), build=lambda: [
        Item('page', tr('Display'), sysset.display_summary(), icon='display', page=lambda: sysset.display_page(L)),
        Item('page', tr('Sound'), tr('Volume {0}% · {1}').format(Volume.get()[0], sysset.output_summary()), icon='volume',
             page=lambda: volume_page(L)),
    ])


def parental_summary(L):
    pc = L.parental_control
    if not pc.is_configured:
        return tr('Not set up')
    return tr('Startup lock on') if pc.is_enabled else tr('Off')


# ====================================================================== apps
def apps_page(L):
    return Page(tr('Apps'), build=lambda: [
        Item('page', tr('Edit'), tr('Name, command, category and cover'), icon='edit',
             page=lambda: edit_apps_page(L)),
        Item('page', tr('Categories'), ', '.join(L.category_label(c) for c in L.category_order()[:4]) + '…',
             icon='category', page=lambda: categories_page(L)),
        Item('header', tr('Covers')),
        Item('action', tr('Download missing covers'), tr('From SteamGridDB'), icon='download',
             on=lambda: L.download_missing_covers()),
        Item('toggle', tr('Download covers automatically'), tr('On startup and when adding apps'), icon='cloud_download',
             value=lambda: L.config_data.get('auto_download', True),
             on=lambda: L.set_option('auto_download', not L.config_data.get('auto_download', True))),
    ])


def choose_apps_page(L, category=None):
    """Checklist of the launcher apps and the installed ones.

    Without a category it edits the favorites; with one, that category's row.
    A built-in category only offers its own kind of apps; one made by the user
    offers all of them.
    """
    try:
        detected = installed_apps.scan_installed()
    except Exception as e:
        print(f"[apps] scan error: {e}")
        detected = []

    def offered(app):
        return category not in installed_apps.CATEGORIES or app.get('category', 'Other') == category

    def member(app):
        if app not in L.apps:
            return False
        return L.in_category(app, category) if category else L.is_favorite(app)

    def toggle(app):
        on = not member(app)
        changes = {'favorite': on} if category is None else {'categorized': on}
        if category and on:
            changes['category'] = category
        L.update_app(app, **changes)

    current = [a for a in L.apps if offered(a)]
    others = [d for d in detected if offered(d) and not any(installed_apps.is_same_app(a, d) for a in L.apps)]
    items = [Item('action', tr('Add manually'), tr('Any command or script'), icon='add',
                  on=lambda: add_manual(L, category)),
             Item('header', tr('On your home screen · {0}').format(len(current)))]
    for app in current:
        items.append(Item('check', app.get('name', ''), L.category_label(app.get('category', 'Other')),
                          value=(lambda app=app: member(app)), on=(lambda app=app: toggle(app))))
    items.append(Item('header', tr('Installed on this computer · {0}').format(len(others))))

    def make_installed(d):
        def entry():
            return next((a for a in L.apps if installed_apps.is_same_app(a, d)), None)

        def pick():
            e = entry()
            if e is not None:
                toggle(e)
                return
            only = {'categorized': False} if category is None else {'favorite': False, 'category': category}
            L.add_app(dict(d, **only), download_cover=L.config_data.get('auto_download', True))
            L.toast(tr('{0} added to Home').format(d['name']), 'check_circle')
        return (lambda: entry() is not None and member(entry())), pick

    src_label = {'flatpak': 'Flatpak', 'snap': 'Snap', 'system': ''}
    for d in others:
        v, t = make_installed(d)
        sub = ' · '.join(x for x in (L.category_label(d['category']), src_label.get(d['source'], ''), d.get('comment', '')) if x)
        items.append(Item('check', d['name'], sub, value=v, on=t))
    if not others:
        items.append(Item('info', tr('No more apps found'), None, icon='info'))
    return Page(L.category_label(category) if category else tr('Favorite apps'), items=items,
                desc=tr('OK adds or removes an app.'))


def add_manual(L, category=None):
    def got_name(name):
        name = name.strip()
        if not name:
            L.toast(tr('The name cannot be empty'), 'info')
            return

        def got_cmd(cmd):
            cmd = cmd.strip()
            if not cmd:
                L.toast(tr('The command cannot be empty'), 'info')
                return
            only = {'favorite': False} if category else {'categorized': False}
            L.add_app({'name': name, 'path': cmd, 'category': category or 'Other', **only},
                      download_cover=L.config_data.get('auto_download', True))
            L.toast(tr('{0} added to Home').format(name), 'check_circle')
        QTimer.singleShot(0, lambda: L.panel.text_input(tr('Command'), '', got_cmd,
                                                        desc=tr('Command or path to open “{0}”. Example: flatpak run org.example.App').format(name)))
    L.panel.text_input(tr('App name'), '', got_name)


def edit_apps_page(L):
    return Page(tr('Edit'), build=lambda: [
        Item('page', a.get('name', ''), f"{i + 1}. {L.category_label(a.get('category', 'Other'))}", icon='edit',
             page=(lambda a=a: app_info_page(L, a))) for i, a in enumerate(L.apps)
    ], desc=tr('To reorder: hold OK on Home.'))


def app_info_page(L, app):
    def build():
        art = L.art.art_path(app)
        return [
            Item('action', tr('Open'), None, icon='open',
                 on=lambda: (L.panel.close(silent=True), L.launch_entry(app))),
            Item('action', tr('Name'), app.get('name', ''), icon='label',
                 on=lambda: L.panel.text_input(tr('Name'), app.get('name', ''),
                                               lambda v: v.strip() and L.update_app(app, name=v.strip()))),
            Item('action', tr('Command'), app.get('path', ''), icon='tune',
                 on=lambda: L.panel.text_input(tr('Command'), app.get('path', ''),
                                               lambda v: v.strip() and L.update_app(app, path=v.strip()))),
            Item('page', tr('Category'), L.category_label(app.get('category', 'Other')), icon='category',
                 page=lambda: app_category_page(L, app)),
            Item('page', tr('Cover'), Path(art).name if art else tr('Generated automatically'), icon='image',
                 page=lambda: cover_page(L, app)),
            Item('header', ''),
            Item('action', tr('Remove from Home'), tr('Does not uninstall the app'), icon='delete', danger=True,
                 on=lambda: L.panel.confirm(tr('Remove {0}?').format(app.get('name')),
                                            tr('It will no longer appear on the home screen.'), tr('Remove'),
                                            lambda: (L.remove_app(app), L.panel.pop()), danger=True, icon='delete')),
        ]
    return Page(app.get('name', tr('App')), build=build)


def app_category_page(L, app):
    def setcat(c):
        L.update_app(app, category=c, categorized=True)

    def new_cat():
        def done(v):
            v = v.strip()
            if v:
                order = L.category_order()
                if v not in order:
                    L.set_category_order(order + [v])
                setcat(v)
        L.panel.text_input(tr('New category'), '', done)

    return Page(tr('Category'), build=lambda: [
        Item('radio', L.category_label(c), value=(lambda c=c: app.get('category', 'Other') == c),
             on=(lambda c=c: setcat(c))) for c in L.category_order()
    ] + [Item('action', tr('New category…'), icon='add', on=new_cat)])


def cover_page(L, app):
    def images():
        out = []
        for d in ART_DIRS + [L.tiles_dir]:
            if Path(d).is_dir():
                out += sorted(p for p in Path(d).iterdir() if p.suffix.lower() in IMAGE_EXT)
        return out

    def set_icon(path):
        L.update_app(app, icon=str(path))

    def download():
        L.download_missing_covers(names=[app['name']])

    def rename_search():
        L.panel.text_input(tr('Search cover as…'), app.get('name', ''),
                           lambda v: v.strip() and L.download_missing_covers(names=[v.strip()]) or None,
                           desc=tr('Name to search on SteamGridDB.'))

    def build():
        cur = L.art.art_path(app)
        items = [Item('action', tr('Download from SteamGridDB'), tr('Find a 16:9 cover for this app'), icon='download',
                      on=download),
                 Item('action', tr('Search with another name…'), None, icon='search', on=rename_search),
                 Item('action', tr('Create a cover from its icon'), tr('Icon and name'),
                      icon='palette', on=lambda: L.make_banner(app)),
                 Item('radio', tr('Automatic'), tr('From the app icon'),
                      value=lambda: not cur and not app.get('icon'),
                      on=lambda: L.update_app(app, icon='')),
                 Item('header', tr('Available images'))]
        for img in images():
            items.append(Item('radio', img.stem, str(img.parent).replace(str(Path.home()), '~'),
                              value=(lambda img=img: cur == str(img)), on=(lambda img=img: set_icon(img))))
        return items
    return Page(tr('Cover'), build=build,
                desc=tr('Folder: ~/FreeTVLauncher-Art'))


def categories_page(L):
    def new_cat():
        def done(v):
            v = v.strip()
            order = L.category_order()
            if v and v not in order:
                L.set_category_order(order + [v])
        L.panel.text_input(tr('New category'), '', done)

    def row_item(c):
        n = sum(1 for a in L.apps if L.in_category(a, c))
        text = tr('{0} app(s)').format(n)
        return Item('page', L.category_label(c), text, icon='label', page=lambda: category_edit_page(L, c))

    def build():
        items = []
        items += [row_item(c) for c in L.category_order()]
        items.append(Item('action', tr('New category…'), icon='add', on=new_cat))
        return items
    return Page(tr('Categories'), build=build)


def category_edit_page(L, cat):
    state = {'name': cat}

    def order():
        return L.category_order()

    def rename(v):
        v = v.strip()
        old = state['name']
        if not v or v == old:
            return
        o = list(dict.fromkeys(v if c == old else c for c in order()))
        for a in L.apps:
            if a.get('category') == old:
                a['category'] = v
        visible = L.category_visible(old)
        rows = list(dict.fromkeys(v if k == old else k for k in L.home_order()))
        L.set_category_visible(old, True)
        state['name'] = v
        L.set_category_order(o)
        L.set_category_visible(v, visible)
        L.set_option('home_rows', rows)
        if L.panel.stack:
            L.panel.stack[-1].title = L.category_label(v)

    def delete():
        o = [c for c in order() if c != state['name']]
        for a in L.apps:
            if a.get('category') == state['name']:
                a['category'] = 'Other'
        if 'Other' not in o:
            o.append('Other')
        L.set_category_order(o)
        L.set_category_visible(state['name'], True)
        L.panel.pop()

    def build():
        return [
            Item('action', tr('Rename'), None, icon='edit',
                 on=lambda: L.panel.text_input(tr('Category name'), state['name'], rename)),
            Item('action', tr('Delete category'), tr('Its apps move to “Other”'), icon='delete', danger=True,
                 on=lambda: L.panel.confirm(tr('Delete the category?'), tr('Apps are not deleted.'), tr('Delete'),
                                            delete, danger=True, icon='delete')),
        ]
    return Page(L.category_label(cat), build=build)


# ====================================================================== home prefs
def category_rows_page(L):
    """Which categories get a row on Home."""
    def check(c):
        n = sum(1 for a in L.apps if L.in_category(a, c))
        return Item('check', L.category_label(c), tr('{0} app(s)').format(n),
                    value=lambda: L.category_visible(c),
                    on=lambda: L.set_category_visible(c, not L.category_visible(c)))

    def build():
        on = L.config_data.get('category_rows', False)
        items = [Item('toggle', tr('Category rows'), None, icon='category',
                      value=lambda: L.config_data.get('category_rows', False),
                      on=lambda: L.set_option('category_rows', not L.config_data.get('category_rows', False)))]
        if on:
            items.append(Item('header', tr('Categories')))
            items += [check(c) for c in L.category_order()]
        return items
    return Page(tr('Category rows'), build=build)


def home_prefs_page(L):
    def opt(key, default):
        return lambda: L.config_data.get(key, default)

    def flip(key, default):
        return lambda: L.set_option(key, not L.config_data.get(key, default))

    def provided():
        """One switch for each app that brings its own rows."""
        feed = getattr(L, 'sources', None)
        out = []
        for sid, src in (feed.sources.items() if feed else []):
            def shown(sid=sid):
                return L.config_data.get('source_rows', {}).get(sid, True)

            def toggle(sid=sid):
                L.set_option('source_rows', dict(L.config_data.get('source_rows', {}), **{sid: not shown()}))
            out.append(Item('toggle', src['name'], None, icon='tv', value=shown, on=toggle))
        return out

    return Page(tr('Home screen'), build=lambda: [
        Item('header', tr('Rows')),
        Item('toggle', tr('Continue'), tr('Row with your recently used apps'), icon='history',
             value=opt('recent_row', False), on=flip('recent_row', False)),
        *provided(),
        Item('page', tr('Category rows'), tr('One row for each app category'), icon='category',
             page=lambda: category_rows_page(L)),
        Item('header', tr('General')),
        Item('toggle', tr('Show clock'), tr('In the top right corner'), icon='schedule',
             value=opt('show_clock', True), on=flip('show_clock', True)),
        Item('toggle', tr('Navigation sounds'), tr('When moving and selecting'), icon='music',
             value=opt('sound_effects', False), on=flip('sound_effects', False)),
    ])


# ====================================================================== wallpaper
def set_wallpaper_mode(L, mode):
    bm = L.background_manager
    ok = bm.set_mode(mode)
    if mode == 'video' and not ok:
        L.toast(tr('The background video could not start: showing a photo'), 'videocam')
    elif mode in ('slideshow', 'ambient') and bm.photo_count() == 0:
        if bm.origin(mode) in ('online', 'both') and bm.online_sources:
            L.toast(tr('Downloading photos from the Internet…'), 'cloud_download', 4000)
        else:
            L.toast(tr('No photos in the chosen folders'), 'photo_library', 4000)
    L.save_config()
    L.home.update()


def set_video_enabled(L, on):
    """Kept for callers of the old on/off switch."""
    set_wallpaper_mode(L, 'video' if on else 'image')


def _count(n, one, many):
    return one if n == 1 else many.format(n)


def _minutes_label(m):
    return _count(m, tr('1 minute'), tr('{0} minutes'))


def _secs_label(sec):
    if sec < 60:
        return tr('{0} seconds').format(sec)
    if sec < 3600:
        return _minutes_label(sec // 60)
    return _count(sec // 3600, tr('1 hour'), tr('{0} hours'))


def _short_path(p):
    return str(p).replace(str(Path.home()), '~')


def _photos_label(n):
    return _count(n, tr('1 photo'), tr('{0} photos'))


def wallpaper_page(L):
    from modules.background_manager import MODE_LABELS, TRANSITIONS
    from modules.slideshow import scan_folders
    vm = L.video_wallpaper_manager
    bm = L.background_manager

    def save(fn):
        def run():
            fn()
            L.save_config()
            L.panel.refresh()
        return run

    def build():
        mode = bm.mode
        items = [
            Item('page', tr('Wallpaper type'), MODE_LABELS.get(mode, mode), icon='wallpaper',
                 page=lambda: wallpaper_mode_page(L)),
        ]
        if mode == 'image':
            items += [
                Item('page', tr('Background image'), Path(bm.image).name if bm.image else tr('Default'),
                     icon='image', page=lambda: image_page(L)),
            ]
        elif mode in ('slideshow', 'ambient'):
            from modules.background_manager import PHOTO_ORIGINS
            nf = len(bm.folders)
            origin = bm.origin(mode)
            items += [
                Item('action', tr('Next photo'), lambda: bm.caption() or None, icon='skip_next',
                     on=lambda: (bm.next_photo(), QTimer.singleShot(1200, L.panel.refresh))),
                Item('page', tr('Photo source'), PHOTO_ORIGINS.get(origin, origin), icon='language',
                     page=lambda: photo_origin_page(L, mode)),
            ]
            if origin in ('online', 'both'):
                items.append(Item('page', tr('Online photos'), online_summary(L), icon='cloud_download',
                                  page=lambda: online_photos_page(L)))
            if origin in ('folders', 'both'):
                items.append(Item('page', tr('Photo folders'),
                                  f"{_count(nf, tr('1 folder'), tr('{0} folders'))} · {_photos_label(len(scan_folders(bm.folders)))}",
                                  icon='photo_library', page=lambda: photo_folders_page(L)))
            items += [
                Item('page', tr('Change photo every'), _secs_label(bm.interval_s), icon='timer',
                     page=lambda: photo_interval_page(L)),
                Item('toggle', tr('Shuffle'), tr('Otherwise by folder and name'), icon='swap',
                     value=lambda: bm.order == 'shuffle',
                     on=save(lambda: bm.set_order('sequential' if bm.order == 'shuffle' else 'shuffle'))),
            ]
            if mode == 'slideshow':
                items += [
                    Item('page', tr('Transition'), TRANSITIONS.get(bm.transition, bm.transition), icon='slideshow',
                         page=lambda: transition_page(L)),
                    Item('toggle', tr('Motion effect'), tr('Slow zoom and pan (Ken Burns)'), icon='movie',
                         value=lambda: bm.kenburns, on=save(lambda: bm.set_kenburns(not bm.kenburns))),
                ]
            items += [
                Item('toggle', tr('Show photo title'), tr('File and folder name'), icon='label',
                     value=lambda: bm.show_caption, on=save(lambda: bm.set_show_caption(not bm.show_caption))),
            ]
        elif mode == 'video':
            items += [
                Item('action', tr('Next video'), lambda: _video_caption(vm) or None, icon='skip_next',
                     on=lambda: (vm.next_video(), QTimer.singleShot(1500, L.panel.refresh))),
                Item('page', tr('Places'), ', '.join(vm.categories) if vm.categories else tr('All'), icon='landscape',
                     page=lambda: video_places_page(L)),
                Item('page', tr('Change video every'), f'{max(1, vm.interval_seconds // 60)} min', icon='timer',
                     page=lambda: video_interval_page(L)),
                Item('page', tr('Quality'), vm.quality, icon='display', page=lambda: video_quality_page(L)),
                Item('page', tr('Advanced video options'), tr('Sound, catalog and your own videos'), icon='tune',
                     page=lambda: video_advanced_page(L)),
            ]
        return items
    return Page(tr('Wallpaper'), build=build)


def online_summary(L):
    from modules.online_photos import SOURCES
    bm = L.background_manager
    if not bm.online_sources:
        return tr('No source chosen')
    names = ', '.join(SOURCES[x]['label'].split(' (')[0] for x in bm.online_sources)
    n = bm.feed.count(bm.online_sources) if bm.feed else 0
    return f"{_photos_label(n)} · {names}"


def photo_origin_page(L, mode):
    from modules.background_manager import PHOTO_ORIGINS
    bm = L.background_manager
    descs = {'online': tr('Downloaded automatically'),
             'folders': tr('Only the photos in your folders'),
             'both': tr('Mixes online photos with yours')}

    def seto(o):
        bm.set_origin(mode, o)
        L.save_config()
    return Page(tr('Photo source'), build=lambda: [
        Item('radio', label, descs[o], value=(lambda o=o: bm.origin(mode) == o), on=(lambda o=o: seto(o)))
        for o, label in PHOTO_ORIGINS.items()])


def online_photos_page(L):
    from modules.online_photos import SOURCES
    bm = L.background_manager

    def toggle(src):
        cur = list(bm.online_sources)
        if src in cur:
            cur.remove(src)
        else:
            cur.append(src)
        bm.set_online_sources(cur)
        L.save_config()

    def refresh():
        if bm.feed is not None and bm.feed.busy:
            L.toast(tr('Photos are already downloading…'), 'cloud_download')
            return
        bm.refresh_online_now()
        L.toast(tr('Downloading new photos…'), 'cloud_download', 4000)

    def clear():
        bm.clear_online_cache()
        L.panel.refresh()
        L.toast(tr('Downloaded photos deleted'), 'delete')

    def build():
        feed = bm.feed
        items = [Item('header', tr('Sources'))]
        items += [Item('check', meta['label'], meta['desc'], icon='photo_library',
                       value=(lambda k=k: k in bm.online_sources), on=(lambda k=k: toggle(k)))
                  for k, meta in SOURCES.items()]
        items += [
            Item('header', tr('Downloads')),
            Item('action', tr('Download new photos now'),
                 lambda: tr('Downloading…') if feed and feed.busy else tr('They update on their own every few hours'),
                 icon='refresh', on=refresh),
            Item('info', tr('Saved photos'),
                 lambda: f"{_photos_label(feed.count() if feed else 0)} · {feed.size_mb() if feed else 0:.0f} MB",
                 icon='folder'),
            Item('action', tr('Delete downloaded photos'), tr('They will be downloaded again'), icon='delete',
                 on=lambda: L.panel.confirm(tr('Delete the downloaded photos?'), None, tr('Delete'), clear,
                                            danger=True, icon='delete')),
        ]
        if feed and feed.last_error:
            items.append(Item('info', tr('Last error'), feed.last_error[:80], icon='wifi_off'))
        return items
    return Page(tr('Online photos'), build=build,
                desc=tr('Also available offline.'))


def wallpaper_mode_page(L):
    from modules.background_manager import MODES, MODE_LABELS, MODE_DESCRIPTIONS
    bm = L.background_manager
    return Page(tr('Wallpaper type'), build=lambda: [
        Item('radio', MODE_LABELS[m], MODE_DESCRIPTIONS[m], value=(lambda m=m: bm.mode == m),
             on=(lambda m=m: set_wallpaper_mode(L, m))) for m in MODES],
        desc=tr('The screensaver can use another one.'))


def photo_folders_page(L):
    from modules.slideshow import scan_folders
    bm = L.background_manager

    def toggle(f):
        folders = list(bm.folders)
        if f in folders:
            folders.remove(f)
        else:
            folders.append(f)
        bm.set_folders(folders)
        L.save_config()

    def add(v):
        v = v.strip()
        if not v:
            return
        path = Path(os.path.expanduser(v))
        if not path.is_dir():
            L.toast(tr('That folder does not exist'), 'folder')
            return
        if str(path) not in bm.folders:
            bm.set_folders(list(bm.folders) + [str(path)])
            L.save_config()
        L.panel.refresh()

    def build():
        items = [
            Item('action', tr('Add folder…'), tr('Type the path, for example ~/Pictures/Trips'), icon='add',
                 on=lambda: L.panel.text_input(tr('Folder path'), '~/', add)),
            Item('header', tr('Choose one or more (includes subfolders)')),
        ]
        for f in bm.candidate_folders():
            sub = f"{_short_path(f)} · {_photos_label(len(scan_folders([f])))}"
            items.append(Item('check', Path(f).name or f, sub, icon='folder',
                              value=(lambda f=f: f in bm.folders), on=(lambda f=f: toggle(f))))
        return items
    return Page(tr('Photo folders'), build=build,
                desc=tr('Copy photos (.jpg, .png, .webp) to {0} or any of these folders.').format(_short_path(bm.wallpaper_folder)))


def photo_interval_page(L):
    bm = L.background_manager

    def setv(sec):
        bm.set_interval(sec)
        L.save_config()
    return Page(tr('Change photo every'), build=lambda: [
        Item('radio', _secs_label(sec), value=(lambda sec=sec: bm.interval_s == sec), on=(lambda sec=sec: setv(sec)))
        for sec in (10, 30, 60, 120, 300, 600, 1800, 3600)])


def transition_page(L):
    from modules.background_manager import TRANSITIONS
    bm = L.background_manager

    def sett(t):
        bm.set_transition(t)
        L.save_config()
    return Page(tr('Transition'), build=lambda: [
        Item('radio', label, value=(lambda t=t: bm.transition == t), on=(lambda t=t: sett(t)))
        for t, label in TRANSITIONS.items()])


def screensaver_source_label(L):
    from modules.background_manager import MODE_LABELS
    bm = L.background_manager
    if bm.ss_source == 'same':
        return tr('Same as Home')
    return MODE_LABELS.get(bm.ss_source, bm.ss_source)


def screensaver_source_page(L):
    from modules.background_manager import SCREENSAVER_SOURCES, MODE_LABELS
    bm = L.background_manager
    labels = dict(MODE_LABELS, same=tr('Same as Home'))
    descs = {'same': tr('The same background as the home screen'),
             'ambient': tr('Slow zoom and fades'),
             'slideshow': tr('Photos from your folders'),
             'image': tr('The chosen background image'), 'video': tr('Aerial videos'),
             'solid': tr('Dark screen with the time')}

    def sets(src):
        bm.set_screensaver_source(src)
        L.save_config()

    def setv(sec):
        bm.set_screensaver_interval(sec)
        L.save_config()

    def build():
        items = [Item('radio', labels[src], descs[src], value=(lambda src=src: bm.ss_source == src),
                      on=(lambda src=src: sets(src))) for src in SCREENSAVER_SOURCES]
        eff = bm.mode if bm.ss_source == 'same' else bm.ss_source
        if eff in ('slideshow', 'ambient'):
            items.append(Item('header', tr('Speed: change photo every')))
            items += [Item('radio', _secs_label(sec), value=(lambda sec=sec: bm.ss_interval_s == sec),
                           on=(lambda sec=sec: setv(sec))) for sec in (10, 20, 30, 60, 120, 300)]
        return items
    return Page(tr('Screensaver background'), build=build,
                desc=tr('Photos come from Wallpaper › Photo folders.'))


def _video_caption(vm):
    e = getattr(vm, 'current_entry', None)
    if isinstance(e, dict):
        return e.get('title') or e.get('location') or ''
    return ''


def video_places_page(L):
    vm = L.video_wallpaper_manager
    names = list(vm.get_available_categories())
    for e in vm.catalog or []:
        loc = (e.get('location') or '').strip()
        if loc and loc not in names:
            names.append(loc)
    for c in vm.categories:
        if c not in names:
            names.insert(0, c)

    def toggle(n):
        cats = list(vm.categories)
        if n in cats:
            cats.remove(n)
        else:
            cats.append(n)
        vm.set_categories(cats)
        L.save_config()

    def all_():
        vm.set_categories([])
        L.save_config()

    def leave():
        if vm.enabled:
            vm.next_video()
    return Page(tr('Places'), on_leave=leave, build=lambda: [
        Item('radio', tr('All'), tr('Any video in the catalog'), value=lambda: not vm.categories, on=all_),
        Item('header', tr('Choose one or more')),
    ] + [Item('check', n, value=(lambda n=n: n in vm.categories), on=(lambda n=n: toggle(n))) for n in names],
        desc=tr('Applied when you go back.'))


def video_interval_page(L):
    vm = L.video_wallpaper_manager

    def setv(m):
        vm.set_interval(m * 60)
        L.save_config()
    return Page(tr('Change video every'), build=lambda: [
        Item('radio', _minutes_label(m), value=(lambda m=m: vm.interval_seconds == m * 60), on=(lambda m=m: setv(m)))
        for m in (2, 5, 10, 15, 30, 60)])


def video_quality_page(L):
    from modules.video import QUALITY_CHAINS
    vm = L.video_wallpaper_manager
    labels = {'1080p': tr('1080p (recommended)'), '1080p_hdr': '1080p HDR', '4k': '4K', '4k_hdr': '4K HDR', 'auto': tr('Automatic')}

    def setq(q):
        vm.set_quality(q)
        L.save_config()
    return Page(tr('Quality'), build=lambda: [
        Item('radio', labels.get(q, q), value=(lambda q=q: vm.quality == q), on=(lambda q=q: setq(q)))
        for q in QUALITY_CHAINS])


def image_page(L):
    from modules.slideshow import scan_folders
    bm = L.background_manager

    def imgs():
        return [Path(p) for p in scan_folders([bm.wallpaper_folder] + ART_DIRS + list(bm.folders), limit=400)]

    def setimg(p):
        bm.set_image(p)
        L.save_config()
    return Page(tr('Background image'), build=lambda: [
        Item('radio', p.stem, _short_path(p.parent),
             value=(lambda p=p: bm.image == str(p)), on=(lambda p=p: setimg(p))) for p in imgs()],
        desc=tr('Copy images to {0} to see them here.').format(_short_path(bm.wallpaper_folder)))


# ====================================================================== ambient
def ambient_summary(L):
    if not L.config_data.get('ambient_enabled', True):
        return tr('Off')
    return tr('After {0} min of inactivity').format(L.config_data.get('ambient_minutes', 5))


def ambient_page(L):
    def setm(m):
        L.set_option('ambient_minutes', m)
    return Page(tr('Screensaver'), build=lambda: [
        Item('toggle', tr('Ambient mode'), tr('Hides the interface and shows the background with the time'), icon='night',
             value=lambda: L.config_data.get('ambient_enabled', True),
             on=lambda: L.set_option('ambient_enabled', not L.config_data.get('ambient_enabled', True))),
        Item('action', tr('Start now'), None, icon='play',
             on=lambda: (L.panel.close(silent=True), L.start_ambient_now())),
        Item('page', tr('Screensaver background'), screensaver_source_label(L), icon='wallpaper',
             page=lambda: screensaver_source_page(L)),
        Item('header', tr('Start after')),
    ] + [Item('radio', _minutes_label(m), value=(lambda m=m: L.config_data.get('ambient_minutes', 5) == m),
              on=(lambda m=m: setm(m))) for m in (1, 2, 5, 10, 15, 30, 60)])


# ====================================================================== network
def _devices():
    out = []
    for line in _run(['nmcli', '-t', '-f', 'DEVICE,TYPE,STATE,CONNECTION', 'device']).splitlines():
        parts = line.split(':')
        if len(parts) >= 4 and parts[1] in ('ethernet', 'wifi', 'bridge'):
            out.append({'dev': parts[0], 'type': parts[1], 'state': parts[2], 'conn': ':'.join(parts[3:])})
    return out


def _ip(dev):
    v = _run(['nmcli', '-g', 'IP4.ADDRESS', 'device', 'show', dev]).strip().split('\n')[0]
    return v.split('/')[0] if v else ''


def network_summary():
    devs = _devices()
    wifi = [d for d in devs if d['type'] == 'wifi' and d['state'].startswith('connected')]
    if wifi:
        return f"Wi‑Fi: {wifi[0]['conn']}"
    if any(d['state'].startswith('connected') for d in devs):
        return tr('Wired connection')
    return tr('Offline') if devs else tr('Network unavailable')


def offline():
    """No way to the internet. False when it cannot be told."""
    return _run(['nmcli', 'networking', 'connectivity'], timeout=2).strip() in ('none', 'limited', 'portal')


def offline_page(L, name, open_anyway):
    """Before opening an app without internet: many stay on an empty screen."""
    def go_on():
        L.panel.close(silent=True)
        open_anyway()
    return Page(tr('No internet connection'),
                desc=tr('{0} may not work. To leave an app, press Home on the remote.').format(name),
                items=[Item('action', tr('Set up the connection'), icon='wifi',
                            on=lambda: L.panel.push(network_page(L))),
                       Item('action', tr('Open anyway'), icon='apps', on=go_on),
                       Item('action', tr('Cancel'), icon='close', on=L.panel.close)])


def network_page(L):
    def wifi_on():
        return _run(['nmcli', 'radio', 'wifi']).strip() == 'enabled'

    def toggle_wifi():
        subprocess.Popen(['nmcli', 'radio', 'wifi', 'off' if wifi_on() else 'on'])
        QTimer.singleShot(1200, L.panel.refresh)

    def build():
        items = []
        devs = _devices()
        has_wifi = any(d['type'] == 'wifi' for d in devs)
        if has_wifi:
            items.append(Item('toggle', 'Wi‑Fi', None, icon='wifi', value=wifi_on, on=toggle_wifi))
            items.append(Item('page', tr('Wi‑Fi networks'), tr('See available networks and connect'), icon='wifi_full',
                              enabled=wifi_on(), page=lambda: wifi_page(L)))
        items.append(Item('header', tr('Connections')))
        for d in devs:
            if d['type'] == 'bridge' and not d['state'].startswith('connected'):
                continue
            label = {'ethernet': 'Ethernet', 'wifi': 'Wi‑Fi', 'bridge': tr('Network bridge')}[d['type']]
            if d['state'].startswith('connected'):
                ip = _ip(d['dev'])
                sub = tr('Connected{0}').format((' · ' + ip) if ip else '')
            elif d['state'] == 'unavailable':
                sub = tr('Cable unplugged') if d['type'] == 'ethernet' else tr('Unavailable')
            else:
                sub = tr('Disconnected')
            items.append(Item('info', f"{label} ({d['dev']})", sub,
                              icon={'ethernet': 'lan', 'wifi': 'wifi', 'bridge': 'router'}[d['type']]))
        items.append(Item('header', ''))
        items.append(Item('action', tr('Advanced settings'), tr('Opens the system network settings'), icon='tune',
                          on=lambda: (L.panel.close(silent=True), L.launch_entry(
                              {'name': tr('Network settings'), 'path': 'systemsettings kcm_networkmanagement'}))))
        return items
    return Page(tr('Network & Internet'), build=build, desc=lambda: tr('Computer: {0}').format(socket.gethostname()))


def wifi_page(L):
    state = {'scanning': False}

    def rescan():
        state['scanning'] = True
        subprocess.Popen(['nmcli', 'device', 'wifi', 'rescan'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        def done():
            state['scanning'] = False
            L.panel.refresh()
        QTimer.singleShot(4500, done)
        L.panel.refresh()

    def connect(ssid, secured):
        def run(pw=None):
            cmd = ['nmcli', 'device', 'wifi', 'connect', ssid] + (['password', pw] if pw else [])
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            L.toast(tr('Connecting to {0}…').format(ssid), 'wifi', 6000)

            def check():
                if proc.poll() is None:
                    QTimer.singleShot(500, check)
                    return
                ok = proc.returncode == 0
                L.toast(tr('Connected to {0}').format(ssid) if ok else tr('Could not connect to {0}').format(ssid), 'wifi' if ok else 'wifi_off', 4000)
                L.panel.refresh()
                if not ok and secured and not pw:       # the saved password may be an old one
                    ask()
            QTimer.singleShot(500, check)

        def ask():
            L.panel.text_input(tr('Password for {0}').format(ssid), '', run, password=True)
        known = ssid in _run(['nmcli', '-t', '-f', 'NAME', 'connection', 'show']).splitlines()
        if secured and not known:
            ask()
        else:
            run()

    def build():
        items = [Item('action', tr('Scanning for networks…') if state['scanning'] else tr('Scan for networks'), None, icon='refresh',
                      on=rescan)]
        seen = set()
        for line in _run(['nmcli', '-t', '-f', 'IN-USE,SSID,SIGNAL,SECURITY', 'device', 'wifi', 'list', '--rescan', 'no']).splitlines():
            parts = line.replace('\\:', '\x00').split(':')
            if len(parts) < 4:
                continue
            inuse, ssid, sig, sec = [p.replace('\x00', ':') for p in parts[:4]]
            if not ssid or ssid in seen:
                continue
            seen.add(ssid)
            secured = bool(sec and sec != '--')
            sub = tr('{0}Signal {1}%{2}').format(tr('Connected · ') if inuse == '*' else '', sig, tr(' · Secured') if secured else tr(' · Open'))
            items.append(Item('action', ssid, sub, icon='wifi_lock' if secured else 'wifi_full',
                              on=(lambda s=ssid, sc=secured: connect(s, sc))))
        if len(items) == 1:
            items.append(Item('info', tr('No networks found'), tr('Press “Scan for networks”'), icon='wifi_off'))
        return items
    return Page(tr('Wi‑Fi networks'), build=build)


# ====================================================================== input
def input_page(L):
    km = L.key_mapper
    pad = getattr(L, 'gamepad', None)
    home = HomeChoice(L.user_data_dir / 'home_button.json')
    home_label = tr('Home (leave apps)')

    def ask_button(label, got):
        def done(key):
            L._remap_filter.paused = False
            # if it was Home, the input service still reports it when released
            L.ignore_home_until = time.monotonic() + 1.5
            got(int(getattr(key, 'value', key)), page.scan_code)
            L.panel.refresh()
        L._remap_filter.paused = True
        page = KeyCapture(tr('Button for “{0}”').format(label), done,
                          desc=tr('The original key still works.'))
        page.on_leave = lambda: setattr(L._remap_filter, 'paused', False)
        L.panel.push(page)

    def free_then(owner, give):
        """Gives the button, after asking when something else has it."""
        def accept():
            give()
            L.panel.refresh()
        if owner is None:
            give()
        else:
            L.panel.confirm(tr('Button already in use'),
                            tr('It is now “{0}”. If you go on, “{0}” loses it.').format(owner),
                            tr('Use it here'), accept)

    def needed():
        L.toast(tr('That button is needed to move around'), 'info', 4000)

    def capture(action):
        label = KEY_ACTION_LABELS.get(action, action)

        def got(key, scan_code):
            # the button chosen as Home arrives as Home: it is that one being asked for
            was_home = key == Qt.Key.Key_HomePage.value and home.name() is not None
            if was_home:
                key = home.key() or key
            if km.protected(key, action):
                return needed()
            owner = km.owner(key, action)
            if was_home or (home.key() and key == home.key()):
                owner_label = home_label
            else:
                owner_label = KEY_ACTION_LABELS.get(owner, owner)

            def give():
                if owner_label == home_label:
                    home.clear()
                km.assign(action, key)
                L.toast(f"{label}: {_key_name(key)}", 'keyboard')
            free_then(owner_label, give)
        ask_button(label, got)

    def capture_home():
        def got(key, scan_code):
            if not home.usable(scan_code):
                return needed()
            owner = km.owner(key)

            def give():
                km.unassign(key)
                home.assign(scan_code, _key_name(key), key)
                L.toast(f"{home_label}: {home.name() or tr('Home')}", 'keyboard')
            free_then(KEY_ACTION_LABELS.get(owner, owner), give)
        ask_button(home_label, got)

    def toggle_hold_ok():
        home.toggle_hold_ok()
        L.panel.refresh()

    def reset():
        km.reset()
        home.reset()
        L.toast(tr('Buttons reset'), 'refresh')

    def toggle_keyboard():
        try:
            if keyboard.enabled():
                keyboard.disable()
            else:
                keyboard.enable()
                if keyboard.needs_sign_in():
                    L.toast(tr('Sign out to apply'), 'keyboard')
        except Exception as e:
            print(f"[keyboard] {e}")
        L.panel.refresh()

    def build():
        maps = km.current()
        items = [Item('page', 'Bluetooth', sysset.Bluetooth.summary, icon='bluetooth',
                      page=lambda: sysset.bluetooth_page(L)),
                 Item('info', tr('Gamepad'), (pad.name if pad and pad.name else tr('Not connected')), icon='gamepad'),
                 Item('page', tr('Button layout'), lambda: LAYOUT_NAMES[L.gstore.layout], icon='gamepad',
                      page=lambda: layout_page(L))]
        if keyboard.supported():
            items.append(Item('toggle', tr('On-screen keyboard'), tr('Hold Menu in apps'), icon='keyboard',
                                 value=keyboard.enabled, on=toggle_keyboard))
        items.append(Item('header', tr('Buttons (OK to change)')))
        if kiosk.available():               # it is the input service that does it
            items.append(Item('action', tr('Home (leave apps)'), home.name() or tr('Home'), icon='keyboard',
                              on=capture_home))
            items.append(Item('toggle', tr('Hold OK as Menu in apps'), tr('Keyboard or game menu'),
                              icon='keyboard', value=home.hold_ok, on=toggle_hold_ok))
        for action, label in KEY_ACTION_LABELS.items():
            if action in maps:
                shown = tr('Not assigned') if maps[action] is None else _key_name(maps[action])
                items.append(Item('action', label, shown, icon='keyboard',
                                  on=(lambda a=action: capture(a))))
        items += [
            Item('action', tr('Reset buttons'), None, icon='refresh', danger=True,
                 on=lambda: L.panel.confirm(tr('Reset the buttons?'), tr('Returns to the initial configuration.'),
                                            tr('Reset'), reset, danger=True)),
        ]
        return items
    return Page(tr('Remotes and accessories'), build=build)


# ====================================================================== system
def language_page(L):
    def choose(code):
        if code == i18n.configured():
            return
        if code:
            L.config_data['language'] = code
        else:
            L.config_data.pop('language', None)
        L.save_config()
        L.restart_launcher()

    options = [(None, tr('Automatic (system)'))] + list(i18n.available().items())
    return Page(tr('Language'), build=lambda: [
        Item('radio', name, value=lambda code=code: i18n.configured() == code,
             on=lambda code=code: choose(code)) for code, name in options
    ] + [Item('header', tr('The launcher restarts.'))])


def _release_date():
    try:
        return datetime.strptime(updater.info()['date'], '%Y-%m-%d').strftime('%d/%m/%Y')
    except (KeyError, ValueError):
        return '—'


def system_page(L):
    def backup():
        L.save_config()
        L.backup_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime('%Y%m%d-%H%M%S')
        dst = L.backup_dir / f'launcher_apps-{ts}.json'
        shutil.copy(L.config_file, dst)
        km = L.user_data_dir / 'key_mappings.json'
        if km.exists():
            shutil.copy(km, L.backup_dir / f'key_mappings-{ts}.json')
        L.toast(tr('Backup created'), 'backup')

    def info():
        ips = [x for x in _run(['hostname', '-I']).split() if ':' not in x]
        return [
            Item('info', 'FreeTVLauncher', tr('Version {0}').format(L.version), icon='tv'),
            Item('info', tr('Release date'), _release_date(), icon='schedule'),
            Item('info', tr('Computer name'), socket.gethostname(), icon='desktop'),
            Item('info', tr('IP address'), ', '.join(ips) or tr('No network'), icon='lan'),
            Item('header', tr('Credits')),
            Item('info', tr('Developed by'), 'Viatech3D', icon='account'),
        ]

    def lock_keys():
        if not L.lock_keys:
            L.set_lock_keys(True)
        elif L.parental_control.is_enabled:     # turning it off is a way out
            L.panel.push(pin_page(L, tr('Required to change parental control.'),
                                  lambda: (L.set_lock_keys(False), L.panel.refresh())))
        else:
            L.set_lock_keys(False)

    return Page(tr('System'), build=lambda: [
        Item('page', tr('Information'), None, icon='info', page=lambda: Page(tr('Information'), build=info)),
        Item('page', tr('Updates'), sysset.Updates.summary, icon='update', page=lambda: sysset.updates_page(L)),
        Item('page', tr('Language'), i18n.available()[i18n.LANGUAGE], icon='language',
             on=lambda: L.panel.push(language_page(L))),
        Item('page', tr('Parental control'), parental_summary(L), icon='lock', page=lambda: parental_entry(L)),
        Item('toggle', tr('Lock keyboard shortcuts'), tr('Alt+Tab, Alt+F4, Windows key'), icon='lock',
             value=lambda: L.lock_keys, on=lock_keys),
        Item('page', tr('Power'), tr('Timer, sleep, restart or shut down'), icon='power', page=lambda: power_page(L)),
        Item('header', tr('Backup')),
        Item('action', tr('Back up'), tr('Apps and settings'), icon='backup', on=backup),
        Item('page', tr('Restore backup'), None, icon='restore', page=lambda: restore_page(L)),
        Item('header', tr('Reset')),
        Item('action', tr('Restart launcher'), None, icon='restart',
             on=lambda: L.panel.confirm(tr('Restart FreeTVLauncher?'), tr('The interface will reload.'), tr('Restart'),
                                        L.restart_launcher)),
        Item('action', tr('Reset settings'), tr('Keeps your apps'), icon='refresh', danger=True,
             on=lambda: L.panel.confirm(tr('Reset settings?'),
                                        tr('Apps, covers and keys are kept. A backup is made first.'),
                                        tr('Reset'), lambda: reset_settings(L, backup), danger=True)),
    ])


def reset_settings(L, backup):
    backup()
    keep = {k: L.config_data[k] for k in ('apps', 'categories') if k in L.config_data}
    L.config_data = dict(keep)
    L.sound_manager.enabled = False
    L.save_config()
    L.home.rebuild()
    L.toast(tr('Settings reset'), 'refresh')


def restore_page(L):
    def restore(f):
        try:
            data = json.loads(Path(f).read_text())
            if not isinstance(data, dict) or 'apps' not in data:
                raise ValueError(tr('invalid backup'))
        except Exception as e:
            L.toast(tr('Could not read the backup: {0}').format(e), 'info', 4000)
            return
        shutil.copy(f, L.config_file)
        km = Path(str(f).replace('launcher_apps-', 'key_mappings-'))
        if km.exists():
            shutil.copy(km, L.user_data_dir / 'key_mappings.json')
        L.toast(tr('Backup restored, restarting…'), 'restore')
        QTimer.singleShot(1200, lambda: _restart_without_saving(L))

    def build():
        files = sorted(L.backup_dir.glob('launcher_apps-*.json'), reverse=True) if L.backup_dir.exists() else []
        items = []
        for f in files:
            ts = f.stem.replace('launcher_apps-', '')
            try:
                label = datetime.strptime(ts, '%Y%m%d-%H%M%S').strftime('%d/%m/%Y %H:%M')
            except ValueError:
                label = ts
            items.append(Item('action', label, f.name, icon='restore',
                              on=(lambda f=f, label=label: L.panel.confirm(
                                  tr('Restore this backup?'), tr('Replaces apps and settings with those from {0}.').format(label),
                                  tr('Restore'), lambda: restore(f)))))
        if not items:
            items.append(Item('info', tr('No backups'), tr('Create one in System'), icon='info'))
        return items
    return Page(tr('Restore backup'), build=build)


def _restart_without_saving(L):
    import sys
    L.cleanup()
    os.execv(sys.executable, [sys.executable] + sys.argv)


# ====================================================================== power
def power_page(L):
    def ask(title, desc, label, action, icon):
        L.panel.confirm(title, desc, label, lambda: (L.panel.close(silent=True),
                                                    QTimer.singleShot(300, lambda: L.power_action(action))), icon=icon)

    def timer_sub():
        left = L.sleep_timer_left()
        return tr('{0} min left').format(left) if left else tr('Off')
    def auto_sleep():
        if not L.auto_sleep.available():        # needs the input service (--system)
            return []
        return [Item('page', tr('Auto sleep'), _auto_sleep_label(L.config_data.get('auto_sleep_minutes', DEFAULT)),
                     icon='bedtime', page=lambda: auto_sleep_page(L))]
    return Page(tr('Power'), build=lambda: [
        Item('page', tr('Sleep timer'), timer_sub, icon='timer', page=lambda: sleep_timer_page(L)),
    ] + auto_sleep() + [
        Item('header', ''),
        Item('action', tr('Sleep'), tr('Low power, instant resume'), icon='bedtime',
             on=lambda: ask(tr('Put the computer to sleep?'), tr('Press any button to resume.'), tr('Sleep'), 'sleep', 'bedtime')),
        Item('action', tr('Restart'), None, icon='restart',
             on=lambda: ask(tr('Restart the computer?'), tr('Open apps will close.'), tr('Restart'), 'restart', 'restart')),
        Item('action', tr('Shut down'), None, icon='power',
             on=lambda: ask(tr('Shut down the computer?'), tr('Open apps will close.'), tr('Shut down'), 'shutdown', 'power')),
    ])


def _auto_sleep_label(minutes):
    return _secs_label(minutes * 60) if minutes else tr('Off')


def auto_sleep_page(L):
    return Page(tr('Auto sleep'), build=lambda: [
        Item('radio', _auto_sleep_label(m), value=(lambda m=m: L.config_data.get('auto_sleep_minutes', DEFAULT) == m),
             on=(lambda m=m: L.set_option('auto_sleep_minutes', m))) for m in CHOICES],
        desc=tr('Counted from the screensaver. Never while video or music plays.'))


def volume_page(L):
    state = {'v': Volume.get()}

    def change(d):
        v = Volume.step(d)
        state['v'] = (v, False)
        L.osd.show_level(v)

    def mute():
        state['v'] = Volume.toggle_mute()
        L.osd.show_level(*state['v'])
    return Page(tr('Volume'), build=lambda: [
        Item('slider', tr('System volume'), value=lambda: state['v'][0], on=change, icon='volume'),
        Item('toggle', tr('Mute'), None, icon='volume_off', value=lambda: state['v'][1], on=mute),
        Item('page', tr('Audio output'), sysset.output_summary, icon='speaker', page=lambda: sysset.audio_output_page(L)),
    ], desc=tr('Also with + / − or the gamepad triggers.'))


def youtube_page(L):
    def opt(key, default=True):
        return lambda: L.config_data.get(key, default)

    def flip(key, default=True):
        return lambda: L.set_option(key, not L.config_data.get(key, default))

    def source():
        if L.yt.source == 'account':
            return tr('Your YouTube account')
        if L.yt.source == 'channels':
            return tr('Chosen channels')
        return L.yt.last_error or tr('Loading…')

    def build():
        has_account = L.yt.account.available()
        items = [
            Item('toggle', tr('Show YouTube on Home'), None, icon='smart_display',
                 value=opt('youtube_rows'), on=flip('youtube_rows')),
            Item('info', tr('Suggestions from'), source, icon='account'),
            Item('action', tr('Refresh now'), None, icon='refresh',
                 on=lambda: (L.refresh_youtube(manual=True), QTimer.singleShot(4000, L.panel.refresh))),
            Item('header', tr('Your account')),
            Item('toggle', tr('Use my YouTube account'), tr('Personal recommendations') if has_account
                 else tr('Sign in to the YouTube app'), icon='account',
                 enabled=has_account, value=lambda: has_account and L.config_data.get('youtube_use_account', True),
                 on=flip('youtube_use_account')),
            Item('toggle', tr('Subscriptions row'), None, icon='subscriptions',
                 value=opt('youtube_subscriptions'), on=flip('youtube_subscriptions')),
            Item('toggle', tr('Topic rows'), tr('The other rows from YouTube'), icon='category',
                 value=opt('youtube_topics', False), on=flip('youtube_topics', False)),
            Item('header', tr('Without account')),
            Item('page', tr('Channels'), tr('{0} channels').format(len(L.youtube_settings()['channels'])),
                 icon='tv', page=lambda: youtube_channels_page(L)),
        ]
        return items
    return Page('YouTube', build=build,
                desc=tr('Videos open in the YouTube app.'))


def youtube_channels_page(L):
    from modules.atv.youtube import resolve_channel

    def chans():
        return list(L.config_data.get('youtube_channels') or [])

    def save(lst):
        L.config_data['youtube_channels'] = lst
        L.save_config()
        L.refresh_youtube()

    def add(text):
        L.toast(tr('Looking for the channel…'), 'search')

        def done(ch):
            if not ch:
                L.toast(tr('Channel “{0}” not found').format(text), 'info', 4000)
                return
            lst = chans()
            if any(c['id'] == ch['id'] for c in lst):
                L.toast(tr('{0} is already in the list').format(ch['name']), 'info')
                return
            save(lst + [ch])
            L.toast(tr('{0} added').format(ch['name']), 'check_circle')
            L.panel.refresh()
        sysset._bg(lambda: resolve_channel(text), done)

    def remove(ch):
        save([c for c in chans() if c['id'] != ch['id']])

    return Page(tr('Channels'), build=lambda: [
        Item('action', tr('Add channel…'), tr('@name, link or channel ID'), icon='add',
             on=lambda: L.panel.text_input(tr('YouTube channel'), '@', add,
                                           desc=tr('Example: @NationalGeographic'))),
        Item('header', tr('OK removes a channel')),
    ] + [Item('action', c['name'], c['id'], icon='tv',
              on=(lambda c=c: L.panel.confirm(tr('Remove {0}?').format(c['name']), None, tr('Remove'), lambda: remove(c),
                                              danger=True, icon='delete'))) for c in chans()])


def video_advanced_page(L):
    from modules.video import DEFAULT_CATALOG_URL, user_videos_dir
    vm = L.video_wallpaper_manager
    state = {'busy': False}

    def mute():
        vm.set_muted(not vm.muted)
        L.save_config()

    def set_url(v):
        v = v.strip()
        if v:
            vm.set_catalog_url(v)
            L.save_config()
            refresh_catalog()

    def refresh_catalog():
        if state['busy']:
            return
        state['busy'] = True
        L.toast(tr('Updating the video catalog…'), 'refresh', 5000)

        def work():
            ok = vm.fetch_catalog(force=True)
            alive = dead = 0
            if ok:
                try:
                    alive, dead = vm.validate_catalog()
                except Exception as e:
                    print(f"[video] validate: {e}")
            return ok, alive, dead

        def done(res):
            state['busy'] = False
            ok, alive, dead = res or (False, 0, 0)
            L.toast(tr('Catalog: {0} videos').format(alive) + (tr(', {0} not responding').format(dead) if dead else '')
                    if ok else tr('Could not download the catalog'), 'videocam', 5000)
            L.panel.refresh()
        sysset._bg(work, done)

    return Page(tr('Advanced video options'), build=lambda: [
        Item('toggle', tr('Video sound'), tr('Usually muted'), icon='volume',
             value=lambda: not vm.muted, on=mute),
        Item('action', tr('Update catalog'), tr('Downloads and checks the list'), icon='refresh',
             on=refresh_catalog),
        Item('info', tr('My videos'), tr('Copy .mp4 files to {0}').format(str(user_videos_dir()).replace(str(Path.home()), '~')),
             icon='folder'),
        Item('header', tr('Catalog')),
        Item('action', tr('Catalog URL'), vm.catalog_url, icon='language',
             on=lambda: L.panel.text_input(tr('Catalog URL'), vm.catalog_url, set_url)),
        Item('action', tr('Restore default URL'), tr('Projectivy Overflight'), icon='restore',
             on=lambda: set_url(DEFAULT_CATALOG_URL)),
    ])


def _key_name(k):
    from PyQt6.QtGui import QKeySequence
    try:
        if isinstance(k, int) and not hasattr(k, 'value'):
            k = Qt.Key(k)
        name = QKeySequence(k.value if hasattr(k, 'value') else int(k)).toString()
        return name or str(k)
    except Exception:
        return str(k)


def _check_pin(L, pin):
    if time.time() < _pc_state['until']:
        return tr('Too many attempts. Wait {0} s').format(int(_pc_state['until'] - time.time()) + 1)
    if L.parental_control.verify_pin(pin):
        _pc_state['fails'] = 0
        return None
    _pc_state['fails'] += 1
    if _pc_state['fails'] >= 5:
        _pc_state['fails'] = 0
        _pc_state['until'] = time.time() + 30
        return tr('Wrong PIN. Locked for 30 seconds')
    return tr('Wrong PIN · {0} attempts left').format(5 - _pc_state['fails'])


def _recovery(L, on_ok):
    pc = L.parental_control
    q_idx = pc.question

    def done(ans):
        if pc.verify_answer(ans):
            on_ok()
        else:
            L.toast(tr('Wrong answer'), 'lock', 3500)
    L.panel.text_input(SECURITY_QUESTIONS[q_idx % len(SECURITY_QUESTIONS)], '', done,
                       desc=tr('Answer your security question.'))


def parental_setup(L, after=None):
    """New PIN -> confirm -> security question -> answer."""
    data = {}

    def got_answer(ans):
        if not ans.strip():
            L.toast(tr('The answer cannot be empty'), 'info')
            return
        L.parental_control.set_pin(data['pin'], data['q'], ans)
        L.toast(tr('Parental control on'), 'lock')
        while len(L.panel.stack) > 1 and not getattr(L.panel.stack[-1], '_pc_root', False):
            L.panel.pop()
        L.panel.refresh()
        if after:
            after()

    def choose_q(i):
        data['q'] = i
        L.panel.text_input(tr('Security answer'), '', got_answer, desc=SECURITY_QUESTIONS[i])

    def confirm_pin(pin):
        if pin != data['pin']:
            return tr('PINs do not match')
        L.panel.push(Page(tr('Security question'), desc=tr('Used if you forget the PIN.'),
                          items=[Item('action', q, None, icon='help' if False else 'key',
                                      on=(lambda i=i: choose_q(i))) for i, q in enumerate(SECURITY_QUESTIONS)]))
        return None

    def first_pin(pin):
        data['pin'] = pin
        L.panel.push(PinInput(tr('Confirm PIN'), confirm_pin, desc=tr('Enter the PIN again.')))
        return None
    L.panel.push(PinInput(tr('New PIN'), first_pin, desc=tr('Choose a 4-digit PIN.')))


def parental_page(L):
    pc = L.parental_control

    def toggle():
        pc.enable(not pc.is_enabled)

    def build():
        if not pc.is_configured:
            return [Item('action', tr('Set up PIN'), tr('Ask for a PIN at power-on'), icon='lock',
                         on=lambda: parental_setup(L))]
        return [
            Item('toggle', tr('Ask for PIN on startup'), tr('Locks the launcher until the PIN is entered'), icon='lock',
                 value=lambda: pc.is_enabled, on=toggle),
            Item('action', tr('Change PIN'), None, icon='key', on=lambda: parental_setup(L)),
        ]
    page = Page(tr('Parental control'), build=build)
    page._pc_root = True
    return page


def parental_entry(L):
    pc = L.parental_control
    if not (pc.is_configured and pc.is_enabled):
        return parental_page(L)

    def ok(pin):
        err = _check_pin(L, pin)
        if err:
            return err
        L.panel.replace(parental_page(L))
        return None
    return PinInput(tr('Enter PIN'), ok, desc=tr('Required to change parental control.'),
                    on_help=lambda: _recovery(L, lambda: (pc.disable(), L.panel.pop(),
                                                          L.panel.replace(parental_page(L)),
                                                          L.toast(tr('Parental control off'), 'lock'))))


def pin_page(L, why, then):
    """Ask for the parental PIN, then do `then`."""
    def ok(pin):
        err = _check_pin(L, pin)
        if err:
            return err

        def go():
            L.panel.pop()
            then()
        QTimer.singleShot(0, go)
        return None
    return PinInput(tr('Enter PIN'), ok, desc=why)


def boot_lock_page(L):
    def ok(pin):
        err = _check_pin(L, pin)
        if err:
            return err
        QTimer.singleShot(0, L.unlock)
        return None

    def recovered():
        L.parental_control.disable()
        L.toast(tr('Parental control off'), 'lock', 4000)
        QTimer.singleShot(0, L.unlock)
    return PinInput(tr('Enter PIN'), ok, desc=tr('Parental control is on.'),
                    on_help=lambda: _recovery(L, recovered))


def sleep_timer_page(L):
    def setm(m):
        L.set_sleep_timer(m)

    def act(a):
        L.config_data['sleep_timer_action'] = a
        L.save_config()

    def build():
        left = L.sleep_timer_left()
        items = [Item('radio', tr('Off'), None, value=lambda: not L.sleep_deadline, on=lambda: setm(0))]
        for m in (15, 30, 45, 60, 90, 120, 180):
            items.append(Item('radio', _minutes_label(m) if m < 60 else f'{m // 60} h' + (f' {m % 60} min' if m % 60 else ''),
                              None, value=(lambda m=m: bool(left) and L._sleep_timer.remainingTime() > 0
                                           and abs(L._sleep_timer.interval() - m * 60000) < 1000),
                              on=(lambda m=m: setm(m))))
        items += [Item('header', tr('When it ends')),
                  Item('radio', tr('Shut down'), None, value=lambda: L.config_data.get('sleep_timer_action', 'shutdown') == 'shutdown',
                       on=lambda: act('shutdown')),
                  Item('radio', tr('Sleep'), None, value=lambda: L.config_data.get('sleep_timer_action') == 'sleep',
                       on=lambda: act('sleep'))]
        return items
    return Page(tr('Sleep timer'), build=build,
                desc=lambda: (tr('{0} min left. ').format(L.sleep_timer_left()) if L.sleep_deadline else '')
                + tr('A warning appears one minute before.'))
