"""
YouTube rows on the home screen — the Android TV "YouTube channel":
the user's own Recommendations and Subscriptions.

Source 1 (account): the YouTube for TV app (VacuumTube) keeps its Google
sign-in in its localStorage. We read the refresh token from there (only in
memory, never logged or copied), get a short-lived access token from
Google and ask YouTube's TV API for the same "Recomendados" and
"Suscripciones" shelves the YouTube TV app shows.
Source 2 (fallback, no account): latest uploads of hand-picked channels
via their public RSS feeds.

Videos open in VacuumTube through a deep link (like casting from a phone).
Works on any PC: VacuumTube is searched in its Flatpak and native paths.
"""
import glob
import json
import os
import re
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

from PyQt6.QtCore import QLocale, QObject, QTimer, pyqtSignal

from modules.atv import services as _services  # noqa: F401  (IPv4-first resolver)
from modules.atv.sources import save_image
from modules.i18n import LANGUAGE, tr
from modules.locale_info import lang_country

UA_WEB = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
          '(KHTML, like Gecko) Chrome/124.0 Safari/537.36')
UA_TV = 'Mozilla/5.0 (PS4; Leanback Shell) Cobalt/19.lts.0-qa; compatible; VacuumTube/1.8.2'
NS = {'a': 'http://www.w3.org/2005/Atom', 'yt': 'http://www.youtube.com/xml/schemas/2015',
      'media': 'http://search.yahoo.com/mrss/'}
FALLBACK_CLIENT_VERSION = '7.20261206.19.00'

SESSION_DIRS = [
    '~/.var/app/rocks.shy.VacuumTube/config/VacuumTube/sessionData',
    '~/.config/VacuumTube/sessionData',
    '~/.config/vacuumtube/sessionData',
]

REFRESH_MINUTES = 20
MAX_PER_ROW = 20


def _get(url, timeout=10, headers=None, data=None):
    lang, country = lang_country()
    h = {'User-Agent': UA_WEB, 'Accept-Language': f'{lang}-{country},{lang};q=0.9'}
    h.update(headers or {})
    req = urllib.request.Request(url, headers=h, data=data)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


# ====================================================================== account session
def _written(path):
    """When a file was last written; VacuumTube may delete it meanwhile."""
    try:
        return path.stat().st_mtime
    except OSError:
        return 0


def find_refresh_token():
    """Refresh token of the signed-in YouTube TV account, or None."""
    for d in SESSION_DIRS:
        base = Path(os.path.expanduser(d)) / 'Local Storage' / 'leveldb'
        if not base.is_dir():
            continue
        files = sorted(base.glob('*.ldb'), key=_written) + \
            sorted(base.glob('*.log'), key=_written)
        found = None
        for f in files:
            try:
                for m in re.finditer(rb'"refreshToken":"(1//[A-Za-z0-9_\-]+)"', f.read_bytes()):
                    found = m.group(1).decode()
            except OSError:
                continue
        if found:
            return found
    return None


def vacuumtube_installed():
    return any(Path(os.path.expanduser(d)).parent.exists() for d in SESSION_DIRS) or \
        os.path.exists('/var/lib/flatpak/app/rocks.shy.VacuumTube')


def tv_oauth_client():
    """(client_id, client_secret) of the YouTube for TV web app, the one
    VacuumTube signs in with. Read from the app's own script when needed."""
    # this generic Cobalt agent is the one that gets the script in a <script src>
    headers = {'User-Agent': 'Mozilla/5.0 (ChromiumStylePlatform) Cobalt/Version', 'Cookie': 'SOCS=CAI'}
    html = _get('https://www.youtube.com/tv', headers=headers).decode('utf-8', 'replace')
    src = re.search(r'<script[^>]*?src="([^"]*kabuki[^"]*)"', html).group(1)
    js = _get(urllib.parse.urljoin('https://www.youtube.com', src), timeout=20,
              headers=headers).decode('utf-8', 'replace')
    return re.search(r'clientId:"([^"]+\.apps\.googleusercontent\.com)",\w+:"([^"]+)"', js).groups()


class Account:
    def __init__(self):
        self._token = None
        self._exp = 0
        self.client_version = None

    def available(self):
        return find_refresh_token() is not None

    def access_token(self):
        if self._token and time.time() < self._exp - 120:
            return self._token
        rt = find_refresh_token()
        if not rt:
            return None
        client_id, client_secret = tv_oauth_client()
        data = urllib.parse.urlencode({'client_id': client_id, 'client_secret': client_secret,
                                       'refresh_token': rt, 'grant_type': 'refresh_token'}).encode()
        r = json.loads(_get('https://oauth2.googleapis.com/token', data=data))
        self._token = r['access_token']
        self._exp = time.time() + int(r.get('expires_in', 3000))
        return self._token

    def _version(self):
        if self.client_version:
            return self.client_version
        try:
            html = _get('https://www.youtube.com/tv', timeout=6, headers={'User-Agent': UA_TV, 'Cookie': 'SOCS=CAI'}).decode('utf-8', 'replace')
            m = re.search(r'"INNERTUBE_CLIENT_VERSION":"([\d.]+)', html)
            self.client_version = m.group(1) if m else FALLBACK_CLIENT_VERSION
        except Exception:
            self.client_version = FALLBACK_CLIENT_VERSION
        return self.client_version

    def browse(self, browse_id=None, continuation=None):
        tok = self.access_token()
        if not tok:
            return None
        body = {'context': {'client': {'clientName': 'TVHTML5', 'clientVersion': self._version(),
                                       'hl': lang_country()[0], 'gl': lang_country()[1]}}}
        if continuation:
            body['continuation'] = continuation
        else:
            body['browseId'] = browse_id
        raw = _get('https://www.youtube.com/youtubei/v1/browse?prettyPrint=false', timeout=15,
                   data=json.dumps(body).encode(),
                   headers={'Content-Type': 'application/json', 'Authorization': 'Bearer ' + tok,
                            'User-Agent': UA_TV})
        return json.loads(raw)


def _text(o):
    if not o:
        return ''
    if 'simpleText' in o:
        return o['simpleText']
    return ''.join(r.get('text', '') for r in o.get('runs', []))


def _iter(o, key):
    if isinstance(o, dict):
        for k, v in o.items():
            if k == key:
                yield v
            else:
                yield from _iter(v, key)
    elif isinstance(o, list):
        for v in o:
            yield from _iter(v, key)


def _continuation(o):
    for c in (o or {}).get('continuations', []) or []:
        tok = c.get('nextContinuationData', {}).get('continuation')
        if tok:
            return tok
    return None


def _videos(o):
    """The videos in a part of an answer, without the tiles that are not as expected."""
    vids = []
    for tile in _iter(o, 'tileRenderer'):
        try:
            v = parse_tile(tile)
        except (AttributeError, KeyError, TypeError):
            continue
        if v:
            vids.append(v)
    return vids


def more_tiles(account, token, pages=3):
    """Follow a horizontal list continuation (the TV app loads rows lazily)."""
    vids = []
    for _ in range(pages):
        if not token:
            break
        try:
            resp = account.browse(continuation=token)
            cont = (resp or {}).get('continuationContents', {}).get('horizontalListContinuation', {})
            vids += _videos(cont.get('items', []))
            token = _continuation(cont)
        except Exception as e:          # what there is so far is still good
            print(f'[youtube] continuation: {e}')
            break
    return vids


def parse_shelves(resp, with_cont=False):
    """[(title, [video, ...]), ...] from a TV browse response (Shorts skipped)."""
    out = []
    for shelf in _iter(resp, 'shelfRenderer'):
        hdr = shelf.get('headerRenderer') or {}
        title = ''
        for t in _iter(hdr, 'title'):
            title = _text(t)
            if title:
                break
        vids = _videos(shelf.get('content'))
        if vids:
            if with_cont:
                out.append((title or 'YouTube', vids,
                            _continuation(shelf.get('content', {}).get('horizontalListRenderer'))))
            else:
                out.append((title or 'YouTube', vids))
    return out


def parse_tile(tile):
    cmd = tile.get('onSelectCommand', {})
    we = cmd.get('watchEndpoint')
    if not we or not we.get('videoId'):
        return None
    md = (tile.get('metadata') or {}).get('tileMetadataRenderer') or {}
    lines = []
    for line in md.get('lines', []):
        parts = [_text(i.get('lineItemRenderer', {}).get('text')) for i in line.get('lineRenderer', {}).get('items', [])]
        parts = [p for p in parts if p and p != '•']
        if parts:
            lines.append(' · '.join(parts))
    duration = ''
    live = False
    hdr = (tile.get('header') or {}).get('tileHeaderRenderer') or {}
    for ov in hdr.get('thumbnailOverlays', []):
        ts = ov.get('thumbnailOverlayTimeStatusRenderer')
        if ts:
            duration = _text(ts.get('text'))
            live = ts.get('style') == 'LIVE'
    return {'id': we['videoId'], 'title': _text(md.get('title')),
            'channel': lines[0] if lines else '', 'meta': lines[1] if len(lines) > 1 else '',
            'duration': tr('LIVE') if live else duration, 'live': live}


# ====================================================================== RSS fallback
def resolve_channel(text):
    """Channel id (UC...), channel URL or @handle -> {'id', 'name'} or None."""
    text = urllib.parse.unquote((text or '').strip())
    m = re.search(r'(UC[\w-]{22})', text)
    cid = m.group(1) if m else None
    if not cid:
        handle = text
        m = re.search(r'youtube\.com/(@[\w.\-]+|c/[\w.\-]+|user/[\w.\-]+)', text)
        if m:
            handle = m.group(1)
        handle = handle.strip().strip('/')
        if not handle.startswith(('@', 'c/', 'user/')):
            handle = '@' + handle.replace(' ', '')
        for _ in range(3):
            try:
                html = _get('https://www.youtube.com/' + urllib.parse.quote(handle, safe='@/'), headers={'Cookie': 'SOCS=CAI'}).decode('utf-8', 'replace')
                m = re.search(r'"externalId":"(UC[\w-]{22})"', html) or \
                    re.search(r'youtube\.com/channel/(UC[\w-]{22})', html)
                if m:
                    cid = m.group(1)
                    break
            except Exception as e:
                print(f"[youtube] resolve {handle}: {e}")
            time.sleep(1)
    if not cid:
        return None
    try:
        root = ET.fromstring(_get(f'https://www.youtube.com/feeds/videos.xml?channel_id={cid}'))
        return {'id': cid, 'name': root.findtext('a:title', default=cid, namespaces=NS)}
    except Exception:
        return None


def time_ago(iso):
    try:
        dt = datetime.fromisoformat(iso.replace('Z', '+00:00'))
        dt = dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return ''
    s = (datetime.now(timezone.utc) - dt).total_seconds()
    if s < 3600:
        return tr('{0} min ago').format(max(1, int(s // 60)))
    if s < 86400:
        h = int(s // 3600)
        return tr('{0} hours ago').format(h) if h > 1 else tr('1 hour ago')
    d = int(s // 86400)
    if d >= 30:
        return tr('{0} month(s) ago').format(d // 30)
    return tr('{0} days ago').format(d) if d > 1 else tr('1 day ago')


def rss_videos(channels, per_channel=5):
    vids = []
    for ch in channels:
        try:
            root = ET.fromstring(_get(f"https://www.youtube.com/feeds/videos.xml?channel_id={ch['id']}"))
        except Exception as e:
            print(f"[youtube] feed {ch.get('name')}: {e}")
            continue
        n = 0
        for e in root.findall('a:entry', NS):
            link = e.find('a:link', NS)
            if link is not None and '/shorts/' in link.get('href', ''):
                continue
            vid = e.findtext('yt:videoId', default='', namespaces=NS)
            if not vid:
                continue
            stats = e.find('media:group/media:community/media:statistics', NS)
            views = stats.get('views') if stats is not None else None
            views = int(views) if views and views.isdecimal() else 0
            pub = e.findtext('a:published', default='', namespaces=NS)
            meta = ' · '.join(x for x in (tr('{0} views').format(QLocale(LANGUAGE).toString(views)) if views else '',
                                          time_ago(pub)) if x)
            vids.append({'id': vid,
                         'title': e.findtext('a:title', default='', namespaces=NS),
                         'channel': e.findtext('a:author/a:name', default=ch.get('name', ''), namespaces=NS),
                         'meta': meta, 'duration': '', '_pub': pub})
            n += 1
            if n >= per_channel:
                break
    vids.sort(key=lambda v: v['_pub'], reverse=True)
    return vids


# ====================================================================== feed object
def _valid(rows):
    """Whether the rows of the cache are as this version writes them."""
    return isinstance(rows, list) and all(
        isinstance(r, dict) and isinstance(r.get('title'), str) and isinstance(r.get('videos'), list)
        and all(isinstance(v, dict) and isinstance(v.get('id'), str) for v in r['videos']) for r in rows)


class YouTubeFeed(QObject):
    updated = pyqtSignal()
    thumb_ready = pyqtSignal(str)

    def __init__(self, parent, config_dir, cache_dir, settings_fn):
        """settings_fn() -> {'enabled', 'use_account', 'channels', 'show_subscriptions'}"""
        super().__init__(parent)
        self.settings_fn = settings_fn
        self.account = Account()
        self.cache_file = Path(config_dir) / 'youtube_cache.json'
        self.thumb_dir = Path(cache_dir) / 'youtube'
        try:
            self.thumb_dir.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            print(f'[youtube] pictures folder: {e}')
        self.rows = []              # [{'title', 'videos'}]
        self.source = None          # 'account' | 'channels' | None
        self.last_error = None
        self._busy = False
        self._again = False         # asked while busy: something may have changed since
        self._fetched_at = 0
        try:
            data = json.loads(self.cache_file.read_text())
            if _valid(data.get('rows')):
                self._fetched_at = float(data.get('fetched_at', 0))
                self.rows, self.source = data['rows'], data.get('source')
        except Exception:
            pass
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(REFRESH_MINUTES * 60 * 1000)
        QTimer.singleShot(3000, self.refresh if time.time() - self._fetched_at > REFRESH_MINUTES * 60
                          else self._fetch_missing_thumbs)

    def thumb_path(self, vid):
        p = self.thumb_dir / f'{vid}.jpg'
        try:
            return str(p) if p.stat().st_size > 0 else None
        except OSError:
            return None

    def _download_thumb(self, vid):
        dst = self.thumb_dir / f'{vid}.jpg'
        if dst.exists() and dst.stat().st_size > 0:
            return False
        for name in ('hq720.jpg', 'maxresdefault.jpg', 'mqdefault.jpg'):
            try:
                data = _get(f'https://i.ytimg.com/vi/{vid}/{name}', timeout=8)
                if len(data) > 2000 and save_image(dst, data):
                    return True
            except Exception:
                continue
        return False

    def _fetch_missing_thumbs(self):
        threading.Thread(target=self._thumbs, daemon=True).start()

    def _thumbs(self):
        for row in list(self.rows):
            for v in row['videos']:
                if self._again:
                    return              # other rows are coming
                if self._download_thumb(v['id']):
                    self.thumb_ready.emit(v['id'])
        self._prune_thumbs()

    def _prune_thumbs(self):
        keep = {v['id'] for r in self.rows for v in r['videos']}
        files = sorted(self.thumb_dir.glob('*.jpg'), key=lambda p: p.stat().st_mtime)
        for p in files[:-300]:
            if p.stem not in keep:
                p.unlink(missing_ok=True)

    def refresh(self):
        if self._busy:
            self._again = True
            return
        self._busy = True
        threading.Thread(target=self._work, daemon=True).start()

    def _work(self):
        try:
            cfg = self.settings_fn()
            if not cfg.get('enabled', True):
                self.rows, self.source = [], None
                self.updated.emit()
                return
            rows, source = [], None
            chans = cfg.get('channels') or []
            account = bool(cfg.get('use_account', True) and self.account.available())
            if account:
                try:
                    home = self.account.browse('FEwhat_to_watch')
                    shelves3 = parse_shelves(home, with_cont=True) if home else []
                    shelves = [(t, vs) for t, vs, _ in shelves3]
                    rec = [(vs, c) for t, vs, c in shelves3 if t.lower().startswith('recomendad')] or \
                          [(vs, c) for t, vs, c in shelves3[:1]]
                    if rec:
                        vids, cont = rec[0]
                        vids = vids + more_tiles(self.account, cont)
                        seen = set()
                        vids = [v for v in vids if not (v['id'] in seen or seen.add(v['id']))]
                        rows.append({'title': tr('Recommended for you'), 'videos': vids[:MAX_PER_ROW]})
                    if cfg.get('show_subscriptions', True):
                        subs = self.account.browse('FEsubscriptions')
                        sv = [v for t, vs in (parse_shelves(subs) if subs else []) for v in vs]
                        seen, uniq = set(), []
                        for v in sv:
                            if v['id'] not in seen:
                                seen.add(v['id'])
                                uniq.append(v)
                        if uniq:
                            rows.append({'title': tr('Subscriptions'), 'videos': uniq[:MAX_PER_ROW]})
                    if cfg.get('show_topics', False):
                        for t, vs in shelves:
                            if not rec or vs is not rec[0][0]:
                                rows.append({'title': t, 'videos': vs[:MAX_PER_ROW]})
                except Exception as e:
                    self.last_error = tr('YouTube account: {0}').format(e)
                    print(f"[youtube] account browse failed: {e}")
                source = 'account' if rows else None
            if not rows:
                vids = rss_videos(chans)
                if vids:
                    rows = [{'title': tr('New on YouTube'), 'videos': vids[:MAX_PER_ROW]}]
                    source = 'channels'
            # without an answer the old ones stay, unless what they came from was removed
            wanted = {'account': account, 'channels': bool(chans)}.get(self.source, account or bool(chans))
            if rows or not wanted or not self.rows:
                self.rows, self.source = rows, source
                if rows or not wanted:
                    self._fetched_at = time.time()
                    self.last_error = None if rows else tr('No data')
                try:
                    self.cache_file.write_text(json.dumps({'fetched_at': self._fetched_at, 'source': source,
                                                           'rows': rows}, ensure_ascii=False))
                except OSError as e:
                    print(f'[youtube] cache: {e}')
            self.updated.emit()
            self._thumbs()
        except Exception as e:
            self.last_error = str(e)
            print(f"[youtube] refresh error: {e}")
        finally:
            self._busy = False
            if self._again:
                self._again = False
                self.refresh()
