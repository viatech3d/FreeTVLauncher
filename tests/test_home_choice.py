import importlib.util
import tempfile
import unittest
from pathlib import Path

from PyQt6.QtCore import Qt

from modules.keys import HomeChoice, KeyMap

SOURCE = Path(__file__).resolve().parents[1] / 'system' / 'bin' / 'freetvlauncher-keylock.py'
spec = importlib.util.spec_from_file_location('keylock_home', SOURCE)
keylock = importlib.util.module_from_spec(spec)
spec.loader.exec_module(keylock)


class HomeChoiceTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.choice = HomeChoice(Path(tmp.name) / 'home_button.json')

    def test_the_service_reads_what_the_launcher_chose(self):
        self.assertTrue(self.choice.assign(127 + 8, 'Menu'))
        self.assertEqual(keylock.home_code(self.choice.path), 127)
        self.assertEqual(self.choice.name(), 'Menu')
        self.assertTrue(self.choice.assign(172 + 8, 'Home'))        # it, pressed again
        self.assertEqual(keylock.home_code(self.choice.path), 127)
        self.choice.reset()
        self.assertIsNone(keylock.home_code(self.choice.path))

    def test_holding_ok_is_off_until_asked_for(self):
        flag = self.choice.path.with_name('hold_ok_menu')
        self.assertFalse(keylock.ok_is_menu(flag))
        self.choice.toggle_hold_ok()
        self.assertTrue(keylock.ok_is_menu(flag))
        self.choice.reset()
        self.assertFalse(keylock.ok_is_menu(flag))

    def test_the_buttons_to_move_around_stay_as_they_are(self):
        for code in (28, 103, 105, 106, 108, 158, 116):
            self.assertFalse(self.choice.assign(code + 8, 'x'), code)
        self.assertFalse(self.choice.assign(0, 'gamepad'))          # no key behind it
        self.assertFalse(self.choice.path.exists())


class KeyConflictTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.km = KeyMap(Path(tmp.name) / 'key_mappings.json')

    def test_who_has_a_button(self):
        self.assertEqual(self.km.owner(Qt.Key.Key_F, 'delete'), 'quick_search')
        self.assertEqual(self.km.owner(Qt.Key.Key_Menu, 'delete'), 'edit')      # built in
        self.assertIsNone(self.km.owner(Qt.Key.Key_F, 'quick_search'))
        self.assertIsNone(self.km.owner(Qt.Key.Key_F5, 'delete'))

    def test_the_one_that_had_it_loses_it(self):
        self.km.assign('delete', Qt.Key.Key_F)
        self.assertIsNone(self.km.current()['quick_search'])
        self.assertEqual(self.km.owner(Qt.Key.Key_F, 'settings'), 'delete')
        self.km.unassign(Qt.Key.Key_F)
        self.assertEqual(self.km.current()['quick_search'], Qt.Key.Key_F)

    def test_the_buttons_to_move_around_cannot_be_taken(self):
        self.assertTrue(self.km.protected(Qt.Key.Key_Return, 'delete'))
        self.assertFalse(self.km.protected(Qt.Key.Key_Return, 'launch'))
        self.assertFalse(self.km.protected(Qt.Key.Key_F, 'delete'))


if __name__ == '__main__':
    unittest.main()
