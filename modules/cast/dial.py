"""
DIAL: how the YouTube app of a phone finds a TV and asks it to open YouTube.

The phone sends a pairing code. Given to YouTube's interface for TVs, both meet
through YouTube, and from then on the launcher is not involved.
"""
import re
from urllib.parse import parse_qsl, urlencode
from xml.sax.saxutils import escape

from modules.cast.server import Response

PATH = '/dd.xml'
APP = '/apps/YouTube'
RUN = APP + '/run'
TYPES = ('urn:dial-multiscreen-org:service:dial:1', 'urn:dial-multiscreen-org:device:dial:1')

# what a phone may ask for. The rest is dropped: it would reach YouTube's page
_ID = r'[A-Za-z0-9_-]{1,128}'
PARAMS = {'pairingCode': _ID, 'v': _ID, 'list': _ID, 'theme': r'[a-z]{1,8}', 'cst': r'[a-z]{1,8}',
          't': r'[0-9]{1,6}(\.[0-9]{1,6})?s?', 'index': r'[0-9]{1,5}'}


def parse_launch(body):
    """The known and well formed parameters of a request to open YouTube."""
    try:
        sent = parse_qsl(body.decode('utf-8'), max_num_fields=32)
    except (UnicodeDecodeError, ValueError):
        return {}
    wrong = [k for k, v in sent if not re.fullmatch(PARAMS.get(k, r'(?!)'), v)]
    if wrong:
        print(f'[cast] not used: {", ".join(repr(k)[:40] for k in wrong)}')
    return {k: v for k, v in sent if k not in wrong}


def device_xml(name, uuid):
    return ('<?xml version="1.0"?>\n<root xmlns="urn:schemas-upnp-org:device-1-0">'
            '<specVersion><major>1</major><minor>0</minor></specVersion><device>'
            '<deviceType>urn:dial-multiscreen-org:device:dial:1</deviceType>'
            f'<friendlyName>{escape(name)}</friendlyName><manufacturer>FreeTVLauncher</manufacturer>'
            f'<modelName>FreeTVLauncher</modelName><UDN>uuid:{escape(uuid)}</UDN>'
            '</device></root>').encode()


def app_xml(running):
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<service xmlns="urn:dial-multiscreen-org:schemas:dial" dialVer="2.1"><name>YouTube</name>'
            f'<options allowStop="true"/><state>{"running" if running else "stopped"}</state>'
            + ('<link rel="run" href="run"/>' if running else '') + '</service>').encode()


class Dial:
    """`state` has `name`, `playing` (YouTube on screen) and `accepting`; `launch`
    gets the parameters and `close` nothing. Both are called from another thread."""

    def __init__(self, state, uuid, launch, close):
        self.state, self.uuid, self.launch, self.close = state, uuid, launch, close

    def handle(self, request):
        where = (request.method, request.path.rstrip('/'))
        if where == ('GET', PATH):
            return Response(200, device_xml(self.state.name, self.uuid),
                            headers={'Application-URL': f'{request.base}/apps'})
        if where == ('GET', APP):
            return Response(200, app_xml(self.state.playing))
        if where == ('POST', APP):
            if not self.state.accepting:
                return Response(503)
            self.launch(parse_launch(request.body))
            return Response(201, headers={'LOCATION': f'{request.base}{RUN}'})
        if where == ('DELETE', RUN):
            if not self.state.playing:
                return Response(404)
            self.close()
            return Response(200)
        return None


def link(params):
    """What YouTube's app for the TV is opened with."""
    return urlencode({'theme': 'cl', **params} if 'pairingCode' in params else params)
