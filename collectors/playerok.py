"""Playerok lots through one open browser page, which asks for the lists the same way the site does.

The search over listings answers with titles, prices and sellers at once, so lot pages are not opened."""
import json
import random
import re

from core import text as t
from .web import Blocked, Failed

SITE = 'Playerok'
HOST = 'https://playerok.com'
API = 'https://api.playerok.com'
FEED = '/v1/catalog/items/category-feed'
GAMES = '/v1/catalog/games'
PAGES = 12                                  # of 48 lots, enough for the most popular games
PAUSE = 400                                 # milliseconds after every answer
REFUSALS = (401, 403, 429, 503)
ASK = """async ([url, body]) => {
  const r = await fetch(url, {credentials: 'omit', signal: AbortSignal.timeout(15000), ...(body && {method: 'POST',
    body: JSON.stringify(body)}), headers: {'x-catalog-block': 'category', ...(body && {'content-type': 'application/json'})}});
  return [r.status, await r.text()];
}"""
COMMON = 'steam/games'                      # one section for all games
OTHER = {'drugie-igry', 'drugie-prilozheniya', 'steam'}
STOP = re.compile(r'captcha|проверка браузера|слишком много запросов|вы не робот|verify you are human|too many requests|'
                  r'access denied|доступ ограничен|just a moment', re.I)
ROMAN = {'ii': '2', 'iii': '3', 'iv': '4', 'v': '5', 'vi': '6', 'vii': '7', 'viii': '8', 'ix': '9'}
EXTRA = re.compile(r'\b(?:длс|смена региона|смен\w* регион\w*)\b')


class Skip(Exception):
    """A lot that is not a plain Steam gift of this game."""


def _numbers(s):
    """«Deliverance II» and «Deliverance 2» are the same game."""
    return ' '.join(ROMAN.get(w, w) for w in t.norm(s).split())


def countries(name, title):
    """Countries of a plain Steam gift. The title is the only description a list has."""
    # «+ ПОДАРОК» is a bonus to a key or an account, not the way of delivery.
    title = re.sub(r'\+\s*подар\w*', ' | ', title, flags=re.I)
    pieces = ' | '.join(_numbers(x) for x in t.fragments(title))
    name = _numbers(name)
    if not t.names_exactly(name, pieces):
        raise Skip('another game')
    # Without the name: «Ready or Not — Steam Gift» must not be read as «not Steam Gift».
    rest = re.sub(rf'(?<!\w){re.escape(name)}(?!\w)', ' | ', pieces)
    if t.EDITION.search(t.STANDARD.sub(' ', rest)) or EXTRA.search(rest):
        raise Skip('another edition')
    if not t.says_gift(rest):
        raise Skip('not a gift')
    codes = t.title_regions(re.sub(re.escape(name), ' | ', title, flags=re.I))
    if not codes:
        raise Skip('country not stated')
    return codes


def right_game(name, title):
    try:
        return bool(countries(name, title))
    except Skip:
        return False


class Site:
    """One open page of the site. The lists are asked for the way the page does it, without loading a new page every time."""

    def __init__(self, page, ids=None):
        self.page = page
        self.ids = {} if ids is None else ids       # {section: [game id, category id]}, shared by the windows
        self.opened = False

    def _check(self):
        try:
            text = self.page.locator('body').inner_text(timeout=3000)
        except Exception as e:
            raise Failed('page did not load') from e
        if STOP.search(text[:1200]):
            raise Blocked('browser check')

    def _open(self):
        try:
            r = self.page.goto(f'{HOST}/{COMMON}', wait_until='domcontentloaded', timeout=60000)
        except Exception as e:
            raise Failed('page did not load') from e
        if r is not None and r.status in REFUSALS:
            raise Blocked('refused')
        self.page.wait_for_timeout(2000)
        self._check()
        self.opened = True

    def _ask(self, path, body=None):
        """JSON of one answer, None when there is no such address."""
        if not self.opened:
            self._open()
        for last in (False, True):
            try:
                status, text = self.page.evaluate(ASK, [API + path, body])
                self.page.wait_for_timeout(PAUSE)
            except Exception as e:
                if last:
                    self._check()
                    raise Failed('no answer') from e
                self.page.wait_for_timeout(2000)
                continue
            if status in REFUSALS:
                raise Blocked('refused')
            if status == 404:
                return None
            if status < 500:
                break
        try:
            return json.loads(text)
        except ValueError as e:
            if STOP.search(text[:3000]):
                raise Blocked('browser check') from e
            raise Failed('unexpected answer') from e

    def _items(self, path, body=None):
        data = self._ask(path, body)
        if data is None:
            return [], {}
        if not isinstance(data, dict) or not isinstance(data.get('items'), list):
            raise Failed('unexpected answer')
        return data['items'], data

    def _section_ids(self, section):
        if section not in self.ids:
            game, kind = section.split('/')
            found = self._ask(f'{GAMES}/{game}')
            kinds, _ = self._items(f'{GAMES}/{game}/game-categories') if found else ([], {})
            kind = next((c.get('id') for c in kinds if c.get('slug') == kind), None)
            if not kind:
                return None         # the section is gone, its address is looked for again once a month
            self.ids[section] = [found['id'], kind]
        return self.ids[section]

    def lots(self, section, query):
        """All lots of a section that the search finds."""
        ids = self._section_ids(section)
        if not ids:
            if section == COMMON:
                raise Failed('no common section')
            return []
        out, page = {}, {'groups': 8, 'seed': random.randrange(2 ** 32)}
        for _ in range(PAGES):
            items, data = self._items(FEED, {'filter': {'gameIds': ids[:1], 'gameCategoryIds': ids[1:], 'searchQuery': query},
                                             'page': page})
            out.update((x.get('id') or x.get('slug'), x) for x in items)
            if not data.get('hasNextPage') or not data.get('endCursor'):
                break
            page = page | {'cursor': data['endCursor']}
        return list(out.values())

    def section(self, name):
        """Address of the game's own section, '' when there is none."""
        words = re.sub('[™®©]', '', name).strip()
        # The search is literal: «Baldur's Gate 3» finds nothing while the section is «Baldurs Gate».
        short = re.sub(r"\s+(?:\d+|[IVX]+)$", '', words.split(':')[0]).strip()
        for query in dict.fromkeys((words, short)):
            games, _ = self._items(GAMES, {'filter': {'name': query}, 'page': {'size': 24}})
            slug = best_section(name, games)
            if slug:
                return slug + '/keys'
        return ''


def best_section(name, games):
    """The longest section name the game name starts with: «Helldivers» for «HELLDIVERS 2»."""
    name, found = _numbers(name) + ' ', []
    for g in games:
        label = _numbers(g.get('name'))
        kinds = {c.get('slug') for c in g.get('categories') or g.get('gameCategories') or []}
        if label and name.startswith(label + ' ') and g.get('slug') not in OTHER and 'keys' in kinds:
            found.append((len(label), g['slug']))
    return max(found)[1] if found else ''


def place(lot):
    """The section a buyer finds this lot in."""
    game, kind = ((lot.get(k) or {}).get('slug') for k in ('game', 'category'))
    path = f'{game}/{kind}'
    return path if game and kind and re.fullmatch(r'[\w-]+/[\w-]+', path) else None


def offers(app, name, lots, cap=10, also=''):
    """Confirmed gifts: the cheapest `cap` for every country and all the lots that have been sold, they show the demand."""
    rows, taken, retitle = {}, {}, t.renamer({also: name})
    for x in sorted((x for x in lots if isinstance(x.get('price'), (int, float)) and x['price'] > 0), key=lambda x: x['price']):
        seller = (x.get('seller') or {}).get('username')
        if not seller or not re.fullmatch(r'[a-f0-9]{12}-[\w-]+', x.get('slug') or ''):
            continue
        try:
            codes = countries(name, retitle(x.get('name') or ''))
        except Skip:
            continue
        for code in codes:
            lot = x['slug'].split('-')[0]
            sold = x.get('dealsCounter')
            if (lot, code) in rows or taken.get(code, 0) >= cap and not sold:
                continue
            taken[code] = taken.get(code, 0) + 1
            rows[lot, code] = dict(lot=lot, app=app, region=code, price=round(x['price'] * 100), seller=seller,
                                   url=f"{HOST}/products/{x['slug']}", title=x['name'], sales=sold, listed=x.get('createdAt'), section=place(x))
    return list(rows.values())


def check(site, app, name, section='', also=''):
    """Gifts of one game from the common Steam section and from its own one. `also` is its Russian name."""
    queries = [re.sub('[™®©]', '', x).strip() for x in (name, also) if x]
    places = [COMMON, section] if section else [COMMON]
    return offers(app, name, [lot for place in places for query in queries for lot in site.lots(place, query)], also=also)
