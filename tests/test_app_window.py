import os
import tempfile
import unittest
from unittest import mock

from modules import app_window


class EffectsTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.loaded = {'scale', 'squash', 'blur'}
        patches = [mock.patch.dict(os.environ, {'XDG_RUNTIME_DIR': folder.name}),
                   mock.patch.object(app_window, '_call', self.kwin)]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def kwin(self, path, interface, method, *args):
        if method == 'isEffectLoaded':
            return f'b {str(args[1] in self.loaded).lower()}'
        if method == 'unloadEffect':
            self.loaded.discard(args[1])
        if method == 'loadEffect':
            self.loaded.add(args[1])
        return ''

    def test_animations_off_while_an_app_runs(self):
        app_window.start()
        self.assertEqual(self.loaded, {'blur'})
        app_window.start()              # a second app before the first stops
        app_window.stop()
        self.assertEqual(self.loaded, {'scale', 'squash', 'blur'})

    def test_stop_without_start_changes_nothing(self):
        app_window.stop()
        self.assertEqual(self.loaded, {'scale', 'squash', 'blur'})


class PanelsTest(unittest.TestCase):
    """The panels of the desktop are only seen in desktop mode."""

    def hidden(self, **state):
        from types import SimpleNamespace
        from FreeTVLauncher import FreeTVLauncher
        launcher = SimpleNamespace(**{'desktop_open': False, 'lock_keys': True, 'inputs_enabled': True,
                                      '_panels_hidden': None, **state})
        with mock.patch.object(app_window, 'hide_panels') as hide:
            FreeTVLauncher.sync_panels(launcher)
            FreeTVLauncher.sync_panels(launcher)        # nothing changed: not asked again
        hide.assert_called_once()
        return hide.call_args.args[0]

    def test_only_in_desktop_mode(self):
        self.assertTrue(self.hidden())
        self.assertTrue(self.hidden(inputs_enabled=False))
        self.assertFalse(self.hidden(desktop_open=True, inputs_enabled=False))

    def test_unlocked_user_keeps_them_in_the_launcher(self):
        self.assertFalse(self.hidden(lock_keys=False))
        self.assertTrue(self.hidden(lock_keys=False, inputs_enabled=False))

    def test_one_script_takes_the_place_of_the_other(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {'XDG_RUNTIME_DIR': folder}), \
                mock.patch.object(app_window, '_run_script', return_value=True) as run:
            app_window.hide_panels(True)
            app_window.hide_panels(False)
        self.assertEqual([c.args[1] for c in run.call_args_list], [app_window.PANELS_NAME] * 2)
