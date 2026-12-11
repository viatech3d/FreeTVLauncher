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
