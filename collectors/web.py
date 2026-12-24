"""Small HTTP helper: one retry for dropped connections, a clear stop when a site says no."""
import gzip
import json
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import ProxyHandler, Request, build_opener, urlopen

BROWSER = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Safari/537.36'


class Blocked(Exception):
    """The site refused or asked to slow down. Stop this source, do not work around it."""


class Failed(Exception):
    """Temporary failure: keep the previous data."""


def proxy_url(text):
    """Proxy sellers write the address as host:port:user:password or user:password@host:port."""
    text = text.strip().removeprefix('http://')
    parts = text.split(':', 3)
    if len(parts) == 4 and parts[1].isdigit():
        host, port, user, password = parts
        text = f'{quote(user, safe="")}:{quote(password, safe="")}@{host}:{port}'
    return 'http://' + text


def fetch(url, headers=None, data=None, timeout=30, tries=3, proxy=None):
    body = json.dumps(data).encode() if data is not None else None
    head = {'Accept-Encoding': 'gzip', 'User-Agent': 'PriceMonitor/2.0', **(headers or {})}
    if body:
        head['Content-Type'] = 'application/json'
    get = build_opener(ProxyHandler({'https': proxy_url(proxy)})).open if proxy else urlopen
    for attempt in range(tries):
        try:
            with get(Request(url, data=body, headers=head), timeout=timeout) as r:
                raw = r.read()
                return gzip.decompress(raw) if r.headers.get('Content-Encoding') == 'gzip' else raw
        except HTTPError as e:
            if e.code in (401, 403, 429, 503):
                raise Blocked(f'HTTP {e.code}') from None
            if e.code < 500:
                raise Failed(f'HTTP {e.code}') from None
            error = f'HTTP {e.code}'
        except (URLError, OSError, EOFError) as e:
            error = type(e).__name__
        if attempt + 1 < tries:
            time.sleep(1 + 2 * attempt)
    raise Failed(error)


def fetch_json(url, **kw):
    kw['headers'] = {'Accept': 'application/json', **(kw.get('headers') or {})}
    try:
        return json.loads(fetch(url, **kw))
    except ValueError:
        raise Failed('not JSON') from None
