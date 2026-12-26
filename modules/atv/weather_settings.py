"""The weather in the side panel: the forecast, the city and the unit, and the search for a city."""
from modules.i18n import tr
from modules.atv import system_settings as sysset
from modules.atv.home import DAYS
from modules.atv.panel import Item, Page

MIN_LETTERS = 2


def _source_note():
    return Item('note', tr('Weather data by Open-Meteo.com (CC BY 4.0)'))


def _loading():
    row = sysset._loading()
    row.key = 'loading'
    return row


def city_name(L):
    city = L.weather.city
    return city['name'] if city else tr('Off')


def now_text(L):
    """'12º Rain', empty without recent data."""
    now = L.weather.now()
    return f"{now['temp']} {now['text']}".strip() if now else ''


def _weekday(date):
    name = DAYS[date.weekday()]
    return name[:1].upper() + name[1:]


def changed(L):
    """Something else to show: painted where it is seen, without moving the focus."""
    L.home.update()
    panel = L.panel
    if not panel.is_open or not panel.stack:
        return
    Item.invalidate_all()
    if isinstance(panel.stack[-1], ForecastPage):
        panel.refresh()
    panel.update()


# ====================================================================== forecast
class ForecastPage(Page):
    def __init__(self, L):
        self.L = L
        super().__init__(city_name(L), build=self._rows)

    def _rows(self):
        weather = self.L.weather
        status = weather.status()
        self.desc = None
        if status == 'loading':
            return [_loading(), _source_note()]
        if status != 'ready':
            return [Item('info', tr('No recent weather data'), tr('It will try again by itself'), icon='wifi_off'),
                    _source_note()]
        about = [tr('Updated at {0}').format(weather.updated())]
        if weather.other_zone():
            about.append(tr('Local time in {0}').format(self.title))
        self.desc = '\n'.join(about)
        rows = []
        hours, days = weather.hours(), weather.days()
        if hours:
            rows.append(Item('header', tr('Next hours')))
            rows += [self._row(h['time'], h['temp'], h, ('hour', h['time'])) for h in hours]
        if days:
            rows.append(Item('header', tr('Next days')))
            rows += [self._row(tr('Today') if d['today'] else _weekday(d['date']), f"{d['max']} / {d['min']}", d,
                               ('day', d['date'])) for d in days]
        return rows + [_source_note()]

    @staticmethod
    def _row(when, degrees, look, key):
        rain = tr('Chance of precipitation: {0}%').format(look['rain']) if look['rain'] else None
        return Item('info', f'{when} · {degrees}', ' · '.join(x for x in (look['text'], rain) if x), icon=look['icon'],
                    key=key)


# ====================================================================== settings
def weather_page(L):
    def set_unit(unit):
        L.set_option('weather_unit', unit)
        L.weather.reload()

    def remove():
        L.set_option('weather_city', None)
        L.weather.reload()
        L.panel.refresh()

    def build():
        city = L.weather.city
        rows = [Item('action', tr('Change city...') if city else tr('Choose city...'), city['name'] if city else None,
                     icon='search', on=lambda: ask_city(L, '', lambda text: L.panel.push(CitiesPage(L, text))),
                     key='city'),
                Item('header', tr('Temperature'))]
        rows += [Item('radio', name, value=lambda unit=unit: L.config_data.get('weather_unit', 'c') == unit,
                      on=lambda unit=unit: set_unit(unit), key=unit)
                 for unit, name in (('c', 'Celsius (ºC)'), ('f', 'Fahrenheit (ºF)'))]
        if city:
            rows.append(Item('action', tr('Remove city'), icon='delete', danger=True, key='remove',
                             on=lambda: L.panel.confirm(tr('Remove {0}?').format(city['name']),
                                                        tr('The weather will no longer be shown.'), tr('Remove'),
                                                        remove, danger=True, icon='delete')))
        return rows + [_source_note()]

    page = Page(tr('Weather'), build=build)
    page.home_key = 'city'
    return page


# ====================================================================== search
def ask_city(L, text, search):
    """The keyboard, then search(text) once with what was confirmed."""
    def done(text):
        text = text.strip()
        if len(text) < MIN_LETTERS:
            L.toast(tr('Type at least 2 letters'), 'info')
            ask_city(L, text, search)
            return
        search(text)
    L.panel.text_input(tr('City'), text, done)


class CitiesPage(Page):
    home_key = 'again'

    def __init__(self, L, text):
        self.L = L
        self.busy, self.found = True, None
        super().__init__(text, build=self._rows, breadcrumb=tr('Weather'))
        self.search(text)

    def search(self, text):
        def done(found):
            self.busy, self.found = False, found
            sysset._refresh_if_top(self.L, self)
        self.title, self.busy = text, True
        sysset._refresh_if_top(self.L, self)
        self.L.weather.search(text, done)

    def _rows(self):
        if self.busy:
            rows = [_loading()]
        elif self.found:
            rows = [Item('action', city['name'], ', '.join(x for x in (city['region'], city['country']) if x),
                         on=lambda city=city: self._choose(city), key=(city['lat'], city['lon'])) for city in self.found]
        else:
            failed = self.found is None
            rows = [Item('info', tr('Could not search. Check the connection.') if failed else tr('No cities found'),
                         icon='wifi_off' if failed else 'info'),
                    Item('action', tr('Search again'), icon='search', key='again',
                         on=lambda: ask_city(self.L, self.title, self.search))]
        return rows + [Item('note', tr('Places: Open-Meteo.com, GeoNames'))]

    def _choose(self, city):
        self.L.set_option('weather_city', city)
        self.L.weather.reload()
        self.L.panel.pop()
        # on the unit in use, where a second OK changes nothing: on the city it would open the keyboard
        page = self.L.panel.stack[-1]
        unit = 'f' if self.L.config_data.get('weather_unit') == 'f' else 'c'
        page.idx = next((i for i, item in enumerate(page.items) if item.key == unit), page.idx)
