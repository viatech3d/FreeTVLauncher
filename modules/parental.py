"""Parental control: a PIN asked at startup, with a security question to recover it.

Three files of the data folder, only readable by the user:
- parental_control.json: the PIN and the answer, sealed. The one that counts.
- parental_control.bak.json: its copy, for when it is damaged or gone.
- parental_attempts.json: the wrong attempts and the wait they cost.
"""
import hashlib
import hmac
import json
import math
import os
import re
import stat
import time
from pathlib import Path

ROUNDS = 200_000
WAITS = {5: 30, 6: 60, 7: 300, 8: 900}      # wrong attempts in a row -> seconds to wait
FIRST_WAIT, LAST_WAIT = min(WAITS), max(WAITS)
ATTEMPTS_SIZE = 512                         # bytes of its file, always the same: filled with spaces
MISSING, DAMAGED, GOOD = 'missing', 'damaged', 'good'


def _digest(text, salt):
    return hashlib.pbkdf2_hmac('sha256', text.encode(), bytes.fromhex(salt), ROUNDS).hex()


def _seal(text):
    salt = os.urandom(16).hex()
    return {'salt': salt, 'hash': _digest(text, salt)}


def _matches(text, sealed):
    return bool(sealed) and hmac.compare_digest(_digest(text, sealed['salt']), sealed['hash'])


def _normalize(answer):
    return ' '.join(answer.split()).casefold()


# ====================================================================== files
def _is_sealed(value):
    return isinstance(value, dict) and all(
        isinstance(value.get(key), str) and re.fullmatch(f'[0-9a-f]{{{size}}}', value[key])
        for key, size in (('salt', 32), ('hash', 64)))


def _is_whole(data):
    return (isinstance(data, dict) and isinstance(data.get('enabled'), bool)
            and type(data.get('question')) is int and data['question'] >= 0
            and _is_sealed(data.get('pin')) and _is_sealed(data.get('answer')))


def _read(path, valid):
    """(state, content) of a JSON file."""
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return MISSING, None
    except (OSError, ValueError, RecursionError):
        return DAMAGED, None
    return (GOOD, data) if valid(data) else (DAMAGED, None)


def _remove(path):
    try:
        path.unlink(missing_ok=True)
    except OSError as e:
        print(f"[parental] {path.name}: {e}")


def _prepare(path, text):
    """The new content, whole on the disk, next to the file it will replace."""
    tmp = path.with_suffix('.tmp')
    tmp.unlink(missing_ok=True)         # left by a power cut
    try:
        with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w', encoding='utf-8') as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())        # before the rename: a power cut could leave it empty
    except OSError:
        _remove(tmp)
        raise
    return tmp


def _put(tmp, path):
    try:
        os.replace(tmp, path)
    except OSError:
        _remove(tmp)
        raise
    try:                                # the rename too, before the next one
        folder = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(folder)
        finally:
            os.close(folder)
    except OSError as e:                # it is done, only not known to be on the disk yet
        print(f"[parental] {path.parent.name}: {e}")


def _overwrite(path, content):
    """In its place, for when the disk has no room for another file.

    What it had stays valid until the new content goes over it: spaces make it
    longer first, and it is only cut at the end."""
    fd = os.open(path, os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise OSError(f'{path.name} is not a file')
        os.fchmod(fd, 0o600)
        for part, at in ((b' ' * (len(content) - info.st_size), info.st_size), (content, 0)):
            if os.pwrite(fd, part, at) != len(part):
                raise OSError(f'{path.name} written in part')
        if info.st_size > len(content):
            os.ftruncate(fd, len(content))
        os.fsync(fd)
    finally:
        os.close(fd)


# ====================================================================== attempts
def _uptime():
    """Seconds since the computer started, asleep or not: nobody can change it."""
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def _boot_id():
    try:
        return Path('/proc/sys/kernel/random/boot_id').read_text(encoding='ascii').strip()
    except (OSError, ValueError):
        return ''                       # not known: as if it was another start


def _wait_for(fails):
    return WAITS[min(fails, LAST_WAIT)] if fails >= FIRST_WAIT else 0


def _are_attempts(data):
    def number(value):
        try:
            return type(value) in (int, float) and math.isfinite(value)
        except OverflowError:
            return False

    def counter(value):
        return (isinstance(value, dict) and type(value.get('fails')) is int and value['fails'] >= 0
                and 'until' in value and (value['until'] is None or number(value['until'])))
    return (isinstance(data, dict) and isinstance(data.get('boot'), str)
            and all(counter(data.get(kind)) for kind in Attempts.KINDS))


class Attempts:
    """Wrong attempts in a row, of the PIN and of the answer, and the wait of each.

    They outlive the launcher and the computer. The waits are measured with the
    time since the computer started; after a restart, one not finished begins again."""
    KINDS = ('pin', 'answer')

    def __init__(self, path):
        self.path = path
        self._boot = _boot_id()
        state, data = _read(path, _are_attempts)
        now = _uptime()
        self._count = {}
        for kind in self.KINDS:
            if state == GOOD:
                fails, until = min(data[kind]['fails'], LAST_WAIT), data[kind]['until']
            else:
                fails, until = (0, None) if state == MISSING else (FIRST_WAIT, math.inf)
            wait = _wait_for(fails)
            if not wait:
                until = None
            elif until is not None and (not self._boot or state != GOOD or data['boot'] != self._boot
                                        or until - now > wait):
                until = now + wait
            self._count[kind] = {'fails': fails, 'until': until}
        if state != MISSING and data != self._content():
            self._save()

    def reserve(self):
        """Its place on the disk, taken before it is needed: a full one can still be overwritten."""
        try:
            if os.lstat(self.path).st_size == ATTEMPTS_SIZE:
                return
        except OSError:
            pass
        self._save()

    def _content(self):
        return {'boot': self._boot, **self._count}

    def _save(self):
        text = json.dumps(self._content()).ljust(ATTEMPTS_SIZE)
        try:
            _put(_prepare(self.path, text), self.path)
        except OSError as e:
            print(f"[parental] attempts not replaced: {e}")
            try:
                _overwrite(self.path, text.encode())
            except OSError as e:        # still counted, until the launcher ends
                print(f"[parental] attempts not saved: {e}")

    def wait(self, kind):
        """Whole seconds left, 0 if there is no wait."""
        count = self._count[kind]
        if count['until'] is None:
            return 0
        left = count['until'] - _uptime()
        if left > 0:
            return min(math.ceil(left), _wait_for(count['fails']))
        count['until'] = None           # noted: a restart must not begin it again
        self._save()
        return 0

    def left(self, kind):
        """Attempts before the next wait, 0 during one."""
        return 0 if self.wait(kind) else max(1, FIRST_WAIT - self._count[kind]['fails'])

    def fail(self, kind):
        fails = min(self._count[kind]['fails'] + 1, LAST_WAIT)
        wait = _wait_for(fails)
        self._count[kind] = {'fails': fails, 'until': _uptime() + wait if wait else None}
        self._save()

    def clear(self, *kinds):
        if any(self._count[kind]['fails'] for kind in kinds):
            for kind in kinds:
                self._count[kind] = {'fails': 0, 'until': None}
            self._save()


# ====================================================================== parental control
class ParentalControl:
    def __init__(self, data_dir):
        self.path = Path(data_dir) / 'parental_control.json'
        self.copy = self.path.with_suffix('.bak.json')
        self._data = {}
        self._damaged = False
        self._load()
        self._attempts = Attempts(self.path.with_name('parental_attempts.json'))
        if self._data:
            self._attempts.reserve()

    def _load(self):
        state, data = _read(self.path, _is_whole)
        copy_state, copy = _read(self.copy, _is_whole)
        if state == GOOD:
            self._data = data
            if copy != data:
                try:
                    _put(_prepare(self.copy, json.dumps(data)), self.copy)
                except OSError as e:
                    print(f"[parental] copy not saved: {e}")
                    if copy_state == GOOD:
                        _remove(self.copy)      # it would bring an old PIN back
        elif copy_state == GOOD:
            print(f"[parental] {self.path.name} {state}: its copy is used")
            self._data = copy
            try:
                _put(_prepare(self.path, json.dumps(copy)), self.path)
            except OSError as e:
                print(f"[parental] not restored: {e}")
        elif DAMAGED in (state, copy_state):    # there was a PIN: it stays locked
            print(f"[parental] {self.path.name} {state}, its copy {copy_state}")
            self._damaged = True

    def _save(self, data):
        """OSError if it could not be saved: then nothing has changed.

        Both files are whole on the disk before either is replaced, so a full disk
        is found out in time. The copy goes first: whenever the power is cut, it is
        never older than the file."""
        if self._damaged:
            raise PermissionError(f'{self.path.name} is damaged')
        copy = _prepare(self.copy, json.dumps(data))
        try:
            new = _prepare(self.path, json.dumps(data))
        except OSError:
            _remove(copy)
            raise
        try:
            _put(copy, self.copy)
        except OSError:
            _remove(new)
            raise
        try:
            _put(new, self.path)
        except OSError:
            self._undo_copy()
            raise
        self._data = data

    def _undo_copy(self):
        """The file was not changed: the copy goes back to what it says."""
        if not self._data:
            _remove(self.copy)
            return
        try:
            _put(_prepare(self.copy, json.dumps(self._data)), self.copy)
        except OSError as e:
            print(f"[parental] copy not saved: {e}")
            if _read(self.path, _is_whole)[1] == self._data:
                _remove(self.copy)

    @property
    def is_damaged(self):
        """There was a PIN, but it cannot be read: locked, and nothing opens it."""
        return self._damaged

    @property
    def is_configured(self):
        return self._damaged or 'pin' in self._data

    @property
    def is_enabled(self):
        return self._damaged or self._data.get('enabled', False)

    @property
    def question(self):
        return self._data.get('question', 0)

    def set_pin(self, pin, question, answer):
        """OSError if it could not be saved: the PIN is still the one of before."""
        self._save({'enabled': True, 'pin': _seal(pin), 'question': question,
                    'answer': _seal(_normalize(answer))})
        self._attempts.reserve()

    def enable(self, on=True):
        """OSError if it could not be saved: it stays as it was."""
        if self._data or self._damaged:
            self._save({**self._data, 'enabled': bool(on)})

    def disable(self):
        self.enable(False)

    def _verify(self, kind, text, clears):
        """A wrong one is on the disk before anybody hears of it. During a wait
        nothing is checked nor counted."""
        if not self._data or self._attempts.wait(kind):
            return False
        if _matches(text, self._data[kind]):
            self._attempts.clear(*clears)
            return True
        self._attempts.fail(kind)
        return False

    def verify_pin(self, pin):
        return self._verify('pin', pin, ('pin',))

    def verify_answer(self, answer):
        return self._verify('answer', _normalize(answer), ('pin', 'answer'))

    def pin_wait(self):
        """Seconds until the PIN can be tried again, 0 if it can now."""
        return self._attempts.wait('pin')

    def answer_wait(self):
        """The same for the security answer."""
        return self._attempts.wait('answer')

    def pin_attempts_left(self):
        """Wrong PINs before the next wait, 0 during one."""
        return self._attempts.left('pin')

    def answer_attempts_left(self):
        return self._attempts.left('answer')

    def note_waits(self):
        """On leaving: the waits that ended are noted, so they are not repeated."""
        self.pin_wait()
        self.answer_wait()
