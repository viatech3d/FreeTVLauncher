"""Parental control: a damaged file keeps the lock, wrong attempts cost a wait, and what is not saved is told."""
import errno
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtWidgets import QApplication, QWidget  # noqa: E402

import FreeTVLauncher as app  # noqa: E402
from modules import parental  # noqa: E402
from modules.atv import settings, store_screen, theme  # noqa: E402
from modules.atv.panel import Item, Page, SidePanel  # noqa: E402
from modules.i18n import tr  # noqa: E402
from modules.parental import ParentalControl  # noqa: E402

qt = QApplication.instance() or QApplication([])
Launcher = app.FreeTVLauncher
FULL = OSError(errno.ENOSPC, 'No space left on device')


class Cut(BaseException):
    """The power goes: nothing in the code can clean up after it."""


class Computer:
    """Its time since it started, and which start it is."""
    def __init__(self):
        self.now, self.boot = 1000.0, 'first'

    def restart(self):
        self.now, self.boot = 20.0, self.boot + '+'


class Faults:
    """Every call that writes to the disk, counted; one of them, or all from it on, fails."""
    CALLS = ('open', 'fsync', 'replace')

    def __init__(self, at=None, error=None, after=False, forever=False):
        self.at, self.error, self.after, self.forever, self.count = at, error, after, forever, 0

    def _wrap(self, real):
        def call(*args, **kwargs):
            self.count += 1
            fails = self.at is not None and (self.count == self.at or self.forever and self.count > self.at)
            if fails and not self.after:
                raise self.error
            result = real(*args, **kwargs)
            if fails:
                raise self.error
            return result
        return call

    def __enter__(self):
        self.patches = [mock.patch.object(os, name, self._wrap(getattr(os, name))) for name in self.CALLS]
        for patch in self.patches:
            patch.start()
        return self

    def __exit__(self, *_):
        for patch in self.patches:
            patch.stop()


class ParentalCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name) / 'data'
        self.folder.mkdir()
        self.computer = Computer()
        for name, value in (('ROUNDS', 5), ('_uptime', lambda: self.computer.now),
                            ('_boot_id', lambda: self.computer.boot)):
            patch = mock.patch.object(parental, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    @property
    def file(self):
        return self.folder / 'parental_control.json'

    @property
    def copy(self):
        return self.folder / 'parental_control.bak.json'

    @property
    def attempts(self):
        return self.folder / 'parental_attempts.json'

    def load(self):
        return ParentalControl(self.folder)

    def with_pin(self, pin='1234', answer='Toby'):
        control = self.load()
        control.set_pin(pin, 2, answer)
        return control

    def assertOpens(self, pin, control=None):
        control = control or self.load()
        self.assertTrue(control.is_configured and control.is_enabled and not control.is_damaged)
        self.assertTrue(control.verify_pin(pin))

    def assertLocked(self, control=None):
        control = control or self.load()
        self.assertTrue(control.is_damaged and control.is_enabled and control.is_configured)
        self.assertFalse(control.verify_pin('1234'))
        self.assertFalse(control.verify_answer('Toby'))


class FileTest(ParentalCase):
    def test_never_set_up(self):
        control = self.load()
        self.assertFalse(control.is_configured or control.is_enabled or control.is_damaged)
        self.assertFalse(control.verify_pin('1234'))
        control.disable()
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_whoever_updates_gets_the_copy(self):
        self.with_pin()
        self.copy.unlink()
        self.assertOpens('1234')
        self.assertEqual(self.copy.read_text(), self.file.read_text())

    def test_the_file_wins_over_another_copy(self):
        self.with_pin('1111')
        old = self.copy.read_text()
        self.with_pin('2222')
        self.copy.write_text(old)
        self.assertOpens('2222')
        self.assertEqual(self.copy.read_text(), self.file.read_text())

    def test_an_old_copy_that_cannot_be_remade_is_removed(self):
        self.with_pin('1111')
        old = self.copy.read_text()
        self.with_pin('2222')
        self.copy.write_text(old)
        with Faults(1, FULL, forever=True):
            self.assertOpens('2222')
        self.assertFalse(self.copy.exists())

    def test_the_copy_restores_the_file(self):
        good = self.with_pin().path.read_text()
        for name, damage in {
            'cut short': lambda: self.file.write_text(good[:40]),
            'empty': lambda: self.file.write_text(''),
            'not text': lambda: self.file.write_bytes(b'\xff\xfe\x00'),
            'nested': lambda: self.file.write_text('[' * 200000),
            'gone': self.file.unlink,
            'not readable': lambda: self.file.chmod(0),
        }.items():
            with self.subTest(name):
                damage()
                self.assertOpens('1234')
                self.assertEqual(self.file.read_text(), good)
                self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)

    def test_the_copy_is_used_even_if_the_file_cannot_be_restored(self):
        self.with_pin()
        self.file.write_text('{')
        with Faults(1, FULL, forever=True):
            self.assertOpens('1234')
        self.assertEqual(self.file.read_text(), '{')
        self.assertOpens('1234')

    def broken(self):
        good = json.loads(self.with_pin().path.read_text())
        self.copy.unlink()
        pin = good['pin']
        yield from ('[]', '{}', 'null', '{', '"x"')
        for key in good:
            yield json.dumps({k: v for k, v in good.items() if k != key})
        for change in ({'enabled': 1}, {'enabled': None}, {'question': '1'}, {'question': True}, {'question': -1},
                       {'pin': None}, {'pin': 'x'}, {'pin': {}}, {'answer': []},
                       {'pin': {**pin, 'salt': 'zz' * 16}}, {'pin': {**pin, 'salt': 5}}, {'pin': {**pin, 'salt': ''}},
                       {'pin': {**pin, 'hash': 'g' * 64}}, {'answer': {**pin, 'hash': 'ab'}},
                       {'pin': {**pin, 'hash': pin['hash'] + '\n'}}):
            yield json.dumps({**good, **change})

    def test_damaged_without_a_copy_stays_locked(self):
        for text in list(self.broken()):
            with self.subTest(text[:80]):
                self.file.write_text(text)
                self.assertLocked()
                self.assertEqual(self.file.read_text(), text)
                self.assertFalse(self.copy.exists())

    def test_both_damaged(self):
        self.with_pin()
        self.file.write_text('{')
        self.copy.write_text('{')
        self.assertLocked()
        self.file.unlink()
        self.assertLocked()             # there was a PIN
        self.assertFalse(self.file.exists())

    def test_not_readable_without_a_copy(self):
        self.with_pin()
        self.copy.unlink()
        self.file.chmod(0)
        self.assertLocked()
        self.assertEqual(self.file.stat().st_mode & 0o777, 0)

    def test_a_damaged_file_is_never_written(self):
        self.file.write_text('{')
        control = self.load()
        for change in (control.disable, control.enable, lambda: control.set_pin('1', 0, 'a')):
            with self.assertRaises(OSError):
                change()
        self.assertEqual(self.file.read_text(), '{')
        self.assertLocked(control)
        self.assertEqual(control.pin_wait(), 0)

    def test_only_the_user_reads_them_from_the_start(self):
        modes = []
        real = os.open

        def opened(path, flags, *mode, **kwargs):
            fd = real(path, flags, *mode, **kwargs)
            if flags & os.O_CREAT:
                modes.append(os.fstat(fd).st_mode & 0o777)
            return fd
        umask = os.umask(0)
        self.addCleanup(os.umask, umask)
        (self.folder / 'parental_control.tmp').write_text('left by a cut')
        with mock.patch.object(os, 'open', opened):
            self.with_pin().verify_pin('0000')
        self.assertEqual(modes, [0o600] * 4)
        for path in (self.file, self.copy, self.attempts):
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(len(list(self.folder.iterdir())), 3)

    def test_the_content_is_on_the_disk_before_the_rename(self):
        synced, real_sync, real_replace = set(), os.fsync, os.replace

        def fsync(fd):
            synced.add((os.fstat(fd).st_ino, os.fstat(fd).st_size))
            real_sync(fd)

        def replace(src, dst):
            self.assertGreater(os.stat(src).st_size, 0)
            self.assertIn((os.stat(src).st_ino, os.stat(src).st_size), synced)
            real_replace(src, dst)
        with mock.patch.object(os, 'fsync', fsync), mock.patch.object(os, 'replace', replace):
            self.with_pin()
        self.assertOpens('1234')


class SaveFaultTest(ParentalCase):
    """A change of PIN stopped at each of its steps."""

    def steps(self):
        control = self.with_pin()
        with Faults() as faults:
            control.set_pin('1234', 2, 'Toby')
        self.assertGreaterEqual(faults.count, 8)
        return range(1, faults.count + 1)

    def fresh(self, pin=None):
        shutil.rmtree(self.folder)
        self.folder.mkdir()
        return self.with_pin(pin) if pin else self.load()

    def which(self, *pins):
        """The PIN that opens it now."""
        control = self.load()
        self.assertFalse(control.is_damaged)
        return next((pin for pin in pins if control.verify_pin(pin)), None)

    def without_the_file(self, *pins):
        """The same if, besides, the file ends damaged: its copy decides."""
        kept = self.folder.with_name('kept')
        shutil.copytree(self.folder, kept)
        self.file.write_text('{')
        try:
            return self.which(*pins)
        finally:
            shutil.rmtree(self.folder)
            kept.rename(self.folder)

    def test_power_cut(self):
        seen = set()
        for step in self.steps():
            for after in (False, True):
                with self.subTest(step=step, after=after):
                    control = self.fresh('1111')
                    with Faults(step, Cut(), after), self.assertRaises(Cut):
                        control.set_pin('2222', 0, 'b')
                    by_copy = self.without_the_file('1111', '2222')
                    pin = self.which('1111', '2222')
                    self.assertIsNotNone(pin)
                    if pin == '2222':
                        self.assertEqual(by_copy, '2222')       # the old one does not come back
                    self.assertIsNotNone(by_copy)
                    self.assertEqual(self.copy.read_text(), self.file.read_text())
                    self.assertEqual(self.without_the_file('1111', '2222'), pin)
                    seen.add(pin)
        self.assertEqual(seen, {'1111', '2222'})

    def test_power_cut_with_the_first_pin(self):
        for step in self.steps():
            with self.subTest(step=step):
                control = self.fresh()
                with Faults(step, Cut()), self.assertRaises(Cut):
                    control.set_pin('2222', 0, 'b')
                control = self.load()
                self.assertFalse(control.is_damaged)
                self.assertEqual(control.is_enabled, control.verify_pin('2222'))

    def test_power_cut_while_the_file_is_restored(self):
        for step in range(1, 5):
            for after in (False, True):
                with self.subTest(step=step, after=after):
                    self.fresh('1111')
                    self.file.write_text('{')
                    with Faults(step, Cut(), after), self.assertRaises(Cut):
                        self.load()
                    self.assertOpens('1111')

    def test_full_disk(self):
        for forever in (False, True):
            for step in self.steps():
                with self.subTest(step=step, forever=forever):
                    control = self.fresh('1111')
                    with Faults(step, FULL, forever=forever):
                        try:
                            control.set_pin('2222', 0, 'b')
                            now, other = '2222', '1111'
                        except OSError:
                            now, other = '1111', '2222'
                    self.assertFalse(control.verify_pin(other))
                    self.assertTrue(control.verify_pin(now))
                    self.assertEqual(list(self.folder.glob('*.tmp')), [])
                    if self.copy.exists():
                        self.assertEqual(self.without_the_file('1111', '2222'), now)
                    self.assertEqual(self.which('1111', '2222'), now)

    def test_full_disk_when_only_the_copy_is_good(self):
        for step in self.steps():
            with self.subTest(step=step):
                self.fresh('1111')
                self.file.write_text('{')
                with Faults(1, FULL, forever=True):
                    control = self.load()
                with Faults(step, FULL, forever=True):
                    try:
                        control.set_pin('2222', 0, 'b')
                    except OSError:
                        self.assertTrue(control.verify_pin('1111'))
                self.assertIsNotNone(self.which('1111', '2222'))

    def test_turning_it_off_that_is_not_saved(self):
        control = self.with_pin()
        with Faults(1, FULL), self.assertRaises(OSError):
            control.disable()
        self.assertTrue(control.is_enabled)
        control.disable()
        self.file.write_text('{')
        self.assertFalse(self.load().is_enabled)        # nor does the lock come back
        self.assertTrue(self.load().is_configured)


class AttemptsTest(ParentalCase):
    LADDER = [0, 0, 0, 0, 30, 60, 300, 900, 900, 900]

    def fail(self, control, times=1, kind='pin'):
        for _ in range(times):
            self.computer.now += getattr(control, f'{kind}_wait')()
            self.assertFalse(getattr(control, f'verify_{kind}')('0000'))

    def test_the_waits(self):
        for kind in ('pin', 'answer'):
            control = self.with_pin()
            wait, left = getattr(control, f'{kind}_wait'), getattr(control, f'{kind}_attempts_left')
            for number, seconds in enumerate(self.LADDER, 1):
                self.fail(control, kind=kind)
                self.assertEqual(wait(), seconds)
                self.assertEqual(left(), 0 if seconds else 5 - number)
            self.computer.now += 899.5
            self.assertEqual(wait(), 1)
            self.computer.now += 0.5
            self.assertEqual((wait(), left()), (0, 1))

    def test_during_a_wait_nothing_is_checked_nor_counted(self):
        control = self.with_pin()
        self.fail(control, 5)
        before = self.attempts.read_text()
        with mock.patch.object(parental, '_matches') as matches:
            for _ in range(10):
                self.assertFalse(control.verify_pin('1234'))
        matches.assert_not_called()
        self.assertEqual(self.attempts.read_text(), before)
        self.computer.now += 30
        self.assertTrue(control.verify_pin('1234'))

    def test_the_right_pin_starts_again(self):
        control = self.with_pin()
        self.fail(control, 7)
        self.computer.now += 300
        self.assertTrue(control.verify_pin('1234'))
        self.assertEqual(control.pin_attempts_left(), 5)
        self.assertEqual(self.load().pin_attempts_left(), 5)

    def test_the_two_counts(self):
        control = self.with_pin()
        self.fail(control, 5, 'answer')
        self.assertEqual((control.pin_wait(), control.answer_wait()), (0, 30))
        self.assertTrue(control.verify_pin('1234'))
        self.assertEqual(control.answer_wait(), 30)
        self.computer.now += 30
        self.fail(control, 5)
        self.assertEqual(control.pin_wait(), 30)
        self.assertTrue(control.verify_answer('  TOBY '))
        control = self.load()
        self.assertEqual((control.pin_wait(), control.pin_attempts_left(), control.answer_attempts_left()), (0, 5, 5))

    def test_the_launcher_restarts(self):
        control = self.with_pin()
        self.fail(control, 3)
        control = self.load()
        self.assertEqual(control.pin_attempts_left(), 2)
        self.fail(control, 3)
        self.computer.now += 25
        self.assertEqual(self.load().pin_wait(), 35)
        self.computer.now += 35
        self.assertEqual(self.load().pin_wait(), 0)

    def test_the_computer_restarts(self):
        control = self.with_pin()
        self.fail(control, 7)
        self.computer.now += 290
        self.computer.restart()
        control = self.load()
        self.assertEqual(control.pin_wait(), 300)       # whole again
        self.computer.now += 100
        self.assertEqual(self.load().pin_wait(), 200)   # but only once
        self.computer.now += 200
        self.assertEqual(self.load().pin_wait(), 0)

    def test_a_wait_that_ended_is_not_repeated(self):
        control = self.with_pin()
        self.fail(control, 5)
        self.fail(control, 5, 'answer')
        self.computer.now += 30
        control.note_waits()
        self.computer.restart()
        control = self.load()
        self.assertEqual((control.pin_wait(), control.answer_wait()), (0, 0))
        self.fail(control)
        self.assertEqual(control.pin_wait(), 60)        # and it is still the 6th

    def test_the_clock_of_the_system_does_not_matter(self):
        control = self.with_pin()
        self.fail(control, 5)
        for shift in (10 ** 9, -10 ** 9):
            with mock.patch.object(time, 'time', return_value=time.time() + shift):
                self.assertEqual(control.pin_wait(), 30)
                self.assertEqual(self.load().pin_wait(), 30)

    def test_the_real_clock_and_start(self):
        mock.patch.stopall()
        uptime = parental._uptime()
        self.assertGreater(uptime, 0)
        self.assertGreaterEqual(parental._uptime(), uptime)
        self.assertRegex(parental._boot_id(), r'^[0-9a-f-]{36}$')

    def test_a_start_that_is_not_known(self):
        self.computer.boot = ''
        control = self.with_pin()
        self.fail(control, 6)
        self.computer.now += 50
        self.assertEqual(self.load().pin_wait(), 60)

    def test_a_damaged_count(self):
        control = self.with_pin()
        self.fail(control)
        good = json.loads(self.attempts.read_text())
        texts = ['', '{', '[]', '{}', 'null', '[' * 200000]
        for bad in ({'fails': -1, 'until': None}, {'fails': '9', 'until': None}, {'fails': True, 'until': None},
                    {'fails': 5}, {'until': 5}, {'fails': 5, 'until': 'x'}, {'fails': 5, 'until': float('nan')},
                    {'fails': 5, 'until': float('inf')}, {'fails': 5, 'until': 10 ** 400}, None):
            texts.append(json.dumps({**good, 'pin': bad}))
        for text in texts:
            with self.subTest(text[:80]):
                self.attempts.write_text(text)
                control = self.load()
                self.assertEqual((control.pin_wait(), control.answer_wait()), (30, 30))
                self.computer.now += 10
                self.assertEqual(self.load().pin_wait(), 20)
                self.fail(control)
                self.assertEqual(control.pin_wait(), 60)

    def test_a_count_that_cannot_be_read(self):
        control = self.with_pin()
        self.fail(control)
        self.attempts.chmod(0)
        self.assertEqual(self.load().pin_wait(), 30)

    def test_absurd_values_end_too(self):
        self.with_pin()
        for fails, until, seconds in ((8, 1e300, 900), (10 ** 300, 1e12, 900), (5, 1e12, 30), (2, 1e12, 0),
                                      (8, -1e300, 0)):
            with self.subTest(fails=fails, until=until):
                self.attempts.write_text(json.dumps({'boot': self.computer.boot, 'pin': {'fails': fails, 'until': until},
                                                     'answer': {'fails': 0, 'until': None}}))
                control = self.load()
                self.assertEqual(control.pin_wait(), seconds)
                self.computer.now += seconds
                self.assertEqual(control.pin_wait(), 0)

    def test_a_removed_count(self):
        control = self.with_pin()
        self.fail(control, 5)
        self.attempts.unlink()
        self.assertEqual(self.load().pin_attempts_left(), 5)

    def test_it_counts_in_memory_when_it_cannot_be_written(self):
        control = self.with_pin()
        with Faults(1, FULL, forever=True):
            self.fail(control, 6)
            self.assertEqual(control.pin_wait(), 60)
            self.computer.now += 60
            self.assertTrue(control.verify_pin('1234'))
            self.assertEqual(control.pin_attempts_left(), 5)

    def full(self):
        """No room for another file; those there can still be written."""
        real = os.open

        def opened(path, flags, *args, **kwargs):
            if flags & os.O_CREAT:
                raise FULL
            return real(path, flags, *args, **kwargs)
        return mock.patch.object(os, 'open', opened)

    def test_its_place_is_taken_before_it_is_needed(self):
        control = self.with_pin()
        self.assertEqual(self.attempts.stat().st_size, 512)
        self.attempts.unlink()
        control = self.load()
        for _ in range(9):
            self.assertEqual(self.attempts.stat().st_size, 512)
            self.fail(control)
        self.assertEqual(self.attempts.stat().st_mode & 0o777, 0o600)

    def grows(self, start):
        """A try at each start of the computer, and the wait it costs."""
        control = self.with_pin()
        self.fail(control, 4)
        waits = []
        with start():
            for _ in range(4):
                self.computer.restart()
                control = self.load()
                self.fail(control)
                waits.append(control.pin_wait())
                self.computer.restart()
                self.assertEqual(self.load().pin_wait(), waits[-1])
            self.computer.restart()
            control = self.load()
            self.computer.now += control.pin_wait()
            self.assertTrue(control.verify_pin('1234'))
            self.computer.restart()
            control = self.load()
            self.assertEqual((control.pin_wait(), control.pin_attempts_left()), (0, 5))
        self.assertEqual(waits, [30, 60, 300, 900])
        self.assertEqual(self.attempts.stat().st_size, 512)
        self.assertEqual(self.attempts.stat().st_mode & 0o777, 0o600)

    def test_a_full_disk_does_not_forget_them(self):
        self.grows(self.full)

    @unittest.skipUnless(os.environ.get('SMALL_DISK'), 'SMALL_DISK: a folder of a small disk, that is filled')
    def test_a_disk_that_is_really_full(self):
        folder = tempfile.TemporaryDirectory(dir=os.environ['SMALL_DISK'])
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.assertLess(shutil.disk_usage(self.folder).free, 512 << 20)

        def fill():
            with open(self.folder / 'filling', 'wb', buffering=0) as f, self.assertRaises(OSError) as raised:
                while True:
                    f.write(bytes(4096))
            self.assertEqual(raised.exception.errno, errno.ENOSPC)
            with self.assertRaises(OSError):
                self.with_pin('2222')
            return mock.patch.object(parental, 'ROUNDS', 5)
        self.grows(fill)

    def test_the_count_of_before_has_no_filling(self):
        self.with_pin()
        text = json.dumps({'boot': self.computer.boot, 'pin': {'fails': 6, 'until': self.computer.now + 60},
                           'answer': {'fails': 2, 'until': None}})
        for full in (False, True):
            with self.subTest(full=full):
                self.attempts.write_text(text)
                with self.full() if full else mock.patch.object(parental, 'ROUNDS', 5):
                    control = self.load()
                self.assertEqual((control.pin_wait(), control.answer_attempts_left()), (60, 3))
                self.assertEqual(json.loads(self.attempts.read_text()), json.loads(text))
                self.assertEqual(self.attempts.stat().st_size, 512)

    def test_a_longer_file_is_cut(self):
        self.with_pin()
        self.attempts.write_text('x' * 5000)
        with self.full():
            self.assertEqual(self.load().pin_wait(), 30)
        self.assertEqual(self.attempts.stat().st_size, 512)
        self.assertEqual(self.load().pin_wait(), 30)

    def test_a_cut_while_it_is_overwritten(self):
        real = os.pwrite
        for size in range(0, 513, 8):
            with self.subTest(size=size):
                self.attempts.unlink(missing_ok=True)
                control = self.with_pin()
                self.fail(control, 4)

                def cut(fd, part, at):
                    if part:
                        real(fd, part[:size], at)
                        raise Cut
                    return 0
                with self.full(), mock.patch.object(os, 'pwrite', cut), self.assertRaises(Cut):
                    control.verify_pin('0000')
                control = self.load()
                self.assertLessEqual(control.pin_attempts_left(), 1)
                self.assertLessEqual(control.pin_wait(), 30)

    def test_a_link_is_not_followed(self):
        control = self.with_pin()
        other = self.folder / 'other'
        other.write_text('mine')
        self.attempts.unlink()
        self.attempts.symlink_to(other)
        with self.full():
            self.fail(control, 5)
        self.assertEqual(control.pin_wait(), 30)
        self.assertEqual(other.read_text(), 'mine')
        control.note_waits()
        self.computer.now += 30
        self.fail(control)              # with room, the link is replaced
        self.assertFalse(self.attempts.is_symlink())
        self.assertEqual(other.read_text(), 'mine')

    def test_neither_way_works(self):
        control = self.with_pin()
        self.fail(control, 4)
        with self.full(), mock.patch.object(os, 'pwrite', side_effect=FULL):
            self.fail(control)
            self.assertEqual(control.pin_wait(), 30)
            self.assertEqual(self.load().pin_attempts_left(), 1)
        with self.full():
            self.attempts.unlink()
            self.fail(control)
            self.assertEqual(control.pin_wait(), 60)
            self.assertOpens('1234')

    def test_the_failure_is_on_the_disk_before_the_answer(self):
        control = self.with_pin()
        for kind in ('pin', 'answer'):
            with Faults(6, Cut()) as faults:
                self.assertFalse(getattr(control, f'verify_{kind}')('0000'))
            self.assertEqual(faults.count, 5)       # file, its sync, the rename and the folder (open and sync)
            self.assertEqual(json.loads(self.attempts.read_text())[kind]['fails'], 1)


class ScreensTest(ParentalCase):
    def setUp(self):
        super().setUp()
        self.L = L = mock.MagicMock()
        L.config_data = {}
        L.parental_control = self.control = self.with_pin()
        self.parent = QWidget()
        L.panel = self.panel = SidePanel(self.parent, theme.Scale(1920, 1080))
        self.panel.open(Page('root', items=[Item('info', 'x')]))

    def toasts(self):
        return [call.args[0] for call in self.L.toast.call_args_list]

    def type(self, page, pin):
        for digit in pin:
            page.press(digit)
        return page.error

    def pages(self):
        """Every place that asks for the PIN."""
        done = mock.Mock()
        store_screen.StoreScreen._guard(SimpleNamespace(L=self.L), done)
        return [self.panel.stack[-1], settings.parental_entry(self.L), settings.boot_lock_page(self.L),
                settings.pin_page(self.L, '', done)]

    def test_one_count_for_every_place(self):
        pages = self.pages() + self.pages()
        errors = [self.type(page, '0000') for page in pages[:6]]
        left = tr('Wrong PIN · {0} attempts left')
        self.assertEqual(errors[:5], [left.format(n) for n in (4, 3, 2, 1)] + [tr('Wrong PIN. Wait {0}').format('30 s')])
        self.assertEqual(errors[5], tr('Too many attempts. Wait {0}').format('30 s'))
        self.assertEqual(self.type(pages[6], '1234'), tr('Too many attempts. Wait {0}').format('30 s'))
        self.computer.now += 30
        self.assertIsNone(settings._check_pin(self.L, '1234'))

    def test_how_a_wait_is_written(self):
        self.assertEqual([settings.wait_label(n) for n in (1, 59, 60, 299, 900)],
                         ['1 s', '59 s', '1:00 min', '4:59 min', '15:00 min'])

    def recover(self, answer):
        page = settings.boot_lock_page(self.L)
        with mock.patch.object(self.panel, 'text_input') as asked:
            page.press('help')
        if asked.called:
            asked.call_args.args[2](answer)
        return asked.called

    def test_the_security_question_has_a_limit(self):
        for _ in range(5):
            self.assertTrue(self.recover('Rex'))
        self.assertEqual(self.toasts(), [tr('Wrong answer')] * 4 + [tr('Wrong answer. Wait {0}').format('30 s')])
        self.assertFalse(self.recover('Toby'))
        self.assertEqual(self.toasts()[-1], tr('Too many attempts. Wait {0}').format('30 s'))
        self.assertTrue(self.control.is_enabled)
        self.computer.now += 30
        with mock.patch.object(settings, 'QTimer') as timer:
            self.assertTrue(self.recover('Toby'))
        timer.singleShot.assert_called_once_with(0, self.L.unlock)
        self.assertFalse(self.control.is_enabled)

    def test_a_damaged_file(self):
        self.copy.unlink()
        self.file.write_text('{')
        self.L.parental_control = self.load()
        damaged = tr('The saved PIN is damaged and cannot be checked')
        for page in self.pages():
            self.assertEqual(self.type(page, '1234'), damaged)
        self.assertFalse(self.recover('Toby'))
        self.assertEqual(self.toasts(), [damaged])
        self.assertEqual(settings.parental_summary(self.L), tr('Startup lock on'))
        self.L.locked = False
        Launcher.boot_lock(self.L)
        self.assertTrue(self.L.locked)

    def test_changes_that_are_not_saved_are_told(self):
        told = tr('Could not save the settings. Check the disk space')
        with Faults(1, FULL, forever=True):
            settings.parental_page(self.L).items[0].on()
            self.assertEqual(self.toasts(), [told])
            self.assertTrue(self.control.is_enabled)
            settings.parental_setup(self.L)
            self.type(self.panel.stack[-1], '9999')
            self.type(self.panel.stack[-1], '9999')
            with mock.patch.object(self.panel, 'text_input') as asked:
                self.panel.stack[-1].items[0].on()
            asked.call_args.args[2]('Rex')
            self.assertEqual(self.toasts(), [told] * 2)
            self.assertFalse(self.control.verify_pin('9999'))
            with mock.patch.object(settings, 'QTimer') as timer:
                self.recover('Toby')
            timer.singleShot.assert_called_once_with(0, self.L.unlock)      # the answer was right
            self.assertEqual(self.toasts(), [told] * 3)
        self.assertOpens('1234')

    def kept(self):
        return {path.name: path.read_text() for path in self.folder.glob('parental_*')}

    def test_reset_and_restore_leave_it_alone(self):
        for _ in range(5):
            self.control.verify_pin('0000')
        before, L = self.kept(), self.L
        L.user_data_dir, L.backup_dir = self.folder, self.folder / 'backups'
        L.config_file = self.folder / 'launcher_apps.json'
        settings.reset_settings(L, mock.Mock())
        self.assertEqual(self.kept(), before)
        L.backup_dir.mkdir()
        (L.backup_dir / 'launcher_apps-20260101-000000.json').write_text('{"apps": []}')
        L.panel = mock.MagicMock()
        with mock.patch.object(settings, 'QTimer'), mock.patch.object(settings, 'pin_page') as asked:
            settings.restore_page(L).items[0].on()
            asked.call_args.args[2]()           # the PIN was right
            L.panel.confirm.call_args.args[3]()
        self.assertTrue(L.config_file.exists())
        self.assertEqual(self.kept(), before)
        self.assertEqual(self.load().pin_wait(), 30)

    def test_the_texts_are_translated(self):
        for path in (Path(app.__file__).parent / 'locales').glob('*.json'):
            texts = json.loads(path.read_text(encoding='utf-8'))
            for text in ('Too many attempts. Wait {0}', 'Wrong PIN. Wait {0}', 'Wrong answer. Wait {0}',
                         'The saved PIN is damaged and cannot be checked',
                         'Could not save the settings. Check the disk space'):
                with self.subTest(path.name, text=text):
                    self.assertEqual(texts[text].count('{0}'), text.count('{0}'))


class SaveConfigTest(unittest.TestCase):
    """The settings: told once when they stop being saved."""
    class Started(Exception):
        pass

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        # the real window, only as far as its first lines
        self.L = L = Launcher.__new__(Launcher)
        with mock.patch.object(app.theme, 'load_fonts', side_effect=self.Started), self.assertRaises(self.Started):
            L.__init__()
        L.config_file = Path(folder.name) / 'launcher_apps.json'
        L.config_data, L.apps, L.recents, L.session_ending = {}, [], [], False
        L.toast_widget, L.toast = mock.Mock(), mock.Mock()
        self.addCleanup(L.deleteLater)

    def save(self, error=None):
        if error is None:
            self.L.save_config()
            return
        with mock.patch.object(app.os, 'replace', side_effect=error):
            self.L.save_config()

    def told(self):
        qt.processEvents()
        return self.L.toast.call_count

    def test_told_once_until_it_is_saved_again(self):
        self.save(FULL)
        self.L.toast.assert_not_called()        # after what the action itself says
        self.assertEqual(self.told(), 1)
        for _ in range(3):
            self.save(FULL)
        self.assertEqual(self.told(), 1)
        self.save()
        self.assertEqual(self.told(), 1)
        self.save(FULL)
        self.assertEqual(self.told(), 2)

    def test_what_cannot_be_written(self):
        for number, value in enumerate(('\udc80', object(), {('a',): 1}), 1):
            with self.subTest(value=repr(value)):
                self.save()
                before = self.L.config_file.read_text()
                self.L.config_data['bad'] = value
                self.save()
                self.assertEqual(self.told(), number)
                self.assertEqual(self.L.config_file.read_text(), before)
                del self.L.config_data['bad']

    def test_before_the_interface_exists(self):
        del self.L.toast_widget
        with mock.patch.object(app, 'QTimer') as timer:
            self.save(FULL)
            self.assertEqual(self.told(), 0)
        again = timer.singleShot.call_args.args[1]
        self.L.toast_widget = mock.Mock()
        again()
        self.assertEqual(self.told(), 1)

    def test_from_another_thread(self):
        threads = []
        self.L.toast.side_effect = lambda *_: threads.append(threading.current_thread())
        worker = threading.Thread(target=self.save, args=(FULL,))
        worker.start()
        worker.join()
        self.assertEqual(threads, [])
        self.assertEqual(self.told(), 1)
        self.assertEqual(threads, [threading.main_thread()])

    def test_nothing_on_leaving(self):
        with mock.patch.object(app.atv_settings, 'restart') as restart, \
                mock.patch.object(app.os, 'replace', side_effect=FULL):
            self.L.restart_launcher()
        restart.assert_called_once_with(self.L)
        self.L.toast.assert_not_called()
        self.L._leaving = True
        self.assertEqual(self.told(), 0)
        self.save()
        self.L._leaving, self.L.session_ending = False, True
        self.save(FULL)
        self.assertEqual(self.told(), 0)

    def test_leaving_notes_the_waits(self):
        L = mock.MagicMock(frozen={}, closing={}, cover_worker=None)
        with mock.patch.object(app, 'app_window'), mock.patch.object(app, 'kiosk'):
            Launcher.cleanup(L)
        self.assertIs(L._leaving, True)
        L.parental_control.note_waits.assert_called_once_with()


if __name__ == '__main__':
    unittest.main()
