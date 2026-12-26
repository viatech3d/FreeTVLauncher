"""
The HTTP server phones talk to. Each protocol is a handler (dial.py, dlna.py)
with `handle(request)`, which gives a Response or None if the path is not its own.

Everything here comes from the network, so it is checked first: only computers of
the home network, only by address (a web page cannot reach it through a domain of
its own), no requests from web pages, and nothing large or slow.
"""
import ipaddress
import socket
import socketserver
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

PORT = 48010
MAX_BODY = 64 * 1024
MAX_CLIENTS = 24
TIMEOUT_S = 5                   # with nothing arriving
WHOLE_S = 15                    # for a whole request, however little by little it comes
WEB_ORIGINS = ('https://www.youtube.com',)
XML = 'text/xml; charset="utf-8"'
HOME_NETWORKS = [ipaddress.IPv4Network(n) for n in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')]
METHODS = ('GET', 'POST', 'DELETE', 'SUBSCRIBE', 'UNSUBSCRIBE')


@dataclass
class Request:
    method: str
    path: str
    headers: dict = field(default_factory=dict)     # names in lower case
    body: bytes = b''
    peer: str = '127.0.0.1'
    base: str = f'http://127.0.0.1:{PORT}'          # this server, as the client reached it


@dataclass
class Response:
    status: int = 200
    body: bytes = b''
    type: str = XML
    headers: dict = field(default_factory=dict)


def at_home(address):
    """An address of a private network, or of this computer."""
    try:
        ip = ipaddress.IPv4Address(address)
    except ValueError:
        return False
    return ip.is_loopback or ip.is_link_local or any(ip in net for net in HOME_NETWORKS)


def by_address(host):
    """The Host header names an IPv4 address."""
    try:
        ipaddress.IPv4Address((host or '').rsplit(':', 1)[0])
        return True
    except ValueError:
        return False


def allowed_origin(origin):
    """Web pages say who they are; apps do not, or with a name of their own."""
    return (not origin or origin in WEB_ORIGINS
            or urlsplit(origin).scheme not in ('http', 'https', 'file', '') and origin != 'null')


class _Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    timeout = TIMEOUT_S

    def version_string(self):
        return 'Linux/1.0 UPnP/1.0 FreeTVLauncher/1.0'

    def log_message(self, *args):
        pass

    def _serve(self):
        self.close_connection = True
        headers = {k.lower(): v.strip() for k, v in self.headers.items()}
        peer = self.client_address[0]
        if not (at_home(peer) and by_address(headers.get('host')) and allowed_origin(headers.get('origin'))):
            return self._reply(Response(403))
        try:
            length = int(headers.get('content-length') or 0)
        except ValueError:
            return self._reply(Response(400))
        if length < 0 or 'transfer-encoding' in headers:
            return self._reply(Response(411))
        if length > MAX_BODY:
            return self._reply(Response(413))
        body = self.rfile.read(length) if length else b''
        if len(body) < length:          # it went away half way
            return self._reply(Response(400))
        address, port = self.connection.getsockname()[:2]
        request = Request(self.command, urlsplit(self.path).path, headers, body, peer, f'http://{address}:{port}')
        for handler in self.server.handlers:
            try:
                response = handler.handle(request)
            except Exception as e:
                print(f'[cast] {request.method} {request.path}: {type(e).__name__}: {e}')
                response = Response(500)
            if response is not None:
                break
        else:
            response = Response(404)
        self._reply(response)

    def _reply(self, response):
        self.send_response(response.status)
        if response.body:
            self.send_header('Content-Type', response.type)
        self.send_header('Content-Length', str(len(response.body)))
        self.send_header('Connection', 'close')
        for name, value in response.headers.items():
            self.send_header(name, value)
        self.end_headers()
        if response.body:
            self.wfile.write(response.body)


for _method in METHODS:
    setattr(_Handler, f'do_{_method}', _Handler._serve)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    block_on_close = False
    allow_reuse_address = True

    def __init__(self, handlers, port=PORT, address=''):
        self.handlers = handlers
        self._clients = threading.BoundedSemaphore(MAX_CLIENTS)
        self._open = {}             # connection -> until when
        super().__init__((address, port), _Handler)

    def server_bind(self):
        """Without the name of the computer, which HTTPServer asks the network for."""
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    @property
    def port(self):
        return self.server_address[1]

    def start(self):
        threading.Thread(target=self.serve_forever, args=(0.2,), daemon=True).start()

    def stop(self):
        self.shutdown()
        self.server_close()
        self._cut(float('inf'))

    def service_actions(self):
        self._cut(time.monotonic())

    def _cut(self, now):
        """Close the connections whose time has passed."""
        for request, until in list(self._open.items()):
            if until <= now:
                try:
                    request.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass            # it has just ended

    def process_request(self, request, client_address):
        if not self._clients.acquire(blocking=False):
            self.shutdown_request(request)
            return
        self._open[request] = time.monotonic() + WHOLE_S
        try:
            super().process_request(request, client_address)
        except Exception:
            self._gone(request)
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._gone(request)

    def _gone(self, request):
        self._open.pop(request, None)
        self._clients.release()

    def handle_error(self, request, client_address):
        """A client that went away, or was too slow, is nothing to tell."""
