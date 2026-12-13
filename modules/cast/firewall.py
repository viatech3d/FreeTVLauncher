"""The firewall of the computer, when there is one: phones have to get through it."""
import re
import shutil
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / 'system' / 'cast-firewall.sh'
UFW = Path('/etc/ufw/ufw.conf')


def on():
    """Told without a password. What it lets through cannot be."""
    try:
        if re.search(r'^ENABLED=yes', UFW.read_text(), re.M | re.I):
            return True
    except OSError:
        pass
    if not shutil.which('firewall-cmd'):
        return False
    try:
        return subprocess.run(['systemctl', 'is-active', '--quiet', 'firewalld'], timeout=3).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def allow():
    """Asks for the password. True if it was done. Blocks."""
    try:
        done = subprocess.run(['pkexec', 'bash', str(SCRIPT), 'allow'], capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.SubprocessError) as e:
        print(f'[cast] firewall: {e}')
        return False
    if done.returncode:
        print(f'[cast] firewall: {done.stderr.strip()[-300:]}')
    return done.returncode == 0
