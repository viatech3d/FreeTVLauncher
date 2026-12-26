"""What the user chose for the games: emulators, folders, favourites and time played."""
import json
import os
import threading
import time
from pathlib import Path

from modules.games import paths
from modules.games.controllers import PAUSE_BUTTONS
from modules.games.emulators import EMULATORS

PLAIN = {'command': '', 'paths': [], 'settings': {}}
RETRY_S = 2                     # between tries of a file the disk did not give


def config_dir():
    base = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config')
    return base / 'FreeTVLauncher'


class Store:
    def __init__(self, directory=None, home=None):
        self.dir = Path(directory) if directory else config_dir()
        # the launcher's folder holds roms, bios and saves; tests give their own
        self.home = Path(home) if home else (paths.launcher_home(self.dir) if not directory else self.dir / 'launcher')
        self.file = self.dir / 'games.json'
        self.stats_file = self.dir / 'games_stats.json'
        self.lock = threading.RLock()
        self._unread = {}               # file the disk did not give -> when it was last tried
        self._held = {self.file: {'frontend': True, 'emulators': {}}, self.stats_file: {}}
        for file, default in self._held.items():
            self._held[file] = self._read(file, default)

    @property
    def data(self):
        return self._get(self.file)

    @property
    def stats(self):
        return self._get(self.stats_file)

    def _get(self, file):
        """What a file has. One the disk did not give is tried again, and then wins over
        what was changed meanwhile, which started from nothing."""
        if file in self._unread:
            with self.lock:
                if time.monotonic() - self._unread.get(file, float('inf')) >= RETRY_S:
                    self._held[file] = self._read(file, self._held[file])
        return self._held[file]

    def _read(self, path, default):
        """What was saved; a damaged file is kept aside, or the next save would replace it."""
        self._unread.pop(path, None)
        try:
            # surrogateescape: the names of files may be in any encoding
            data = json.loads(Path(path).read_text(encoding='utf-8', errors='surrogateescape'))
            if not isinstance(data, dict):
                raise ValueError('not an object')
            return data
        except FileNotFoundError:
            return default
        except OSError as e:            # it may be whole: neither moved nor written over
            print(f'[games] could not read {path.name}: {e}')
            self._unread[path] = time.monotonic()
            return default
        except ValueError as e:
            print(f'[games] {path.name} is damaged: {e}')
            try:
                os.replace(path, f'{path}.corrupt')
            except OSError as e:
                print(f'[games] could not keep {path.name} aside: {e}')
            return default

    def _write(self, path, data):
        if path in self._unread:
            print(f'[games] {path.name} not saved: the one on the disk could not be read')
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            paths.write_whole(path, json.dumps(data, indent=1, ensure_ascii=False).encode('utf-8', 'surrogateescape'))
        except OSError as e:
            print(f'[games] could not save {path.name}: {e}')

    def save(self):
        with self.lock:
            self._write(self.file, self.data)

    def save_stats(self):
        with self.lock:
            self._write(self.stats_file, self.stats)

    # ------------------------------------------------------------------ switch
    @property
    def frontend(self):
        return bool(self.data.get('frontend', True))

    @frontend.setter
    def frontend(self, on):
        self.data['frontend'] = bool(on)
        self.save()

    @property
    def layout(self):
        """'auto', 'xbox', 'playstation' or 'nintendo': the buttons drawn on the games screen."""
        v = self.data.get('layout', 'auto')
        return v if v in ('auto', 'xbox', 'playstation', 'nintendo') else 'auto'

    @layout.setter
    def layout(self, v):
        self.data['layout'] = v
        self.save()

    @property
    def style(self):
        """The look of the games screen."""
        return self.data.get('style', 'graphite')

    @style.setter
    def style(self, v):
        self.data['style'] = v
        self.save()

    @property
    def pause_button(self):
        """What opens the pause menu in every game: a key of controllers.PAUSE_BUTTONS."""
        v = self.data.get('pause_button')
        return v if v in PAUSE_BUTTONS else 'start+select'

    @pause_button.setter
    def pause_button(self, v):
        self.data['pause_button'] = v
        self.save()

    # ------------------------------------------------------------------ emulators
    def emulator(self, eid):
        with self.lock:
            e = self.data.setdefault('emulators', {}).setdefault(eid, {})
            for k, v in PLAIN.items():
                e.setdefault(k, type(v)())
            return e

    def own_roms(self, eid):
        """The emulator's folders inside the launcher."""
        return [paths.roms(self.home, s) for s in EMULATORS[eid].systems]

    def paths(self, eid):
        """[(folder, with subfolders)]: the launcher's own roms folders, then any the user added."""
        out = [(p, True) for p in self.own_roms(eid)]
        out += [(Path(os.path.expanduser(p['path'])), bool(p.get('recursive', True)))
                for p in self.emulator(eid)['paths'] if p.get('path')]
        seen, uniq = set(), []
        for p, rec in out:
            if str(p) not in seen:
                seen.add(str(p))
                uniq.append((p, rec))
        return uniq

    def add_path(self, eid, path, recursive=True):
        path = str(path)
        e = self.emulator(eid)
        if any(p['path'] == path for p in e['paths']):
            return False
        e['paths'].append({'path': path, 'recursive': recursive})
        self.save()
        return True

    def remove_path(self, eid, path):
        e = self.emulator(eid)
        e['paths'] = [p for p in e['paths'] if p['path'] != str(path)]
        self.save()

    def toggle_recursive(self, eid, path):
        for p in self.emulator(eid)['paths']:
            if p['path'] == str(path):
                p['recursive'] = not p.get('recursive', True)
        self.save()

    def setting(self, eid, key, default=None):
        return self.emulator(eid)['settings'].get(key, default)

    def set_setting(self, eid, key, value):
        self.emulator(eid)['settings'][key] = value
        self.save()

    def set_command(self, eid, command):
        self.emulator(eid)['command'] = command
        self.save()

    # ------------------------------------------------------------------ stats
    def _game(self, path):
        return self.stats.setdefault(str(path), {})

    def is_favorite(self, path):
        return bool(self.stats.get(str(path), {}).get('fav'))

    def toggle_favorite(self, path):
        g = self._game(path)
        g['fav'] = not g.get('fav', False)
        self.save_stats()
        return g['fav']

    def played(self, path):
        return self.stats.get(str(path), {}).get('seconds', 0)

    def plays(self, path):
        """Times it has been started. Games played before this was counted have at least one."""
        g = self.stats.get(str(path), {})
        return g.get('plays', 1 if g.get('seconds') else 0)

    def count_play(self, path, n=1):
        """n=-1 takes back a start that came to nothing."""
        plays = max(0, self.plays(path) + n)
        self._game(path)['plays'] = plays
        self.save_stats()

    def last_played(self, path):
        return self.stats.get(str(path), {}).get('last', 0)

    def started(self, path):
        g = self._game(path)
        g['last'] = int(time.time())
        self.save_stats()

    def add_time(self, path, seconds):
        g = self._game(path)
        g['seconds'] = g.get('seconds', 0) + max(0, int(seconds))
        self.save_stats()

    def game_settings(self, path):
        """Options set for this game alone; they win over the emulator's."""
        return dict(self.stats.get(str(path), {}).get('settings', {}))

    def set_game_setting(self, path, key, value):
        g = self._game(path).setdefault('settings', {})
        if value is None:
            g.pop(key, None)
        else:
            g[key] = value
        self.save_stats()

    def slot(self, path):
        return int(self.stats.get(str(path), {}).get('slot', 1))

    def set_slot(self, path, slot):
        self._game(path)['slot'] = int(slot)
        self.save_stats()

    def code(self, path):
        """The code its emulator gave the game: what its save states are named after."""
        return self.stats.get(str(path), {}).get('code', '')

    def set_code(self, path, code):
        if code != self.code(path):
            self._game(path)['code'] = code
            self.save_stats()

    def cover_choice(self, path):
        return self.stats.get(str(path), {}).get('cover')

    def set_cover(self, path, image):
        self._game(path)['cover'] = image
        self.save_stats()
