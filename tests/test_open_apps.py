import unittest
from unittest import mock

from PyQt6.QtWidgets import QApplication, QWidget

from FreeTVLauncher import FreeTVLauncher
from modules.atv import theme
from modules.atv.home import HomeScreen

app = QApplication.instance() or QApplication([])


class OpenAppsTest(unittest.TestCase):
    def setUp(self):
        self.listed = {'name': 'Listed', 'path': 'listed', 'category': 'Games'}
        self.other = {'name': 'Network', 'path': 'settings'}
        L = self.L = mock.MagicMock()
        L.apps = [self.listed]
        L.running, L.front, L.recents = {10: self.listed, 20: self.other}, 20, []
        L.config_data = {'youtube_rows': False}
        L.home_order.return_value = ['@apps']
        L.is_favorite = FreeTVLauncher.is_favorite
        parent = QWidget()
        for name in ('apps', 'config_data', 'is_favorite', 'home_order', 'running', 'front'):
            setattr(parent, name, getattr(L, name))
        self.home = HomeScreen(parent, theme.Scale(1920, 1080), None)
        self.home.L = L

    def test_unlisted_apps_are_in_the_open_row_only(self):
        rows = {r['kind']: [self.home.app(i)['name'] for i in r['items'] if i != 'add'] for r in self.home.rows}
        self.assertEqual(rows, {'open': ['Network', 'Listed'], 'apps': ['Listed']})

    def test_ok_on_an_unlisted_app_returns_to_it(self):
        self.L.pid_of.return_value = 20
        self.home._activate()
        self.L.resume_app.assert_called_once_with(20)
        self.L.launch_app.assert_not_called()


class CloseTest(unittest.TestCase):
    def test_apps_are_closed_before_shutting_down(self):
        L = mock.MagicMock()
        L.running = {1: {}}
        with mock.patch('FreeTVLauncher.QTimer'), mock.patch('FreeTVLauncher.subprocess.call') as call:
            FreeTVLauncher.power_action(L, 'shutdown')
        L.close_all_apps.assert_called_once()
        call.assert_not_called()

    def test_removing_an_open_app_closes_it(self):
        L = mock.MagicMock()
        entry = {'name': 'a'}
        L.apps = [entry]
        FreeTVLauncher.remove_app(L, entry)
        L.close_app.assert_called_once_with(entry, silent=True)
