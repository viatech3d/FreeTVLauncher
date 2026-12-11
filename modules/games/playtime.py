"""How long and how many times each game has been played."""
import time

from modules.i18n import tr

SAVE_S = 60         # written this often; longer than a start is watched, so a failed one adds nothing


class Clock:
    """Counts the time one open game is played: not while it is paused or left behind."""

    def __init__(self, store, path):
        self.store, self.path = store, path
        self.seconds, self.playing, self.last = 0.0, True, time.monotonic()

    def tick(self, playing):
        """Call often, with whether the game is being played right now."""
        now = time.monotonic()
        if self.playing:
            self.seconds += now - self.last
        self.last, self.playing = now, playing
        if self.seconds >= SAVE_S:
            self.save()

    def save(self):
        whole = int(self.seconds)
        if whole:
            self.store.add_time(self.path, whole)
            self.seconds -= whole

    def stop(self):
        self.tick(False)
        self.save()


def duration_text(seconds):
    hours, minutes = divmod(int(seconds) // 60, 60)
    if hours:
        return tr('{0} h {1} min').format(hours, minutes)
    return tr('{0} min').format(minutes) if minutes else tr('Less than 1 min')


def times_text(plays):
    if not plays:
        return tr('Never played')
    return tr('Played once') if plays == 1 else tr('Played {0} times').format(plays)


def summary(store, path):
    """One line: times played and time spent."""
    plays = store.plays(path)
    if not plays:
        return times_text(0)
    return f'{times_text(plays)}  ·  {duration_text(store.played(path))}'
