"""Background work of the games screen."""
from PyQt6.QtCore import QObject, QThread, pyqtSignal


class MainCall(QObject):
    """Run a function in the interface thread, whichever thread asks."""
    _call = pyqtSignal(object)

    def __init__(self):
        super().__init__()
        self._call.connect(lambda fn: fn())

    def __call__(self, fn):
        self._call.emit(fn)


class CoverWorker(QThread):
    got = pyqtSignal(str, str)          # game path, image file
    finished_all = pyqtSignal(int)

    def __init__(self, covers, games):
        super().__init__()
        self.covers, self.games = covers, list(games)

    def run(self):
        n = 0
        for game in self.games:
            try:
                file = self.covers.fetch(game)
            except Exception as e:
                print(f"[games] cover {game['title']}: {e}")
                file = None
            if file:
                n += 1
                self.got.emit(game['path'], file)
        self.finished_all.emit(n)


class BiosWorker(QThread):
    done = pyqtSignal(list)             # names saved

    def __init__(self, store, emu, url):
        super().__init__()
        self.store, self.emu, self.url = store, emu, url

    def run(self):
        from modules.games import biosfetch
        try:
            self.done.emit(biosfetch.fetch(self.store, self.emu, self.url))
        except Exception as e:
            print(f'[games] BIOS download: {e}')
            self.done.emit([])
