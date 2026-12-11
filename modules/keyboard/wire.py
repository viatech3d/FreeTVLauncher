"""
The little of the Wayland wire protocol the keyboard needs, without bindings
or generated code.
"""
import array
import os
import socket
import struct


def u(v):
    return struct.pack('=I', v & 0xffffffff)


def i(v):
    return struct.pack('=i', v)


def s(text):
    data = text.encode() + b'\0'
    return u(len(data)) + data + b'\0' * (-len(data) % 4)


class Reader:
    def __init__(self, data):
        self.data, self.pos = data, 0

    def u(self):
        v = struct.unpack_from('=I', self.data, self.pos)[0]
        self.pos += 4
        return v

    def i(self):
        v = struct.unpack_from('=i', self.data, self.pos)[0]
        self.pos += 4
        return v

    def s(self):
        n = self.u()
        v = self.data[self.pos:self.pos + max(0, n - 1)].decode('utf-8', 'replace')
        self.pos += n + (-n % 4)
        return v


class Connection:
    DISPLAY = 1

    def __init__(self):
        fd = os.environ.pop('WAYLAND_SOCKET', None)
        if fd is not None:      # the compositor started us and passed the socket
            self.sock = socket.socket(fileno=int(fd))
        else:
            path = os.environ.get('WAYLAND_DISPLAY', 'wayland-0')
            if not path.startswith('/'):
                path = os.path.join(os.environ['XDG_RUNTIME_DIR'], path)
            self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.sock.connect(path)
        self.sock.setblocking(True)
        self.handlers = {}          # object id -> fn(opcode, Reader)
        self.fds = []               # file descriptors received, in order
        self.globals = {}           # interface -> (name, version)
        self._last = 1
        self._free = []
        self._in = bytearray()
        self.handlers[self.DISPLAY] = self._on_display
        self.registry = self.new_id(self._on_registry)
        self.send(self.DISPLAY, 1, u(self.registry))
        self.roundtrip()

    def fileno(self):
        return self.sock.fileno()

    def new_id(self, handler=None):
        if self._free:
            oid = self._free.pop()
        else:
            self._last += 1
            oid = self._last
        if handler:
            self.handlers[oid] = handler
        return oid

    def send(self, obj, opcode, payload=b'', fds=()):
        msg = u(obj) + u((8 + len(payload)) << 16 | opcode) + payload
        anc = [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array('i', fds))] if fds else []
        sent = self.sock.sendmsg([msg], anc)
        if sent < len(msg):
            self.sock.sendall(msg[sent:])

    def bind(self, interface, version, handler=None):
        name, offered = self.globals[interface]
        oid = self.new_id(handler)
        self.send(self.registry, 0, u(name) + s(interface) + u(min(version, offered)) + u(oid))
        return oid

    def dispatch(self):
        """Reads what has arrived and calls the handlers. False: disconnected."""
        data, anc, _, _ = self.sock.recvmsg(65536, socket.CMSG_SPACE(16 * 4))
        for level, kind, blob in anc:
            if level == socket.SOL_SOCKET and kind == socket.SCM_RIGHTS:
                got = array.array('i')
                got.frombytes(blob[:len(blob) - len(blob) % got.itemsize])
                self.fds.extend(got)
        if not data:
            return False
        self._in.extend(data)
        while len(self._in) >= 8:
            obj, word = struct.unpack_from('=II', self._in)
            size, opcode = word >> 16, word & 0xffff
            if len(self._in) < size:
                break
            body = bytes(self._in[8:size])
            del self._in[:size]
            handler = self.handlers.get(obj)
            if handler:
                handler(opcode, Reader(body))
        return True

    def roundtrip(self):
        done = []
        cb = self.new_id(lambda op, r: done.append(1))
        self.send(self.DISPLAY, 0, u(cb))
        while not done:
            if not self.dispatch():
                raise ConnectionError('compositor closed the connection')

    def _on_display(self, opcode, r):
        if opcode == 0:
            obj, code = r.u(), r.u()
            raise ConnectionError(f'protocol error {code} on object {obj}: {r.s()}')
        if opcode == 1:
            oid = r.u()
            self.handlers.pop(oid, None)
            self._free.append(oid)

    def _on_registry(self, opcode, r):
        if opcode == 0:
            name, interface, version = r.u(), r.s(), r.u()
            self.globals.setdefault(interface, (name, version))
