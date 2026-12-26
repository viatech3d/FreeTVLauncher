"""The PIN pad during a wait, and the page of a damaged file, in every place that asks for the PIN."""
import json
import re
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests.test_parental import ParentalCase, app, qt

from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QWidget

from modules.atv import cast_settings, settings, store_screen, system_settings, theme
from modules.atv.panel import Item, Page, PinInput, SidePanel, TextInput
from modules.i18n import tr

Launcher = app.FreeTVLauncher
Key = Qt.Key


class ScreenCase(ParentalCase):
    def setUp(self):
        super().setUp()
        self.L = L = mock.MagicMock()
        L.config_data = {}
        L.locked = L.desktop_open = False
        L.lock_keys = True
        L.running = {}
        L.parental_control = self.control = self.with_pin()
        self.parent = QWidget()
        self.addCleanup(self.parent.deleteLater)
        self.parent.resize(1920, 1080)
        self.parent.show()
        L.panel = self.panel = SidePanel(self.parent, theme.Scale(1920, 1080))
        self.addCleanup(lambda: self.panel.close(silent=True, force=True))      # no countdown goes on after the test
        L.unlock = mock.Mock(side_effect=lambda: Launcher.unlock(L))
        L.user_data_dir, L.backup_dir = self.folder, self.folder / 'backups'
        L.config_file = self.folder / 'launcher_apps.json'
        L.config_file.write_text('{"apps": [], "lock_keys": true}')
        L.backup_dir.mkdir()
        (L.backup_dir / 'launcher_apps-20260101-000000.json').write_text('{"apps": [], "lock_keys": false}')
        for target, name, value in ((cast_settings.firewall, 'on', lambda: False),
                                    (system_settings, '_bg', lambda work, done: done(work()))):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.done = mock.Mock()

    def root(self):
        self.panel.open(Page('root', items=[Item('info', 'x')]))

    def press_row(self, page, title):
        next(it for it in page.items if it.title == title).on()

    def places(self):
        """name -> opens the request of the PIN over a page of the panel."""
        L = self.L
        return {
            'parental control': lambda: self.panel.push(settings.parental_entry(L)),
            'any change': lambda: self.panel.push(settings.pin_page(L, 'why', self.done)),
            'desktop': lambda: Launcher.request_desktop(L),
            'keyboard lock': lambda: self.press_row(settings.system_page(L), tr('Lock keyboard shortcuts')),
            'cast': lambda: next(it for it in cast_settings.cast_page(L).items if it.icon == 'smart_display').on(),
            'store': lambda: store_screen.StoreScreen._guard(SimpleNamespace(L=L), self.done),
            'restore': lambda: settings.restore_page(L).items[0].on(),
            'reset': lambda: self.press_row(settings.system_page(L), tr('Reset settings')),
        }

    def every_place(self):
        for name, ask in self.places().items():
            with self.subTest(name):
                self.root()
                ask()
                self.assertIsInstance(self.top, PinInput)
                yield name
        self.done.assert_not_called()

    @property
    def top(self):
        return self.panel.stack[-1]

    @property
    def counting(self):
        return self.panel._wait_timer.isActive()

    def key(self, *keys):
        for key in keys:
            QTest.keyClick(self.panel, key)

    def type(self, digits):
        self.key(*(Key(Key.Key_0 + int(d)) for d in digits))

    def tick(self, seconds=0):
        self.computer.now += seconds
        self.panel._wait_timer.timeout.emit()

    def use_up(self, kind='pin', times=5):
        for _ in range(times):
            getattr(self.control, f'verify_{kind}')('0000')

    def damage(self):
        self.copy.unlink()
        self.file.write_text('{')
        self.L.parental_control = self.control = self.load()
        self.assertTrue(self.control.is_damaged)

    def painted(self):
        """The texts that a paint of the panel asks for."""
        for name in ('open', 'pg'):
            self.panel.a.jump(name, 1.0)
        texts = []
        real = theme.QPainter.drawText

        def draw(p, *args):
            texts.extend(a for a in args if isinstance(a, str))
            return real(p, *args)
        with mock.patch.object(theme.QPainter, 'drawText', draw):
            self.panel.grab()
        return texts


class WaitTest(ScreenCase):
    def test_a_wait_that_was_already_running(self):
        self.use_up()
        for _ in self.every_place():
            self.assertEqual(self.top.left, 30)
            self.assertTrue(self.counting)
            texts = self.painted()
            self.assertIn(tr('Too many attempts'), texts)
            self.assertIn(tr('Wait {0}').format('30 s'), texts)
            self.key(Key.Key_Escape)
            self.assertEqual([p.title for p in self.panel.stack], ['root'])
            self.assertFalse(self.counting)

    def test_the_wait_ends_with_the_page_open(self):
        for _ in self.every_place():
            self.use_up(times=1 if self.control._attempts._count['pin']['fails'] else 5)
            self.panel._watch_wait()
            page, left = self.top, self.top.left
            self.key(Key.Key_Down, Key.Key_Right)
            self.type('12')
            self.key(Key.Key_Return)
            self.assertEqual((page.pin, page.kr, page.kc), ('', 1, 2))
            self.tick(1)
            self.assertEqual(page.left, left - 1)
            self.tick(left - 1)
            self.assertIs(self.top, page)
            self.assertEqual((page.left, page.pin, page.error, page.kr, page.kc), (0, '', '', 1, 2))
            self.assertFalse(self.counting)
            self.assertNotIn(tr('Too many attempts'), self.painted())
            self.key(Key.Key_Return)
            self.assertEqual(page.pin, '6')

    def test_digits_spend_no_attempts(self):
        self.use_up()
        self.root()
        self.places()['any change']()
        before = self.attempts.read_text()
        self.type('1234' * 3)
        self.assertEqual((self.attempts.read_text(), self.top.pin), (before, ''))
        self.tick(30)
        self.type('1234')
        qt.processEvents()
        self.done.assert_called_once_with()

    def test_the_fifth_wrong_pin_starts_it(self):
        self.root()
        self.places()['any change']()
        self.type('0000' * 4)
        self.assertFalse(self.counting)
        self.assertEqual(self.top.left, 0)
        self.type('0000')
        self.assertTrue(self.counting)
        self.assertEqual(self.top.left, 30)

    def test_the_focus_is_painted_during_the_wait(self):
        self.use_up()
        self.root()
        self.places()['any change']()
        for name in ('open', 'pg'):
            self.panel.a.jump(name, 1.0)
        before = self.panel.grab().toImage()
        self.key(Key.Key_Down)
        self.assertNotEqual(self.panel.grab().toImage(), before)

    def test_it_counts_by_itself(self):
        self.use_up()
        self.root()
        self.places()['any change']()
        self.computer.now += 30
        QTest.qWait(600)
        self.assertEqual(self.top.left, 0)
        self.assertFalse(self.counting)

    def test_only_with_the_page_in_sight(self):
        self.use_up()
        self.root()
        self.assertFalse(self.counting)
        self.places()['any change']()
        page = self.top
        self.panel.push(Page('over it', items=[Item('info', 'x')]))
        self.assertFalse(self.counting)
        self.panel.pop()
        self.assertTrue(self.counting)
        self.parent.hide()
        self.assertFalse(self.counting)
        self.parent.show()
        self.assertTrue(self.counting)
        self.panel.push(Page('over it', items=[Item('info', 'x')]))
        self.computer.now += 30
        self.panel.pop()            # it ended out of sight
        self.assertEqual((page.left, page.error, self.counting), (0, '', False))

    def test_closed_before_it_ends(self):
        self.use_up()
        self.root()
        self.places()['any change']()
        self.panel.close()
        self.assertFalse(self.counting)
        self.computer.now += 30
        self.root()
        self.places()['any change']()
        self.assertEqual((self.top.left, self.counting), (0, False))

    def test_it_is_no_activity(self):
        self.use_up()
        self.root()
        self.places()['any change']()
        self.L.reset_mock()
        for _ in range(5):
            self.tick(1)
        self.assertEqual(self.L.mock_calls, [])

    def test_a_new_pin_does_not_wait(self):
        self.use_up()
        self.root()
        settings.parental_setup(self.L)
        self.assertFalse(self.counting)
        self.type('12')
        self.assertEqual(self.top.pin, '12')


class BootWaitTest(ScreenCase):
    def setUp(self):
        super().setUp()
        self.use_up()
        Launcher.boot_lock(self.L)

    def test_nothing_skips_the_lock(self):
        self.assertTrue(self.counting)
        self.key(Key.Key_Escape, Key.Key_Back, Key.Key_HomePage, Key.Key_S, Key.Key_Left)
        self.type('1234')
        qt.processEvents()
        self.assertTrue(self.L.locked and self.panel.locked and self.panel.is_open and self.counting)
        self.L.unlock.assert_not_called()

    def test_it_opens_when_the_wait_ends(self):
        self.tick(30)
        self.assertTrue(self.L.locked and self.panel.is_open)
        self.type('1234')
        qt.processEvents()
        self.assertFalse(self.L.locked or self.panel.is_open or self.counting)

    def help(self):
        self.key(Key.Key_Down, Key.Key_Down, Key.Key_Down, Key.Key_Right, Key.Key_Return)

    def test_the_question_opens_it_during_the_wait(self):
        self.help()
        self.assertIsInstance(self.top, TextInput)
        self.assertFalse(self.counting)
        self.top.on_done('Toby')
        qt.processEvents()
        self.assertFalse(self.L.locked or self.panel.is_open or self.counting)

    def test_back_from_the_question_goes_on_counting(self):
        self.help()
        self.key(Key.Key_Escape)
        self.assertIsInstance(self.top, PinInput)
        self.assertEqual((self.top.kr, self.top.kc), (3, 2))
        self.assertTrue(self.counting and self.L.locked)

    def test_the_answer_waits_too(self):
        self.use_up('answer')
        self.help()
        self.assertIsInstance(self.top, PinInput)
        self.assertEqual(self.L.toast.call_args.args[0], tr('Too many attempts. Wait {0}').format('30 s'))
        self.assertTrue(self.L.locked)


class DamagedTest(ScreenCase):
    def setUp(self):
        super().setUp()
        self.damage()

    def test_every_place_says_it_and_goes_back(self):
        for key in (Key.Key_Return, Key.Key_Escape):
            for _ in self.every_place():
                self.assertFalse(self.top.has_pad or self.counting)
                self.assertEqual([it.title for it in self.top.items], [tr('Back')])
                self.assertTrue(self.top.items[self.top.idx].focusable)
                self.assertIn('README', self.top.desc)
                self.assertIn(tr('Back'), self.painted())
                self.type('1234')
                qt.processEvents()
                self.key(key)
                self.assertEqual([p.title for p in self.panel.stack], ['root'])

    def test_the_emergency_keys_close_the_panel(self):
        Launcher.emergency_desktop(self.L)
        self.assertFalse(self.top.has_pad)
        self.key(Key.Key_Return)
        self.assertFalse(self.panel.is_open)
        self.L.open_desktop.assert_not_called()

    def test_nothing_to_change_in_settings(self):
        page = settings.parental_page(self.L)
        self.assertEqual([it.title for it in page.items], [tr('Back')])
        self.assertIn('README', page.desc)

    def test_at_boot_nothing_skips_the_lock(self):
        Launcher.boot_lock(self.L)
        self.assertEqual([it.title for it in self.top.items], [tr('Restart'), tr('Shut down')])
        self.assertEqual(self.top.idx, 0)
        self.key(Key.Key_Escape, Key.Key_Back, Key.Key_Left, Key.Key_Backspace, Key.Key_HomePage, Key.Key_S)
        self.type('1234')
        qt.processEvents()
        self.assertTrue(self.L.locked and self.panel.locked and self.panel.is_open)
        self.assertEqual(len(self.panel.stack), 1)
        self.L.unlock.assert_not_called()

    def test_at_boot_it_restarts_or_shuts_down(self):
        Launcher.boot_lock(self.L)
        for down, action in ((0, 'restart'), (1, 'shutdown')):
            with self.subTest(action):
                self.top.idx = down
                self.key(Key.Key_Return)
                self.key(Key.Key_Return)            # the focus is on Cancel
                self.L.power_action.assert_not_called()
                self.assertEqual((len(self.panel.stack), self.top.idx), (1, down))
                self.key(Key.Key_Return, Key.Key_Escape)
                self.assertEqual(len(self.panel.stack), 1)
                self.key(Key.Key_Return, Key.Key_Up, Key.Key_Return)
                self.L.power_action.assert_called_once_with(action)
                self.L.power_action.reset_mock()
                self.assertTrue(self.L.locked and self.panel.is_open)


class RestoreAndResetTest(ScreenCase):
    """Both can turn off the keyboard lock: they need the PIN, and then the confirmation of always."""
    def setUp(self):
        super().setUp()
        self.reset = mock.Mock()
        real = settings.QTimer.singleShot       # all but the restart after a backup is restored
        timer = SimpleNamespace(singleShot=lambda ms, work: real(ms, work) if not ms else None)
        for name, value in (('reset_settings', self.reset), ('QTimer', timer)):
            patch = mock.patch.object(settings, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def rows(self):
        """Each row, with the focus on it: (page, title of its confirmation, whether it was done)."""
        L = self.L
        before = L.config_file.read_text()
        for page, row, title, done in (
                (settings.restore_page, '01/01/2026 00:00', tr('Restore this backup?'),
                 lambda: L.config_file.read_text() != before),
                (settings.system_page, tr('Reset settings'), tr('Reset settings?'), lambda: self.reset.called)):
            with self.subTest(title):
                page = page(L)
                self.panel.open(page)
                page.idx = next(i for i, it in enumerate(page.items) if it.title == row)
                self.key(Key.Key_Return)
                yield page, title, done

    def confirm(self, title, done):
        self.assertEqual(self.top.title, title)
        self.assertFalse(done())
        self.key(Key.Key_Up, Key.Key_Return)
        self.assertTrue(done())

    def test_the_pin_and_then_the_confirmation(self):
        for page, title, done in self.rows():
            self.assertIsInstance(self.top, PinInput)
            self.type('0000')
            qt.processEvents()
            self.assertIsInstance(self.top, PinInput)
            self.type('1234')
            qt.processEvents()
            self.assertEqual(self.panel.stack[:-1], [page])
            self.confirm(title, done)

    def test_back_changes_nothing(self):
        for page, title, done in self.rows():
            row = page.idx
            self.assertIsInstance(self.top, PinInput)
            self.key(Key.Key_Escape)
            self.assertEqual((self.panel.stack, page.idx), ([page], row))
            self.key(Key.Key_Return)
            self.type('1234')
            qt.processEvents()
            self.assertEqual(self.top.title, title)
            self.key(Key.Key_Escape)
            self.assertEqual((self.panel.stack, page.idx), ([page], row))
            self.assertFalse(done())

    def test_without_parental_control_there_is_no_pin(self):
        self.control.disable()
        for _, title, done in self.rows():
            self.confirm(title, done)

    def test_damaged_neither_can_be_done(self):
        self.damage()
        for page, _, done in self.rows():
            row = page.idx
            self.assertIsInstance(self.top, PinInput)
            self.assertFalse(self.top.has_pad)
            self.type('1234')
            qt.processEvents()
            self.key(Key.Key_Return)
            self.assertEqual((self.panel.stack, page.idx), ([page], row))
            self.assertFalse(done())


class HeldDigitTest(ScreenCase):
    def hold(self, key, times=40):
        for i in range(times):
            self.panel.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier,
                                               '', autorep=i > 0))

    def test_it_is_written_once(self):
        self.root()
        self.places()['any change']()
        left = self.control.pin_attempts_left()
        self.hold(Key.Key_0)
        self.assertEqual((self.top.pin, self.top.error), ('0', ''))
        self.assertEqual((self.control.pin_attempts_left(), self.control.pin_wait()), (left, 0))

    def test_the_same_digit_pressed_again_is_written(self):
        self.control.set_pin('1111', 0, 'Toby')
        self.root()
        self.places()['any change']()
        self.type('1111')
        qt.processEvents()
        self.done.assert_called_once_with()

    def test_backspace_goes_on_deleting(self):
        self.root()
        self.places()['any change']()
        self.type('123')
        self.hold(Key.Key_Backspace, 3)
        self.assertEqual(self.top.pin, '')


class TextsTest(unittest.TestCase):
    def test_they_are_translated(self):
        folder = Path(app.__file__).parent
        source = (folder / 'modules/atv/settings.py').read_text(encoding='utf-8')
        body = re.search(r'def _damaged_text\(\):\n(.*?)\n\n\n', source, re.S).group(1)
        long = [''.join(re.findall(r"'((?:[^'\\]|\\.)*)'", call)) for call in re.findall(r'tr\((.*?)\)', body, re.S)]
        self.assertEqual(len(long), 2)
        for path in (folder / 'locales').glob('*.json'):
            texts = json.loads(path.read_text(encoding='utf-8'))
            for text in ['Too many attempts', 'Wait {0}', 'Required to restore a backup.',
                         'Required to reset the settings.', *long]:
                with self.subTest(path.name, text=text):
                    self.assertEqual(texts[text].count('{0}'), text.count('{0}'))


if __name__ == '__main__':
    unittest.main()
