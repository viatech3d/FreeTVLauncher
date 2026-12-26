"""
The apps opened from the launcher that are still running. Each one starts in its
own session, whose id (the pid of the command) is how it is followed and closed.
"""
import os
import re
import shlex
import shutil
import signal
import subprocess
import time

import psutil

# not the app itself
_WRAPPERS = {'bash', 'sh', 'env', 'flatpak', 'snap', 'python', 'python3'}
# they hold the app (its shell, its sandbox): told to end, they take it down at
# once, before it has saved anything
_HOLDERS = {'sh', 'bash', 'dash', 'env', 'flatpak', 'bwrap', 'xdg-dbus-proxy'}


def flatpak_id(command):
    if 'flatpak' not in command:
        return None
    return next((t for t in command.split() if re.fullmatch(r'[A-Za-z_][\w-]*(\.[\w-]+){2,}', t)), None)


def window_names(app):
    """What the window class or desktop file of the app may be called (lower case)."""
    command = app.get('path', '')
    try:
        parts = shlex.split(command)
    except ValueError:
        parts = command.split()
    names = [app.get('desktop_id', ''), flatpak_id(command) or '']
    names += [p.split('=', 1)[1] for p in parts if p.startswith('--command=')]
    names += parts[:1]
    names = (os.path.basename(n).removesuffix('.desktop').lower() for n in names)
    return sorted({n for n in names if n and n not in _WRAPPERS})


def alive(pid):
    try:
        return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False
    except psutil.Error:
        return True


def process_ids(pid, app):
    """Every process of the app: its session and, for flatpak, its scope."""
    marker = f'app-flatpak-{flatpak_id(app.get("path", ""))}-'
    found = []
    for other in psutil.pids():
        try:
            if os.getsid(other) == pid:
                found.append(other)
                continue
            with open(f'/proc/{other}/cgroup') as f:
                if marker in f.read():
                    found.append(other)
        except OSError:
            pass
    return [p for p in found if alive(p)]


def freeze(pid, app):
    """Stop the app where it is, sound included. Returns what to thaw."""
    stopped = [p for p in process_ids(pid, app) if p != os.getpid()]
    _signal(stopped, signal.SIGSTOP)
    return stopped


def thaw(pids):
    _signal(pids, signal.SIGCONT)


def _signal(pids, sig):
    for pid in pids:
        try:
            os.kill(pid, sig)
        except OSError:
            pass


def kill(pid, app):
    """End the app at once, whatever it was doing. Returns the command still at it, if any."""
    _signal(process_ids(pid, app), signal.SIGKILL)
    app_id = flatpak_id(app.get('path', ''))
    if app_id and shutil.which('flatpak'):
        return subprocess.Popen(['flatpak', 'kill', app_id], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return None


class Closing:
    """A game being closed: it stays stopped until it is asked, so that its window does not
    flash, and then has `grace` seconds to write what was saved in it (its memory cards)."""
    COVER_S = 1         # what the launcher may take to cover its window
    KILLED_S = 3        # to be gone once killed

    def __init__(self, pid, app, stopped, grace):
        self.pid, self.app, self.stopped, self.grace = pid, app, stopped, grace
        self.since = time.monotonic()
        self.asked = None               # when
        self.covered = False
        self._killed, self._killer = False, None
        self._left = self._remember(stopped)

    @staticmethod
    def _remember(pids):
        found = []
        for pid in pids:
            try:
                found.append(psutil.Process(pid))       # which one it was, not just its number
            except psutil.Error:
                pass
        return found

    def covered_by_now(self):
        return time.monotonic() - self.since >= self.COVER_S

    def ask(self):
        if self.asked is None:
            self.asked = time.monotonic()
            # sent while it is stopped: it is the first thing it finds when it goes on
            _signal(_to_ask(self.stopped, scripts=True), signal.SIGTERM)
            thaw(self.stopped)

    def over(self):
        """Nothing of it is left. Kills it when its time is up."""
        if self.asked is None:
            return False
        self._left = [p for p in self._left if p.is_running() and alive(p.pid)]
        if not self._left:              # something it opened meanwhile?
            self._left = self._remember(process_ids(self.pid, self.app))
        if not self._left and (self._killer is None or self._killer.poll() is not None):
            return True
        waited = time.monotonic() - self.asked
        if waited >= self.grace and not self._killed:
            self._killed = True
            try:
                self._killer = kill(self.pid, self.app)
            except OSError as e:
                print(f'kill: {e}')
        return waited >= self.grace + self.KILLED_S


def _name(process):
    try:
        return process.name()
    except psutil.Error:
        return ''


def _helper(process):
    """A part of a Chromium app (its network, its windows), ended by the app."""
    try:
        return any('--type=' in arg for arg in process.cmdline())
    except psutil.Error:
        return False


def _command(process):
    try:
        return os.path.basename((process.cmdline() or [''])[0]).lower()
    except psutil.Error:
        return ''


def _to_ask(pids, scripts=False):
    """Of the processes of an app, the ones to ask to close: the first below
    whatever holds it, never its helpers. With `scripts`, the script that opens an
    emulator holds it too (it goes by its own name, not by that of the shell)."""
    found = {}
    for pid in pids:
        try:
            found[pid] = psutil.Process(pid)
        except psutil.Error:
            pass

    def holds(process):
        return _name(process) in _HOLDERS or scripts and _command(process) in ('sh', 'bash', 'dash')

    def below_holders(process):
        try:
            parent = process.ppid()
            while parent in found:
                if not holds(found[parent]):
                    return False
                parent = found[parent].ppid()
        except psutil.Error:
            pass
        return True

    asked = [pid for pid, p in found.items()
             if not holds(p) and not _helper(p) and below_holders(p)]
    if scripts:         # an AppImage keeps its files mounted with a process of its own, which must stay
        asked = [pid for pid in asked if not _command(found[pid]).endswith('.appimage')] or asked
    return asked or list(pids)          # nothing but shells: all of them


def terminate(pid, app):
    """Ask the app to close. Returns what forces it, to be called a bit later."""
    command = app.get('path', '')
    if 'steam' in window_names(app) and shutil.which(command.split()[0]):
        subprocess.Popen([command.split()[0], '-shutdown'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    found = process_ids(pid, app)
    processes = []
    for p in found:
        try:
            processes.append(psutil.Process(p))     # remembers which one it was, not just its number
        except psutil.Error:
            pass
    _signal(_to_ask(found), signal.SIGTERM)

    def force():
        # only what was there: the app may have been opened again meanwhile
        for process in processes:
            try:
                if process.is_running():
                    process.kill()
            except psutil.Error:
                pass
    return force


def close_keyboard():
    """The on-screen keyboard shown over an X11 app, which is its own program."""
    for p in psutil.process_iter(['cmdline']):
        if 'modules.keyboard.x11' in (p.info['cmdline'] or []):
            try:
                p.terminate()
            except psutil.Error:
                pass
