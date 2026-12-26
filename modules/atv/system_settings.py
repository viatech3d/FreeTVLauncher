"""
System pages of the Android TV settings panel that talk to the OS:
Bluetooth (bluetoothctl), audio output (PipeWire / wpctl), display (KScreen)
and updates (Flatpak, APT through a root systemd unit, FreeTVLauncher releases).

Page builders run on the UI thread, so anything slow (scanning, pairing,
checking for updates, installing) runs in a worker thread and reports back
through `_ui()`, which queues the callback onto the Qt main thread.
"""
import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path

from PyQt6.QtCore import QLocale, QObject, QTimer, pyqtSignal, pyqtSlot

from modules import update_progress, updater
from modules.i18n import LANGUAGE, tr
from modules.atv.panel import Page, Item

SYSTEM_UPDATE_UNIT = 'freetvlauncher-system-update.service'


def _env(cmd):
    # kscreen-doctor is a Qt program: a forced QT_QPA_PLATFORM (offscreen, xcb…)
    # inherited from the launcher would stop it from reaching KWin.
    if cmd and cmd[0] == 'kscreen-doctor':
        return {k: v for k, v in os.environ.items() if k != 'QT_QPA_PLATFORM'}
    return None


def _run(cmd, timeout=6):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=_env(cmd)).stdout
    except Exception:
        return ''


def _rc(cmd, timeout=30):
    """(returncode, combined output)"""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=_env(cmd))
        return r.returncode, (r.stdout or '') + (r.stderr or '')
    except subprocess.TimeoutExpired:
        return 124, 'timeout'
    except Exception as e:
        return 1, str(e)


# ====================================================================== threading
class _Dispatcher(QObject):
    call = pyqtSignal(object)

    def __init__(self):
        super().__init__()
        self.call.connect(self._run)

    @pyqtSlot(object)
    def _run(self, fn):
        try:
            fn()
        except Exception as e:
            print(f"[system_settings] UI callback error: {e}")


_dispatcher = None


def _ensure_dispatcher():
    """Must first be called on the UI thread (every page builder does)."""
    global _dispatcher
    if _dispatcher is None:
        _dispatcher = _Dispatcher()
    return _dispatcher


def _ui(fn):
    _dispatcher.call.emit(fn)


def _bg(work, done=None):
    _ensure_dispatcher()

    def run():
        try:
            res = work()
        except Exception as e:
            print(f"[system_settings] worker error: {e}")
            res = None
        if done:
            _ui(lambda: done(res))
    threading.Thread(target=run, daemon=True).start()


def _refresh_if_top(L, page):
    st = L.panel.stack
    if L.panel.is_open and st and st[-1] is page:
        L.panel.refresh()


class Reading:
    """The answer of a program that may be slow: `get` gives the last one, reads it
    again in the background and repaints the panel when it is another."""

    def __init__(self, read):
        self.read, self.value, self.known, self.busy = read, None, False, False

    def set(self, value):
        self.value, self.known = value, True

    def get(self, L):
        def done(value):
            self.busy = False
            changed = not self.known or value != self.value
            self.set(value)
            if changed and L.panel.is_open:
                Item.invalidate_all()
                L.panel.update()
        if not self.busy:
            self.busy = True
            _bg(self.read, done)
        return self.value

    def text(self, L):
        value = self.get(L)
        return value if self.known else tr('Loading…')


class PageReading(Reading):
    """What the rows of `page` are made of: it is built again when the answer is another."""
    page, again = None, False

    def get(self, L):
        def done(value):
            changed = not self.known or value != self.value
            self.set(value)
            again = self.again
            if changed:
                _refresh_if_top(L, self.page)
            self.busy = self.again = False
            if again:
                self.get(L)
        if self.busy:
            self.again = True       # something may have changed since it was asked
        else:
            self.busy = True
            _bg(self.read, done)
        return self.value


def _loading():
    return Item('info', tr('Loading…'), None, icon='refresh')


# ====================================================================== bluetooth
RETRY_SECONDS = 20
_MAC = re.compile(r'^([0-9A-F]{2}:){5}[0-9A-F]{2}$')
_BT_ICONS = {'audio-headset': 'headset', 'audio-headphones': 'headset', 'audio-card': 'speaker',
             'input-gaming': 'gamepad', 'input-keyboard': 'keyboard', 'input-mouse': 'mouse',
             'phone': 'devices', 'computer': 'desktop', 'video-display': 'tv'}
_BT_KIND = {'headset': tr('Headphones'), 'speaker': tr('Speaker'), 'gamepad': tr('Gamepad'),
            'keyboard': tr('Keyboard'), 'mouse': tr('Mouse'), 'devices': tr('Phone'), 'desktop': tr('Computer'),
            'tv': tr('Display')}


def _bt_list(which=None):
    out = {}
    for line in _run(['bluetoothctl', 'devices'] + ([which] if which else [])).splitlines():
        parts = line.strip().split(' ', 2)
        if len(parts) >= 2 and parts[0] == 'Device' and _MAC.match(parts[1]):
            out[parts[1]] = parts[2] if len(parts) > 2 else parts[1]
    return out


def _bt_info(mac):
    info = {}
    for line in _run(['bluetoothctl', 'info', mac]).splitlines():
        k, _, v = line.strip().partition(': ')
        if k and v:
            info[k] = v
    return info


def waking_remote():
    """A paired Bluetooth remote not connected yet, by its address, else None."""
    connected = _bt_list('Connected')
    for mac in _bt_list('Paired'):
        if mac not in connected and _bt_info(mac).get('Appearance', '').startswith('0x0180'):
            return mac
    return None


def bt_state():
    """Snapshot of the adapter and devices (slow-ish: run it in a worker)."""
    show = _run(['bluetoothctl', 'show'])
    if 'Controller' not in show:
        return {'adapter': False, 'powered': False, 'devices': []}
    powered = bool(re.search(r'Powered:\s*yes', show))
    all_ = _bt_list()
    paired = _bt_list('Paired')
    connected = _bt_list('Connected')
    devs = []
    for mac, name in all_.items():
        is_paired = mac in paired
        d = {'mac': mac, 'name': name, 'paired': is_paired, 'connected': mac in connected,
             'icon': 'bluetooth', 'battery': None}
        if is_paired or mac in connected:
            info = _bt_info(mac)
            d['icon'] = _BT_ICONS.get(info.get('Icon', ''), 'bluetooth')
            m = re.search(r'\((\d+)\)', info.get('Battery Percentage', ''))
            d['battery'] = int(m.group(1)) if m else None
        elif name.replace('-', ':').upper() == mac:
            continue      # nameless advertisement (beacons, phones in the street…)
        devs.append(d)
    devs.sort(key=lambda d: (not d['connected'], not d['paired'], d['name'].lower()))
    return {'adapter': True, 'powered': powered, 'devices': devs}


class Bluetooth:
    state = {'adapter': True, 'powered': False, 'devices': []}
    loaded = False
    scanning = False
    busy = {}          # mac -> 'Emparejando…' / 'Conectando…' / …
    _scan_proc = None
    _seen = []         # macs in the order they showed up: rows do not move while choosing
    _wanted = None     # the last device asked for: the others stop trying

    @classmethod
    def keep_order(cls, devices):
        """The known ones as they were, the new ones at the end."""
        cls._seen += [d['mac'] for d in devices if d['mac'] not in cls._seen]
        return sorted(devices, key=lambda d: (not d['connected'], not d['paired'], cls._seen.index(d['mac'])))

    @classmethod
    def summary(cls):
        if not cls.loaded:
            return tr('Devices and accessories')
        if not cls.state['adapter']:
            return tr('Unavailable')
        if not cls.state['powered']:
            return tr('Off')
        con = [d['name'] for d in cls.state['devices'] if d['connected']]
        return ', '.join(con) if con else tr('On · not connected')

    @classmethod
    def reload(cls, then=None):
        def done(st):
            if st is not None:
                cls.state = {**st, 'devices': cls.keep_order(st['devices'])}
                cls.loaded = True
            if then:
                then()
        _bg(bt_state, done)

    @classmethod
    def start_scan(cls, L, page, seconds=25):
        if cls.scanning:
            return
        cls.scanning = True
        try:
            cls._scan_proc = subprocess.Popen(['bluetoothctl', '--timeout', str(seconds), 'scan', 'on'],
                                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            cls.scanning = False
            L.toast(tr('Could not scan for devices'), 'bluetooth_disabled')
            return
        t0 = time.monotonic()

        def tick():
            finished = cls._scan_proc is None or cls._scan_proc.poll() is not None
            if finished or time.monotonic() - t0 > seconds + 5:
                cls.scanning = False
            cls.reload(lambda: _refresh_if_top(L, page))
            if cls.scanning:
                QTimer.singleShot(2500, tick)
        QTimer.singleShot(1500, tick)
        _refresh_if_top(L, page)

    @classmethod
    def stop_scan(cls):
        p = cls._scan_proc
        if p and p.poll() is None:
            p.terminate()
        cls._scan_proc = None
        cls.scanning = False

    @classmethod
    def act(cls, L, page, mac, name, label, steps, ok_msg, fail_msg, icon='bluetooth_connected',
            discover=False):
        """Run bluetoothctl commands in order; stops at the first that fails.
        With discover, the adapter keeps scanning and failed steps are tried again."""
        cls.busy[mac] = label
        cls._wanted = mac
        _refresh_if_top(L, page)

        def run_step(cmd, timeout, ok_text):
            """bluetoothctl --timeout sits out the whole timeout even after the
            command is done, so stop it as soon as the success text shows."""
            try:
                flags = ['--timeout', str(timeout)] if ok_text else []
                p = subprocess.Popen(['bluetoothctl'] + flags + cmd,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            except Exception:
                return False
            ok = False
            try:
                for line in p.stdout if ok_text else ():
                    if ok_text in line:
                        ok = True
                        break
                    if 'Failed to' in line or 'not available' in line:
                        print(f'[bluetooth] {cmd[0]}: {line.strip()}')
                        break
                if not ok_text:
                    ok = p.wait(timeout=timeout + 5) == 0
            except Exception:
                ok = False
            finally:
                if p.poll() is None:
                    p.terminate()
                    try:
                        p.wait(3)
                    except Exception:
                        p.kill()
            return ok

        def steps_ok():
            # some adapters drop several connections in a row before one holds
            end = time.monotonic() + (RETRY_SECONDS if discover else 0)
            for step in steps:
                while not run_step(*step):
                    if time.monotonic() >= end or cls._wanted != mac:
                        return False
                    time.sleep(1)
            return True

        def work():
            scan = None
            if discover:
                cls.stop_scan()
                try:
                    scan = subprocess.Popen(['bluetoothctl', '--timeout', '90', 'scan', 'on'],
                                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    time.sleep(1.5)
                except Exception:
                    scan = None
            try:
                return steps_ok()
            finally:
                if scan and scan.poll() is None:
                    scan.terminate()

        def done(ok):
            cls.busy.pop(mac, None)
            L.toast((ok_msg if ok else fail_msg).format(name=name), icon if ok else 'bluetooth_disabled', 4000)
            cls.reload(lambda: _refresh_if_top(L, page))
        _bg(work, done)


def bluetooth_page(L):
    _ensure_dispatcher()
    B = Bluetooth
    page = None

    def toggle_power():
        on = not B.state['powered']
        if not on:
            B.stop_scan()
        subprocess.Popen(['bluetoothctl', 'power', 'on' if on else 'off'],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        B.state['powered'] = on
        QTimer.singleShot(1500, lambda: B.reload(lambda: _refresh_if_top(L, page)))
        L.panel.refresh()

    def pair(d):
        L.toast(tr('Pairing with {0}…').format(d['name']), 'bluetooth_searching', 6000)
        B.act(L, page, d['mac'], d['name'], tr('Pairing…'), [
            (['pair', d['mac']], 30, 'Pairing successful'),
            (['trust', d['mac']], 5, None),
            (['connect', d['mac']], 20, 'Connection successful'),
        ], tr('{name} paired and connected'), tr('Could not pair with {name}'), discover=True)

    def sub(d):
        if d['mac'] in B.busy:
            return B.busy[d['mac']]
        kind = _BT_KIND.get(d['icon'])
        bits = [tr('Connected') if d['connected'] else (tr('Paired') if d['paired'] else tr('Available'))]
        if kind:
            bits.append(kind)
        if d['battery'] is not None:
            bits.append(tr('Battery {0}%').format(d['battery']))
        return ' · '.join(bits)

    def build():
        st = B.state
        if B.loaded and not st['adapter']:
            return [Item('info', tr('No Bluetooth adapter'), tr('Plug in a USB Bluetooth adapter'),
                         icon='bluetooth_disabled')]
        items = [Item('toggle', 'Bluetooth', None, icon='bluetooth',
                      value=lambda: B.state['powered'], on=toggle_power)]
        if not st['powered']:
            return items
        paired = [d for d in st['devices'] if d['paired']]
        others = [d for d in st['devices'] if not d['paired']]
        items.append(Item('header', tr('Paired devices')))
        if not B.loaded:
            items.append(Item('info', tr('Loading…'), None, icon='bluetooth_searching'))
        for d in paired:
            items.append(Item('page', d['name'], (lambda d=d: sub(d)),
                              icon='bluetooth_connected' if d['connected'] else d['icon'], key=d['mac'],
                              page=(lambda d=d: bt_device_page(L, d, page))))
        if B.loaded and not paired:
            items.append(Item('info', tr('None yet'), tr('Scan to pair a device'), icon='devices'))
        items.append(Item('header', tr('Pair a new device')))
        items.append(Item('action', tr('Scanning…') if B.scanning else tr('Scan for devices'),
                          tr('Put the device in pairing mode'), icon='bluetooth_searching',
                          key='scan', on=lambda: B.start_scan(L, page)))
        for d in others:
            items.append(Item('action', d['name'], (lambda d=d: sub(d)), icon=d['icon'], key=d['mac'],
                              on=(lambda d=d: None if d['mac'] in B.busy else pair(d))))
        return items

    page = Page('Bluetooth', build=build, on_leave=B.stop_scan,
                desc=tr('Headphones, speakers, gamepads and keyboards.'))
    page.home_key = 'scan'
    B.reload(lambda: _refresh_if_top(L, page))
    return page


def bt_device_page(L, d, parent):
    B = Bluetooth
    mac, name = d['mac'], d['name']

    def cur():
        return next((x for x in B.state['devices'] if x['mac'] == mac), d)

    def connect():
        if mac in B.busy:       # two at once: BlueZ rejects one and it would look like a failure
            L.panel.pop()
            return
        B.act(L, parent, mac, name, tr('Connecting…'), [(['connect', mac], 20, 'Connection successful')],
              tr('Connected to {name}'), tr('Could not connect to {name}'))
        L.panel.pop()

    def disconnect():
        B.act(L, parent, mac, name, tr('Disconnecting…'), [(['disconnect', mac], 10, None)],
              tr('{name} disconnected'), tr('Could not disconnect {name}'), icon='link_off')
        L.panel.pop()

    def forget():
        B.act(L, parent, mac, name, tr('Forgetting…'), [(['remove', mac], 10, None)],
              tr('{name} forgotten'), tr('Could not forget {name}'), icon='delete')
        L.panel.pop()

    def build():
        x = cur()
        items = []
        if x['connected']:
            items.append(Item('action', tr('Disconnect'), None, icon='link_off', on=disconnect))
        else:
            items.append(Item('action', tr('Connect'), None, icon='bluetooth_connected', on=connect))
        items.append(Item('action', tr('Forget device'), tr('You will have to pair it again'), icon='delete',
                          danger=True, on=lambda: L.panel.confirm(tr('Forget {0}?').format(name), None, tr('Forget'), forget,
                                                                  danger=True, icon='delete')))
        items.append(Item('header', ''))
        items.append(Item('info', tr('Address'), mac, icon='bluetooth'))
        if x['battery'] is not None:
            items.append(Item('info', tr('Battery'), f"{x['battery']} %", icon='info'))
        return items
    return Page(name, build=build)


# ====================================================================== audio output
def _pw_dump():
    try:
        return json.loads(_run(['pw-dump'], timeout=4) or '[]')
    except ValueError:
        return []


def _meta_name(v):
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            return v
    return v.get('name') if isinstance(v, dict) else None


def audio_state():
    sinks, devices, default = [], {}, None
    for o in _pw_dump():
        t = o.get('type', '')
        info = o.get('info') or {}
        props = info.get('props') or o.get('props') or {}   # Metadata objects keep props at the top level
        if t.endswith('Metadata') and props.get('metadata.name') == 'default':
            for m in o.get('metadata') or []:
                if m.get('key') == 'default.audio.sink':
                    default = _meta_name(m.get('value'))
        elif t.endswith('Device') and props.get('media.class') == 'Audio/Device':
            params = info.get('params') or {}
            cur = (params.get('Profile') or [{}])[0].get('index')
            devices[o['id']] = {'id': o['id'], 'desc': props.get('device.description', ''),
                                'profiles': params.get('EnumProfile') or [], 'profile': cur}
        elif t.endswith('Node') and props.get('media.class') == 'Audio/Sink':
            sinks.append({'id': o['id'], 'name': props.get('node.name', ''),
                          'desc': props.get('node.description') or props.get('node.nick') or '',
                          'nick': props.get('node.nick', ''), 'device': props.get('device.id'),
                          'api': props.get('device.api', '')})
    return {'sinks': sinks, 'devices': devices, 'default': default}


def _sink_label(s):
    name, desc = s['name'], s['desc']
    if s['api'] == 'bluez5':
        return desc, 'Bluetooth', 'headset'
    if 'hdmi' in name:
        tv = s['nick'] if s['nick'] and 'HDMI' not in s['nick'] else ''
        return (tr('TV · {0}').format(tv) if tv else tr('TV (HDMI)')), desc, 'tv'
    if 'usb' in name.lower():
        return desc, 'USB', 'speaker'
    return desc, None, 'speaker'


def _hdmi_formats(dev):
    """[(index, label)] for the HDMI device's output formats that the TV accepts."""
    out = []
    for p in dev['profiles']:
        n = p.get('name', '')
        if not n.startswith('output:hdmi') or p.get('available') == 'no' or '+input' in n:
            continue
        if 'surround71' in n:
            label = tr('Surround 7.1')
        elif 'surround' in n:
            label = tr('Surround 5.1')
        else:
            label = tr('Stereo')
        if 'extra' in n:
            label += f" ({tr('another HDMI output')})"
        out.append((p.get('index'), label))
    return out


def output_summary():
    try:
        st = audio_state()
        s = next((s for s in st['sinks'] if s['name'] == st['default']), None)
        return _sink_label(s)[0] if s else tr('No output')
    except Exception:
        return ''


def audio_output_page(L):
    _ensure_dispatcher()
    reading = PageReading(audio_state)

    def change(work, done):
        """The answer of `work`, with what there is after it."""
        def finish(res):
            ok, st = res or (False, None)
            if st:
                reading.set(st)
            done(ok)
            _refresh_if_top(L, page)
        _bg(lambda: (work(), audio_state()), finish)

    def set_default(s):
        def done(ok):
            if ok:
                L.toast(tr('Sound through {0}').format(_sink_label(s)[0]), _sink_label(s)[2])
            else:
                L.toast(tr('Could not change the audio output'), 'volume_off', 4000)
        change(lambda: _rc(['wpctl', 'set-default', str(s['id'])], timeout=3)[0] == 0, done)

    def set_format(dev, idx, label):
        was_default = any(s['device'] == dev['id'] and s['name'] == reading.value['default']
                          for s in reading.value['sinks'])

        def follow():
            # the sink is recreated with a new name: keep it as the default output
            new = next((s for s in audio_state()['sinks'] if s['device'] == dev['id']), None)
            if was_default and new:
                _rc(['wpctl', 'set-default', str(new['id'])], timeout=3)

        def done(ok):
            if not ok:
                L.toast(tr('Could not change the audio output'), 'volume_off', 4000)
                return
            QTimer.singleShot(900, lambda: change(follow, lambda _: None))
            L.toast(tr('Audio format: {0}').format(label), 'surround')
        change(lambda: _rc(['wpctl', 'set-profile', str(dev['id']), str(idx)], timeout=3)[0] == 0, done)

    def build():
        st = reading.get(L) or {'sinks': [], 'devices': {}, 'default': None}
        if not reading.known:
            return [_loading()]
        items = [Item('header', tr('Play sound through'))]
        for s in st['sinks']:
            title, sub, icon = _sink_label(s)
            items.append(Item('radio', title, sub, icon=icon,
                              value=(lambda s=s: s['name'] == st['default']),
                              on=(lambda s=s: set_default(s))))
        if not st['sinks']:
            items.append(Item('info', tr('No audio outputs'), None, icon='volume_off'))
        for dev in st['devices'].values():
            fmts = _hdmi_formats(dev)
            if len(fmts) < 2:
                continue
            items.append(Item('header', tr('HDMI audio format')))
            for idx, label in fmts:
                desc = {tr('Stereo'): tr('2 channels'),
                        tr('Surround 5.1'): tr('5.1 soundbar or receiver'),
                        tr('Surround 7.1'): tr('7.1 receiver')}.get(label)
                items.append(Item('radio', label, desc, icon='surround',
                                  value=(lambda dev=dev, idx=idx: dev['profile'] == idx),
                                  on=(lambda dev=dev, idx=idx, label=label: set_format(dev, idx, label))))
        return items

    page = reading.page = Page(tr('Audio output'), build=build,
                               desc=tr('Some apps have their own output setting.'))
    return page


# ====================================================================== display
def display_state():
    try:
        d = json.loads(_run(['kscreen-doctor', '-j'], timeout=6) or '{}')
    except ValueError:
        return None
    outs = [o for o in d.get('outputs', []) if o.get('connected') and o.get('enabled')]
    if not outs:
        return None
    o = sorted(outs, key=lambda o: o.get('priority', 99))[0]
    text = re.sub(r'\x1b\[[0-9;]*m', '', _run(['kscreen-doctor', '-o'], timeout=6))
    block = text.split(f"Output: {o['id']} ", 1)[-1].split('\nOutput: ', 1)[0]
    m = re.search(r'Overscan:\s*(\d+)', block)
    modes = {}
    for md in o.get('modes', []):
        sz = md.get('size') or {}
        key = (sz.get('width', 0), sz.get('height', 0), round(float(md.get('refreshRate', 0)), 2))
        if md['id'] == o.get('currentModeId') or key not in modes:
            modes[key] = md['id']
    cur = next((k for k, v in modes.items() if v == o.get('currentModeId')), None)
    return {'name': o['name'], 'modes': modes, 'current': cur, 'mode_id': o.get('currentModeId'),
            'hdr': bool(o.get('hdr')), 'hdr_capable': not re.search(r'HDR:\s*incapable', block),
            'rgb': o.get('rgbRange', 0), 'overscan': int(m.group(1)) if m else 0,
            'scale': o.get('scale', 1), 'max_bpc': o.get('maxBpc')}


def _hz(r):
    s = f'{r:.3f}'.rstrip('0').rstrip('.')
    return {'23.98': '23.976'}.get(s, s).replace('.', QLocale(LANGUAGE).decimalPoint()) + ' Hz'


def _res_label(w, h):
    name = {3840: '4K UHD', 2560: 'QHD', 1920: 'Full HD', 1280: 'HD', 720: 'SD'}.get(w)
    return f'{w} × {h}' + (f'  ·  {name}' if name and h in (2160, 1440, 1080, 720, 576, 480) else '')


def display_summary():
    st = display_state()
    if not st or not st['current']:
        return tr('Resolution and HDR')
    w, h, r = st['current']
    return f"{_res_label(w, h).split('  ·  ')[-1] if w in (3840, 1920) else f'{w}×{h}'} · {_hz(r)}" + \
        (' · HDR' if st['hdr'] else '')


RGB_LABELS = {0: ('automatic', tr('Automatic'), tr('Recommended')),
              1: ('full', tr('Full (0‑255)'), tr('Monitors and PC mode')),
              2: ('limited', tr('Limited (16‑235)'), tr('If blacks look grey'))}


def _kscreen(*args):
    return _rc(['kscreen-doctor', *args], timeout=15)[0] == 0


def mode_args(st, key, rescale=False):
    """kscreen-doctor arguments to switch to the mode `key` (width, height, Hz),
    and to undo it.

    4K at 50/60 Hz in more than 8 bits is beyond HDMI 2.0 and many cables: the
    TV stays black. With `rescale` the interface keeps its size (1080p = 100%)."""
    width, height, rate = key
    out = f"output.{st['name']}"
    apply, revert = [f"{out}.mode.{st['modes'][key]}"], [f"{out}.mode.{st['mode_id']}"]
    if st['max_bpc'] is not None:      # older KScreen has no such setting
        wanted = '8' if width >= 3840 and rate >= 49 else 'automatic'
        apply.append(f'{out}.maxbpc.{wanted}')
        revert.append(f"{out}.maxbpc.{st['max_bpc'] or 'automatic'}")
    if rescale:
        apply.append(f'{out}.scale.{round(max(1, height / 1080), 2):g}')
        revert.append(f"{out}.scale.{st['scale']:g}")
    return apply, revert


def try_display_change(L, label, apply_args, revert_args, restart_on_keep=False, seconds=15):
    """Apply a display change and roll it back unless the user confirms in `seconds`
    (in case the TV cannot show the new mode and the screen goes black)."""
    if not _kscreen(*apply_args):
        L.toast(tr('The TV rejected the change'), 'display', 4000)
        return
    state = {'left': seconds, 'done': False}
    timer = QTimer(L)

    def finish(keep):
        if state['done']:
            return
        state['done'] = True
        timer.stop()
        if keep:
            L.toast(tr('{0}: saved').format(label), 'check_circle')
            if restart_on_keep:
                L.toast(tr('Adjusting to the new resolution…'), 'display', 3000)
                QTimer.singleShot(1500, L.restart_launcher)
        else:
            if _kscreen(*revert_args):
                L.toast(tr('Previous settings restored'), 'restore', 4000)
            else:
                L.toast(tr('Could not restore the previous settings'), 'info', 4000)
        QTimer.singleShot(400, L.panel.refresh)

    def keep():
        if time.monotonic() - shown < 0.5:      # OK pressed again while the TV was changing
            return
        finish(True)
        L.panel.pop()

    def tick():
        state['left'] -= 1
        if state['left'] <= 0:
            finish(False)
            if L.panel.stack and L.panel.stack[-1] is page:
                L.panel.pop()
        else:
            _refresh_if_top(L, page)

    page = Page(tr('Keep this setting?'), items=[
        Item('action', tr('Keep'), label, icon='check', on=keep),
        Item('action', tr('Restore'), tr('Revert'), icon='restore', on=lambda: L.panel.pop()),
    ], desc=lambda: tr('Reverting in {0} s.').format(state['left']),
        on_leave=lambda: finish(False))
    page.idx = 0
    shown = time.monotonic()
    timer.timeout.connect(tick)
    timer.start(1000)
    L.panel.push(page)


def _with_display(L, page, change):
    """change(state of the display now), unless the user left `page` meanwhile."""
    def done(st):
        page.asking = False
        if st and L.panel.is_open and L.panel.stack and L.panel.stack[-1] is page:
            change(st)
    if not getattr(page, 'asking', False):      # OK pressed again
        page.asking = True
        _bg(display_state, done)


def display_page(L):
    reading = PageReading(display_state)

    def switch_hdr(st):
        try_display_change(L, tr('HDR off') if st['hdr'] else tr('HDR on'),
                           [f"output.{st['name']}.hdr.{'disable' if st['hdr'] else 'enable'}"],
                           [f"output.{st['name']}.hdr.{'enable' if st['hdr'] else 'disable'}"])

    def build():
        st = reading.get(L)
        if not reading.known:
            return [_loading()]
        if not st:
            return [Item('info', tr('No display detected'), tr('kscreen-doctor did not respond'), icon='display')]
        w, h, r = st['current'] or (0, 0, 0)
        items = [
            Item('page', tr('Resolution'), _res_label(w, h), icon='aspect_ratio', page=lambda: resolution_page(L)),
            Item('page', tr('Refresh rate'), _hz(r), icon='high_quality', page=lambda: refresh_page(L)),
        ]
        if st['hdr_capable']:
            items.append(Item('toggle', 'HDR', tr('Needs TV support'), icon='hdr',
                              value=lambda: st['hdr'],
                              on=lambda: _with_display(L, page, switch_hdr)))
        items += [
            Item('page', tr('RGB color range'), RGB_LABELS.get(st['rgb'], RGB_LABELS[0])[1], icon='contrast',
                 page=lambda: rgb_page(L)),
            Item('page', tr('Overscan'), f"{st['overscan']} %" if st['overscan'] else tr('None'),
                 icon='fit_screen', page=lambda: overscan_page(L)),
            Item('header', ''),
            Item('info', tr('Output'), f"{st['name']}", icon='hdmi'),
        ]
        return items
    page = reading.page = Page(tr('Display'), build=build,
                               desc=tr('If the screen goes black, wait 15 s.'))
    return page


def _best_rate(st, w, h, prefer):
    rates = sorted({k[2] for k in st['modes'] if k[:2] == (w, h)}, reverse=True)
    if not rates:
        return None
    return min(rates, key=lambda x: (abs(x - prefer), -x))


def resolution_page(L):
    reading = PageReading(display_state)

    def choose(st, w, h):
        r = _best_rate(st, w, h, st['current'][2] if st['current'] else 60)
        mid = st['modes'].get((w, h, r))
        if not mid or mid == st['mode_id']:
            return
        try_display_change(L, f'{_res_label(w, h)} · {_hz(r)}', *mode_args(st, (w, h, r), rescale=True),
                           restart_on_keep=True)

    def build():
        st = reading.get(L)
        if not reading.known:
            return [_loading()]
        if not st:
            return []
        cur = st['current'][:2] if st['current'] else None
        # TV-style list: 16:9 modes only (plus whatever is in use right now)
        sizes = sorted({k[:2] for k in st['modes'] if abs(k[0] * 9 - k[1] * 16) <= 16 or k[:2] == cur},
                       key=lambda s: (s[0] * s[1], s[0]), reverse=True)
        return [Item('radio', _res_label(w, h), None, value=(lambda w=w, h=h: (w, h) == cur),
                     on=(lambda w=w, h=h: _with_display(L, page, lambda st: choose(st, w, h)))) for (w, h) in sizes]
    page = reading.page = Page(tr('Resolution'), build=build,
                               desc=tr('The interface restarts after changing.'))
    return page


def refresh_page(L):
    reading = PageReading(display_state)

    def choose(st, r):
        if not st['current']:
            return
        w, h, _ = st['current']
        mid = st['modes'].get((w, h, r))
        if not mid or mid == st['mode_id']:
            return
        try_display_change(L, _hz(r), *mode_args(st, (w, h, r)))

    def build():
        st = reading.get(L)
        if not reading.known:
            return [_loading()]
        if not st or not st['current']:
            return []
        w, h, cr = st['current']
        rates = sorted({k[2] for k in st['modes'] if k[:2] == (w, h)}, reverse=True)
        hints = {60.0: tr('Menus and games'), 50.0: tr('European TV (PAL)'), 23.98: tr('Cinema (films)'),
                 24.0: tr('Cinema')}
        return [Item('radio', _hz(r), hints.get(r), value=(lambda r=r: r == cr),
                     on=(lambda r=r: _with_display(L, page, lambda st: choose(st, r))))
                for r in rates]
    page = reading.page = Page(tr('Refresh rate'), build=build)
    return page


def rgb_page(L):
    reading = PageReading(display_state)

    def choose(st, code):
        if st['rgb'] == code:
            return
        try_display_change(L, tr('RGB range {0}').format(RGB_LABELS[code][1]),
                           [f"output.{st['name']}.rgbrange.{RGB_LABELS[code][0]}"],
                           [f"output.{st['name']}.rgbrange.{RGB_LABELS.get(st['rgb'], RGB_LABELS[0])[0]}"])

    def build():
        st = reading.get(L) or {'rgb': 0}
        if not reading.known:
            return [_loading()]
        return [Item('radio', lbl, desc, value=(lambda c=c: st['rgb'] == c),
                     on=(lambda c=c: _with_display(L, page, lambda st: choose(st, c))))
                for c, (_, lbl, desc) in RGB_LABELS.items()]
    page = reading.page = Page(tr('RGB color range'), build=build)
    return page


def overscan_page(L):
    reading = PageReading(display_state)

    def choose(st, v):
        _kscreen(f"output.{st['name']}.overscan.{v}")
        L.panel.refresh()

    def build():
        st = reading.get(L) or {'overscan': 0}
        if not reading.known:
            return [_loading()]
        return [Item('radio', tr('None') if v == 0 else f'{v} %',
                     tr('Recommended') if v == 0 else None,
                     value=(lambda v=v: st['overscan'] == v),
                     on=(lambda v=v: _with_display(L, page, lambda st: choose(st, v))))
                for v in (0, 1, 2, 3, 4, 5, 6, 8, 10)]
    page = reading.page = Page(tr('Overscan'), build=build,
                               desc=tr('Raise it if the edges are cut off.'))
    return page


# ====================================================================== updates
def _check_launcher():
    try:
        release = updater.latest()
    except Exception as e:
        print(f"[update] check failed: {e}")
        return {'status': 'error'}
    return {'status': 'ok', 'release': release, 'blocked': bool(release) and updater.local_changes()}


_FLATPAK_RUNTIMES = ('org.freedesktop.', 'org.gnome.', 'org.kde.', 'org.gtk.')


def _listed(cmd, timeout):
    """The lines a program writes: none when it is not installed, None when it failed."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        return []
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return r.stdout.splitlines() if r.returncode == 0 or r.stdout.strip() else None


def _check_flatpak():
    lines = _listed(['flatpak', 'remote-ls', '--updates', '--columns=application'], 60)
    return lines and sorted({ln.strip() for ln in lines if ln.strip() and 'Application' not in ln})


def _check_apt():
    lines = _listed(['apt', 'list', '--upgradable'], 30)
    return lines and [ln.split('/')[0] for ln in lines if '/' in ln and '[' in ln]


def _unit_state():
    out = _run(['systemctl', 'show', SYSTEM_UPDATE_UNIT, '-p', 'LoadState,ActiveState,Result'])
    return dict(ln.split('=', 1) for ln in out.splitlines() if '=' in ln)


def auto_security_updates():
    try:
        txt = Path('/etc/apt/apt.conf.d/20auto-upgrades').read_text()
        return bool(re.search(r'Unattended-Upgrade\s+"1"', txt))
    except OSError:
        return False


class Updates:
    info = {'flatpak': None, 'apt': None, 'launcher': None, 'checked': 0}
    checking = False
    _waiting = []       # called when the check under way ends
    running = None      # 'flatpak' | 'apt'
    eta = update_progress.Estimator()

    flatpak = update_progress.Job()

    @classmethod
    def system_progress(cls):
        """(title, subtitle) while the system is being updated."""
        warning = tr('Do not turn off the computer')
        now = update_progress.read()
        if not now:
            return tr('Updating the system…'), warning
        phase, percent = now
        text = tr('Downloading… {0}%') if phase == 'download' else tr('Installing… {0}%')
        left = cls.eta.minutes(phase, percent)
        if left:
            warning = tr('About {0} min left').format(left) + ' · ' + warning
        return text.format(percent), warning
    on_checked = None       # called after every check

    @classmethod
    def total(cls):
        i = cls.info
        n = len(i['flatpak'] or []) + len(i['apt'] or [])
        lo = i['launcher'] or {}
        return n + (1 if lo.get('release') else 0)

    @classmethod
    def summary(cls):
        if cls.running:
            return tr('Updating…')
        if cls.checking:
            return tr('Checking for updates…')
        if not cls.info['checked']:
            return tr('Apps, system and FreeTVLauncher')
        n = cls.total()
        if n:
            return tr('Updates available: {0}').format(n)
        failed = None in (cls.info['flatpak'], cls.info['apt']) or (cls.info['launcher'] or {}).get('status') == 'error'
        return tr('Could not check for updates') if failed else tr('Everything is up to date')

    @classmethod
    def check(cls, then=None):
        if then:
            cls._waiting.append(then)
        if cls.checking:
            return
        cls.checking = True

        def work():
            return {'flatpak': _check_flatpak(), 'apt': _check_apt(), 'launcher': _check_launcher(),
                    'checked': time.time()}

        def done(res):
            cls.checking = False
            if res:
                cls.info = res
                if cls.on_checked:
                    cls.on_checked()
            waiting, cls._waiting = cls._waiting, []
            for fn in waiting:
                fn()
        _bg(work, done)

    @classmethod
    def run_flatpak(cls, L, page):
        cls.running = 'flatpak'
        cls.flatpak.reset()
        L.toast(tr('Updating apps…'), 'download', 5000)

        def read(output):
            percent = update_progress.parse_flatpak(output)
            if percent is not None:
                cls.flatpak.set(percent)

        def work():
            # English, and on a terminal: only there it tells how far it is
            env = dict(update_progress.flatpak_env(), TERM='xterm', COLUMNS='120')
            return update_progress.run(['flatpak', 'update', '-y'], read, timeout=3600,
                                       env=env, terminal=True)

        def done(res):
            cls.running = None
            ok = bool(res) and res[0] == 0
            if ok:
                L.forget_notice('update-apps')
                L.toast(tr('Apps updated'), 'check_circle', 5000)
            else:
                L.notify('update-apps', tr('Could not update the apps'), icon='info', action='updates')
            cls.check(lambda: _refresh_if_top(L, page))
        _bg(work, done)
        _follow(L, page, lambda: cls.running == 'flatpak')

    @classmethod
    def run_system(cls, L, page):
        cls.running = 'apt'
        L.toast(tr('Updating the system…'), 'download', 6000)
        rc, out = _rc(['systemctl', 'start', '--no-block', SYSTEM_UPDATE_UNIT], timeout=20)
        if rc != 0:
            cls.running = None
            L.notify('system', tr('No permission (run scripts/install.sh --system)'), icon='lock',
                     action='install_system')
            _refresh_if_top(L, page)
            return

        cls.eta = update_progress.Estimator()

        def poll():
            _bg(_unit_state, polled)

        def polled(st):
            # no answer is not an end: systemctl can be slow while packages are installed
            if not st or st.get('ActiveState') in ('activating', 'active', 'reloading'):
                _refresh_if_top(L, page)
                QTimer.singleShot(3000, poll)
                return
            cls.running = None
            ok = st.get('Result') == 'success'
            reboot = Path('/var/run/reboot-required').exists()
            if not ok:
                L.notify('update-system', tr('System update failed'), f'journalctl -u {SYSTEM_UPDATE_UNIT}',
                         'info', 'updates')
            elif reboot:
                L.forget_notice('update-system')
                L.notify('reboot', tr('Restart to finish updating'), tr('System updated'), 'restart',
                         'restart_computer')
            else:
                L.forget_notice('update-system')
                L.toast(tr('System updated'), 'check_circle', 6000)
            cls.check(lambda: _refresh_if_top(L, page))
        QTimer.singleShot(3000, poll)
        _refresh_if_top(L, page)

    @classmethod
    def sync_notice(cls, L):
        """The notification about updates says what the last check found."""
        launcher = cls.info['launcher'] or {}
        release = launcher.get('release')
        if release and SelfUpdate.enabled(L) and not launcher['blocked']:
            release = None      # installs itself, nothing to tell
        apps, system = cls.info['flatpak'] or [], cls.info['apt'] or []
        n = len(apps) + len(system) + (1 if release else 0)
        if not n:
            L.forget_notice('updates')
            return
        title, notes = tr('Updates available: {0}').format(n), ''
        if release and release.get('notes'):
            notes = release['notes']
            if n == 1:
                title = tr('Version {0} available').format(release['version'])
        tag = repr((sorted(apps), len(system), (release or {}).get('version')))
        L.notify('updates', title, notes, 'update', 'updates', tag=tag, ms=10000 if notes else 6000)

    @classmethod
    def start_auto(cls, L, first_delay_ms=120_000, every_h=12):
        """Periodic background check."""
        _ensure_dispatcher()
        cls.on_checked = lambda: cls.sync_notice(L)

        def tick():
            if L.config_data.get('update_check', True) and not cls.running:
                cls.check()
            QTimer.singleShot(every_h * 3600 * 1000, tick)
        QTimer.singleShot(first_delay_ms, tick)


class SelfUpdate:
    """FreeTVLauncher releases: a light check every few hours (one HTTP request) and
    an unattended install and restart once nobody is using the TV."""
    FIRST_S, EVERY_S, WAIT_S = 90, 6 * 3600, 60
    pending = None          # release waiting for an idle moment
    installing = False
    job = update_progress.Job()
    restart_due = False

    @staticmethod
    def enabled(L):
        return L.config_data.get('auto_update', True)

    @classmethod
    def start(cls, L):
        _ensure_dispatcher()
        previous = L.config_data.get('installed_version')
        if previous != L.version:
            L.config_data['installed_version'] = L.version
            L.save_config()
            if previous:
                notes = updater.short_notes(updater.info().get('notes'))
                text = tr('Updated to version {0}').format(L.version)
                QTimer.singleShot(4000, lambda: L.notify('updated', text, notes, 'check_circle', tag=L.version,
                                                         ms=10000 if notes else 6000))
        if updater.pending_system_updates():
            L.config_data['system_install_pending'] = True
            L.save_config()
        if L.config_data.get('system_install_pending'):
            QTimer.singleShot(5000, lambda: cls.notify_system(L))
        if not Path('/var/run/reboot-required').exists():
            L.forget_notice('reboot')

        def check():
            if cls.enabled(L) and not cls.installing and not cls.restart_due:
                def done(res):
                    if res:
                        Updates.info['launcher'] = res
                        cls.pending = res.get('release') if not res.get('blocked') else None
                _bg(_check_launcher, done)

        def apply_when_idle():
            if cls.restart_due and L.idle_for_update():
                L.restart_launcher()
            elif cls.pending and cls.enabled(L) and L.idle_for_update():
                cls.install(L, cls.pending)

        for every, fn in ((cls.EVERY_S, check), (cls.WAIT_S, apply_when_idle)):
            timer = QTimer(L)
            timer.timeout.connect(fn)
            timer.start(every * 1000)
        QTimer.singleShot(cls.FIRST_S * 1000, check)

    @staticmethod
    def notify_system(L):
        L.notify('system', tr('System services need installing'), tr('Asks for the password'), 'lock',
                 'install_system', tag=L.version)

    @classmethod
    def install_system(cls, L, page=None):
        if cls.installing or Updates.running:
            return
        cls.installing = True
        cls.job.reset()

        def work():
            try:
                updater.install_system(cls.job.set)
                return True
            except Exception as e:
                print(f"[update] system: {e}")
                return False

        def done(ok):
            cls.installing = False
            if ok:
                L.set_option('system_install_pending', False)
                L.forget_notice('system')
                L.toast(tr('System services installed'), 'check_circle', 5000)
            else:
                L.toast(tr('Could not install the system services'), 'info', 5000)
            _refresh_if_top(L, page)
        _bg(work, done)
        _follow(L, page, lambda: cls.installing)

    @classmethod
    def install(cls, L, release, page=None):
        """With `page` the user asked for it: report and restart right away."""
        if cls.installing or Updates.running:
            return
        cls.installing, cls.pending = True, None
        cls.job.reset()

        def work():
            try:
                return {'system': updater.install(release, cls.job.set)}
            except updater.LocalCommits as e:
                print(f"[update] {release['version']}: {e}")
                return {'local_commits': True}
            except Exception as e:
                print(f"[update] {release['version']}: {e}")
                return None

        def done(res):
            cls.installing = False
            if not res or res.get('local_commits'):
                why = tr('This copy has changes of its own') if res else ''
                # asked for by hand it is always news; unattended, once for each version
                L.notify('update-launcher', tr('Could not update FreeTVLauncher'), why, 'info', 'updates',
                         tag=None if page else release['version'])
                if page:
                    _refresh_if_top(L, page)
                return
            L.forget_notice('update-launcher')
            cls.restart_due = True
            Updates.info['launcher'] = {'status': 'ok', 'release': None, 'blocked': False}
            if res['system']:
                L.config_data['system_install_pending'] = True
                L.save_config()
                cls.notify_system(L)
            if page or L.idle_for_update():
                L.toast(tr('FreeTVLauncher updated, restarting…'), 'restart', 3000)
                QTimer.singleShot(1500, L.restart_launcher)
        _bg(work, done)
        if page:
            L.toast(tr('Updating…'), 'download', 5000)
            _follow(L, page, lambda: cls.installing)


def _job_text(job, title, subtitle):
    """Title with the percent, subtitle with the time left."""
    if job.percent is not None:
        title = f'{title} {job.percent}%'
        left = job.minutes()
        if left:
            subtitle = tr('About {0} min left').format(left)
    return title, subtitle


def _follow(L, page, busy):
    """Repaint the page while `busy()`."""
    _refresh_if_top(L, page)
    if page and busy():
        QTimer.singleShot(1000, lambda: _follow(L, page, busy))


def updates_page(L):
    _ensure_dispatcher()
    U = Updates
    page = None

    def when():
        t = U.info['checked']
        return time.strftime(tr('Last check: %d/%m %H:%M'), time.localtime(t)) if t else tr('Not checked')

    def _checked(found):
        if found is not None:
            return tr('Up to date'), None, 'check_circle'
        return (tr('Could not check for updates') if U.info['checked'] else '—'), None, 'info'

    def build():
        i = U.info
        busy = U.running
        items = [Item('action', tr('Checking…') if U.checking else tr('Check for updates'), when, icon='refresh',
                      on=lambda: U.check(lambda: _refresh_if_top(L, page)))]

        # ---- Flatpak apps
        fl = i['flatpak']
        items.append(Item('header', tr('Apps (Flatpak)')))
        if busy == 'flatpak':
            title, subtitle = _job_text(U.flatpak, tr('Updating apps…'), tr('You can keep watching'))
            items.append(Item('info', title, subtitle, icon='download'))
        elif fl:
            apps = [x for x in fl if not x.startswith(_FLATPAK_RUNTIMES)]
            names = ', '.join(x.split('.')[-1] for x in apps[:4]) + ('…' if len(apps) > 4 else '')
            rest = len(fl) - len(apps)
            if rest:
                names += (', ' if names else '') + tr('Components: {0}').format(rest)
            items.append(Item('action', tr('Update apps ({0})').format(len(fl)), names,
                              icon='download', enabled=not busy, on=lambda: U.run_flatpak(L, page)))
        else:
            items.append(Item('info', *_checked(fl)))

        # ---- System (APT)
        ap = i['apt']
        items.append(Item('header', tr('System')))
        if busy == 'apt':
            title, subtitle = U.system_progress()
            items.append(Item('info', title, subtitle, icon='download'))
        elif ap:
            if _unit_state().get('LoadState') == 'loaded':
                items.append(Item('action', tr('Update packages ({0})').format(len(ap)),
                                  'Ubuntu / Kubuntu', icon='download', enabled=not busy,
                                  on=lambda: L.panel.confirm(tr('Update the system?'),
                                                             tr('It may take a few minutes.'), tr('Update'),
                                                             lambda: U.run_system(L, page), icon='download')))
            else:
                items.append(Item('info', tr('{0} pending packages').format(len(ap)),
                                  tr('Enable with: install.sh --system'),
                                  icon='lock'))
        else:
            items.append(Item('info', *_checked(ap)))
        items.append(Item('info', tr('Automatic security patches'),
                          tr('On (daily)') if auto_security_updates() else tr('Off'), icon='security'))
        if Path('/var/run/reboot-required').exists():
            items.append(Item('action', tr('Restart to finish updating'), None, icon='restart',
                              on=lambda: L.panel.confirm(tr('Restart the computer?'), None, tr('Restart'),
                                                         lambda: L.power_action('restart'), icon='restart')))

        # ---- FreeTVLauncher
        lo = i['launcher'] or {}
        release = lo.get('release')
        version = tr('Version {0}').format(L.version)
        items.append(Item('header', 'FreeTVLauncher'))
        if SelfUpdate.installing:
            title, subtitle = _job_text(SelfUpdate.job, tr('Updating…'), None)
            items.append(Item('info', title, subtitle, icon='download'))
        elif release and lo.get('blocked'):
            items.append(Item('info', tr('Version {0} available').format(release['version']),
                              tr('Local changes: update with git'), icon='info'))
        elif release:
            items.append(Item('action', tr('Update to version {0}').format(release['version']), version,
                              icon='download', enabled=not busy,
                              on=lambda: SelfUpdate.install(L, release, page)))
        else:
            status = {'ok': tr('Up to date'), 'error': tr('Cannot reach the repository')}.get(lo.get('status'))
            items.append(Item('info', version, status, icon='tv'))
        if release and release.get('notes') and not SelfUpdate.installing:
            items.append(Item('note', release['notes']))
        if L.config_data.get('system_install_pending'):
            items.append(Item('action', tr('System services changed'), tr('Install (asks for the password)'),
                              icon='lock', on=lambda: SelfUpdate.install_system(L, page)))

        items += [
            Item('header', ''),
            Item('toggle', tr('Update FreeTVLauncher automatically'), tr('When the TV is not in use'),
                 icon='update', value=lambda: SelfUpdate.enabled(L),
                 on=lambda: L.set_option('auto_update', not SelfUpdate.enabled(L))),
            Item('toggle', tr('Notify about updates'), tr('Checks every 12 hours'),
                 icon='notifications', value=lambda: L.config_data.get('update_check', True),
                 on=lambda: L.set_option('update_check', not L.config_data.get('update_check', True))),
        ]
        return items

    page = Page(tr('Updates'), build=build)
    busy = lambda: bool(U.running or SelfUpdate.installing)
    if busy():
        QTimer.singleShot(1000, lambda: _follow(L, page, busy))
    if U.checking or time.time() - U.info['checked'] > 600:
        U.check(lambda: _refresh_if_top(L, page))
    return page
