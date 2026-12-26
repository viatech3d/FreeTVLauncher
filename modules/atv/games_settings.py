"""
Settings pages of the games screen: emulators, game folders, BIOS and their basic options.
Everything is picked from lists, with the remote or the gamepad.
"""
import os
import shlex
from pathlib import Path

from modules.i18n import tr
from modules.atv.panel import Page, Item
from modules.games import bios, biosfetch, controllers, detect, launch, playtime
from modules.games.emulators import EMULATORS
from modules.atv import games_look, system_settings as sysset
from modules.atv.games_look import games_text

BIOS_EXT = ('.zip', '.bin', '.rom1', '.rom2', '.erom', '.nvm', '.mec')


def _short(path):
    return str(path).replace(str(Path.home()), '~')


def _count(L, emu):
    return sum(1 for g in L.glib.snapshot() if g['emu'] == emu.id)


def emulator_summary(L, emu):
    found = detect.find(emu, L.gstore.emulator(emu.id).get('command'))
    if not found:
        return tr('Not installed')
    games = games_text(_count(L, emu))
    return f'{games}  ·  {found.label()}' if found.label() else games


# ====================================================================== root
def _emulator_item(L, emu):
    return Item('page', emu.name, lambda: f'{emu.platform}  ·  {emulator_summary(L, emu)}', icon='gamepad',
                page=lambda: emulator_page(L, emu))


def games_page(L):
    def build():
        have = detect.installed(L.gstore, EMULATORS.values())
        rest = [e for e in EMULATORS.values() if e not in have]
        items = [Item('toggle', tr('Games screen'), tr('One place for all your games'), icon='gamepad',
                      value=lambda: L.gstore.frontend, on=lambda: L.set_games_frontend(not L.gstore.frontend)),
                 Item('page', tr('Style'), lambda: games_look.names().get(L.gstore.style, ''), icon='palette',
                      page=lambda: style_page(L)),
                 Item('page', tr('Pause menu button'), lambda: pause_names()[L.gstore.pause_button], icon='gamepad',
                      page=lambda: pause_page(L)),
                 Item('header', tr('Emulators'))]
        items += [_emulator_item(L, e) for e in have]
        if not have:
            items.append(Item('note', tr('Install an emulator from the Store.')))
        if rest:
            items.append(Item('page', tr('Other emulators'), tr('Not installed'), icon='add',
                              page=lambda: Page(tr('Other emulators'),
                                                build=lambda: [_emulator_item(L, e) for e in rest])))
        return items + [
            Item('header', tr('Library')),
            Item('info', tr('Roms folder'), lambda: _short(L.gstore.home / 'roms'), icon='folder'),
            Item('action', tr('Scan again'), lambda: games_text(len(L.glib.snapshot())), icon='refresh',
                 on=L.scan_games),
            Item('action', tr('Download missing covers'), tr('From the internet'), icon='download',
                 on=L.fetch_game_covers),
        ]
    return Page(tr('Retroteca'), build=build)


def style_page(L):
    return Page(tr('Style'), build=lambda: [
        Item('radio', name, value=lambda k=k: L.gstore.style == k, on=lambda k=k: L.set_games_style(k))
        for k, name in games_look.names().items()])


def pause_names():
    return {'start+select': 'Start + Select', 'l3+r3': 'L3 + R3', 'select': tr('Hold Select'),
            'start': tr('Hold Start'), 'guide': tr('Guide button')}


def pause_page(L):
    return Page(tr('Pause menu button'), desc=tr('Opens the pause menu in every game'), build=lambda: [
        Item('radio', name, value=lambda k=k: L.gstore.pause_button == k,
             on=lambda k=k: setattr(L.gstore, 'pause_button', k))
        for k, name in pause_names().items()])


# ====================================================================== one emulator
def LAYOUT_NAMES_():
    return {'auto': tr('Auto'), 'xbox': 'Xbox', 'playstation': 'PlayStation', 'nintendo': 'Nintendo'}


class _Names(dict):
    def __getitem__(self, k):
        return LAYOUT_NAMES_()[k]


LAYOUT_NAMES = _Names()


def layout_page(L):
    return Page(tr('Button layout'), desc=tr('Buttons drawn in the games screen'), build=lambda: [
        Item('radio', name, value=lambda k=k: L.gstore.layout == k, on=lambda k=k: L.set_button_layout(k))
        for k, name in LAYOUT_NAMES_().items()])


def emulator_page(L, emu):
    def build():
        found = detect.find(emu, L.gstore.emulator(emu.id).get('command'))
        items = []
        if not found:
            items.append(Item('note', tr('{0} is not installed. Install it, or pick its program below.').format(emu.name)))
        items.append(Item('page', tr('Game folders'), lambda: tr('{0} folders').format(len(L.gstore.paths(emu.id))),
                          icon='folder', page=lambda: folders_page(L, emu)))
        if emu.needs_bios:
            items.append(Item('page', tr('BIOS'), lambda: tr('Ready') if bios.has_bios(L.gstore, emu, found) else tr('Missing'),
                              icon='key', page=lambda: bios_page(L, emu)))
        items.append(Item('page', tr('Controller'), controller_summary, icon='gamepad',
                          page=lambda: controller_page(L, emu)))
        items.append(Item('header', tr('Options')))
        for s in emu.settings:
            if s.kind == 'choice':
                items.append(Item('page', s.label,
                                  lambda s=s: s.label_of(L.gstore.setting(emu.id, s.key, s.default)),
                                  icon='tune', page=lambda s=s: choice_page(L, emu, s)))
        items.append(Item('header', tr('Program')))
        if found:
            items.append(Item('action', tr('Open {0}').format(emu.name), tr('Its own window'), icon='open',
                              on=lambda: open_emulator(L, emu, found)))
        items.append(Item('page', tr('Use another program'),
                          lambda: _short(L.gstore.emulator(emu.id).get('command')) or tr('Automatic'),
                          icon='apps', page=lambda: program_page(L, emu)))
        return items
    return Page(emu.name, desc=emu.platform, build=build)


def controller_summary():
    names = controllers.pads()
    return (names[0] + (f' +{len(names) - 1}' if len(names) > 1 else '')) if names else tr('No controller')


def controller_page(L, emu):
    def flip(key, default):
        L.gstore.set_setting(emu.id, key, not L.gstore.setting(emu.id, key, default))

    def now():
        try:
            n = launch.setup_controllers(emu, L.gstore)
        except Exception as e:
            print(f'[games] controller setup: {e}')
            text = tr('Could not set up {0}').format(emu.name)
        else:
            missing = not n and not detect.find(emu, L.gstore.emulator(emu.id).get('command'))
            text = tr('Controller set up') if n else \
                tr('{0} not installed').format(emu.name) if missing else tr('No controller found')
        L.toast(text, 'gamepad', 3500)

    def toggle(key, default, title, sub):
        return Item('toggle', title, sub, icon='gamepad', value=lambda: L.gstore.setting(emu.id, key, default),
                    on=lambda: flip(key, default))
    def build():
        items = [toggle('pad_auto', True, tr('Set up automatically'), tr('Uses the controller as it is'))]
        if emu.vibration_toggle:
            items.append(toggle('pad_rumble', True, tr('Vibration'), None))
        items += [toggle('pad_swap', False, tr('Swap A and B'), tr('For the Nintendo layout')),
                  Item('action', tr('Set up now'), icon='refresh', on=now),
                  Item('header', tr('Players'))]
        pads = controllers.pads()
        return items + [Item('info', tr('Player {0}').format(i + 1), pads[i] if i < len(pads) else tr('No controller'),
                             icon='gamepad') for i in range(emu.players)]
    return Page(tr('Controller'), desc=tr('Buttons are set up for you each time a game starts.'), build=build)


def open_emulator(L, emu, found):
    argv = list(found.argv) + ([found.flatpak] if found.flatpak else [])
    L.panel.close(silent=True)
    L.games.hide()
    L.launch_entry({'name': emu.name, 'path': ' '.join(shlex.quote(a) for a in argv), 'category': 'Games'})


def choice_page(L, emu, s):
    def pick(v):
        L.gstore.set_setting(emu.id, s.key, v)
    return Page(s.label, build=lambda: [
        Item('radio', label, value=(lambda v=v: L.gstore.setting(emu.id, s.key, s.default) == v),
             on=(lambda v=v: pick(v))) for v, label in s.options])


def program_page(L, emu):
    def use(command):
        L.gstore.set_command(emu.id, command)
        L.emulators_changed()

    def pick(path):
        use(str(path))
        L.panel.pop()

    return Page(tr('Use another program'), build=lambda: [
        Item('action', tr('Choose a file'), tr('An app, a script or an AppImage'), icon='folder',
             on=lambda: L.panel.push(browser_page(L, Path.home(), 'file', pick, None, tr('Choose a program')))),
        Item('action', tr('Automatic'), tr('Find it on its own'), icon='refresh',
             on=lambda: use('')),
    ])


# ====================================================================== folders
def folders_page(L, emu):
    def add(path):
        L.gstore.add_path(emu.id, path)
        L.panel.pop()
        L.glib.refresh(L.games_changed)

    def build():
        items = [Item('action', tr('Add a folder'), tr('Subfolders are searched too'), icon='add',
                      on=lambda: L.panel.push(browser_page(L, Path.home(), 'folder', add, None,
                                                           tr('Choose the folder with the games'))))]
        for p, rec in L.gstore.paths(emu.id):
            items.append(Item('page', _short(p), tr('With subfolders') if rec else tr('This folder only'), icon='folder',
                              page=lambda p=p: folder_page(L, emu, p)))
        return items
    return Page(tr('Game folders'), build=build)


def folder_page(L, emu, path):
    def rec():
        return dict(L.gstore.paths(emu.id)).get(path, True)

    def remove():
        L.gstore.remove_path(emu.id, path)
        L.panel.pop()
        L.glib.refresh(L.games_changed)

    if path in L.gstore.own_roms(emu.id):
        return Page(_short(path), desc=tr('Put the games here'), build=lambda: [
            Item('info', tr('Subfolders are searched too'), None, icon='folder')])
    return Page(_short(path), build=lambda: [
        Item('toggle', tr('Search subfolders'), icon='folder', value=rec,
             on=lambda: (L.gstore.toggle_recursive(emu.id, path), L.glib.refresh(L.games_changed))),
        Item('action', tr('Remove folder'), tr('Does not delete any file'), icon='delete', danger=True, on=remove),
    ])


# ====================================================================== BIOS
def bios_page(L, emu):
    def imported(path):
        L.panel.pop()
        try:
            kept = bios.import_bios(L.gstore, emu, path)
        except Exception as e:
            print(f'[games] BIOS import: {e}')
            kept = []
        if kept:
            L.forget_notice(f'bios-{emu.id}')
        L.toast(tr('BIOS added') if kept else tr('No BIOS in that file'), 'key' if kept else 'info', 3500)

    def folder(path):
        L.gstore.set_setting(emu.id, 'bios', str(path))
        L.panel.pop()
        if emu.bios_files(path):
            L.forget_notice(f'bios-{emu.id}')
        L.toast(tr('BIOS folder set') if emu.bios_files(path) else tr('No BIOS in that folder'), 'key', 3500)

    def download(url):
        if biosfetch.valid(url):
            L.fetch_bios(emu, url, then=L.panel.refresh)
        else:
            L.toast(tr('Not a web address'), 'info', 3500)

    found = detect.find(emu)

    def build():
        items = [Item('info', tr('Status'), tr('Ready') if bios.has_bios(L.gstore, emu, found) else tr('Missing'),
                      icon='key')]
        items += [
            Item('action', tr('Add a file or zip'), tr('A BIOS file, or a zip with it'), icon='add',
                 on=lambda: L.panel.push(browser_page(L, Path.home(), 'file', imported, None, tr('Choose the BIOS')))),
            Item('action', tr('Use a folder'), lambda: _short(L.gstore.setting(emu.id, 'bios') or '') or tr('Not set'),
                 icon='folder', on=lambda: L.panel.push(browser_page(L, Path.home(), 'folder', folder, None,
                                                                     tr('Choose the BIOS folder')))),
            Item('action', tr('Download from a URL'), tr('A file, a zip or a GitHub folder'), icon='download',
                 on=lambda: L.panel.text_input(tr('BIOS address'), 'https://', download)),
        ]
        return items
    return Page(tr('BIOS'), desc=tr('{0} needs a BIOS file from your own console.').format(emu.platform), build=build)


# ====================================================================== file browser
def browser_page(L, start, mode, on_pick, exts=None, title=''):
    """A list of folders to walk through with the remote. mode: 'folder' or 'file'."""
    state = {}
    page = Page(title or tr('Choose'), desc=None)

    def read(cwd):
        """(folders outside, [(name, path, size or None if it is a folder)]); no list if it cannot be read."""
        mounts = _mounts() if cwd == Path.home() else []
        try:
            entries = sorted(os.scandir(cwd), key=lambda e: e.name.lower())
        except OSError:
            return mounts, None
        found = []
        for e in entries:
            if e.name.startswith('.'):
                continue
            try:
                if e.is_dir():
                    found.append((e.name, e.path, None))
                elif mode == 'file' and (not exts or e.name.lower().endswith(tuple(exts))):
                    found.append((e.name, e.path, _size_text(e)))
            except OSError:
                pass
        return mounts, found

    def go(path):
        cwd = Path(path)
        asked = object()
        state.update(cwd=cwd, asked=asked, read=None)
        page.idx = 0
        page.scroll = 0.0

        def done(answer):
            if state['asked'] is asked:         # not of a folder already left
                state['read'] = answer or ([], None)
                sysset._refresh_if_top(L, page)
        sysset._bg(lambda: read(cwd), done)     # a network or sleeping disk may take long to answer

    def build():
        cwd = state['cwd']
        page.desc = _short(cwd)
        items = []
        if mode == 'folder':
            items.append(Item('action', tr('Use this folder'), _short(cwd), icon='check', on=lambda: on_pick(cwd)))
        if cwd.parent != cwd:
            items.append(Item('action', tr('Up'), _short(cwd.parent), icon='arrow_back', on=lambda: go(cwd.parent)))
        if state['read'] is None:
            return items + [sysset._loading()]
        mounts, entries = state['read']
        for extra in mounts:
            items.append(Item('action', extra.name, str(extra), icon='folder', on=lambda extra=extra: go(extra)))
        if entries is None:
            return items + [Item('note', tr('Cannot open this folder'))]
        for name, path, size in entries:
            if size is None:
                items.append(Item('action', name, icon='folder', on=lambda p=path: go(p)))
            else:
                items.append(Item('action', name, size, icon='apps', on=lambda p=path: on_pick(Path(p))))
        return items
    go(start)
    page.build = build
    page.refresh()
    return page


def _mounts():
    user = os.environ.get('USER') or Path.home().name
    out = []
    for base in (Path('/media') / user, Path('/run/media') / user, Path('/mnt')):
        try:
            out += [base / n for n in sorted(os.listdir(base)) if (base / n).is_dir()]
        except OSError:
            pass
    return out


def _size_text(entry):
    try:
        n = entry.stat().st_size
    except OSError:
        return ''
    return f'{n / 1e9:.1f} GB' if n >= 1e9 else f'{n / 1e6:.0f} MB' if n >= 1e6 else f'{max(1, n // 1000)} KB'


# ====================================================================== one game
def game_page(L, game):
    def cover(path):
        L.panel.pop()
        L.set_game_cover(game, path)

    return Page(game['title'], desc=f"{game['platform']}  ·  {_short(game['path'])}", build=lambda: [
        Item('action', tr('Play'), icon='play', on=lambda: (L.panel.close(silent=True), L.play_game(game))),
        Item('toggle', tr('Favorite'), icon='star', value=lambda: L.gstore.is_favorite(game['path']),
             on=lambda: L.toggle_game_favorite(game)),
        Item('info', tr('Time played'), lambda: playtime.summary(L.gstore, game['path']), icon='timer'),
        Item('header', tr('Settings')),
        Item('page', tr('{0} settings').format(EMULATORS[game['emu']].name), tr('Video, language, controller'),
             icon='tune', page=lambda: emulator_page(L, EMULATORS[game['emu']])),
        Item('page', tr('Game options'), tr('Only for this game'), icon='tune', page=lambda: game_options_page(L, game)),
        Item('header', tr('Cover')),
        Item('action', tr('Search for a cover'), tr('Type a name and pick one'), icon='search',
             on=lambda: L.panel.text_input(tr('Cover name'), game['title'].lower(),
                                           lambda text: L.search_game_cover(game, text))),
        Item('action', tr('Choose a cover'), tr('An image from this computer'), icon='image',
             on=lambda: L.panel.push(browser_page(L, Path.home(), 'file', cover,
                                                  ('.png', '.jpg', '.jpeg', '.webp'), tr('Choose an image')))),
        Item('action', tr('Find the cover again'), icon='refresh', on=lambda: L.fetch_game_covers([game], force=True)),
    ])


def game_options_page(L, game):
    emu = EMULATORS[game['emu']]

    def current(s):
        mine = L.gstore.game_settings(game['path'])
        if s.key in mine:
            return s.label_of(mine[s.key])
        return tr('Same as {0}').format(emu.name)

    def pick(s):
        def build():
            items = [Item('radio', tr('Same as {0}').format(emu.name),
                          value=lambda: s.key not in L.gstore.game_settings(game['path']),
                          on=lambda: L.gstore.set_game_setting(game['path'], s.key, None))]
            items += [Item('radio', label, value=(lambda v=v: L.gstore.game_settings(game['path']).get(s.key, object()) == v),
                           on=(lambda v=v: L.gstore.set_game_setting(game['path'], s.key, v))) for v, label in s.options]
            return items
        return Page(s.label, build=build)

    return Page(tr('Game options'), build=lambda: [
        Item('page', s.label, lambda s=s: current(s), icon='tune', page=lambda s=s: pick(s))
        for s in emu.settings if s.kind == 'choice'])
