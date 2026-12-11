"""The cover search key that comes with the launcher.

It is stored scrambled so it does not show up in a text search of the repository.
The app has to read it, so this is no protection against someone who runs the code.
To change it: printf '%s' KEY | python -m modules.builtin_key
"""
import base64
import hashlib
import hmac
import os
import sys

_SALT = b'freetvlauncher/covers'
_WORDS = ('free', 'tv', 'launcher', 'covers')
_ROUNDS = 60000
_BLOB = 'o^4$x%8JdS;E_VLz8H~|;2y`4WUM0-|CU}Rc^<)m{w6dSR~%Lv@l=NjptyYRE8BjXortVD4(m>#'


def _keys():
    root = hashlib.pbkdf2_hmac('sha256', '/'.join(_WORDS).encode(), _SALT, _ROUNDS, 64)
    return root[:32], root[32:]


def _stream(key, nonce, length):
    out, n = b'', 0
    while len(out) < length:
        out += hmac.new(key, nonce + n.to_bytes(4, 'big'), 'sha256').digest()
        n += 1
    return out[:length]


def seal(text):
    """Text scrambled into a short string (a new random nonce each time)."""
    enc, mac = _keys()
    nonce, raw = os.urandom(12), text.encode()
    body = bytes(a ^ b for a, b in zip(raw, _stream(enc, nonce, len(raw))))
    tag = hmac.new(mac, nonce + body, 'sha256').digest()[:16]
    return base64.b85encode(nonce + body + tag).decode()


def unseal(blob):
    """The text of a sealed string, or '' when it is empty or has been changed."""
    try:
        data = base64.b85decode(blob)
        enc, mac = _keys()
        nonce, body, tag = data[:12], data[12:-16], data[-16:]
        if not hmac.compare_digest(tag, hmac.new(mac, nonce + body, 'sha256').digest()[:16]):
            return ''
        return bytes(a ^ b for a, b in zip(body, _stream(enc, nonce, len(body)))).decode()
    except (ValueError, UnicodeDecodeError):
        return ''


def steamgriddb():
    return unseal(_BLOB)


if __name__ == '__main__':
    print(seal(sys.stdin.read().strip()))
