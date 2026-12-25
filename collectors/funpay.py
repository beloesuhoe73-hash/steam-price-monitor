"""FunPay sections. A section page already holds every lot, so no browser is needed."""
import html
import re

from core import text as t
from .web import BROWSER, Failed, fetch

SITE = 'FunPay'
MAIN = '211'     # Steam -> Gifts, all games together


def load(section):
    page = fetch(f'https://funpay.com/lots/{section}/', timeout=60,
                 headers={'User-Agent': BROWSER, 'Accept-Language': 'ru', 'Cookie': 'cy=rub'}).decode('utf8', 'replace')
    rows = items(page)
    if not rows or '</html>' not in page[-2000:].lower():
        raise Failed('incomplete page')
    if sum(r['price'] is not None for r in rows) < len(rows) * .95:
        raise Failed('no ruble prices')
    return rows


def items(page):
    out = {}
    for chunk in re.split(r'(?=<a href="https://funpay\.com/lots/offer\?id=\d+")', page)[1:]:
        chunk = chunk.split('</a>', 1)[0]
        head = chunk.split('>', 1)[0]
        lot = re.search(r'offer\?id=(\d+)', head)[1]
        attr = {k: html.unescape(v) for k, v in re.findall(r'data-f-([a-z0-9]+)="([^"]*)"', head)}

        def inner(css):
            m = re.search(rf'class="{css}"[^>]*>(.*?)</div>', chunk, re.S)
            return html.unescape(re.sub('<[^>]+>', '', m[1])).strip() if m else ''
        price = re.search(r'class="tc-price"[^>]*>\s*<div>([^<]*)<span class="unit">([^<]*)<', chunk)
        count = re.search(r'rating-mini-count">\s*([\d ]+)', chunk)
        out[lot] = dict(lot=lot, attr=attr, title=inner('tc-desc-text'), seller=inner('media-user-name'),
                        price=t.amount(price[1].strip() + ' ' + price[2]) if price else None,
                        trust=int(count[1].replace(' ', '')) if count else 0)
    return list(out.values())


def offers(section, rows, games, app=None):
    """Confirmed plain Steam gifts. `app` is the game of a single-game section."""
    out = []
    for r in rows:
        a = r['attr']
        codes = t.regions(a.get('region', ''))
        if not codes or not r['price'] or not r['seller']:
            continue
        # Lot attributes are repeated at the end of the title: «..., Подарком, Россия».
        title = r['title']
        for value in reversed(list(a.values())):
            title = re.sub(r',\s*' + re.escape(value) + r'\s*$', '', title, flags=re.I)
        title = games.retitle(title)
        if t.NOT_GIFT.search(t.norm(title)):
            continue
        if section == MAIN:
            found = games.by_title(title)
            if found:
                if t.tail_edition(t.after_name(games.names[found], title)) != 'base':
                    continue
            else:
                found = games.by_decorated(title)
                if not found:
                    continue
        else:
            if 'platform' in a and t.norm(a['platform']) not in ('pc', 'пк', 'steam'):
                continue
            if 'method' in a:
                if 'подар' not in a['method'].lower():
                    continue
            elif not t.says_gift(title):
                continue
            found = games.by_name(games.retitle(a['game'])) if 'game' in a else app
            if not found:
                continue
            name, words = t.norm(games.names[found]), t.norm(title)
            if 'type' in a and not t.base_edition(games.names[found], a['type']):
                continue
            # A shared section («Dark Souls») sells several games: the title must name this one.
            m = re.search(rf'(?:^| ){re.escape(name)}(?: |$)', words)
            if not m:
                continue
            rest = words[m.end():].strip()
            if t.SEQUEL.match(rest) and not rest.startswith('24 7'):
                continue
            if t.EDITION.search(t.STANDARD.sub(' ', words.replace(name, ' '))):
                continue
            if not t.names_exactly(games.names[found], title):
                continue
            longer = games.by_title(title)
            if longer and longer != found:
                continue
        for code in codes:
            out.append(dict(lot=r['lot'], app=found, region=code, price=r['price'], seller=r['seller'],
                            url='https://funpay.com/lots/offer?id=' + r['lot'], title=r['title'], trust=r['trust']))
    return out
