"""Telling that a game did not start: its emulator leaves at once, says so in its
output, or never gets to load the disc. The output also tells the code of the game."""
import re
import time

EARLY_S = 20            # an emulator that leaves by itself this soon never ran the game
WATCH_S = 45            # how long its output is read for a start that failed
CODE_S = 600            # and for the code of the game: a busy disk takes its time


class Watch:
    def __init__(self, emu, log):
        self.emu, self.log = emu, log
        self.started = time.monotonic()
        self.code = ''          # as the emulator knows the game, once it has said it
        self._read, self._text, self._begun, self._loaded = 0, '', None, False

    def early(self):
        return time.monotonic() - self.started < EARLY_S

    def over(self):
        waiting = self.emu.boot_code and not self.code
        return time.monotonic() - self.started > (CODE_S if waiting else WATCH_S)

    def failed(self):
        """Whether the output so far shows that the game did not start."""
        try:
            with open(self.log, 'rb') as f:
                f.seek(self._read)
                new = f.read(1 << 20)
        except OSError:
            return False
        self._read += len(new)
        # the end of the last piece again: a line may have been cut in two
        text = self._text + new.decode('utf-8', 'replace')
        self._text = text[-500:]
        found = re.search(self.emu.boot_code, text) if self.emu.boot_code and not self.code else None
        if found:
            self.code = found.group(1)
        if time.monotonic() - self.started > WATCH_S:
            return False
        if self.emu.boot_error and re.search(self.emu.boot_error, text):
            return True
        if not self.emu.boot_steps or self._loaded:
            return False
        begin, done, seconds = self.emu.boot_steps
        if re.search(done, text):
            self._loaded = True
        elif self._begun is None and re.search(begin, text):
            self._begun = time.monotonic()
        return not self._loaded and self._begun is not None and time.monotonic() - self._begun > seconds
