"""
Progress of the long actions: percent done and minutes left.

  System update  APT's status lines, kept by the update service in STATUS_FILE
                 (dlstatus:/pmstatus:<what>:<percent>:<text>)
  Flatpak        what `flatpak update` draws on a terminal ("Updating 2/5... 40%")
  Launcher       the steps announced by scripts/install.sh
"""
import os
import pty
import re
import signal
import subprocess
import threading
import time
from pathlib import Path

STATUS_FILE = Path('/run/freetvlauncher-update/status')
_LINE = re.compile(r'^(dlstatus|pmstatus):.*?:(\d+(?:\.\d+)?):')
_PHASES = {'dlstatus': 'download', 'pmstatus': 'install'}
MIN_ADVANCE = 10        # percent seen before guessing the time left


def parse(text):
    """('download' | 'install', percent) of the last progress line, or None."""
    for line in reversed(text.splitlines()):
        m = _LINE.match(line)
        if m:
            return _PHASES[m.group(1)], min(100, int(float(m.group(2))))
    return None


def read(path=STATUS_FILE):
    try:
        with open(path, 'rb') as f:
            f.seek(max(0, f.seek(0, 2) - 4096))
            return parse(f.read().decode('utf-8', 'replace'))
    except OSError:
        return None


class Estimator:
    """Minutes left of the current phase, from how fast it advances."""

    def __init__(self):
        self.start = None       # (phase, percent, time)

    def minutes(self, phase, percent, now=None):
        now = time.monotonic() if now is None else now
        if not self.start or self.start[0] != phase or percent < self.start[1]:
            self.start = (phase, percent, now)
        _, first, since = self.start
        if percent - first < MIN_ADVANCE:
            return None
        return max(1, round((100 - percent) * (now - since) / (percent - first) / 60))


class Job:
    """Percent of a running action, set by the worker thread, read by the UI."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.percent = None
        self.eta = Estimator()

    def set(self, percent):
        percent = min(100, int(percent))
        if self.percent is None:
            self.eta.minutes('job', percent)        # start of the clock
        self.percent = max(percent, self.percent or 0)

    def minutes(self):
        return None if self.percent is None else self.eta.minutes('job', self.percent)


def run(cmd, on_output, timeout, **popen):
    """Run `cmd` calling on_output(text) as it writes. Returns (code, output)."""
    master = None
    if popen.pop('terminal', False):
        # a terminal for its output only: with a session of its own and no
        # input, nothing can sit there waiting for an answer or a password
        master, slave = pty.openpty()
        popen.update(stdout=slave, stderr=slave)
    else:
        popen.update(stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, start_new_session=True, **popen)
    if master is None:
        fd = proc.stdout.fileno()
    else:
        os.close(slave)
        fd = master

    def kill():
        # with what it started: pip or flatpak would go on, and this keep waiting for them
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
    timer = threading.Timer(timeout, kill)
    timer.start()
    output = ''
    try:
        while True:
            try:
                data = os.read(fd, 4096)
            except OSError:         # the terminal closed
                break
            if not data:
                break
            output = (output + data.decode('utf-8', 'replace'))[-8000:]
            on_output(output)
        return proc.wait(), output
    finally:
        timer.cancel()
        if master is None:
            proc.stdout.close()
        else:
            os.close(master)


_ANSI = re.compile(r'\x1b\[[0-9;?]*[A-Za-z]')
_FLATPAK = re.compile(r'(?:Installing|Updating|Uninstalling)(?: (\d+)/(\d+))?\u2026[^%\r\n]*?(\d+)%')


def flatpak_env():
    """For a flatpak command whose output is read: messages in English.

    The user's languages stay in LANGUAGE: flatpak downloads only the locales of the ones it
    sees there, and an app without its user's locale can abort (Dolphin did on saving a state)."""
    langs = ['en']
    for var, value in sorted(os.environ.items()):
        if var in ('LANG', 'LANGUAGE') or var.startswith('LC_'):
            for name in value.split(':'):
                m = re.match(r'([a-z]{2,3})(?=[_.@]|$)', name)
                if m and m.group(1) not in langs:
                    langs.append(m.group(1))
    return dict(os.environ, LC_ALL='C.UTF-8', LANGUAGE=':'.join(langs))


def parse_flatpak(text):
    """Overall percent of a flatpak transaction, or None."""
    found = _FLATPAK.findall(_ANSI.sub('', text))
    if not found:
        return None
    n, total, percent = found[-1]
    n, total = int(n or 1), int(total or 1)
    return (100 * (n - 1) + int(percent)) // max(total, 1)


# percent reached when scripts/install.sh announces each step
INSTALL_STEPS = {'Python': 20, 'libmpv': 25, 'Audio tools': 30, 'Flatpak': 32, 'Dependencies': 35,
                 'Menu entry': 85, 'Kiosk': 90, 'System services': 95}


def parse_installer(text):
    reached = [INSTALL_STEPS[line] for line in text.splitlines() if line in INSTALL_STEPS]
    return max(reached) if reached else None
