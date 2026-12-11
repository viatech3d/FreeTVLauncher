"""Parental control: a PIN asked at startup, with a security question to recover it."""
import hashlib
import hmac
import json
import os
from pathlib import Path

ROUNDS = 200_000


def _digest(text, salt):
    return hashlib.pbkdf2_hmac('sha256', text.encode(), bytes.fromhex(salt), ROUNDS).hex()


def _seal(text):
    salt = os.urandom(16).hex()
    return {'salt': salt, 'hash': _digest(text, salt)}


def _matches(text, sealed):
    return bool(sealed) and hmac.compare_digest(_digest(text, sealed['salt']), sealed['hash'])


def _normalize(answer):
    return ' '.join(answer.split()).casefold()


class ParentalControl:
    def __init__(self, data_dir):
        self.path = Path(data_dir) / 'parental_control.json'
        try:
            self._data = json.loads(self.path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            self._data = {}

    def _save(self):
        tmp = self.path.with_suffix('.tmp')
        tmp.write_text(json.dumps(self._data), encoding='utf-8')
        os.chmod(tmp, 0o600)
        os.replace(tmp, self.path)

    @property
    def is_configured(self):
        return 'pin' in self._data

    @property
    def is_enabled(self):
        return self.is_configured and self._data.get('enabled', False)

    @property
    def question(self):
        return self._data.get('question', 0)

    def set_pin(self, pin, question, answer):
        self._data = {'enabled': True, 'pin': _seal(pin), 'question': question,
                      'answer': _seal(_normalize(answer))}
        self._save()

    def enable(self, on=True):
        self._data['enabled'] = on
        self._save()

    def disable(self):
        self.enable(False)

    def verify_pin(self, pin):
        return _matches(pin, self._data.get('pin'))

    def verify_answer(self, answer):
        return _matches(_normalize(answer), self._data.get('answer'))
