"""
DLNA: videos, photos and music sent by apps such as BubbleUPnP or Web Video Caster.

The phone gives the address of a file (its own, or on the internet) and the
orders; the player of the launcher opens it. `Transport` is what both sides
share: the orders come from the network threads, the state from the player.
"""
import http.client
import queue
import re
import threading
import time
import uuid
import xml.etree.ElementTree as ET
from urllib.parse import urlsplit
from xml.sax.saxutils import escape

from modules.cast.server import Response

PATH = '/dlna/device.xml'
DEVICE = 'urn:schemas-upnp-org:device:MediaRenderer:1'
NS = 'urn:schemas-upnp-org:service:{}:1'
SERVICES = ('AVTransport', 'RenderingControl', 'ConnectionManager')
TYPES = (DEVICE, *(NS.format(s) for s in SERVICES))
MAX_SUBSCRIPTIONS = 32
SUBSCRIPTION_S = 1800
MAX_URL = 4096

FORMATS = ('video/mp4', 'video/x-matroska', 'video/webm', 'video/mpeg', 'video/vnd.dlna.mpeg-tts', 'video/mp2t',
           'video/quicktime', 'video/x-msvideo', 'video/avi', 'video/3gpp', 'video/x-flv', 'video/x-ms-wmv',
           'application/vnd.apple.mpegurl', 'application/x-mpegURL',
           'audio/mpeg', 'audio/mp4', 'audio/x-m4a', 'audio/aac', 'audio/flac', 'audio/x-flac', 'audio/ogg',
           'audio/opus', 'audio/wav', 'audio/x-wav', 'audio/L16', 'audio/x-ms-wma',
           'image/jpeg', 'image/png', 'image/webp', 'image/gif')
PROTOCOLS = ','.join(f'http-get:*:{f}:*' for f in FORMATS)

STOPPED, PLAYING, PAUSED, LOADING, EMPTY = ('STOPPED', 'PLAYING', 'PAUSED_PLAYBACK', 'TRANSITIONING',
                                            'NO_MEDIA_PRESENT')

# service -> {action: ((arguments in), (arguments out))}, each argument with its state variable
_ID = ('InstanceID', 'A_ARG_TYPE_InstanceID')
_CH = ('Channel', 'A_ARG_TYPE_Channel')
ACTIONS = {
    'AVTransport': {
        'SetAVTransportURI': ((_ID, ('CurrentURI', 'AVTransportURI'), ('CurrentURIMetaData', 'AVTransportURIMetaData')), ()),
        'GetMediaInfo': ((_ID,), (('NrTracks', 'NumberOfTracks'), ('MediaDuration', 'CurrentMediaDuration'),
                                  ('CurrentURI', 'AVTransportURI'), ('CurrentURIMetaData', 'AVTransportURIMetaData'),
                                  ('NextURI', 'NextAVTransportURI'), ('NextURIMetaData', 'NextAVTransportURIMetaData'),
                                  ('PlayMedium', 'PlaybackStorageMedium'), ('RecordMedium', 'RecordStorageMedium'),
                                  ('WriteStatus', 'RecordMediumWriteStatus'))),
        'GetTransportInfo': ((_ID,), (('CurrentTransportState', 'TransportState'),
                                      ('CurrentTransportStatus', 'TransportStatus'),
                                      ('CurrentSpeed', 'TransportPlaySpeed'))),
        'GetPositionInfo': ((_ID,), (('Track', 'CurrentTrack'), ('TrackDuration', 'CurrentTrackDuration'),
                                     ('TrackMetaData', 'CurrentTrackMetaData'), ('TrackURI', 'CurrentTrackURI'),
                                     ('RelTime', 'RelativeTimePosition'), ('AbsTime', 'AbsoluteTimePosition'),
                                     ('RelCount', 'RelativeCounterPosition'), ('AbsCount', 'AbsoluteCounterPosition'))),
        'GetDeviceCapabilities': ((_ID,), (('PlayMedia', 'PossiblePlaybackStorageMedia'),
                                           ('RecMedia', 'PossibleRecordStorageMedia'),
                                           ('RecQualityModes', 'PossibleRecordQualityModes'))),
        'GetTransportSettings': ((_ID,), (('PlayMode', 'CurrentPlayMode'), ('RecQualityMode', 'CurrentRecordQualityMode'))),
        'GetCurrentTransportActions': ((_ID,), (('Actions', 'CurrentTransportActions'),)),
        'Play': ((_ID, ('Speed', 'TransportPlaySpeed')), ()),
        'Pause': ((_ID,), ()),
        'Stop': ((_ID,), ()),
        'Seek': ((_ID, ('Unit', 'A_ARG_TYPE_SeekMode'), ('Target', 'A_ARG_TYPE_SeekTarget')), ()),
        'Next': ((_ID,), ()),
        'Previous': ((_ID,), ()),
    },
    'RenderingControl': {
        'ListPresets': ((_ID,), (('CurrentPresetNameList', 'PresetNameList'),)),
        'SelectPreset': ((_ID, ('PresetName', 'A_ARG_TYPE_PresetName')), ()),
        'GetVolume': ((_ID, _CH), (('CurrentVolume', 'Volume'),)),
        'SetVolume': ((_ID, _CH, ('DesiredVolume', 'Volume')), ()),
        'GetMute': ((_ID, _CH), (('CurrentMute', 'Mute'),)),
        'SetMute': ((_ID, _CH, ('DesiredMute', 'Mute')), ()),
    },
    'ConnectionManager': {
        'GetProtocolInfo': ((), (('Source', 'SourceProtocolInfo'), ('Sink', 'SinkProtocolInfo'))),
        'GetCurrentConnectionIDs': ((), (('ConnectionIDs', 'CurrentConnectionIDs'),)),
        'GetCurrentConnectionInfo': ((('ConnectionID', 'A_ARG_TYPE_ConnectionID'),),
                                     (('RcsID', 'A_ARG_TYPE_RcsID'), ('AVTransportID', 'A_ARG_TYPE_AVTransportID'),
                                      ('ProtocolInfo', 'A_ARG_TYPE_ProtocolInfo'),
                                      ('PeerConnectionManager', 'A_ARG_TYPE_ConnectionManager'),
                                      ('PeerConnectionID', 'A_ARG_TYPE_ConnectionID'),
                                      ('Direction', 'A_ARG_TYPE_Direction'), ('Status', 'A_ARG_TYPE_ConnectionStatus'))),
    },
}
_EVENTED = {'AVTransport': ('LastChange',), 'RenderingControl': ('LastChange',),
            'ConnectionManager': ('SourceProtocolInfo', 'SinkProtocolInfo', 'CurrentConnectionIDs')}
_TYPES = {'A_ARG_TYPE_InstanceID': 'ui4', 'NumberOfTracks': 'ui4', 'CurrentTrack': 'ui4', 'Volume': 'ui2',
          'Mute': 'boolean', 'RelativeCounterPosition': 'i4', 'AbsoluteCounterPosition': 'i4',
          'A_ARG_TYPE_ConnectionID': 'i4', 'A_ARG_TYPE_RcsID': 'i4', 'A_ARG_TYPE_AVTransportID': 'i4'}
_VALUES = {'TransportState': (STOPPED, PLAYING, PAUSED, LOADING, EMPTY), 'TransportStatus': ('OK', 'ERROR_OCCURRED'),
           'A_ARG_TYPE_SeekMode': ('REL_TIME', 'ABS_TIME'), 'A_ARG_TYPE_Channel': ('Master',),
           'CurrentPlayMode': ('NORMAL',), 'TransportPlaySpeed': ('1',), 'A_ARG_TYPE_Direction': ('Input', 'Output'),
           'A_ARG_TYPE_PresetName': ('FactoryDefaults',)}


class Refused(Exception):
    """An order that cannot be followed, with its UPnP code."""

    def __init__(self, code, text):
        super().__init__(text)
        self.code = code


# ---------------------------------------------------------------- small things
def read_xml(data):
    """An XML document of the network. Those that declare entities are not read:
    a small one can grow without end."""
    text = data.decode('utf-8-sig') if isinstance(data, bytes) else data
    if '<!DOCTYPE' in text or '<!ENTITY' in text:
        raise ValueError('it has a DOCTYPE')
    return ET.fromstring(re.sub(r'^\s*<\?xml[^>]*\?>', '', text).strip())


def clock(seconds):
    s = int(seconds or 0)
    return f'{s // 3600}:{s // 60 % 60:02}:{s % 60:02}'


def seconds(text):
    """Of 'H:MM:SS', with or without a fraction. None if it is something else."""
    m = re.fullmatch(r'(\d{1,3}):([0-5]?\d):([0-5]?\d)(\.\d+)?(?:/\d+)?', text.strip(), re.ASCII)
    return int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3]) + float(m[4] or 0) if m else None


def playable(url):
    """Only what comes over the network: never a file of this computer."""
    try:
        parts = urlsplit(url)
        return (parts.scheme.lower() in ('http', 'https') and bool(parts.hostname) and len(url) <= MAX_URL
                and not re.search(r'[\x00-\x20\x7f]', url))
    except ValueError:
        return False


def describe(metadata):
    """{title, artist, kind} of a DIDL-Lite text; kind: video | audio | image | ''."""
    found = {'title': '', 'artist': '', 'kind': ''}
    try:
        root = read_xml(metadata)
    except (ET.ParseError, ValueError):
        return found
    for node in root.iter():
        name, text = node.tag.rsplit('}', 1)[-1], (node.text or '').strip()[:200]
        if name == 'title' and not found['title']:
            found['title'] = text
        elif name in ('artist', 'creator') and not found['artist'] and text.lower() not in ('unknown', '<unknown>'):
            found['artist'] = text
        elif name == 'class':
            found['kind'] = next((k for k in ('video', 'audio', 'image') if f'.{k}item' in text.lower()), '')
    return found


def device_xml(name, device):
    services = ''.join(
        f'<service><serviceType>{NS.format(s)}</serviceType><serviceId>urn:upnp-org:serviceId:{s}</serviceId>'
        f'<SCPDURL>/dlna/{s}.xml</SCPDURL><controlURL>/dlna/{s}/control</controlURL>'
        f'<eventSubURL>/dlna/{s}/event</eventSubURL></service>' for s in SERVICES)
    return ('<?xml version="1.0"?>\n<root xmlns="urn:schemas-upnp-org:device-1-0" xmlns:dlna="urn:schemas-dlna-org:device-1-0">'
            f'<specVersion><major>1</major><minor>0</minor></specVersion><device><deviceType>{DEVICE}</deviceType>'
            f'<friendlyName>{escape(name)}</friendlyName><manufacturer>FreeTVLauncher</manufacturer>'
            f'<modelName>FreeTVLauncher</modelName><UDN>uuid:{escape(device)}</UDN>'
            f'<dlna:X_DLNADOC>DMR-1.50</dlna:X_DLNADOC><serviceList>{services}</serviceList></device></root>').encode()


def service_xml(service):
    """What a service can do."""
    out, names = [], list(_EVENTED[service])
    for action, (given, returned) in ACTIONS[service].items():
        out.append(f'<action><name>{action}</name><argumentList>')
        for direction, arguments in (('in', given), ('out', returned)):
            for name, variable in arguments:
                names.append(variable)
                out.append(f'<argument><name>{name}</name><direction>{direction}</direction>'
                           f'<relatedStateVariable>{variable}</relatedStateVariable></argument>')
        out.append('</argumentList></action>')
    variables = []
    for name in dict.fromkeys(names):
        values = ''.join(f'<allowedValue>{v}</allowedValue>' for v in _VALUES.get(name, ()))
        limits = ('<allowedValueRange><minimum>0</minimum><maximum>100</maximum><step>1</step></allowedValueRange>'
                  if name == 'Volume' else '')
        variables.append(f'<stateVariable sendEvents="{"yes" if name in _EVENTED[service] else "no"}"><name>{name}</name>'
                         f'<dataType>{_TYPES.get(name, "string")}</dataType>'
                         + (f'<allowedValueList>{values}</allowedValueList>' if values else '') + limits
                         + '</stateVariable>')
    return ('<?xml version="1.0"?>\n<scpd xmlns="urn:schemas-upnp-org:service-1-0">'
            '<specVersion><major>1</major><minor>0</minor></specVersion>'
            f'<actionList>{"".join(out)}</actionList><serviceStateTable>{"".join(variables)}</serviceStateTable></scpd>').encode()


# ---------------------------------------------------------------- what plays
class Transport:
    """`order(name, value)` tells the launcher what the phone wants: load, pause,
    stop, seek, volume, mute. `changed(service)` is called when a phone should know."""

    def __init__(self, order=lambda name, value: None):
        self.order = order
        self.changed = lambda service: None
        self.lock = threading.RLock()
        self.state, self.uri, self.metadata = EMPTY, '', ''
        self.position = self.duration = 0.0
        self.volume, self.mute = 0, False
        self.failed = False
        self.pending = False        # a file the player has not taken yet: what it tells is of the one before
        self.holding = False        # told to pause, and the player has not said so yet

    # from the phone
    def set_uri(self, uri, metadata):
        with self.lock:
            again = self.state in (PLAYING, LOADING)
            self.pending, self.holding = True, False
            self.uri, self.metadata = uri, metadata
            self.position = self.duration = 0.0
            self.failed = False
            self.state = STOPPED
        if again:
            self.play()
        else:
            self.changed('AVTransport')

    def play(self):
        with self.lock:
            if not self.uri:
                raise Refused(701, 'Transition not available')
            going = self.state in (PLAYING, LOADING)
            if going and not self.holding:
                return
            paused, self.state = going or self.state == PAUSED, LOADING
            self.failed = self.holding = False
            if not paused:
                self.pending = True
            item = {'url': self.uri, **describe(self.metadata)}
        self.changed('AVTransport')
        self.order('pause', False) if paused else self.order('load', item)

    def pause(self):
        if self.state == PAUSED:
            return
        if self.state not in (PLAYING, LOADING):
            raise Refused(701, 'Transition not available')
        self.holding = True
        self.order('pause', True)

    def stop(self):
        if self.state in (PLAYING, LOADING, PAUSED) or self.pending:
            self.order('stop', None)

    def seek(self, unit, target):
        if unit not in ('REL_TIME', 'ABS_TIME'):
            raise Refused(710, 'Seek mode not supported')
        to = seconds(target)
        if to is None or self.duration and to > self.duration:
            raise Refused(711, 'Illegal seek target')
        if self.state not in (PLAYING, LOADING, PAUSED):
            raise Refused(701, 'Transition not available')
        self.position = to          # asked again at once, it would seem not to have moved
        self.order('seek', to)

    # from the launcher
    def taken(self):
        self.pending = False

    def update(self, state, position=0.0, duration=0.0, failed=False):
        with self.lock:
            if not self.uri or self.pending:
                return
            # a second STOPPED would look like the end of another one of the list
            news = (state, failed) != (self.state, self.failed) or state != STOPPED and duration != self.duration
            self.state, self.position, self.duration, self.failed = state, position, duration, failed
        if news:
            self.changed('AVTransport')

    def sound(self, volume, mute):
        if (volume, mute) != (self.volume, self.mute):
            self.volume, self.mute = volume, mute
            self.changed('RenderingControl')


# ---------------------------------------------------------------- subscriptions
class Events:
    """Tells the phones that asked for it what changes, from a thread of its own."""

    def __init__(self, content):
        self.content = content          # service -> what an event says now
        self.subscribed = {}            # sid -> [service, address, port, path, until, number]
        self.lock = threading.Lock()
        self.pending = queue.Queue()
        threading.Thread(target=self._work, daemon=True).start()

    def subscribe(self, service, callback, peer, timeout):
        url = next((u for u in re.findall(r'<([^<>]*)>', callback)), '')
        parts = urlsplit(url)
        # only to who asks: otherwise it could be sent against others
        if parts.scheme != 'http' or parts.hostname != peer or not playable(url):
            return None
        path = (parts.path or '/') + (f'?{parts.query}' if parts.query else '')
        sid = f'uuid:{uuid.uuid4()}'
        with self.lock:
            now = time.monotonic()
            self.subscribed = {k: v for k, v in self.subscribed.items() if v[4] > now}
            if len(self.subscribed) >= MAX_SUBSCRIPTIONS:
                return None
            self.subscribed[sid] = [service, parts.hostname, parts.port or 80, path, now + timeout, 0]
        self.pending.put((sid, 0.2))        # after the answer with its sid
        return sid

    def renew(self, sid, timeout):
        with self.lock:
            if sid not in self.subscribed:
                return False
            self.subscribed[sid][4] = time.monotonic() + timeout
            return True

    def cancel(self, sid):
        with self.lock:
            return self.subscribed.pop(sid, None) is not None

    def changed(self, service):
        with self.lock:
            for sid, (mine, *_) in self.subscribed.items():
                if mine == service:
                    self.pending.put((sid, 0))

    def close(self):
        self.pending.put(None)

    def _work(self):
        while (job := self.pending.get()) is not None:
            sid, wait = job
            time.sleep(wait)
            with self.lock:
                entry = self.subscribed.get(sid)
                if not entry or entry[4] < time.monotonic():
                    self.subscribed.pop(sid, None)
                    continue
                service, address, port, path, _, number = entry
                entry[5] = number + 1 if number < 0xffffffff else 1
            connection = http.client.HTTPConnection(address, port, timeout=2)
            try:
                connection.request('NOTIFY', path, self.content(service), {
                    'Content-Type': 'text/xml; charset="utf-8"', 'NT': 'upnp:event', 'NTS': 'upnp:propchange',
                    'SID': sid, 'SEQ': str(number)})
                connection.getresponse()
            except (OSError, http.client.HTTPException, ValueError):
                self.cancel(sid)            # gone
            finally:
                connection.close()


# ---------------------------------------------------------------- the device
class Renderer:
    """`state` has `name` and `accepting`."""

    def __init__(self, state, device, transport):
        self.state, self.device, self.transport = state, device, transport
        self.events = Events(self.event_xml)
        transport.changed = self.events.changed

    def close(self):
        self.transport.changed = lambda service: None
        self.events.close()

    def handle(self, request):
        if not request.path.startswith('/dlna/'):
            return None
        if request.method == 'GET':
            if request.path == PATH:
                return Response(200, device_xml(self.state.name, self.device))
            name = request.path[len('/dlna/'):].removesuffix('.xml')
            return Response(200, service_xml(name)) if name in SERVICES else None
        service, _, what = request.path[len('/dlna/'):].partition('/')
        if service not in SERVICES:
            return None
        if request.method == 'POST' and what == 'control':
            return self._control(service, request)
        if request.method == 'SUBSCRIBE' and what == 'event':
            return self._subscribe(service, request)
        if request.method == 'UNSUBSCRIBE' and what == 'event':
            return Response(200 if self.events.cancel(request.headers.get('sid')) else 412)
        return None

    # ------------------------------------------------------------ events
    def _subscribe(self, service, request):
        asked = re.fullmatch(r'second-(\d{1,6})', request.headers.get('timeout', ''), re.I)
        timeout = max(60, min(SUBSCRIPTION_S, int(asked[1]))) if asked else SUBSCRIPTION_S
        sid = request.headers.get('sid')
        if sid:
            done = self.events.renew(sid, timeout)
        else:
            sid = done = self.events.subscribe(service, request.headers.get('callback', ''), request.peer, timeout)
        return Response(200, headers={'SID': sid, 'TIMEOUT': f'Second-{timeout}'}) if done else Response(412)

    def event_xml(self, service):
        t = self.transport
        if service == 'ConnectionManager':
            values = {'SourceProtocolInfo': '', 'SinkProtocolInfo': PROTOCOLS, 'CurrentConnectionIDs': '0'}
        else:
            if service == 'AVTransport':
                kind, now = 'AVT', {
                    'TransportState': t.state, 'TransportStatus': 'ERROR_OCCURRED' if t.failed else 'OK',
                    'TransportPlaySpeed': '1', 'CurrentPlayMode': 'NORMAL', 'NumberOfTracks': int(bool(t.uri)),
                    'CurrentTrack': int(bool(t.uri)), 'AVTransportURI': t.uri, 'CurrentTrackURI': t.uri,
                    'AVTransportURIMetaData': t.metadata, 'CurrentTrackMetaData': t.metadata,
                    'CurrentTrackDuration': clock(t.duration), 'CurrentMediaDuration': clock(t.duration),
                    'CurrentTransportActions': self._actions()}
            else:
                kind, now = 'RCS', {'Volume': t.volume, 'Mute': int(t.mute)}
            channel = ' channel="Master"' if kind == 'RCS' else ''
            inside = ''.join(f'<{k}{channel} val="{_attribute(v)}"/>' for k, v in now.items())
            values = {'LastChange': f'<Event xmlns="urn:schemas-upnp-org:metadata-1-0/{kind}/">'
                                    f'<InstanceID val="0">{inside}</InstanceID></Event>'}
        body = ''.join(f'<e:property><{k}>{escape(v)}</{k}></e:property>' for k, v in values.items())
        return ('<?xml version="1.0"?>\n<e:propertyset xmlns:e="urn:schemas-upnp-org:event-1-0">'
                f'{body}</e:propertyset>').encode()

    def _actions(self):
        return {PLAYING: 'Pause,Stop,Seek', LOADING: 'Pause,Stop,Seek', PAUSED: 'Play,Stop,Seek',
                STOPPED: 'Play'}.get(self.transport.state, '')

    # ------------------------------------------------------------ orders
    def _control(self, service, request):
        name = request.headers.get('soapaction', '').strip('"').rpartition('#')
        action = ACTIONS[service].get(name[2])
        if name[0] != NS.format(service) or not action:
            return _fault(401, 'Invalid action')
        try:
            root = read_xml(request.body)
        except (ET.ParseError, ValueError):
            return _fault(402, 'Invalid args')
        call = next((n for n in root.iter() if n.tag.rsplit('}', 1)[-1] == name[2]), None)
        given = {} if call is None else {n.tag.rsplit('}', 1)[-1]: n.text or '' for n in call}
        if any(argument not in given for argument, _ in action[0] if argument != 'Speed'):
            return _fault(402, 'Invalid args')
        if given.get('InstanceID', '0').strip() != '0':
            return _fault(718, 'Invalid InstanceID')
        try:
            values = getattr(self, name[2])(given) or ()
        except Refused as e:
            return _fault(e.code, str(e))
        out = ''.join(f'<{argument}>{escape(str(value))}</{argument}>'
                      for (argument, _), value in zip(action[1], values))
        return Response(200, _envelope(f'<u:{name[2]}Response xmlns:u="{NS.format(service)}">{out}'
                                       f'</u:{name[2]}Response>'), headers={'EXT': ''})

    def SetAVTransportURI(self, given):
        if not playable(given['CurrentURI'].strip()):
            raise Refused(716, 'Resource not found')
        if not self.state.accepting:
            raise Refused(701, 'Transition not available')
        self.transport.set_uri(given['CurrentURI'].strip(), given['CurrentURIMetaData'])

    def GetMediaInfo(self, _):
        t = self.transport
        return int(bool(t.uri)), clock(t.duration), t.uri, t.metadata, '', '', 'NETWORK', 'NOT_IMPLEMENTED', 'NOT_IMPLEMENTED'

    def GetTransportInfo(self, _):
        return self.transport.state, 'ERROR_OCCURRED' if self.transport.failed else 'OK', '1'

    def GetPositionInfo(self, _):
        t = self.transport
        now = clock(t.position)
        return int(bool(t.uri)), clock(t.duration), t.metadata, t.uri, now, now, 2147483647, 2147483647

    def GetDeviceCapabilities(self, _):
        return 'NETWORK', 'NOT_IMPLEMENTED', 'NOT_IMPLEMENTED'

    def GetTransportSettings(self, _):
        return 'NORMAL', 'NOT_IMPLEMENTED'

    def GetCurrentTransportActions(self, _):
        return self._actions(),

    def Play(self, _):
        if not self.state.accepting:
            raise Refused(701, 'Transition not available')
        self.transport.play()

    def Pause(self, _):
        self.transport.pause()

    def Stop(self, _):
        self.transport.stop()

    def Seek(self, given):
        self.transport.seek(given['Unit'], given['Target'])

    def Next(self, _):
        raise Refused(711, 'Illegal seek target')       # a single one at a time: the phone keeps the list

    Previous = Next

    def ListPresets(self, _):
        return 'FactoryDefaults',

    def SelectPreset(self, _):
        pass

    def GetVolume(self, _):
        return self.transport.volume,

    def SetVolume(self, given):
        if not re.fullmatch(r'\d{1,3}', given['DesiredVolume'].strip(), re.ASCII):
            raise Refused(402, 'Invalid args')
        level = min(100, int(given['DesiredVolume']))
        self.transport.order('volume', level)
        self.transport.sound(level, self.transport.mute)

    def GetMute(self, _):
        return int(self.transport.mute),

    def SetMute(self, given):
        mute = given['DesiredMute'].strip().lower() in ('1', 'true', 'yes')
        self.transport.order('mute', mute)
        self.transport.sound(self.transport.volume, mute)

    def GetProtocolInfo(self, _):
        return '', PROTOCOLS

    def GetCurrentConnectionIDs(self, _):
        return '0',

    def GetCurrentConnectionInfo(self, given):
        if given['ConnectionID'].strip() != '0':
            raise Refused(706, 'Invalid connection reference')
        return 0, 0, '', '', -1, 'Input', 'OK'


def _attribute(value):
    return escape(str(value), {'"': '&quot;', '\n': '&#10;', '\r': '&#13;', '\t': '&#9;'})


def _envelope(body):
    return ('<?xml version="1.0" encoding="utf-8"?>\n<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            f's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>{body}</s:Body></s:Envelope>').encode()


def _fault(code, text):
    return Response(500, _envelope(
        '<s:Fault><faultcode>s:Client</faultcode><faultstring>UPnPError</faultstring><detail>'
        f'<UPnPError xmlns="urn:schemas-upnp-org:control-1-0"><errorCode>{code}</errorCode>'
        f'<errorDescription>{escape(text)}</errorDescription></UPnPError></detail></s:Fault>'), headers={'EXT': ''})
