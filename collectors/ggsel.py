"""GGsel lots from the public product record."""
import html
import re

from core import text as t
from .web import fetch_json

SITE = 'GGsel'


class Reject(Exception):
    """A readable card that is not a plain Steam gift of this game. Not an error."""


def fetch(key):
    if not key.isdigit():
        raise ValueError('bad lot id')
    return fetch_json(f'https://seller.ggsel.com/api_sellers/api/products/{key}/data', timeout=20)


def _change(variant, base):
    value = float(variant.get('modify_value') or 0)
    kind = variant.get('modify_type')
    if kind == '%':
        return base * value / 100
    if kind == 'RUB' or not value:
        return value
    raise Reject('unknown price change')


def _combined(name, text):
    """«Game - Deluxe Edition (Россия)» -> (edition text, countries)."""
    m = re.fullmatch(r'(.*\S)\s*[(\[]([^()\[\]]*)[)\]]\s*', text)
    if m and t.regions(m[2]):
        return m[1], t.regions(m[2])
    # «DayZ Беларусь»
    head, rest = t.norm(name), t.norm(text)
    if rest.startswith(head + ' ') and t.regions(rest[len(head):]):
        return name, t.regions(rest[len(head):])
    parts = re.split(r'\s+[-–—|/·]\s+|:\s+', text)
    if len(parts) > 1 and t.regions(parts[-1]) and t.norm(name) in t.norm(text):
        return text[:text.rindex(parts[-1])].rstrip(' -–—|/·:'), t.regions(parts[-1])
    return None


def parse(data, key, app, name, also=''):
    a = data.get('product') or {}
    if data.get('retval') != 0 or str(a.get('id')) != key:
        raise ValueError('unexpected record')
    if a.get('is_available') != 1:
        raise Reject('not on sale')
    retitle = t.renamer({also: name})
    title, info = retitle(html.unescape(a['name'])), a.get('info') or ''
    tail = t.after_name(name, title)
    if tail is None:
        raise Reject('another game')
    if not t.says_gift(title, info):
        raise Reject('not a gift')
    if a['currency'] != 'RUB':
        raise Reject('not in rubles')
    base = float(a['price'])
    kind = t.tail_edition(tail)

    region_group = edition_change = None
    combined = []
    for group in a.get('options') or []:
        variants = [{**v, 'text': retitle(html.unescape(v['text']))} for v in group.get('variants') or [] if v.get('visible') == 1 and v.get('rest') != 0]
        if not variants:
            continue
        # The label may carry a plain country list: every option names countries.
        named = [(t.regions(v['text']), v) for v in variants]
        both = [(_combined(name, v['text']), v) for v in variants]
        if sum(bool(c) for c, _ in named) * 2 >= len(variants):
            if region_group is None:
                region_group = named
                continue
        elif sum(bool(c) for c, _ in both) * 2 >= len(variants):
            combined = [(c, v) for c, v in both if c]
            continue
        elif edition_change is None and (re.search('издани|верси|вариант|edition', group['label'], re.I)
                                         or any(t.norm(v['text']).startswith(t.norm(name)) for v in variants)):
            plain = [v for v in variants if t.base_edition(name, v['text'])]
            if not plain:
                raise Reject('no plain edition')
            edition_change = min(_change(v, base) for v in plain)
            continue
        if group.get('required') and any(_change(v, base) for v in variants):
            raise Reject('extra paid option')

    prices = {}

    def add(codes, value):
        for code in codes:
            prices[code] = min(value, prices.get(code, value))

    if combined:
        for (edition, codes), v in combined:
            if t.base_edition(name, edition):
                add(codes, base + _change(v, base))
        if not prices:
            raise Reject('no plain edition')
    else:
        if edition_change is None and kind == 'other':
            raise Reject('another edition')
        extra = edition_change or 0
        if region_group:
            for codes, v in region_group:
                add(codes, base + extra + _change(v, base))
        else:
            code = _fixed_region(title, info)
            if not code:
                raise Reject('country not stated')
            add([code], base + extra)
    if not prices:
        raise Reject('country not stated')

    stats = a.get('statistics') or {}
    return [dict(lot=key, app=app, region=code, price=round(value * 100), seller=a['seller']['name'].strip(),
                 url=f'https://ggsel.net/catalog/product/{key}', title=title, sales=stats.get('sales'),
                 listed=a.get('release_date'), trust=stats.get('good_reviews'))
            for code, value in prices.items() if 0 < value < 1_000_000]


def _fixed_region(title, body):
    if re.search(r'\bне\s+только\b', body[:1600], re.I):
        return None
    m = re.search(r'следующих Steam регионов\s*:\s*([^\n<]+)', body, re.I)
    if m:
        return t.region(m[1])
    for part in re.findall(r'[\[({|]([^\[\](){}|]+)', title):
        words = re.sub(r'steam|gift|стим|гифт|подарок', '', part, flags=re.I)
        if t.region(words):
            return t.region(words)
    if re.search(r'(?:\bтолько (?:для |в )?(?:росси[ияю]|рф)|^регион(?: аккаунта)?[: ]+россия)[.!]?[ \t]*$',
                 re.sub('<[^>]+>', '\n', body[:1600]), re.I | re.M):
        return 'RU'
    return None
