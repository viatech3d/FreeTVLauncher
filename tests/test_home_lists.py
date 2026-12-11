import unittest
from unittest import mock

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QWidget

from FreeTVLauncher import FreeTVLauncher
from modules.atv import settings, theme
from modules.atv.home import HomeScreen

app = QApplication.instance() or QApplication([])

INSTALLED = [{'name': 'Game', 'path': 'game', 'category': 'Games', 'source': 'system'},
             {'name': 'Player', 'path': 'player', 'category': 'Media', 'source': 'system'}]


class ListsTest(unittest.TestCase):
    def setUp(self):
        self.L = L = mock.MagicMock()
        L.apps = [{'name': 'Old', 'path': 'old', 'category': 'Games'}]
        L.is_favorite = FreeTVLauncher.is_favorite
        L.in_category = FreeTVLauncher.in_category
        L.category_label = str
        L.update_app = lambda a, **changes: a.update(changes)
        L.add_app = lambda a, **_: L.apps.append(a)

    def page(self, category=None):
        with mock.patch.object(settings.installed_apps, 'scan_installed', return_value=INSTALLED):
            return {i.title: i for i in settings.choose_apps_page(self.L, category).items}

    def test_leaving_favorites_keeps_the_category(self):
        self.page()['Old'].on()
        old = self.L.apps[0]
        self.assertFalse(self.L.is_favorite(old))
        self.assertTrue(self.L.in_category(old, 'Games'))

    def test_leaving_the_category_keeps_the_favorite(self):
        self.page('Games')['Old'].on()
        old = self.L.apps[0]
        self.assertTrue(self.L.is_favorite(old))
        self.assertFalse(self.L.in_category(old, 'Games'))

    def test_a_category_offers_only_its_apps(self):
        titles = self.page('Games')
        self.assertIn('Game', titles)
        self.assertNotIn('Player', titles)
        self.assertNotIn('Old', self.page('Media'))

    def test_added_to_one_list_only(self):
        self.page('Games')['Game'].on()
        self.page()['Player'].on()
        game, player = self.L.apps[1:]
        self.assertEqual((self.L.is_favorite(game), self.L.in_category(game, 'Games')), (False, True))
        self.assertEqual((self.L.is_favorite(player), self.L.in_category(player, 'Media')), (True, False))


class RowOrderTest(unittest.TestCase):
    def test_moving_in_one_row_leaves_the_others(self):
        L = mock.MagicMock()
        L.apps = [{'name': n, 'category': 'Games'} for n in 'abc']
        L.is_favorite, L.in_category = FreeTVLauncher.is_favorite, FreeTVLauncher.in_category
        L.home_order.return_value = ['@apps', 'Games']
        L.category_label = str
        L.config_data = {'category_rows': True, 'youtube_rows': False}
        L.running, L.recents = {}, []
        parent = QWidget()
        for name in ('apps', 'config_data', 'is_favorite', 'in_category', 'home_order', 'category_label', 'category_visible'):
            setattr(parent, name, getattr(L, name))
        home = HomeScreen(parent, theme.Scale(1920, 1080), None)
        home.L = L
        home.moving = home.focused_item()
        home._move_key(Qt.Key.Key_Right)
        names = [[L.apps[i]['name'] for i in row['items'] if i != 'add'] for row in home.rows]
        self.assertEqual(names, [['b', 'a', 'c'], ['a', 'b', 'c']])
        self.assertEqual([a['name'] for a in L.apps], ['a', 'b', 'c'])
