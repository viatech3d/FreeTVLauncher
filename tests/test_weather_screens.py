"""The weather on the screens: where the focus is at each step, and what is painted in each state."""
import datetime
import json
import unittest
from unittest import mock

from PyQt6.QtCore import QEvent, QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QImage, QKeyEvent, QPainter, QRawFont
from PyQt6.QtWidgets import QApplication, QWidget

from FreeTVLauncher import FreeTVLauncher
from modules import i18n
from modules.atv import home as home_module, settings, theme, weather_settings
from modules.atv.home import HomeScreen
from modules.atv.panel import SidePanel, TextInput
from modules.i18n import tr

app = QApplication.instance() or QApplication([])
OK, UP, DOWN, BACK = Qt.Key.Key_Return, Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_Escape
MADRID = {'name': 'Madrid', 'region': 'Madrid', 'country': 'Spain', 'lat': 40.4, 'lon': -3.7, 'timezone': 'Europe/Madrid'}
TOKYO = {'name': 'Tokyo', 'region': '', 'country': 'Japan', 'lat': 35.7, 'lon': 139.7, 'timezone': 'Asia/Tokyo'}
MONDAY = datetime.date(2026, 6, 1)
ICONS = ('wb_sunny', 'nights_stay', 'cloud', 'dehaze', 'grain', 'ac_unit', 'opacity', 'flash_on')


class Weather:
    """What the screens use of modules.weather.Weather, with the answers at hand."""

    def __init__(self, config):
        self.config, self.state, self.zone = config, 'ready', False
        self.at, self.icon, self.text, self.rain = '12º', 'opacity', 'Rain', 60
        self.first_hour, self.reloads, self.searches = 14, 0, []

    @property
    def city(self):
        return self.config.get('weather_city')

    def status(self):
        return self.state if self.city else 'off'

    def _look(self):
        return {'icon': self.icon, 'text': self.text}

    def now(self):
        return {'temp': self.at, **self._look()} if self.status() == 'ready' else None

    def hours(self):
        return [{'time': f'{self.first_hour + i}:00', 'temp': self.at, 'rain': self.rain, **self._look()} for i in range(8)]

    def days(self):
        return [{'date': MONDAY + datetime.timedelta(i), 'today': i == 0, 'max': '14º', 'min': '6º', 'rain': self.rain,
                 **self._look()} for i in range(7)]

    def updated(self):
        return '13:45'

    def other_zone(self):
        return self.zone

    def search(self, text, done):
        self.searches.append((text, done))

    def reload(self):
        self.reloads += 1

    def answer(self, found):
        self.searches[-1][1](found)


class WeatherCase(unittest.TestCase):
    def setUp(self):
        self.L = L = mock.MagicMock()
        L.config_data = {'weather_city': dict(MADRID)}
        L.set_option.side_effect = L.config_data.__setitem__
        L.weather = self.weather = Weather(L.config_data)
        self.parent = QWidget()
        L.panel = self.panel = SidePanel(self.parent, theme.Scale(1920, 1080))
        self.panel.resize(1920, 1080)

    def press(self, *keys):
        for k in keys:
            self.panel.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, k, Qt.KeyboardModifier.NoModifier))

    @property
    def page(self):
        return self.panel.stack[-1]

    @property
    def focused(self):
        return self.page.items[self.page.idx]

    def titles(self):
        return [i.title for i in self.page.items]

    def focus(self, key):
        self.page.idx = [i.key for i in self.page.items].index(key)

    def type(self, text):
        """Confirms `text` with the OK of the remote."""
        self.assertIsInstance(self.page, TextInput)
        self.page.text = text
        rows = self.page.rows()
        self.page.kr, self.page.kc = len(rows) - 1, len(rows[-1]) - 1
        self.press(OK)


class CitySearchTest(WeatherCase):
    def setUp(self):
        super().setUp()
        self.L.config_data.clear()
        self.panel.open(weather_settings.weather_page(self.L))

    def search(self, text='tok'):
        self.focus('city')
        self.press(OK)
        self.type(text)

    def test_the_focus_from_the_search_to_the_choice(self):
        self.assertEqual((self.focused.key, self.focused.title), ('city', tr('Choose city...')))
        self.search()
        self.assertEqual(self.focused.key, 'loading')
        self.weather.answer([MADRID, TOKYO])
        self.assertEqual(self.focused.title, 'Madrid')
        self.assertEqual([i.subtitle for i in self.page.items[:2]], ['Madrid, Spain', 'Japan'])
        self.press(DOWN, OK)
        self.assertEqual(self.L.config_data['weather_city'], TOKYO)
        self.assertEqual(self.weather.reloads, 1)
        self.assertEqual(len(self.panel.stack), 1)
        self.assertEqual((self.page.items[0].title, self.page.items[0].subtitle), (tr('Change city...'), 'Tokyo'))
        self.assertEqual(self.focused.key, 'c')

    def test_choosing_with_two_presses_changes_nothing_else(self):
        for unit in ('c', 'f'):
            with self.subTest(unit):
                self.L.config_data.update(weather_city=dict(MADRID), weather_unit=unit)
                self.panel.refresh()
                self.search()
                self.weather.answer([TOKYO])
                self.press(OK, OK)
                self.assertEqual((len(self.panel.stack), self.focused.key), (1, unit))
                self.assertEqual(self.L.config_data, {'weather_city': TOKYO, 'weather_unit': unit})

    def test_it_is_asked_once_for_each_confirmed_text(self):
        self.search(' tok ')
        for _ in range(3):
            self.panel.refresh()
            self.panel.grab()
        self.assertEqual([text for text, _ in self.weather.searches], ['tok'])

    def test_a_short_text_is_not_searched(self):
        for text in ('', ' t '):
            self.search(text)
            self.L.toast.assert_called_with(tr('Type at least 2 letters'), 'info')
            self.assertIsInstance(self.page, TextInput)
            self.assertEqual(self.page.text, text.strip())
            self.press(BACK)
            self.assertEqual(self.focused.key, 'city')
        self.assertEqual(self.weather.searches, [])

    def test_searching_again_after_nothing_or_a_failure(self):
        for answer, text in (([], 'No cities found'), (None, 'Could not search. Check the connection.')):
            with self.subTest(text):
                self.search()
                self.weather.answer(answer)
                self.assertEqual(self.titles()[0], tr(text))
                self.assertEqual(self.focused.key, 'again')
                self.press(OK)
                self.assertEqual(self.page.text, 'tok')
                self.type('madrid')
                self.assertEqual((self.page.title, self.focused.key), ('madrid', 'loading'))
                self.weather.answer([MADRID])
                self.assertEqual(self.focused.title, 'Madrid')
                self.press(BACK)
                self.assertEqual((len(self.panel.stack), self.focused.key), (1, 'city'))

    def test_leaving_the_keyboard_goes_back_to_search_again(self):
        self.search()
        self.weather.answer([])
        self.press(OK, BACK)
        self.assertEqual(self.focused.key, 'again')

    def test_an_answer_with_the_page_closed_changes_nothing(self):
        self.search()
        self.press(BACK)
        self.focus('f')
        page, rows = self.page, self.page.items
        self.weather.answer([TOKYO])
        self.assertIs(self.page, page)
        self.assertIs(self.page.items, rows)
        self.assertEqual(self.focused.key, 'f')
        self.search()
        self.panel.close()
        self.weather.answer([TOKYO])
        self.assertFalse(self.panel.is_open)
        self.assertNotIn('weather_city', self.L.config_data)


class WeatherSettingsTest(WeatherCase):
    def setUp(self):
        super().setUp()
        self.panel.open(weather_settings.weather_page(self.L))

    def test_removing_the_city(self):
        self.focus('remove')
        self.press(OK)
        self.assertEqual(self.focused.title, tr('Cancel'))
        self.press(OK)
        self.assertEqual(self.focused.key, 'remove')
        self.press(OK, UP, OK)
        self.assertIsNone(self.L.config_data['weather_city'])
        self.assertEqual(self.weather.reloads, 1)
        self.assertEqual((len(self.panel.stack), self.focused.key), (1, 'city'))
        self.assertEqual(self.focused.title, tr('Choose city...'))
        self.assertNotIn('remove', [i.key for i in self.page.items])

    def test_the_unit(self):
        self.assertEqual([i.key for i in self.page.items if i.kind == 'radio' and i.state()], ['c'])
        self.focus('f')
        self.press(OK)
        self.assertEqual(self.L.config_data['weather_unit'], 'f')
        self.assertEqual(self.weather.reloads, 1)
        self.assertEqual(self.focused.key, 'f')
        self.assertEqual([i.key for i in self.page.items if i.kind == 'radio' and i.state()], ['f'])

    def test_the_menu_tells_where_it_is(self):
        self.L.apps = []
        rows = {i.title: i.subtitle for i in settings.root(self.L).items}
        self.assertEqual(rows[tr('Home screen')], tr('Rows, clock, weather, sounds'))

    def test_the_row_in_home_screen_settings(self):
        for city, subtitle in ((MADRID, 'Madrid'), (None, tr('Off'))):
            self.L.config_data['weather_city'] = city
            rows = settings.home_prefs_page(self.L).items
            self.assertEqual([i.subtitle for i in rows if i.title == tr('Weather')], [subtitle])


class ForecastTest(WeatherCase):
    def open(self):
        self.panel.open(weather_settings.ForecastPage(self.L))
        self.panel.grab()

    def test_with_data(self):
        self.open()
        rows = self.page.items
        self.assertEqual(self.page.title, 'Madrid')
        self.assertEqual((rows[0].title, rows[9].title), (tr('Next hours'), tr('Next days')))
        rain = tr('Chance of precipitation: {0}%').format(60)
        self.assertEqual((rows[1].title, rows[1].subtitle), ('14:00 · 12º', f'Rain · {rain}'))
        self.assertEqual(rows[10].subtitle, f'Rain · {rain}')
        self.assertEqual([rows[10].title, rows[11].title],
                         [f"{tr('Today')} · 14º / 6º", f"{tr('Tuesday')} · 14º / 6º"])
        self.assertEqual(self.page.desc, tr('Updated at {0}').format('13:45'))
        self.weather.zone = True
        self.panel.refresh()
        self.assertIn(tr('Local time in {0}').format('Madrid'), self.page.desc)

    def test_no_chance_of_rain(self):
        for self.weather.rain in (0, None):
            with self.subTest(self.weather.rain):
                self.open()
                self.assertEqual([self.page.items[i].subtitle for i in (1, 10)], ['Rain', 'Rain'])

    def test_an_unknown_look(self):
        self.weather.icon, self.weather.text, self.weather.rain = None, '', None
        self.open()
        self.assertEqual((self.page.items[1].title, self.page.items[1].subtitle), ('14:00 · 12º', ''))

    def test_without_data(self):
        for state, title in (('loading', 'Loading\u2026'), ('offline', 'No recent weather data')):
            with self.subTest(state):
                self.weather.state = state
                self.open()
                self.assertEqual(self.titles(), [tr(title), tr('Weather data by Open-Meteo.com (CC BY 4.0)')])
                self.assertIsNone(self.page.desc)

    def test_new_data_does_not_move_the_focus(self):
        self.weather.state = 'loading'
        self.open()
        self.weather.state = 'ready'
        weather_settings.changed(self.L)
        self.assertEqual(self.focused.key, ('hour', '14:00'))
        self.press(DOWN, DOWN)
        self.weather.first_hour = 15            # an hour later
        weather_settings.changed(self.L)
        self.assertEqual(self.focused.key, ('hour', '16:00'))
        self.L.home.update.assert_called()

    def test_new_data_on_another_page(self):
        self.panel.open(weather_settings.weather_page(self.L))
        self.focus('f')
        rows = self.page.items
        weather_settings.changed(self.L)
        self.assertIs(self.page.items, rows)
        self.assertEqual(self.focused.key, 'f')
        self.panel.close()
        weather_settings.changed(self.L)
        self.assertFalse(self.panel.is_open)


class QuickSettingsTest(WeatherCase):
    def test_the_tile(self):
        self.panel.open(settings.quick_settings(self.L))
        tile = self.page.items[-1]
        self.assertEqual((tile.kind, tile.title, tile.subtitle), ('tile', tr('Weather'), '12º Rain'))
        self.assertTrue(self.page.desc().replace('\u2060', '').endswith('12º Rain  ·  Open-Meteo.com'))
        self.page.idx = len(self.page.items) - 1
        self.press(OK)
        self.assertIsInstance(self.page, weather_settings.ForecastPage)
        self.press(BACK)
        self.assertEqual(self.focused.title, tr('Weather'))

    def test_without_data_or_city(self):
        self.weather.state = 'offline'
        self.panel.open(settings.quick_settings(self.L))
        self.assertEqual(self.page.items[-1].subtitle, 'Madrid')
        self.assertNotIn('Open-Meteo', self.page.desc())
        self.L.config_data['weather_city'] = None
        self.panel.refresh()
        self.assertNotIn(tr('Weather'), self.titles())
        self.assertNotIn('Open-Meteo', self.page.desc())


class HomeWeatherTest(WeatherCase):
    def setUp(self):
        super().setUp()
        theme.load_fonts()          # the real widths
        L = self.L
        L.apps = [{'name': 'a', 'category': 'Games'}]
        L.is_favorite, L.in_category = FreeTVLauncher.is_favorite, FreeTVLauncher.in_category
        L.home_order.return_value = ['@apps']
        L.category_label = str
        L.running, L.recents = {}, []
        L.sleep_deadline = None
        L.notices.unread.return_value = 0
        L.background_manager.caption.return_value = 'A very long photo title ' * 12
        for name in ('apps', 'config_data', 'is_favorite', 'in_category', 'home_order', 'category_label',
                     'category_visible'):
            setattr(self.parent, name, getattr(L, name))
        self.home = HomeScreen(self.parent, theme.Scale(1920, 1080), None)
        self.home.L = L
        self.home.resize(1920, 1080)

    def painted(self, paint):
        """What was written, as {text: where its letters are}."""
        shown = {}

        class Painter(QPainter):
            def drawText(self, *args):
                if len(args) == 3 and isinstance(args[0], QRectF):
                    shown[args[2]] = self.boundingRect(*args)
                super().drawText(*args)
        image = QImage(1920, 1080, QImage.Format.Format_ARGB32_Premultiplied)
        p = Painter(image)
        paint(p)
        p.end()
        return shown

    def test_the_place_is_kept_until_the_data_arrives(self):
        with_data = self.home._top_geom()
        for state in ('loading', 'offline'):
            self.weather.state = state
            self.assertEqual(self.home._top_geom(), with_data)
            shown = self.painted(self.home._paint_topbar)
            self.assertNotIn('12º', shown)
            self.assertNotIn(home_module.WEATHER_SOURCE, shown)
        self.L.config_data['weather_city'] = None
        without = self.home._top_geom()
        self.assertEqual(without['settings'].left() - with_data['settings'].left(), 120)

    def test_the_top_bar(self):
        for show_clock in (True, False):
            for temp in ('12º', '-12º', '104º'):
                with self.subTest(temp, clock=show_clock):
                    self.L.config_data['show_clock'] = show_clock
                    self.weather.at = temp
                    shown = self.painted(self.home._paint_topbar)
                    slot = self.home._top_geom()['weather']
                    icon = shown[theme.ICONS['opacity']]
                    self.assertGreaterEqual(icon.left(), slot.left() - 1)
                    self.assertLess(icon.right(), shown[temp].left())
                    self.assertLessEqual(shown[temp].right(), slot.right() + 1)
                    self.assertGreaterEqual(shown[home_module.WEATHER_SOURCE].left(), slot.left())

    def test_the_source_is_read_over_a_light_photo(self):
        def light(color):
            parts = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in color.getRgbF()[:3]]
            return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]
        where = self.painted(self.home._paint_topbar)[home_module.WEATHER_SOURCE].toRect()
        image = QImage(1920, 1080, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(QColor(250, 250, 250))
        p = QPainter(image)
        self.home._paint_scrims(p)
        self.home._paint_topbar(p)
        p.end()
        behind = max(light(image.pixelColor(x, y)) for x in (where.left() - 3, where.right() + 3)
                     for y in range(where.top() + 5, where.bottom() - 5))
        letters = max(light(image.pixelColor(x, y)) for x in range(where.left(), where.right())
                      for y in range(where.top(), where.bottom()))
        self.assertGreater((letters + 0.05) / (behind + 0.05), 4.5)

    def test_the_screensaver(self):
        for temp in ('12º', '-12º', '104º'):
            with self.subTest(temp):
                self.weather.at = temp
                with mock.patch.object(home_module, 'datetime') as clock:
                    clock.now.return_value = datetime.datetime(2026, 9, 23, 20, 44)
                    shown = self.painted(self.home._paint_ambient)
                title = next(r for t, r in shown.items() if t.startswith('A very'))
                source = shown[home_module.WEATHER_SOURCE]
                self.assertAlmostEqual(shown['20:44'].left() - shown[temp].right(), 40, delta=2)
                self.assertGreater(shown[theme.ICONS['opacity']].left(), title.right())
                self.assertLessEqual(source.bottom(), 1080)
        self.weather.state = 'offline'
        self.assertNotIn(home_module.WEATHER_SOURCE, self.painted(self.home._paint_ambient))

    def test_an_unknown_look(self):
        self.weather.icon, self.weather.text = None, ''
        self.assertIn('12º', self.painted(self.home._paint_topbar))
        self.assertIn('12º', self.painted(self.home._paint_ambient))


class IconsTest(unittest.TestCase):
    def test_the_font_has_them(self):
        font = QRawFont(str(theme.FONTS_DIR / 'MaterialIcons-Regular.ttf'), 30)
        self.assertEqual([n for n in ICONS if not font.supportsCharacter(theme.ICONS[n])], [])

    def test_partly_cloudy_has_a_sun_and_a_cloud(self):
        theme.load_fonts()
        image = QImage(100, 100, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(0)
        p = QPainter(image)
        theme.draw_icon(p, 'partly_cloudy', QRectF(0, 0, 100, 100), QColor('white'))
        p.end()
        self.assertGreater(image.pixelColor(70, 30).alpha(), 200)       # the sun
        self.assertGreater(image.pixelColor(40, 65).alpha(), 200)       # the cloud
        self.assertEqual(image.pixelColor(5, 5).alpha(), 0)


class TranslationsTest(unittest.TestCase):
    def test_every_language_has_the_texts(self):
        texts = ['Rows, clock, weather, sounds', 'Chance of precipitation: {0}%',
                 'Weather', 'Next hours', 'Next days', 'Today', 'Local time in {0}', 'Updated at {0}',
                 'Weather data by Open-Meteo.com (CC BY 4.0)', 'No recent weather data', 'It will try again by itself',
                 'Choose city...', 'Change city...', 'Remove city', 'The weather will no longer be shown.', 'Temperature',
                 'City', 'Type at least 2 letters', 'No cities found', 'Could not search. Check the connection.',
                 'Search again', 'Places: Open-Meteo.com, GeoNames']
        for file in i18n.LOCALES_DIR.glob('*.json'):
            words = json.loads(file.read_text(encoding='utf-8'))
            for text in texts:
                with self.subTest(text, language=file.stem):
                    self.assertTrue(words.get(text))
                    self.assertEqual('Open-Meteo.com' in text, 'Open-Meteo.com' in words[text])
                    self.assertEqual('{0}' in text, '{0}' in words[text])


if __name__ == '__main__':
    unittest.main()
