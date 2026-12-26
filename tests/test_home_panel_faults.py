import json
import unittest
from pathlib import Path
from unittest import mock

from PyQt6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt
from PyQt6.QtGui import QImage, QKeyEvent, QMouseEvent, QPainter, QWheelEvent
from PyQt6.QtWidgets import QApplication, QWidget

from FreeTVLauncher import FreeTVLauncher
from modules.atv import home as home_module, notifications, theme
from modules.atv.art import ArtCache
from modules.atv.home import HomeScreen
from modules.atv.panel import Item, Page, SidePanel, TextInput

app = QApplication.instance() or QApplication([])
OK = Qt.Key.Key_Return
NO_MODS = Qt.KeyboardModifier.NoModifier


def key(k, repeat=False):
    return QKeyEvent(QEvent.Type.KeyPress, k, NO_MODS, 0, 0, 0, '', repeat)


def click(x, y):
    p = QPointF(x, y)
    left = Qt.MouseButton.LeftButton
    return QMouseEvent(QEvent.Type.MouseButtonPress, p, p, left, left, NO_MODS)


def wheel(dy):
    return QWheelEvent(QPointF(5, 5), QPointF(5, 5), QPoint(), QPoint(0, dy), Qt.MouseButton.NoButton, NO_MODS,
                       Qt.ScrollPhase.NoScrollPhase, False)


class HomeCase(unittest.TestCase):
    def setUp(self):
        self.L = L = mock.MagicMock()
        L.apps = [{'name': n, 'category': 'Games'} for n in 'abc']
        L.is_favorite, L.in_category = FreeTVLauncher.is_favorite, FreeTVLauncher.in_category
        L.home_order.return_value = ['@apps', 'Games']
        L.category_label = str
        L.config_data = {'category_rows': True, 'youtube_rows': False}
        L.running, L.recents = {}, []
        L.weather = None
        self.parent = QWidget()
        for name in ('apps', 'config_data', 'is_favorite', 'in_category', 'home_order', 'category_label',
                     'category_visible'):
            setattr(self.parent, name, getattr(L, name))
        self.home = HomeScreen(self.parent, theme.Scale(1920, 1080), None)
        self.home.L = L
        self.home.resize(1920, 1080)


class MovingAnAppTest(HomeCase):
    def test_holding_ok_on_move_does_not_end_it(self):
        self.home.open_menu()
        self.home.menu['idx'] = [i[0] for i in self.home.menu['items']].index('move')
        self.home.keyPressEvent(key(OK))
        self.home.keyPressEvent(key(OK, repeat=True))
        self.assertIsNotNone(self.home.moving)
        self.home.keyPressEvent(key(OK))
        self.assertIsNone(self.home.moving)

    def test_the_wheel_does_not_leave_the_row(self):
        self.home.moving = self.home.focused_item()
        self.home.wheelEvent(wheel(-120))
        self.assertEqual(self.home.row, 0)
        self.home.keyPressEvent(key(Qt.Key.Key_Right))
        self.assertEqual([self.L.apps[i]['name'] for i in self.home.rows[0]['items'][:3]], ['b', 'a', 'c'])

    def test_a_click_drops_the_app_and_opens_nothing(self):
        self.home.moving = self.home.focused_item()
        self.home._hits = [(QRectF(0, 0, 100, 100), ('card', 0, 0))]
        self.home.mousePressEvent(click(50, 50))
        self.L.launch_app.assert_not_called()
        self.assertIsNone(self.home.moving)


class SameTitleRowsTest(HomeCase):
    def test_focus_stays_in_its_row(self):
        def row(sid):
            return {'id': 'next', 'title': 'Continue watching',
                    'items': [{'id': f'{sid}:1', 'src': sid, 'title': sid, 'action': 'play', 'target': 'x'}]}
        self.L.sources.rows.return_value = [('@src:one:next', {}, row('one')), ('@src:two:next', {}, row('two'))]
        self.L.home_order.return_value = ['@apps', '@src:one:next', '@src:two:next']
        self.home.rebuild()
        self.home.row = 2
        self.home.rebuild()
        self.assertEqual(self.home.row, 2)
        self.assertEqual(self.home.focused_item()['src'], 'two')


class DateTest(unittest.TestCase):
    def test_the_month_keeps_its_capital(self):
        with mock.patch.object(home_module, 'spanish_date', return_value='Samstag, 26. Dezember'):
            self.assertEqual(home_module.sentence_date(), 'Samstag, 26. Dezember')
        with mock.patch.object(home_module, 'spanish_date', return_value='sábado, 26 de diciembre'):
            self.assertEqual(home_module.sentence_date(), 'Sábado, 26 de diciembre')


class PanelCase(unittest.TestCase):
    def setUp(self):
        self.parent = QWidget()
        self.parent.resize(1920, 1080)
        self.panel = SidePanel(self.parent, theme.Scale(1920, 1080))
        self.panel.resize(1920, 1080)


class HeldKeyTest(PanelCase):
    def setUp(self):
        super().setUp()
        self.panel.open(Page('One', items=[
            Item('action', 'Rename', on=lambda: self.panel.text_input('Name', 'TV', self.fail))]))

    def test_the_press_that_opens_the_keyboard_types_nothing(self):
        self.panel.keyPressEvent(key(OK))
        for _ in range(4):
            self.panel.keyPressEvent(key(OK, repeat=True))
        self.assertEqual(self.panel.stack[-1].text, 'TV')

    def test_a_key_held_on_the_keyboard_still_repeats(self):
        self.panel.keyPressEvent(key(OK))
        self.panel.keyPressEvent(key(OK))
        self.panel.keyPressEvent(key(OK, repeat=True))
        self.assertEqual(self.panel.stack[-1].text, 'TVqq')


class AccentsTest(PanelCase):
    """The letters of the language: a folder, a game or a network may have them in its name."""
    def input(self, language):
        with mock.patch('modules.atv.panel.LANGUAGE', language):
            page = TextInput('Name')
        self.panel.open(page)
        return page

    def test_they_are_there(self):
        for language, letters in (('es', 'áéíóúüñ'), ('fr', 'àâçéèêëîïôùûœ'), ('de', 'äöüß'), ('it', 'àèéìòù'),
                                  ('en', '')):
            with self.subTest(language):
                page = self.input(language)
                found = {k for row in page.rows() for k, _ in row}
                page.press('mode')
                found |= {k for row in page.rows() for k, _ in row}
                self.assertLessEqual(set(letters), found)
                self.assertTrue(all(sum(span for _, span in row) <= 10.001 for row in page.rows()))
                page.press('shift')
                self.assertTrue(all(len(k) == 1 for row in page.rows()[:-1] for k, _ in row))

    def test_the_focus_stays_on_the_key_of_the_symbols(self):
        page = self.input('es')
        page.kr, page.kc = len(page.rows()) - 1, 0
        for _ in range(2):
            self.panel.keyPressEvent(key(OK))
            self.assertEqual(page.key_at(), 'mode')


class PanelStackTest(PanelCase):
    def test_opening_over_an_open_page_leaves_it(self):
        left = []
        self.panel.open(Page('Scan', items=[Item('info', 'x')], on_leave=lambda: left.append(1)))
        self.panel.open(Page('Other', items=[Item('info', 'x')]))
        self.assertEqual(left, [1])

    def test_going_back_up_shows_the_heading(self):
        page = Page('One', items=[Item('header', 'Group')] + [Item('action', str(n)) for n in range(30)])
        self.panel.open(page)
        page.idx = 30
        self.panel.grab()
        self.assertGreater(page.scroll, 0)
        page.idx = 1
        self.panel.grab()
        self.assertEqual(page.scroll, 0)


    def test_the_last_item_shows_the_note_after_it(self):
        page = Page('One', items=[Item('action', str(n)) for n in range(30)] + [Item('note', 'A long note. ' * 40)])
        self.panel.open(page)
        page.idx = 29
        self.panel.grab()
        self.assertLessEqual(page._layout[-1][1].bottom() - page.scroll, 1080)


class ScreensaverCaptionTest(HomeCase):
    def test_a_long_photo_title_is_cut_with_dots(self):
        painter = mock.MagicMock()
        image = QImage(1920, 1080, QImage.Format.Format_ARGB32_Premultiplied)
        real = QPainter(image)
        painter.fontMetrics.side_effect = real.fontMetrics
        painter.setFont.side_effect = real.setFont
        self.L.background_manager.caption.return_value = 'A very long photo title ' * 12
        self.home._paint_ambient(painter)
        rect, _, text = painter.drawText.call_args.args
        fits = real.fontMetrics().horizontalAdvance(text) <= rect.width()
        real.end()
        self.assertTrue(text.endswith('\u2026'), text)
        self.assertTrue(fits)


class GeneratedBannerTest(unittest.TestCase):
    def test_a_long_name_is_cut_with_dots(self):
        shown = []

        class Painter(QPainter):
            def drawText(self, *args):
                shown.append((args[-1], self.font().pixelSize()))
                super().drawText(*args)
        with mock.patch('modules.atv.art.QPainter', Painter):
            for w, h in ((264, 148), (1280, 720)):      # a card, the saved banner
                ArtCache()._generated('A very long name ' * 8, w, h, 10)
                text, px = shown.pop()
                self.assertTrue(text.endswith('\u2026'), text)
                self.assertGreaterEqual(px, h * 0.06)


class NoticesFocusTest(PanelCase):
    def setUp(self):
        super().setUp()
        self.L = mock.MagicMock()
        self.L.notices.items = [{'key': k, 'title': k, 'time': 0} for k in ('a', 'b', 'c')]
        self.page = notifications.page(self.L)

    def test_a_new_notice_does_not_take_the_focus(self):
        self.page.idx = 1
        self.L.notices.items.insert(0, {'key': 'new', 'title': 'new', 'time': 0})
        self.page.refresh()
        self.assertEqual(self.page.items[self.page.idx].title, 'b')

    def test_dismissing_one_goes_to_its_neighbour(self):
        self.page.idx = 1
        del self.L.notices.items[1]
        self.page.refresh()
        self.assertEqual(self.page.items[self.page.idx].title, 'c')


class LocaleSpacesTest(unittest.TestCase):
    def test_pieces_that_are_joined_keep_their_spaces(self):
        for path in (Path(home_module.__file__).parents[2] / 'locales').glob('*.json'):
            for source, text in json.loads(path.read_text(encoding='utf-8')).items():
                with self.subTest(path.name, text=source):
                    self.assertEqual((source[:1] == ' ', source[-1:] == ' '), (text[:1] == ' ', text[-1:] == ' '))


if __name__ == '__main__':
    unittest.main()
