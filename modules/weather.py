"""
The weather of the city chosen in Settings, from open-meteo.com (no key, no account).

What is shown is worked out from the last answer each time it is asked for, so it goes
on being right as the hours pass without asking again. The answer is kept in the cache:
after a restart there is something to show at once. Temperatures are always asked for in
Celsius and converted here.
"""
import contextlib
import json
import math
import re
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from PyQt6.QtCore import QObject, Qt, QTimer, pyqtSignal

from modules import i18n
from modules.games.paths import write_whole

SEARCH_URL = 'https://geocoding-api.open-meteo.com/v1/search'
FORECAST_URL = 'https://api.open-meteo.com/v1/forecast'
HEADERS = {'User-Agent': 'FreeTVLauncher', 'Accept': 'application/json'}
TIMEOUT_S = 10                          # each operation
TOTAL_S = 20                            # the whole answer
MAX_BYTES = 256 * 1024
CHUNK = 16 * 1024

CACHE_VERSION = 1
TICK_MS = 60000
REFRESH_S = 60 * 60
STALE_S = 3 * 60 * 60                   # from here on it is not shown
RETRIES_S = (60, 5 * 60, 15 * 60, 30 * 60)      # the last one, for ever
REFUSED_S = 60 * 60                     # it answered no: asking sooner is no use
RESUME_S = 5                            # the network takes a moment after waking

MIN_TEXT = 2
MAX_CITIES = 10
MAX_HOURS = 8
MAX_DAYS = 7
MAX_TIME = 2 ** 33                      # year 2242: dates that every function takes

_SUN = ('wb_sunny', 'bedtime')
_SNOW = ('ac_unit', 'ac_unit')
_RAIN = ('opacity', 'opacity')
_FOG = ('dehaze', 'dehaze')
_DRIZZLE = ('grain', 'grain')
_STORM = ('flash_on', 'flash_on')
CODES = {                               # WMO code: (text, (icon by day, by night))
    0: ('Clear sky', _SUN),
    1: ('Mainly clear', _SUN),
    2: ('Partly cloudy', ('partly_cloudy', 'nights_stay')),
    3: ('Overcast', ('cloud', 'cloud')),
    **dict.fromkeys((45, 48), ('Fog', _FOG)),
    **dict.fromkeys((51, 53, 55), ('Drizzle', _DRIZZLE)),
    **dict.fromkeys((56, 57), ('Freezing drizzle', _SNOW)),
    **dict.fromkeys((61, 63, 65), ('Rain', _RAIN)),
    **dict.fromkeys((66, 67), ('Freezing rain', _SNOW)),
    **dict.fromkeys((71, 73, 75, 77), ('Snow', _SNOW)),
    **dict.fromkeys((80, 81, 82), ('Showers', _RAIN)),
    **dict.fromkeys((85, 86), ('Snow showers', _SNOW)),
    95: ('Thunderstorm', _STORM),
    **dict.fromkeys((96, 99), ('Thunderstorm with hail', _STORM)),
}


class _Dropped(Exception):
    """Nobody waits for the answer any more."""


# ====================================================================== checking what comes from outside
def _number(value, low=-math.inf, high=math.inf):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError('not a number')
    value = float(value)
    if not math.isfinite(value) or not low <= value <= high:
        raise ValueError('number out of range')
    return value


def _maybe(value, low, high):
    """A whole number, None if it is not a good one: the rest can do without it."""
    try:
        return round(_number(value, low, high))
    except (ValueError, OverflowError):
        return None


def _city(data):
    """A city as it is kept in the settings, None if something in it is wrong."""
    if not isinstance(data, dict):
        return None
    city = {}
    for field in ('name', 'region', 'country', 'timezone'):
        value = data.get(field)
        if value is None:
            value = ''
        if not isinstance(value, str):
            return None
        city[field] = value.strip()
    try:
        ''.join(city.values()).encode()         # half a surrogate pair: the settings could not be saved
        city['lat'] = _number(data.get('lat'), -90, 90)
        city['lon'] = _number(data.get('lon'), -180, 180)
    except (ValueError, OverflowError):
        return None
    return city if city['name'] else None


def _place(city):
    """The coordinates that are asked for: about a kilometre, no need to tell more."""
    return (round(city['lat'], 2) + 0.0, round(city['lon'], 2) + 0.0) if city else None     # + 0.0: no "-0"


def _zone(name, offset=None):
    try:
        return ZoneInfo(name)
    except (KeyError, ValueError, OSError):     # OSError: the name of a folder
        return None if offset is None else timezone(timedelta(seconds=offset))


def _column(table, field, check):
    values = table[field]
    if not isinstance(values, list):
        raise ValueError(f'{field} is not a list')
    return [check(v) for v in values]


def _table(table, checks):
    clean = {field: _column(table, field, check) for field, check in checks.items()}
    if len({len(v) for v in clean.values()}) != 1 or not clean['time']:
        raise ValueError('lists of different length, or empty')
    return clean


def _moment(value):
    return round(_number(value, 0, MAX_TIME))


def _celsius(value):
    return _number(value, -150, 150)            # beyond any weather: it could not be converted, or not fit


def _code(value):
    return _maybe(value, 0, 99)


def _day(value):
    return 0 if _maybe(value, 0, 1) == 0 else 1


def _chance(value):
    return _maybe(value, 0, 100)


def _forecast(raw):
    """What is used of an answer, once checked. Raises if it cannot be trusted."""
    current = raw['current']
    name = raw.get('timezone')
    return {
        'timezone': name if isinstance(name, str) else '',
        'utc_offset_seconds': round(_number(raw['utc_offset_seconds'], -86399, 86399)),
        'current': {'time': _moment(current['time']), 'temperature_2m': _celsius(current['temperature_2m']),
                    'weather_code': _code(current.get('weather_code')), 'is_day': _day(current.get('is_day'))},
        'hourly': _table(raw['hourly'], {'time': _moment, 'temperature_2m': _celsius, 'weather_code': _code,
                                         'is_day': _day, 'precipitation_probability': _chance}),
        'daily': _table(raw['daily'], {'time': _moment, 'weather_code': _code, 'temperature_2m_max': _celsius,
                                       'temperature_2m_min': _celsius,'precipitation_probability_max': _chance}),
    }


def _cities(raw):
    results = raw.get('results') or []          # left out when there are none
    if not isinstance(results, list):
        raise ValueError('results is not a list')
    found = []
    for r in results:
        if not isinstance(r, dict) or not str(r.get('feature_code')).startswith('PPL'):
            continue                            # countries, airports, mountains...
        city = _city({'name': r.get('name'), 'region': r.get('admin1'), 'country': r.get('country'),
                      'lat': r.get('latitude'), 'lon': r.get('longitude'), 'timezone': r.get('timezone')})
        if city:
            found.append(city)
    return found[:MAX_CITIES]


# ====================================================================== network
def _get(url, params, wanted):
    """The JSON object of an answer. `wanted` tells whether somebody still waits for it."""
    limit = time.monotonic() + TOTAL_S
    request = urllib.request.Request(f'{url}?{urlencode(params, safe=",")}', headers=HEADERS)
    data = bytearray()
    with urllib.request.urlopen(request, timeout=TIMEOUT_S) as r:
        while True:
            if not wanted():
                raise _Dropped
            if time.monotonic() > limit:
                raise TimeoutError('the answer takes too long')
            chunk = r.read1(CHUNK)              # what there is: read() would wait for all of it
            if not chunk:
                break
            data += chunk
            if len(data) > MAX_BYTES:
                raise ValueError('the answer is too big')
    answer = json.loads(data)
    if not isinstance(answer, dict):
        raise ValueError('the answer is not an object')
    return answer


def _log(what, error, private=''):
    """The reason the server gives may repeat what it was asked: neither the numbers nor `private` are told."""
    text = f'{type(error).__name__}: {error}'
    if isinstance(error, urllib.error.HTTPError):
        text = f'HTTP {error.code}'
        with contextlib.suppress(Exception):    # there may be no reason
            with error:
                reason = str(json.loads(error.read1(CHUNK))['reason'])
            if private:
                reason = re.sub(re.escape(private), '#', reason, flags=re.IGNORECASE)
            reason = re.sub(r'[-+]?\d+(?:[.,]\d+)*', '#', reason)
            text += ': ' + ' '.join(reason.split())[:200]
    print(f'[weather] {what}: {text.encode("ascii", "replace").decode()}')


# ====================================================================== the service
class Weather(QObject):
    """`config` gives the settings; `cache_dir` is where the last answer is kept.
    Everything here is called from the interface thread, and answers in it."""
    changed = pyqtSignal()
    _fetched = pyqtSignal(int, object, object)
    _found = pyqtSignal(int, object)

    def __init__(self, parent, config, cache_dir):
        super().__init__(parent)
        self._config = config
        self._file = Path(cache_dir) / 'weather.json'
        self._lock = threading.Lock()           # the cache file
        self._closed = False
        self._seq = 0                           # an answer to another number is not wanted
        self._search_seq = 0
        self._search_done = None
        self._place = None                      # of the city everything below is about
        self._data = None                       # (when it came, forecast)
        self._zone = None
        self._asking = False
        self._failed = False
        self._tries = 0
        self._not_before = 0.0                  # monotonic
        self._fetched.connect(self._received)
        self._found.connect(self._searched)
        self._timer = QTimer(self)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self._tick)
        self._retry = QTimer(self)
        self._retry.setSingleShot(True)
        self._retry.setTimerType(Qt.TimerType.PreciseTimer)
        self._retry.timeout.connect(self._try_again)
        self._sync()
        if self._place:
            self._load()
        else:
            self._forget()
        self._seen = self._visible()
        self._check()

    # ------------------------------------------------------------------ what is shown
    @property
    def city(self):
        return _city(self._config().get('weather_city'))

    def status(self):
        if not self.city:
            return 'off'
        if self._usable():
            return 'ready'
        return 'offline' if self._failed else 'loading'

    def now(self):
        data = self._usable()
        if not data:
            return None
        current = data['current']
        return {'temp': self._degrees(current['temperature_2m']),
                **self._look(current['weather_code'], current['is_day'])}

    def hours(self):
        data = self._usable()
        if not data:
            return []
        h = data['hourly']
        rows = zip(h['time'], h['temperature_2m'], h['weather_code'], h['is_day'], h['precipitation_probability'])
        this_hour = time.time() - 3600
        return [{'time': datetime.fromtimestamp(at, self._zone).strftime('%H:%M'), 'temp': self._degrees(temp),
                 **self._look(code, day), 'rain': rain}
                for at, temp, code, day, rain in rows if at > this_hour][:MAX_HOURS]

    def days(self):
        data = self._usable()
        if not data:
            return []
        d = data['daily']
        today = datetime.fromtimestamp(time.time(), self._zone).date()
        days = []
        for at, code, high, low, rain in zip(d['time'], d['weather_code'], d['temperature_2m_max'],
                                             d['temperature_2m_min'], d['precipitation_probability_max']):
            # each is a midnight with today's offset, an hour off after a clock change: noon is safe
            date = datetime.fromtimestamp(at + 12 * 3600, self._zone).date()
            if date >= today:
                days.append({'date': date, 'today': date == today, 'max': self._degrees(high),
                             'min': self._degrees(low), **self._look(code, True), 'rain': rain})
        return days[:MAX_DAYS]

    def updated(self):
        if self._age() == math.inf:
            return None
        return datetime.fromtimestamp(self._data[0]).strftime('%H:%M')

    def other_zone(self):
        if not self.city or not self._zone:
            return False
        now = time.time()
        return datetime.fromtimestamp(now, self._zone).utcoffset() != datetime.fromtimestamp(now).astimezone().utcoffset()

    def _age(self):
        """Seconds; infinite without data, or with a date in the future: the clock was wrong."""
        if not self._data or _place(self.city) != self._place:
            return math.inf
        age = time.time() - self._data[0]
        return age if age >= 0 else math.inf

    def _usable(self):
        return self._data[1] if self._age() < STALE_S else None

    def _degrees(self, celsius):
        value = celsius * 9 / 5 + 32 if self._config().get('weather_unit') == 'f' else celsius
        return f'{math.floor(value + 0.5)}º'

    @staticmethod
    def _look(code, day):
        text, icons = CODES.get(code, ('', (None, None)))
        return {'icon': icons[0 if day else 1], 'text': i18n.tr(text) if text else ''}

    def _visible(self):
        return (self.city, self.status(), self.now(), self.hours(), self.days(), self.updated(), self.other_zone())

    def _notice(self):
        seen = self._visible()
        if seen != self._seen:
            self._seen = seen
            self.changed.emit()

    # ------------------------------------------------------------------ orders
    def reload(self):
        """The city or the unit may be another."""
        self._tick()

    def resume(self):
        """The computer woke up: a request from before is lost, and the failures no longer count."""
        if self._closed or not self._place:
            return
        self._seq += 1
        self._asking = self._failed = False
        self._tries = 0
        self._wait(RESUME_S)
        self._notice()

    def stop(self):
        self._closed = True
        self._seq += 1
        self._search_seq += 1
        self._search_done = None
        self._timer.stop()
        self._retry.stop()

    def search(self, text, done):
        """done(cities), or done(None) if it could not be asked. Only the last search answers."""
        if self._closed:
            return
        self._search_seq += 1
        self._search_done = done
        seq, text = self._search_seq, text.strip()
        if len(text) < MIN_TEXT:
            QTimer.singleShot(0, lambda: self._searched(seq, []))
            return
        threading.Thread(target=self._search, args=(seq, text), daemon=True).start()

    def _search(self, seq, text):
        try:
            found = _cities(_get(SEARCH_URL, {'name': text, 'count': 20, 'language': i18n.LANGUAGE, 'format': 'json'},
                                 lambda: seq == self._search_seq))
        except _Dropped:
            return
        except Exception as e:                  # it has to answer
            _log('search', e, text)
            found = None
        with contextlib.suppress(RuntimeError):     # closed meanwhile
            self._found.emit(seq, found)

    def _searched(self, seq, found):
        if seq == self._search_seq and self._search_done:
            done, self._search_done = self._search_done, None
            done(found)

    # ------------------------------------------------------------------ keeping it up to date
    def _tick(self):
        if self._closed:
            return
        self._sync()
        self._check()
        self._notice()

    def _sync(self):
        """Another city: nothing of the one before is of use, nor what is on its way."""
        city = self.city
        place = _place(city)
        if place == self._place:
            return
        self._seq += 1
        self._place = place
        self._data = None
        self._zone = _zone(city['timezone']) if city else None
        self._asking = self._failed = False
        self._tries = 0
        self._not_before = 0.0
        self._retry.stop()
        if place:
            self._timer.start()
        else:
            self._timer.stop()
            # not here: the file may be being written
            threading.Thread(target=self._forget, daemon=True).start()

    def _check(self):
        if (self._closed or not self._place or self._asking or time.monotonic() < self._not_before
                or self._age() < REFRESH_S):
            return
        self._asking = True
        threading.Thread(target=self._fetch, args=(self._seq, self._place), daemon=True).start()

    def _wait(self, seconds):
        self._not_before = time.monotonic() + seconds
        self._retry.start(seconds * 1000)

    def _try_again(self):
        self._not_before = 0.0
        self._tick()

    def _fetch(self, seq, place):
        answer = wait = None
        try:
            raw = _get(FORECAST_URL, {
                'latitude': f'{place[0]:.2f}', 'longitude': f'{place[1]:.2f}',
                'current': 'temperature_2m,weather_code,is_day',
                'hourly': 'temperature_2m,weather_code,is_day,precipitation_probability',
                'daily': 'weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max',
                'forecast_days': 7, 'forecast_hours': 12, 'timezone': 'auto', 'timeformat': 'unixtime',
            }, lambda: seq == self._seq)
            answer = (time.time(), _forecast(raw))
        except _Dropped:
            return
        except Exception as e:                  # it has to answer: no other request starts until then
            if isinstance(e, urllib.error.HTTPError) and 400 <= e.code < 500:
                wait = REFUSED_S
            _log('forecast', e)
        with contextlib.suppress(RuntimeError):     # closed meanwhile
            self._fetched.emit(seq, answer, wait)
        if answer:
            self._save(seq, place, *answer)

    def _received(self, seq, answer, wait):
        if seq != self._seq:
            return
        self._asking = False
        if answer:
            self._take(answer)
            self._failed = False
            self._tries = 0
        else:
            self._failed = True
            if wait is None:
                wait = RETRIES_S[min(self._tries, len(RETRIES_S) - 1)]
                self._tries += 1
            self._wait(wait)
        self._notice()

    def _take(self, answer):
        self._data = answer
        self._zone = _zone(answer[1]['timezone'], answer[1]['utc_offset_seconds'])

    # ------------------------------------------------------------------ cache
    def _load(self):
        try:
            with open(self._file, 'rb') as f:
                raw = f.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                return
            cache = json.loads(raw)
            if cache['version'] == CACHE_VERSION and (cache['lat'], cache['lon']) == self._place:
                self._take((_number(cache['fetched'], 0, MAX_TIME), _forecast(cache['data'])))
        except FileNotFoundError:
            pass
        except Exception as e:                  # damaged: it is asked for again
            print(f'[weather] cache: {type(e).__name__}')

    def _save(self, seq, place, fetched, data):
        content = json.dumps({'version': CACHE_VERSION, 'lat': place[0], 'lon': place[1],
                              'fetched': fetched, 'data': data}).encode()
        with self._lock:
            if seq != self._seq:                # another city, or none
                return
            try:
                self._file.parent.mkdir(parents=True, exist_ok=True)
                write_whole(self._file, content)
            except OSError as e:
                print(f'[weather] cache: {e}')

    def _forget(self):
        with self._lock:
            if self._place is None:             # none was chosen meanwhile
                try:
                    self._file.unlink(missing_ok=True)
                except OSError as e:
                    print(f'[weather] cache: {e}')
