"""The weather: what is shown, when it is asked for, and what happens when the answer is no good."""
import contextlib
import errno
import io
import json
import math
import os
import tempfile
import threading
import time
import unittest
import urllib.error
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtCore import QObject, pyqtSignal  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from modules import weather  # noqa: E402
from modules.atv import settings  # noqa: E402
from modules.i18n import tr  # noqa: E402

qt = QApplication.instance() or QApplication([])

MADRID = {'name': 'Madrid', 'region': 'Madrid', 'country': 'España', 'lat': 40.4165, 'lon': -3.70256,
          'timezone': 'Europe/Madrid'}
TOKYO = {'name': 'Tokio', 'region': '', 'country': 'Japón', 'lat': 35.6895, 'lon': 139.69171,
         'timezone': 'Asia/Tokyo'}
MIN = 60


def utc(*when):
    return datetime(*when, tzinfo=timezone.utc).timestamp()


NOON = utc(2026, 6, 15, 12, 10)


def wait(until, seconds=5):
    end = time.monotonic() + seconds
    while not until():
        if time.monotonic() > end:
            return False
        qt.processEvents()
        time.sleep(0.002)
    return True


def settle():
    """Time for something that must not happen."""
    end = time.monotonic() + 0.02
    while time.monotonic() < end:
        qt.processEvents()
        time.sleep(0.002)


class Clock:
    """In the place of the time module."""

    def __init__(self, now):
        self.now, self.up = now, 1000.0

    def time(self):
        return self.now

    def monotonic(self):
        return self.up

    def go(self, seconds):
        self.now += seconds
        self.up += seconds


def forecast(now=NOON, zone='Europe/Madrid', temp=20.0, code=0, is_day=1):
    """What the server says, with a single offset for everything as it does."""
    offset = int(datetime.fromtimestamp(now, ZoneInfo(zone)).utcoffset().total_seconds())
    hour = int((now + offset) // 3600 * 3600 - offset)
    midnight = int((now + offset) // 86400 * 86400 - offset)
    return {
        'latitude': 40.4, 'longitude': -3.7, 'timezone': zone, 'utc_offset_seconds': offset,
        'current': {'time': int(now), 'interval': 900, 'temperature_2m': temp, 'weather_code': code, 'is_day': is_day},
        'hourly': {'time': [hour + i * 3600 for i in range(12)], 'temperature_2m': [temp + i for i in range(12)],
                   'weather_code': [code] * 12, 'is_day': [is_day] * 12,
                   'precipitation_probability': [i * 5 for i in range(12)]},
        'daily': {'time': [midnight + i * 86400 for i in range(7)], 'weather_code': [code] * 7,
                  'temperature_2m_max': [temp + 5] * 7, 'temperature_2m_min': [temp - 5] * 7,
                  'precipitation_probability_max': [40] * 7},
    }


def refusal(code, reason=None):
    body = b'' if reason is None else json.dumps({'error': True, 'reason': reason}).encode()
    return urllib.error.HTTPError('https://example.invalid', code, 'no', {}, io.BytesIO(body))


class WeatherCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.file = self.dir / 'weather.json'
        self.clock = Clock(NOON)
        self.config = {'weather_city': dict(MADRID)}
        self.asked = []                         # requests
        self.answer = forecast()                # an object, bytes, an error, or a function of the request
        self.threads = []
        self.log = io.StringIO()
        self.made = []
        real = threading.Thread

        def thread(*args, **kwargs):
            self.threads.append(real(*args, **kwargs))
            return self.threads[-1]
        for patch in (mock.patch.object(weather, 'time', self.clock),
                      mock.patch.object(weather.urllib.request, 'urlopen', self.urlopen),
                      mock.patch.object(weather.threading, 'Thread', thread),
                      contextlib.redirect_stdout(self.log)):
            patch.__enter__()
            self.addCleanup(patch.__exit__, None, None, None)
        self.addCleanup(self.close)
        self.local('UTC')

    def close(self):
        for w in self.made:
            w.stop()
        self.finish()

    def finish(self):
        for t in list(self.threads):
            t.join(5)
            self.assertFalse(t.is_alive())
        settle()

    def local(self, zone):
        """The time zone of the computer."""
        before = os.environ.get('TZ')

        def put(value):
            os.environ.pop('TZ', None)
            if value is not None:
                os.environ['TZ'] = value
            time.tzset()
        put(zone)
        self.addCleanup(put, before)

    def urlopen(self, request, timeout=None):
        self.asked.append((request, timeout))
        answer = self.answer(request) if callable(self.answer) else self.answer
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, (dict, list)):
            answer = json.dumps(answer).encode()
        return io.BytesIO(answer) if isinstance(answer, bytes) else answer

    def query(self, i=-1):
        return {k: v[0] for k, v in parse_qs(urlsplit(self.asked[i][0].full_url).query).items()}

    def make(self):
        """The launcher starts."""
        w = weather.Weather(None, lambda: self.config, self.dir)
        w.told = []
        w.changed.connect(lambda: w.told.append(threading.current_thread() is threading.main_thread()))
        self.made.append(w)
        return w

    def ready(self, answer=None):
        if answer is not None:
            self.answer = answer
        w = self.make()
        self.finish()
        self.assertEqual(w.status(), 'ready', self.log.getvalue())
        return w

    def cache(self, **changes):
        cache = {'version': 1, 'lat': 40.42, 'lon': -3.7, 'fetched': NOON - 60, 'data': forecast(temp=11), **changes}
        self.file.write_text(json.dumps(cache))

    def held(self):
        """Every request waits: gates[i].set() lets it answer answers[i]."""
        gates, answers = [], []

        def answer(request):
            gate = threading.Event()
            gates.append(gate)
            i = len(gates) - 1
            gate.wait(5)
            return answers[i]
        self.answer = answer

        def release():
            for g in gates:
                g.set()
        self.addCleanup(release)
        return gates, answers


class CityTest(WeatherCase):
    def test_without_a_city_nothing_is_asked(self):
        for city in (None, {}, 'Madrid', [], dict(MADRID, name=''), dict(MADRID, name=3), dict(MADRID, lat=91),
                     dict(MADRID, lon=-181), dict(MADRID, lat='40'), dict(MADRID, lat=True), dict(MADRID, lat=None),
                     dict(MADRID, lon=math.nan), dict(MADRID, lat=10 ** 400), dict(MADRID, timezone=1)):
            with self.subTest(city=str(city)[:80]):
                self.config = {'weather_city': city}
                w = self.make()
                self.assertIsNone(w.city)
                self.assertEqual((w.status(), w.now(), w.hours(), w.days(), w.updated(), w.other_zone()),
                                 ('off', None, [], [], None, False))
        self.config = {}
        self.assertEqual(self.make().status(), 'off')
        self.assertEqual(self.asked, [])

    def test_the_city_as_saved(self):
        self.assertEqual(self.ready().city, MADRID)

    def test_what_may_be_missing(self):
        self.config['weather_city'] = {'name': 'X', 'lat': 1, 'lon': 2, 'region': None}
        self.assertEqual(self.ready().city, {'name': 'X', 'region': '', 'country': '', 'timezone': '',
                                             'lat': 1.0, 'lon': 2.0})


class ShownTest(WeatherCase):
    TABLE = {
        'Clear sky': ([0], 'wb_sunny', 'bedtime'), 'Mainly clear': ([1], 'wb_sunny', 'bedtime'),
        'Partly cloudy': ([2], 'partly_cloudy', 'nights_stay'), 'Overcast': ([3], 'cloud', 'cloud'),
        'Fog': ([45, 48], 'dehaze', 'dehaze'), 'Drizzle': ([51, 53, 55], 'grain', 'grain'),
        'Freezing drizzle': ([56, 57], 'ac_unit', 'ac_unit'), 'Rain': ([61, 63, 65], 'opacity', 'opacity'),
        'Freezing rain': ([66, 67], 'ac_unit', 'ac_unit'), 'Snow': ([71, 73, 75, 77], 'ac_unit', 'ac_unit'),
        'Showers': ([80, 81, 82], 'opacity', 'opacity'), 'Snow showers': ([85, 86], 'ac_unit', 'ac_unit'),
        'Thunderstorm': ([95], 'flash_on', 'flash_on'), 'Thunderstorm with hail': ([96, 99], 'flash_on', 'flash_on'),
    }

    def test_every_code_by_day_and_by_night(self):
        self.assertEqual(sorted(c for codes, *_ in self.TABLE.values() for c in codes), sorted(weather.CODES))
        w = self.ready()
        for text, (codes, day, night) in self.TABLE.items():
            for code in codes:
                for is_day, icon in ((1, day), (0, night)):
                    with self.subTest(code=code, is_day=is_day):
                        w._take((NOON, weather._forecast(forecast(code=code, is_day=is_day))))
                        self.assertEqual(w.now(), {'temp': '20º', 'icon': icon, 'text': tr(text)})
                        self.assertEqual((w.hours()[0]['icon'], w.hours()[0]['text']), (icon, tr(text)))
                        self.assertEqual((w.days()[0]['icon'], w.days()[0]['text']), (day, tr(text)))

    def test_every_text_is_translated(self):
        for file in weather.i18n.LOCALES_DIR.glob('*.json'):
            catalog = json.loads(file.read_text(encoding='utf-8'))
            self.assertEqual([t for t in self.TABLE if not catalog.get(t)], [], file.name)

    def test_an_unknown_code_leaves_the_temperature(self):
        for code in (4, 100, None, 'rain', [1], True, 1e300):
            with self.subTest(code=code):
                answer = forecast()
                answer['current']['weather_code'] = code
                answer['hourly']['weather_code'][0] = code
                answer['daily']['weather_code'][0] = code
                w = self.ready(answer)
                self.file.unlink()
                self.assertEqual(w.now(), {'temp': '20º', 'icon': None, 'text': ''})
                self.assertEqual((w.hours()[0]['icon'], w.days()[0]['text']), (None, ''))

    def test_rounding_and_fahrenheit(self):
        w = self.ready()
        for celsius, c, f in ((12.4, '12º', '54º'), (12.5, '13º', '55º'), (-0.4, '0º', '31º'), (-0.5, '0º', '31º'),
                              (-0.6, '-1º', '31º'), (-3.5, '-3º', '26º'), (-17.9, '-18º', '0º'), (-40, '-40º', '-40º'),
                              (0, '0º', '32º'), (-0.0, '0º', '32º')):
            w._take((NOON, weather._forecast(forecast(temp=celsius))))
            for unit, shown in (('c', c), ('f', f)):
                with self.subTest(celsius=celsius, unit=unit):
                    self.config['weather_unit'] = unit
                    self.assertEqual(w.now()['temp'], shown)

    def test_another_unit_is_not_another_request(self):
        w = self.ready()
        w.told.clear()
        self.config['weather_unit'] = 'f'
        w.reload()
        self.assertEqual((w.now()['temp'], w.days()[0]['max'], w.days()[0]['min']), ('68º', '77º', '59º'))
        self.assertEqual((w.told, len(self.asked)), ([True], 1))

    def test_hours_and_days(self):
        answer = forecast()
        answer['hourly']['precipitation_probability'][1] = None
        w = self.ready(answer)
        hours, days = w.hours(), w.days()
        self.assertEqual([h['time'] for h in hours], [f'{h}:00' for h in range(14, 22)])
        self.assertEqual([h['rain'] for h in hours[:3]], [0, None, 10])
        self.assertEqual([h['temp'] for h in hours[:2]], ['20º', '21º'])
        self.assertEqual([d['date'] for d in days], [date(2026, 6, 15) + timedelta(days=i) for i in range(7)])
        self.assertEqual([d['today'] for d in days], [True] + [False] * 6)
        self.assertEqual((days[0]['max'], days[0]['min'], days[0]['rain']), ('25º', '15º', 40))

    def test_past_hours_are_left_out(self):
        w = self.ready()
        w.told.clear()
        self.clock.go(49 * MIN)
        w._notice()
        self.assertEqual((w.hours()[0]['time'], w.told), ('14:00', []))
        self.clock.go(MIN)                      # 13:00 UTC on the dot
        w._notice()
        self.assertEqual((w.hours()[0]['time'], len(w.hours()), w.told), ('15:00', 8, [True]))

    def test_midnight_in_the_city(self):
        self.clock.now = utc(2026, 6, 15, 21, 30)      # 23:30 in Madrid
        w = self.ready(forecast(self.clock.now))
        self.assertEqual((w.days()[0]['date'], len(w.days())), (date(2026, 6, 15), 7))
        self.clock.go(30 * MIN)
        self.assertEqual((w.days()[0]['date'], w.days()[0]['today'], len(w.days())), (date(2026, 6, 16), True, 6))
        self.assertEqual(w.hours()[0]['time'], '00:00')

    def test_another_zone(self):
        self.config['weather_city'] = TOKYO
        self.clock.now = utc(2026, 6, 15, 16, 5)       # already the 16th there
        w = self.ready(forecast(self.clock.now, 'Asia/Tokyo'))
        self.assertEqual((w.hours()[0]['time'], w.days()[0]['date']), ('01:00', date(2026, 6, 16)))
        self.assertTrue(w.other_zone())
        self.assertEqual(w.updated(), '16:05')         # the one of the computer
        self.local('Asia/Seoul')                       # another name, the same time
        self.assertFalse(w.other_zone())
        self.assertEqual(w.updated(), '01:05')

    def test_other_zone_is_about_today(self):
        self.local('Europe/London')
        self.config['weather_city'] = dict(MADRID, timezone='Africa/Casablanca')
        self.assertFalse(self.ready(forecast(zone='Africa/Casablanca')).other_zone())      # +1 both in summer
        self.file.unlink()
        self.clock.now = utc(2026, 1, 15, 12)
        self.assertTrue(self.ready(forecast(self.clock.now, 'Africa/Casablanca')).other_zone())

    def test_a_zone_this_computer_does_not_know(self):
        for name in ('Mars/Base', '', 'Europe', '../etc', None):
            with self.subTest(name=name):
                answer = dict(forecast(), timezone=name, utc_offset_seconds=20700)     # 5:45
                w = self.ready(answer)
                self.file.unlink()
                self.assertEqual(w.hours()[0]['time'], '17:45')
                self.assertTrue(w.other_zone())

    def test_the_clocks_change(self):
        for now, hours, first in ((utc(2026, 10, 24, 22, 30), ['00:00', '01:00', '02:00', '02:00', '03:00'], 25),
                                  (utc(2026, 3, 28, 23, 30), ['00:00', '01:00', '03:00', '04:00', '05:00'], 29)):
            with self.subTest(first=first):
                self.clock.now = now
                w = self.ready(forecast(now))
                self.file.unlink()
                self.assertEqual([h['time'] for h in w.hours()[:5]], hours)
                start = datetime.fromtimestamp(now, ZoneInfo('Europe/Madrid')).date()
                self.assertEqual(start.day, first)
                self.assertEqual([d['date'] for d in w.days()], [start + timedelta(days=i) for i in range(7)])

    def test_midnights_with_the_offset_of_each_day(self):
        self.clock.now = utc(2026, 3, 28, 12)
        answer, madrid = forecast(self.clock.now), ZoneInfo('Europe/Madrid')
        days = [date(2026, 3, 28) + timedelta(days=i) for i in range(7)]
        answer['daily']['time'] = [int(datetime(d.year, d.month, d.day, tzinfo=madrid).timestamp()) for d in days]
        self.assertEqual([d['date'] for d in self.ready(answer).days()], days)


class RequestTest(WeatherCase):
    def test_what_is_asked(self):
        self.ready()
        request, timeout = self.asked[0]
        self.assertTrue(request.full_url.startswith('https://api.open-meteo.com/v1/forecast?'))
        self.assertEqual({k.lower(): v for k, v in request.header_items()},
                         {'user-agent': 'FreeTVLauncher', 'accept': 'application/json'})
        self.assertEqual((request.get_method(), timeout), ('GET', 10))
        self.assertEqual(self.query(), {
            'latitude': '40.42', 'longitude': '-3.70', 'current': 'temperature_2m,weather_code,is_day',
            'hourly': 'temperature_2m,weather_code,is_day,precipitation_probability',
            'daily': 'weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max',
            'forecast_days': '7', 'forecast_hours': '12', 'timezone': 'auto', 'timeformat': 'unixtime'})

    def test_no_minus_zero_in_the_coordinates(self):
        self.config['weather_city'] = dict(MADRID, lat=-0.001, lon=-0.004)
        self.ready()
        self.assertEqual((self.query()['latitude'], self.query()['longitude']), ('0.00', '0.00'))

    def test_loading_and_then_told_in_the_interface_thread(self):
        w = self.make()
        self.assertEqual(w.status(), 'loading')
        self.finish()
        self.assertEqual((w.status(), w.told, w.updated()), ('ready', [True], '12:10'))

    def test_ages(self):
        w = self.ready()
        self.answer = OSError('no network')
        for minutes, status, asked in ((59, 'ready', 1), (60, 'ready', 2), (179, 'ready', 3), (180, 'offline', 4)):
            with self.subTest(minutes=minutes):
                self.clock.now = NOON + minutes * MIN
                self.clock.up += 3600           # no retry pending
                w._tick()
                self.finish()
                self.assertEqual((w.status(), len(self.asked)), (status, asked))
                self.assertEqual((w.now() is None, w.hours() == [], w.days() == []), (status != 'ready',) * 3)
                self.assertEqual(w.updated(), '12:10')
        self.assertEqual(w._timer.interval(), 60000)
        self.assertTrue(w._timer.isActive())

    def test_one_request_at_a_time(self):
        gates, answers = self.held()
        w = self.make()
        self.assertTrue(wait(lambda: gates))
        for _ in range(3):
            w._tick()
            w.reload()
        self.assertEqual(len(self.threads), 1)
        answers.append(forecast())
        gates[0].set()
        self.finish()
        self.assertEqual(w.status(), 'ready')

    def test_retries(self):
        self.answer = OSError('no network')
        w = self.make()
        for i, minutes in enumerate((1, 5, 15, 30, 30)):
            with self.subTest(i=i):
                self.finish()
                self.assertEqual((len(self.asked), w.status()), (i + 1, 'offline'))
                self.assertEqual((w._retry.interval(), w._retry.isActive()), (minutes * MIN * 1000, True))
                self.clock.go(minutes * MIN - 1)
                w._tick()                       # not yet
                self.finish()
                self.assertEqual(len(self.asked), i + 1)
                self.clock.go(1)
                w._try_again()
        self.finish()
        self.answer = forecast(self.clock.now)
        self.clock.go(30 * MIN)
        w._try_again()
        self.finish()
        self.assertEqual(w.status(), 'ready')
        self.answer = OSError('no network')     # from the start again
        self.clock.go(60 * MIN)
        w._tick()
        self.finish()
        self.assertEqual((w.status(), w._retry.interval()), ('ready', 60000))

    def test_refused(self):
        for code, minutes in ((429, 60), (400, 60), (404, 60), (500, 1), (503, 1)):
            with self.subTest(code=code):
                self.answer = lambda request, code=code: refusal(code)
                w = self.make()
                self.finish()
                self.assertEqual((w.status(), w._retry.interval()), ('offline', minutes * MIN * 1000))

    def test_the_reason_is_logged_without_the_place(self):
        self.answer = refusal(400, 'Latitude must be in range of -90 to 90°.\nGiven: 40.42, -3.70')
        self.make()
        self.finish()
        log = self.log.getvalue()
        self.assertIn('HTTP 400: Latitude must be in range', log)
        self.assertEqual(log.count('\n'), 1)
        for private in ('40.42', '3.7', 'Madrid'):
            self.assertNotIn(private, log)

    def test_a_reason_that_is_not_one(self):
        for body in (b'<html>', b'[]', b'{"reason": null}', b'\xff\xfe'):
            self.answer = urllib.error.HTTPError('https://example.invalid', 400, 'no', {}, io.BytesIO(body))
            w = self.make()
            self.finish()
            self.assertEqual(w.status(), 'offline')

    def bad_answers(self):
        good = json.dumps(forecast()).encode()

        def changed(change):
            answer = forecast()
            change(answer)
            return answer
        return {
            'huge': b'{"a": "' + b'x' * weather.MAX_BYTES + b'"}',
            'one byte too many': good + b' ' * (weather.MAX_BYTES + 1 - len(good)),
            'cut': good[:len(good) // 2], 'empty': b'', 'not json': b'<html>captive portal</html>', 'not text': b'\xff\x00\xfe',
            'a list': [], 'nothing in it': {}, 'nested': b'[' * 100000,
            'short list': changed(lambda a: a['hourly']['temperature_2m'].pop()),
            'short days': changed(lambda a: a['daily']['time'].pop()),
            'no list': changed(lambda a: a['daily'].update(time=5)),
            'a list missing': changed(lambda a: a['hourly'].pop('precipitation_probability')),
            'empty lists': changed(lambda a: a.update(hourly={k: [] for k in a['hourly']})),
            'no temperature': changed(lambda a: a['current'].update(temperature_2m=None)),
            'text': changed(lambda a: a['current'].update(temperature_2m='20')),
            'nan': changed(lambda a: a['hourly']['temperature_2m'].__setitem__(3, math.nan)),
            'infinite': changed(lambda a: a['daily']['temperature_2m_max'].__setitem__(3, math.inf)),
            'too long': changed(lambda a: a['current'].update(temperature_2m=10 ** 400)),
            'too hot': changed(lambda a: a['current'].update(temperature_2m=1.7e308)),
            'time': changed(lambda a: a['daily']['time'].__setitem__(0, 1e18)),
            'offset': changed(lambda a: a.update(utc_offset_seconds=10 ** 9)),
        }

    def test_a_bad_answer_keeps_the_one_before(self):
        w = self.ready()
        before, kept = (w.now(), w.hours(), w.days(), w.updated()), self.file.read_bytes()
        for name, answer in self.bad_answers().items():
            with self.subTest(name):
                asked = len(self.asked)
                self.answer = answer
                w._data = (NOON - 60 * MIN, w._data[1])
                w._not_before = 0
                w._tick()
                self.finish()
                self.assertEqual((len(self.asked), w._failed), (asked + 1, True))
                w._data = (NOON, w._data[1])
                self.assertEqual((w.now(), w.hours(), w.days(), w.updated()), before)
                self.assertEqual(self.file.read_bytes(), kept)

    def test_a_bad_answer_with_nothing_before(self):
        for name, answer in self.bad_answers().items():
            with self.subTest(name):
                self.answer = answer
                w = self.make()
                self.finish()
                self.assertEqual((w.status(), w.now()), ('offline', None))
                self.assertFalse(self.file.exists())

    def test_the_biggest_answer_allowed(self):
        good = json.dumps(forecast()).encode()
        self.ready(good + b' ' * (weather.MAX_BYTES - len(good)))

    def test_a_slow_answer(self):
        case, good = self, json.dumps(forecast()).encode()

        class Slow(io.BytesIO):
            step = reads = 0

            def read1(self, size=-1):
                case.clock.up += self.step
                self.reads += 1
                return super().read1(100)
        slow = Slow(good)
        slow.step = 0.1
        w = self.ready(slow)
        self.assertGreater(slow.reads, 5)
        w._data = None
        self.answer = Slow(good)
        self.answer.step = 9                    # never late for one read, but for all of them
        w._tick()
        self.finish()
        self.assertEqual(w.status(), 'offline')
        self.assertEqual((self.answer.reads, self.answer.closed), (3, True))
        self.assertIn('TimeoutError', self.log.getvalue())

    def test_a_date_in_the_future_is_old(self):
        w = self.ready()
        self.answer = OSError('no network')
        self.clock.now = NOON - 3600
        w._tick()
        self.finish()
        self.assertEqual((len(self.asked), w.status(), w.now(), w.updated()), (2, 'offline', None, None))


class CacheTest(WeatherCase):
    def test_it_is_there_after_a_restart(self):
        w = self.ready()
        cache = json.loads(self.file.read_text())
        self.assertEqual({k: cache[k] for k in ('version', 'lat', 'lon', 'fetched')},
                         {'version': 1, 'lat': 40.42, 'lon': -3.7, 'fetched': NOON})
        self.clock.go(59 * MIN)
        again = self.make()
        self.assertEqual(again.status(), 'ready')
        self.assertEqual((again.now(), again.days(), again.updated()), (w.now(), w.days(), w.updated()))
        self.assertEqual(len(self.asked), 1)

    def test_an_old_one_is_shown_while_asking(self):
        self.cache(fetched=NOON - 61 * MIN)
        w = self.make()
        self.assertEqual(w.now()['temp'], '11º')
        self.finish()
        self.assertEqual((w.now()['temp'], len(self.asked)), ('20º', 1))

    def test_one_that_cannot_be_used(self):
        def whole(**changes):
            self.cache(**changes)
            return self.file.read_bytes()
        good = whole()
        for name, content in {
                'half': good[:200], 'empty': b'', 'list': b'[]', 'not text': b'\xff\x00', 'huge': b' ' * 300000 + good,
                'version': whole(version=2), 'another city': whole(lat=35.69, lon=139.69), 'no data': whole(data=None),
                'bad data': whole(data={'current': {}}), 'no date': whole(fetched=None), 'nan': whole(fetched=math.nan),
                'future': whole(fetched=NOON + 10)}.items():
            with self.subTest(name):
                self.file.write_bytes(content)
                w = self.make()
                self.assertEqual((w.status(), w.now()), ('loading', None))
                self.finish()
                self.assertEqual((w.status(), w.now()['temp']), ('ready', '20º'))

    def test_a_folder_in_its_place(self):
        self.file.mkdir()
        self.ready()

    def test_a_full_disk(self):
        with mock.patch.object(weather, 'write_whole', side_effect=OSError(errno.ENOSPC, 'No space left')):
            w = self.ready()
        self.assertFalse(w._failed)
        self.assertFalse(self.file.exists())
        self.assertIn('No space left', self.log.getvalue())

    def test_the_cache_folder_was_emptied(self):
        self.dir = self.dir / 'gone'
        self.ready()
        self.assertTrue((self.dir / 'weather.json').exists())

    def test_without_a_city_it_is_deleted(self):
        w = self.ready()
        self.assertTrue(self.file.exists())
        self.config['weather_city'] = None
        w.told.clear()
        w.reload()
        self.assertEqual((w.status(), w.now(), w.told), ('off', None, [True]))
        self.assertFalse(w._timer.isActive())
        self.finish()
        self.assertFalse(self.file.exists())

    def test_it_is_not_deleted_if_a_city_was_chosen_meanwhile(self):
        w = self.ready()
        w._forget()                             # late, from when there was none
        self.assertTrue(self.file.exists())

    def test_left_behind_by_a_city_removed_while_closing(self):
        self.cache()
        self.config = {}
        self.make()
        self.assertFalse(self.file.exists())


class ChangeTest(WeatherCase):
    def test_the_one_before_goes_at_once_and_its_answer_is_dropped(self):
        gates, answers = self.held()
        self.cache(fetched=NOON - 61 * MIN)
        w = self.make()
        self.assertTrue(wait(lambda: len(gates) == 1))
        self.assertEqual(w.status(), 'ready')
        self.config = {'weather_city': TOKYO}           # another dictionary, as when resetting
        self.assertIsNone(w.now())                      # even before it is told
        w.reload()
        self.assertEqual((w.status(), w.now(), w.updated(), w.other_zone()), ('loading', None, None, True))
        self.assertTrue(wait(lambda: len(gates) == 2))
        answers += [forecast(temp=1), forecast(zone='Asia/Tokyo', temp=30)]
        gates[1].set()
        self.assertTrue(wait(lambda: w.status() == 'ready'))
        gates[0].set()                                  # late
        self.finish()
        self.assertEqual((w.now()['temp'], w.hours()[0]['time']), ('30º', '21:00'))
        self.assertEqual(json.loads(self.file.read_text())['lat'], 35.69)

    def test_late_when_there_is_no_city(self):
        gates, answers = self.held()
        w = self.make()
        self.assertTrue(wait(lambda: gates))
        self.config['weather_city'] = None
        w.reload()
        answers.append(forecast())
        gates[0].set()
        self.finish()
        self.assertEqual((w.status(), w.now()), ('off', None))
        self.assertFalse(self.file.exists())

    def test_a_change_between_the_answer_and_the_file(self):
        w = self.ready()
        self.file.unlink()
        old = w._seq
        self.config['weather_city'] = TOKYO
        w.reload()
        self.finish()
        kept = self.file.read_bytes()
        w._save(old, (40.42, -3.7), NOON, forecast())
        w._received(old, (NOON, weather._forecast(forecast(temp=1))), None)
        self.assertEqual((self.file.read_bytes(), w.now()['temp']), (kept, '20º'))

    def test_removed_while_the_file_is_written(self):
        writing, go_on, write = threading.Event(), threading.Event(), weather.write_whole

        def slow(*args):
            writing.set()
            go_on.wait(5)
            write(*args)
        with mock.patch.object(weather, 'write_whole', slow):
            w = self.make()
            self.assertTrue(writing.wait(5))
            self.config['weather_city'] = None
            w.reload()                          # it does not wait for the disk
            self.assertEqual(w.status(), 'off')
            go_on.set()
            self.finish()
        self.assertFalse(self.file.exists())

    def test_a_failure_of_the_one_before_does_not_count(self):
        self.answer = refusal(429)
        w = self.make()
        self.finish()
        self.answer = forecast(zone='Asia/Tokyo')
        self.config['weather_city'] = TOKYO
        w.reload()
        self.assertFalse(w._retry.isActive())
        self.finish()
        self.assertEqual(w.status(), 'ready')

    def test_a_city_for_the_first_time(self):
        self.config = {}
        w = self.make()
        self.config['weather_city'] = MADRID
        w.reload()
        self.assertEqual((w.status(), w._timer.isActive()), ('loading', True))
        self.finish()
        self.assertEqual(w.status(), 'ready')


class WakingTest(WeatherCase):
    def test_it_looks_again_after_five_seconds(self):
        self.answer = OSError('no network')
        w = self.make()
        self.finish()
        for _ in range(2):
            self.clock.go(30 * MIN)
            w._try_again()
            self.finish()
        self.assertEqual((w._tries, w.status()), (3, 'offline'))
        self.clock.now += 8 * 3600
        w.resume()
        self.assertEqual((w._tries, w.status(), w._retry.interval()), (0, 'loading', 5000))
        w._tick()                               # the timer of every minute comes first
        self.finish()
        self.assertEqual(len(self.asked), 3)
        self.clock.go(5)
        w._try_again()
        self.finish()
        self.assertEqual((len(self.asked), w._retry.interval()), (4, 60000))

    def test_with_data_that_is_still_good(self):
        w = self.ready()
        w.told.clear()
        w.resume()
        self.clock.go(5)
        w._try_again()
        self.finish()
        self.assertEqual((len(self.asked), w.status(), w.told), (1, 'ready', []))

    def test_a_request_from_before_sleeping(self):
        gates, answers = self.held()
        w = self.make()
        self.assertTrue(wait(lambda: len(gates) == 1))
        w.resume()
        self.clock.go(5)
        w._try_again()
        self.assertTrue(wait(lambda: len(gates) == 2))
        answers += [OSError('connection lost'), forecast()]
        gates[0].set()
        settle()
        self.assertEqual((w.status(), w._asking), ('loading', True))
        gates[1].set()
        self.finish()
        self.assertEqual(w.status(), 'ready')

    def test_without_a_city(self):
        self.config = {}
        w = self.make()
        w.resume()
        self.assertFalse(w._retry.isActive())

    def test_closing_with_requests_on_their_way(self):
        gates, answers = self.held()
        w, done = self.make(), mock.Mock()
        w.search('Madrid', done)
        self.assertTrue(wait(lambda: len(gates) == 2))
        start = time.monotonic()
        w.stop()
        self.assertLess(time.monotonic() - start, 0.5)
        answers += [forecast(), forecast()]
        for g in gates:
            g.set()
        self.finish()
        self.assertEqual(w.told, [])
        done.assert_not_called()
        self.assertFalse(self.file.exists())
        for order in (w.reload, w.resume, w._tick, w._try_again, lambda: w.search('Madrid', done)):
            order()
        self.finish()
        self.assertEqual(len(self.asked), 2)
        self.assertFalse(w._timer.isActive() or w._retry.isActive())


class SearchTest(WeatherCase):
    def setUp(self):
        super().setUp()
        self.config = {}
        self.w = self.make()

    @staticmethod
    def result(name='Toledo', code='PPLA', **changes):
        return {'id': 1, 'name': name, 'latitude': 39.8581, 'longitude': -4.02263, 'feature_code': code,
                'admin1': 'Castilla-La Mancha', 'country': 'España', 'timezone': 'Europe/Madrid', **changes}

    def search(self, text, answer=None):
        if answer is not None:
            self.answer = answer
        got = []
        self.w.search(text, lambda found: got.append((found, threading.current_thread() is threading.main_thread())))
        self.assertEqual(got, [])
        self.finish()
        self.assertEqual(len(got), 1)
        self.assertTrue(got[0][1])
        return got[0][0]

    def test_what_is_asked_and_what_comes(self):
        found = self.search('  Toledo ', {'results': [self.result()]})
        self.assertEqual(found, [{'name': 'Toledo', 'region': 'Castilla-La Mancha', 'country': 'España',
                                  'lat': 39.8581, 'lon': -4.02263, 'timezone': 'Europe/Madrid'}])
        self.assertTrue(self.asked[0][0].full_url.startswith('https://geocoding-api.open-meteo.com/v1/search?'))
        self.assertEqual(self.query(), {'name': 'Toledo', 'count': '20', 'language': weather.i18n.LANGUAGE,
                                        'format': 'json'})
        self.config['weather_city'] = found[0]
        self.assertEqual(self.w.city, found[0])

    def test_special_characters(self):
        self.search('A Coruña & más', {})
        self.assertEqual(self.query()['name'], 'A Coruña & más')

    def test_only_towns_and_ten_at_most(self):
        others = [self.result(code=c) for c in ('ADM1', 'AIRP', None, 5)] + [
            self.result(latitude=None), self.result(name=''), 'x', None]
        found = self.search('to', {'results': others + [self.result(f'T{i}', 'PPL') for i in range(12)]})
        self.assertEqual([c['name'] for c in found], [f'T{i}' for i in range(10)])

    def test_text_that_cannot_be_saved(self):
        """Half a surrogate pair: with it in the settings, nothing would be saved any more."""
        for field in ('name', 'admin1', 'country', 'timezone'):
            with self.subTest(field):
                found = self.search('to', {'results': [self.result(**{field: 'a\ud83d'}), self.result('A \U0001f600')]})
                self.assertEqual([c['name'] for c in found], ['A \U0001f600'])
                json.dumps(found, ensure_ascii=False).encode()

    def test_fields_left_out(self):
        result = self.result()
        for field in ('admin1', 'country'):
            del result[field]
        found = self.search('Toledo', {'results': [result]})
        self.assertEqual((found[0]['region'], found[0]['country']), ('', ''))

    def test_nothing_found(self):
        self.assertEqual(self.search('xyzzy', {'generationtime_ms': 0.5}), [])

    def test_too_short(self):
        for text in ('', ' ', ' a '):
            self.assertEqual(self.search(text), [])
        self.assertEqual(self.asked, [])

    def test_failures(self):
        for answer in (OSError('no network'), refusal(429), refusal(400, 'Bad name TOLEDO 5'), b'<html>', b'[]',
                       {'results': {'a': 1}}, b' ' * (weather.MAX_BYTES + 1)):
            with self.subTest(str(answer)[:40]):
                self.assertIsNone(self.search('Toledo', answer))
        self.assertNotIn('toledo', self.log.getvalue().lower())

    def test_a_new_one_cancels_the_one_before(self):
        gates, answers = self.held()
        first, second, third = mock.Mock(), mock.Mock(), mock.Mock()
        self.w.search('Tol', first)
        self.assertTrue(wait(lambda: len(gates) == 1))
        self.w.search('Toledo', second)
        self.assertTrue(wait(lambda: len(gates) == 2))
        answers += [{'results': [self.result('Tolosa')]}, {'results': [self.result()]}]
        gates[1].set()
        self.assertTrue(wait(lambda: second.called))
        gates[0].set()
        self.finish()
        first.assert_not_called()
        self.assertEqual([c['name'] for c in second.call_args.args[0]], ['Toledo'])
        self.w.search('Tole', first)
        self.assertTrue(wait(lambda: len(gates) == 3))
        self.w.search('T', third)               # the text was deleted
        answers.append({'results': []})
        gates[2].set()
        self.finish()
        first.assert_not_called()
        third.assert_called_once_with([])

    def test_an_answer_already_on_its_way_is_dropped(self):
        first, second = mock.Mock(), mock.Mock()
        self.answer = {'results': [self.result('Tolosa')]}
        self.w.search('Tol', first)
        for t in self.threads:
            t.join(5)                           # sent, not delivered yet
        self.answer = {'results': [self.result()]}
        self.w.search('Toledo', second)
        self.finish()
        first.assert_not_called()
        second.assert_called_once()
        self.assertEqual([c['name'] for c in second.call_args.args[0]], ['Toledo'])

    def test_searching_again_from_the_answer(self):
        self.answer, second = {'results': [self.result()]}, mock.Mock()
        self.w.search('Toledo', lambda _: self.w.search('Madrid', second))
        self.finish()
        self.finish()
        second.assert_called_once()


class LauncherTest(unittest.TestCase):
    """Where the launcher uses it."""

    def test_new_data_reaches_the_screens(self):
        import FreeTVLauncher as app

        class Started(Exception):
            """The rest of the start is not needed."""

        class Source(QObject):
            changed = pyqtSignal()
        source = Source()
        mocked = ('QApplication', 'theme', 'kiosk', 'Sounds', 'KeyMap', 'KeyRemapFilter', 'CoverSource', 'ArtCache',
                  'ParentalControl', 'Notices', 'BackgroundManager', 'VideoWallpaper', 'YouTubeFeed', 'SourceFeed', 'cast')
        with contextlib.ExitStack() as patches:
            for name in mocked:
                patches.enter_context(mock.patch.object(app, name))
            for name in ('_move_desktop_tile', '_name_youtube', '_thaw_leftovers', '_adopt_apps', 'init_ui'):
                patches.enter_context(mock.patch.object(app.FreeTVLauncher, name))
            patches.enter_context(mock.patch.object(app.FreeTVLauncher, 'load_config', return_value={}))
            patches.enter_context(mock.patch.object(app, 'Weather', return_value=source))
            changed = patches.enter_context(mock.patch.object(app.weather_settings, 'changed'))
            app.BackgroundManager.return_value.initialize.side_effect = Started
            L = app.FreeTVLauncher.__new__(app.FreeTVLauncher)
            with self.assertRaises(Started):
                L.__init__()
            source.changed.emit()
            changed.assert_called_once_with(L)

    def test_waking_and_closing(self):
        import FreeTVLauncher as app
        L = mock.MagicMock(sleep_deadline=None, frozen={}, closing={}, cover_worker=None)
        with mock.patch.object(app, '_bg'):
            app.FreeTVLauncher._on_resume(L)
        L.weather.resume.assert_called_once_with()
        with mock.patch.object(app, 'app_window'), mock.patch.object(app, 'kiosk'):
            app.FreeTVLauncher.cleanup(L)
        L.weather.stop.assert_called_once_with()

    def test_resetting_the_settings(self):
        L = mock.MagicMock(config_data={'weather_city': MADRID, 'apps': []})
        L.save_config.side_effect = lambda: L.weather.reload.assert_not_called()
        with mock.patch.object(settings, 'type', lambda _: lambda *a: mock.Mock(get_config=dict), create=True):
            settings.reset_settings(L, mock.Mock())
            self.assertNotIn('weather_city', L.config_data)
            L.weather.reload.assert_called_once_with()
            L.save_config.side_effect = None
            del L.weather
            settings.reset_settings(L, mock.Mock())


if __name__ == '__main__':
    unittest.main()
