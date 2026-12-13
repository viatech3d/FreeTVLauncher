"""
Receiving from the phone: what is announced, and the way from the network threads
to the launcher. Those only emit signals and read `state`, a copy of what the
launcher is doing; nothing else of it is touched outside the main thread.
"""
import socket
import uuid

from PyQt6.QtCore import QObject, pyqtSignal

from modules.cast import dlna, server, ssdp
from modules.cast.dial import PATH as DIAL_PATH, TYPES as DIAL_TYPES, Dial


class State:
    def __init__(self):
        self.name = ''
        self.accepting = False      # something sent now would be shown
        self.playing = False        # YouTube, sent from a phone, is on screen


def default_name():
    return socket.gethostname().split('.')[0] or 'FreeTVLauncher'


def identity(config):
    """The same device for the phone after every start."""
    try:
        return str(uuid.UUID(config.get('cast_uuid', '')))
    except (ValueError, TypeError, AttributeError):
        return str(uuid.uuid4())


class Receiver(QObject):
    youtube = pyqtSignal(dict)      # sent from the phone: what YouTube is opened with
    youtube_stop = pyqtSignal()
    media = pyqtSignal(str, object)     # an order for the player: modules/cast/dlna.py

    def __init__(self, parent=None, port=server.PORT):
        super().__init__(parent)
        self.state = State()
        self.port = port
        self.error = ''             # '' | 'port' | 'search'
        self.services = ()
        self.transport = dlna.Transport(self.media.emit)
        self._server = self._announcer = self._renderer = None

    @property
    def active(self):
        return self._server is not None

    def start(self, device, name, services=('youtube',)):
        """Announce `services`. False if it cannot be done: `error` tells why."""
        self.stop()
        self.error = ''
        self.state.name = name
        handlers, devices = [], []
        if 'youtube' in services:
            handlers.append(Dial(self.state, device, self.youtube.emit, self.youtube_stop.emit))
            devices.append(ssdp.Device(device, DIAL_PATH, DIAL_TYPES))
        if 'media' in services:
            other = str(uuid.uuid5(uuid.UUID(device), 'media'))
            self._renderer = dlna.Renderer(self.state, other, self.transport)
            handlers.append(self._renderer)
            devices.append(ssdp.Device(other, dlna.PATH, dlna.TYPES))
        if not handlers:
            return True
        try:
            self._server = server.Server(handlers, self.port)
        except OSError as e:
            print(f'[cast] port {self.port}: {e}')
            self.stop()
            self.error = 'port'
            return False
        self._server.start()
        try:
            self._announcer = ssdp.Announcer(devices, self._server.port)
        except OSError as e:
            print(f'[cast] port {ssdp.PORT}: {e}')
            self.stop()
            self.error = 'search'
            return False
        self.services = tuple(services)
        print(f'[cast] {", ".join(services)} as "{name}", port {self._server.port}')
        return True

    def refresh(self):
        if self._announcer:
            self._announcer.refresh()

    def stop(self):
        if self._announcer:
            self._announcer.stop()
        if self._server:
            self._server.stop()
        if self._renderer:
            self._renderer.close()
        self._server = self._announcer = self._renderer = None
        self.services = ()
