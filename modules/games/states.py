"""The save states of a game: which slots have one, which is the latest and what they look like."""
import shutil
import time
from pathlib import Path

from modules.games import paths
from modules.games.emulators import EMULATORS

PICTURE_SLACK_S = 30            # a screenshot further than this from its state is of another one
SHOT_WAIT_S = 8
SAVE_TRIES = 5                  # PlayStation emulators refuse while the game writes its memory card
SAVE_WAIT_S = 3                 # for an emulator to begin writing the state
WRITE_WAIT_S = 20               # and to finish it, with the disk busy
KEY_GAP_S = 0.25


def saved(home, game):
    """{slot: (file, time it was saved)} of the slots that hold a state."""
    emu = EMULATORS[game['emu']]
    out = {}
    for slot in range(1, emu.slots + 1):
        try:
            file = emu.state_file(home, game, slot)
            if file:
                out[slot] = (file, file.stat().st_mtime)
        except OSError as e:
            print(f'[games] state of slot {slot}: {e}')
    return out


def latest(home, game):
    """(slot, file, time) of the state saved last, or None."""
    found = saved(home, game)
    if not found:
        return None
    slot = max(found, key=lambda n: found[n][1])
    return (slot, *found[slot])


def picture_file(home, game, slot):
    """Where the screenshot of a slot is kept, for emulators whose states carry none."""
    emu = EMULATORS[game['emu']]
    # the disc code when there is one: many games are in a file called game.iso
    name = game.get('id') or Path(game['path']).stem
    return paths.saves_dir(home, emu) / 'thumbs' / f'{name}.{slot}.png'


def picture(home, game, slot, file):
    """What the state in `file` looks like: PNG bytes, (width, height, RGBA) or None."""
    try:
        inside = EMULATORS[game['emu']].state_picture(file)
        if inside:
            return inside
        shot = picture_file(home, game, slot)
        if shot.is_file() and abs(shot.stat().st_mtime - file.stat().st_mtime) <= PICTURE_SLACK_S:
            return shot.read_bytes()
    except Exception as e:                      # a picture is never worth more than the game
        print(f'[games] picture of slot {slot}: {e}')
    return None


def _stamp(home, game, slot):
    try:
        file = EMULATORS[game['emu']].state_file(home, game, slot)
        if file:
            st = file.stat()
            return file, st.st_mtime_ns, st.st_size
    except OSError:
        pass
    return None


def _written(home, game, slot, before):
    """Wait for a state other than `before`, whole. Whether it came."""
    emu = EMULATORS[game['emu']]
    end, last = time.monotonic() + SAVE_WAIT_S, None
    while time.monotonic() < end:
        now = _stamp(home, game, slot)
        if now and now != before:
            if last is None:
                end = time.monotonic() + WRITE_WAIT_S
            try:
                if now == last and now[2] and emu.state_whole(now[0]):
                    return True
            except OSError:
                pass                            # the emulator is putting it in its place: look again
            last = now
        time.sleep(KEY_GAP_S)
    return False


def save(home, game, slot, script, press, stop):
    """Save a state, making sure of it: the emulator may refuse, and the file takes a while.
    script(again): the keys to press, the first time and after it. `stop`, an event, is set when
    the user wants something else: the save ends, with its picture, but is not tried again.
    Whether the state is there, None when there is no telling. Its picture is taken too."""
    emu = EMULATORS[game['emu']]
    blind = emu.needs_code and not game.get('id')
    before = _stamp(home, game, slot)
    for attempt in range(SAVE_TRIES):
        if attempt and stop.is_set():
            break
        for keys in script(attempt > 0):
            press(*keys)
            time.sleep(KEY_GAP_S)
        if blind:
            return None
        if _written(home, game, slot, before):
            for _ in range(2):
                if take_picture(home, game, slot, press, SHOT_WAIT_S / 2) or stop.is_set():
                    break
            return True
    return False


def take_picture(home, game, slot, press, wait=SHOT_WAIT_S):
    """Right after saving a state: have the emulator take a screenshot and keep it for the
    slot. `press` sends a key. Whether there is one: some states carry their own picture."""
    emu = EMULATORS[game['emu']]
    if emu.shot_key is None:
        return True
    folder, target = emu.shots_dir(home), picture_file(home, game, slot)
    try:
        target.unlink(missing_ok=True)                  # never the picture of the state before
        before = set(folder.rglob('*.png'))
        press(emu.shot_key)
        end, size = time.monotonic() + wait, -1
        while time.monotonic() < end:
            time.sleep(KEY_GAP_S)
            new = sorted(set(folder.rglob('*.png')) - before)
            if not new:
                continue
            now = new[-1].stat().st_size
            if now and now == size:                     # it has finished writing it
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(new[-1], target)
                return True
            size = now
    except OSError as e:
        print(f'[games] screenshot: {e}')
    return False
