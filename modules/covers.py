"""16:9 app covers from SteamGridDB, saved as tiles/<name>.<ext>."""
import os
from pathlib import Path
from urllib.parse import quote

import requests
from PyQt6.QtGui import QImage

from modules.atv.art import safe_name

API = 'https://www.steamgriddb.com/api/v2'


class CoverSource:
    def __init__(self, api_key, tiles_dir):
        self.api_key = api_key
        self.tiles_dir = Path(tiles_dir)

    def _get(self, path, **params):
        r = requests.get(f'{API}/{path}', params=params, timeout=15,
                         headers={'Authorization': f'Bearer {self.api_key}'})
        r.raise_for_status()
        return r.json().get('data') or []

    def download(self, name):
        """Path of the new cover, or None if there is none for `name`."""
        if not self.api_key:
            return None
        games = self._get(f'search/autocomplete/{quote(name, safe="")}')
        if not games:
            return None
        grids = self._get(f"grids/game/{games[0]['id']}", dimensions='920x430,460x215')
        if not grids:
            return None
        url = grids[0]['url']
        ext = Path(url.split('?')[0]).suffix.lower()
        image = requests.get(url, timeout=30)
        image.raise_for_status()
        if QImage.fromData(image.content).isNull():     # an error page, a cut download
            return None
        dest = self.tiles_dir / f"{safe_name(name)}{ext if ext in ('.png', '.jpg', '.jpeg', '.webp') else '.png'}"
        tmp = dest.with_name(dest.name + '.part')
        try:
            tmp.write_bytes(image.content)
            os.replace(tmp, dest)
        except OSError:             # a full disk: no half cover may stay
            tmp.unlink(missing_ok=True)
            raise
        return dest
