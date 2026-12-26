"""
Being found: phones ask the whole network (SSDP, multicast) for a TV, and each
service here answers with the address of its description.

Port 1900 is shared: YouTube's app for the TV and media servers listen on it too.
"""
import select
import socket
import struct
import threading
import time
from dataclasses import dataclass
from email.utils import formatdate

import psutil

from modules.cast.server import at_home

GROUP, PORT = '239.255.255.250', 1900
MAX_AGE_S = 1800
ALIVE_S = 600
INTERFACES_S = 30
# of virtual machines and containers: no phone is there
VIRTUAL = ('lo', 'virbr', 'docker', 'br-', 'veth', 'vnet')
ROOT = 'upnp:rootdevice'


@dataclass(frozen=True)
class Device:
    uuid: str
    path: str               # of its description, in our server
    types: tuple            # what it answers to


def targets(device):
    return (ROOT, f'uuid:{device.uuid}', *device.types)


def _usn(device, target):
    uuid = f'uuid:{device.uuid}'
    return uuid if target == uuid else f'{uuid}::{target}'


def parse_search(data):
    """What a search looks for, or None if it is something else."""
    lines = data.decode('utf-8', 'replace').split('\r\n')
    if not lines[0].startswith('M-SEARCH * HTTP/1.'):
        return None
    headers = {}
    for line in lines[1:]:
        name, colon, value = line.partition(':')
        if colon:
            headers[name.strip().upper()] = value.strip()
    return headers.get('ST') if headers.get('MAN', '').strip('"') == 'ssdp:discover' else None


def answers(devices, target, base):
    """The replies to a search, one for each thing found."""
    found = []
    for device in devices:
        for mine in targets(device):
            if target in ('ssdp:all', mine):
                found.append('\r\n'.join((
                    'HTTP/1.1 200 OK', f'CACHE-CONTROL: max-age={MAX_AGE_S}', f'DATE: {formatdate(usegmt=True)}',
                    'EXT:', f'LOCATION: {base}{device.path}', 'SERVER: Linux/1.0 UPnP/1.0 FreeTVLauncher/1.0',
                    f'ST: {mine}', f'USN: {_usn(device, mine)}', '', '')).encode())
    return found


def notices(devices, base, alive=True):
    """What is told to everybody when starting (and now and then), and when leaving."""
    out = []
    for device in devices:
        for target in targets(device):
            lines = ['NOTIFY * HTTP/1.1', f'HOST: {GROUP}:{PORT}', f'NT: {target}',
                     f'NTS: ssdp:{"alive" if alive else "byebye"}', f'USN: {_usn(device, target)}']
            if alive:
                lines += [f'CACHE-CONTROL: max-age={MAX_AGE_S}', f'LOCATION: {base}{device.path}',
                          'SERVER: Linux/1.0 UPnP/1.0 FreeTVLauncher/1.0']
            out.append('\r\n'.join([*lines, '', '']).encode())
    return out


def addresses():
    """The IPv4 address of every network a phone may be on."""
    up = {name for name, stats in psutil.net_if_stats().items() if stats.isup}
    return {a.address for name, found in psutil.net_if_addrs().items()
            if name in up and not name.startswith(VIRTUAL) for a in found if a.family == socket.AF_INET}


def address_towards(peer):
    """Our address, as the one who asks sees it."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect((peer, 9))        # nothing is sent: it only picks the way
        return s.getsockname()[0]


class Announcer:
    """Answers searches from a thread until stop()."""

    def __init__(self, devices, http_port):
        self.devices = tuple(devices)
        self.http_port = http_port
        self.joined = set()
        self._stop = threading.Event()
        self._again = threading.Event()
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if hasattr(socket, 'SO_REUSEPORT'):
                self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
            self._sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
            self._sock.bind(('', PORT))
        except OSError:
            self._sock.close()
            raise
        self._wake = socket.socketpair()        # stop() is called from the screen: it does not wait
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def _base(self, address):
        return f'http://{address}:{self.http_port}'

    def refresh(self):
        """Announce again, as after the computer slept."""
        self._again.set()

    def _join(self):
        """Follow the networks that come and go. True if there is a new one."""
        now = addresses()
        new = now - self.joined
        for address in now:
            try:            # also the known ones: a network that went down lost it
                self._sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                                      struct.pack('4s4s', socket.inet_aton(GROUP), socket.inet_aton(address)))
            except OSError:
                pass        # already in
        self.joined = now
        return bool(new)

    def _tell(self, alive=True):
        for address in self.joined:
            try:
                self._sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(address))
                for message in notices(self.devices, self._base(address), alive):
                    self._sock.sendto(message, (GROUP, PORT))
            except OSError:
                pass        # that network has just gone

    def _loop(self):
        told, looked = 0.0, None
        while not self._stop.is_set():
            now = time.monotonic()
            try:
                if self._again.is_set() or looked is None or now - looked >= INTERFACES_S:
                    new = self._join()
                    looked = now
                    if new or self._again.is_set() or now - told >= ALIVE_S:
                        told = now
                        self._again.clear()
                        self._tell()
                if self._sock in select.select([self._sock, self._wake[0]], [], [], 0.5)[0]:
                    self._answer(*self._sock.recvfrom(2048))
            except OSError as e:
                print(f'[cast] search: {e}')
                self._stop.wait(1)

    def _answer(self, data, peer):
        target = parse_search(data)
        if target is None or not at_home(peer[0]):
            return
        for reply in answers(self.devices, target, self._base(address_towards(peer[0]))):
            self._sock.sendto(reply, peer)

    def stop(self):
        self._stop.set()
        self._wake[1].send(b'.')
        self._thread.join(2)
        self._tell(alive=False)
        for s in (self._sock, *self._wake):
            s.close()
