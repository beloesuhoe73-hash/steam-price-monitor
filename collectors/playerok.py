"""Playerok lots through a normal browser page. The site draws prices with scripts."""
import re
import time

from core import text as t
from .web import Blocked, Failed

SITE = 'Playerok'
HOST = 'https://playerok.com'
PRODUCT = re.compile(r'https://playerok\.com/products/[a-f0-9]{12}-[\w-]+/?')
STOP = re.compile(r'captcha|проверка браузера|слишком много запросов|вы не робот|verify you are human|too many requests|'
                  r'access denied|доступ ограничен|just a moment', re.I)


class Skip(Exception):
    """A readable card that is not a plain Steam gift of this game."""


def _check(page):
    if STOP.search(page.locator('body').inner_text(timeout=8000)[:1200]):
        raise Blocked('browser check')


def _open(page, url):
    r = page.goto(url, wait_until='commit', timeout=60000)
    if not r or r.status in (401, 403, 429, 503):
        raise Blocked('refused')
    if not r.ok or page.url.rstrip('/') != url.rstrip('/'):
        raise Skip('redirect')
    page.wait_for_timeout(2500)
    _check(page)


def search(page, name):
    """Lot links of the game's «Keys» section, most relevant first."""
    _open(page, HOST + '/')
    inputs = page.locator('input[data-slot=search-input]:visible')
    inputs.first.locator('..').click(timeout=8000)
    page.wait_for_timeout(800)
    inputs.last.fill(name, timeout=5000)
    page.wait_for_timeout(2300)
    _check(page)
    links = page.locator('a[href*="/keys"]').evaluate_all('xs=>xs.map(a=>[a.href,a.innerText.split("\\n")[0]])')
    for url, label in links:
        if t.norm(label) != t.norm(name) or not re.fullmatch(r'https://playerok\.com/[\w.-]+/keys', url):
            continue
        page.wait_for_timeout(1500)
        page.locator(f'a[href="{url.removeprefix(HOST)}"],a[href="{url}"]').first.click(timeout=12000)
        page.wait_for_url(url, wait_until='commit', timeout=20000)
        page.wait_for_timeout(2500)
        _check(page)
        page.locator('a[href*="/products/"]').first.wait_for(state='attached', timeout=16000)
        page.wait_for_timeout(1200)
        cards = page.locator('a[href*="/products/"]').evaluate_all('xs=>xs.map(a=>[a.href,a.innerText])')
        return list(dict.fromkeys(u for u, text in cards if PRODUCT.fullmatch(u) and _title_ok(name, text)))
    return []


def _title_ok(name, text):
    return any(t.after_name(name, line) is not None and t.tail_edition(t.after_name(name, line)) == 'base'
               and t.says_gift(line) for line in text.splitlines())


def read(page, url, app, name):
    if not PRODUCT.fullmatch(url):
        raise Skip('bad link')
    _open(page, url)
    page.locator('h1:visible').first.wait_for(timeout=18000)
    page.wait_for_timeout(1100)
    title = page.locator('h1:visible').first.inner_text().strip()
    body = page.locator('body').inner_text()
    profiles = page.locator('a[href*="/profile/"]').evaluate_all('''xs=>xs.filter(a=>{
        const buy=[...document.querySelectorAll('button')].find(x=>x.innerText.trim()==='Купить')
        return buy && (a.compareDocumentPosition(buy) & Node.DOCUMENT_POSITION_FOLLOWING)
    }).map(a=>a.pathname)''')
    seller = next((m[1] for p in profiles if (m := re.fullmatch(r'/profile/([^/]+)/(?:reviews|products)', p))), '')
    code, price, seller = parse(name, title, body, seller)
    return dict(lot=url.rsplit('/', 1)[-1].split('-')[0], app=app, region=code, price=price, seller=seller,
                url=url, title=title)


def parse(name, title, body, seller):
    tail = t.after_name(name, title)
    if tail is None or t.tail_edition(tail) != 'base':
        raise Skip('another game or edition')
    lines = [s.strip() for s in body.splitlines() if s.strip()]
    if title not in lines or 'Купить' not in lines:
        raise Skip('no active offer')
    n = lines.index(title)
    if re.search(r'продано|товар недоступен|снят с продажи', body[:500], re.I):
        raise Skip('sold')
    prices = {t.amount(v) for v in lines[:n]} - {None}
    if len(prices) != 1:
        raise Skip('unclear price')
    details = lines[n:][:26]

    def field(key):
        return next((v for k, v in zip(details, details[1:]) if k == key), '')
    if 'Официально от Playerok' in details:
        seller = 'Playerok'
    if not seller:
        raise Skip('no seller')
    if field('Издание') and not t.base_edition(name, field('Издание')):
        raise Skip('another edition')
    if field('Платформа') not in ('', 'PC', 'ПК', 'Steam'):
        raise Skip('another platform')
    if field('Игра') and t.norm(field('Игра')) != t.norm(name):
        raise Skip('another game')
    delivery = field('Способ получения')
    if delivery and t.norm(delivery) not in ('подарок', 'steam gift', 'гифт', 'подарок steam'):
        raise Skip('not a gift')
    if not re.search(r'\b(?:steam|стим)\b', ' '.join(details), re.I) or not t.says_gift(title, delivery):
        raise Skip('not a gift')
    code = t.region(field('Регион'))
    if not code:
        raise Skip('country not stated')
    return code, prices.pop(), seller


def check(page, app, name, known, cap=4):
    """Returns (offers, readable). readable=False means nothing could be verified this time."""
    urls, problems = list(known), 0
    try:
        urls += search(page, name)
    except Blocked:
        raise
    except Exception:
        problems += 1
    rows = []
    for url in list(dict.fromkeys(urls))[:cap]:
        time.sleep(1.5)
        try:
            rows.append(read(page, url, app, name))
        except (Blocked, KeyboardInterrupt):
            raise
        except Skip:
            pass
        except Exception:
            problems += 1
    if problems and not rows:
        raise Failed('page did not load')
    return rows
