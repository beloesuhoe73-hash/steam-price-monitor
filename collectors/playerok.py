"""Playerok lots through a normal browser page: the site draws its lists with scripts.

The search over listings answers with titles, prices and sellers at once, so lot pages are not opened."""
import re
from urllib.parse import quote

from core import text as t
from .web import Blocked, Failed

SITE = 'Playerok'
HOST = 'https://playerok.com'
FEED = '/v1/catalog/items/category-feed'
GAMES = '/v1/catalog/games'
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
    """One open browser page. Every answer is the one the page itself asks for."""

    def __init__(self, page):
        self.page = page

    def _check(self):
        try:
            text = self.page.locator('body').inner_text(timeout=3000)
        except Exception as e:
            raise Failed('page did not load') from e
        if STOP.search(text[:1200]):
            raise Blocked('browser check')

    def _answer(self, wanted, action, timeout=20000):
        """JSON the site sends in reply to `action`."""
        try:
            with self.page.expect_response(wanted, timeout=timeout) as got:
                r = action()
                if r is not None and r.status in (401, 403, 429, 503):
                    raise Blocked('refused')
        except Blocked:
            raise
        except Exception as e:
            self._check()
            raise Failed('page did not load') from e
        if got.value.status in (401, 403, 429, 503):
            raise Blocked('refused')
        try:
            items = got.value.json()['items']
        except Exception as e:
            raise Failed('unexpected answer') from e
        if not isinstance(items, list):
            raise Failed('unexpected answer')
        return got.value.json(), items

    def lots(self, section, query):
        """([lot], everything is on the first page)."""
        def load(timeout):
            return self._answer(lambda r: FEED in r.url and r.request.method == 'POST', lambda: self.page.goto(
                f'{HOST}/{section}?searchQuery={quote(query)}', wait_until='commit', timeout=timeout), timeout)
        try:
            data, items = load(10000)
        except Failed:          # now and then the site leaves a page hanging, the second try usually opens
            self.page.wait_for_timeout(1000)
            data, items = load(20000)
        self.page.wait_for_timeout(1000)
        return items, not data.get('hasNextPage')

    def _search_box(self):
        """The search line at the top of any page. The home page is opened only when there is none."""
        box = self.page.locator('input[data-slot=search-input]:visible')
        for home in (False, True):
            try:
                if home:
                    r = self.page.goto(HOST + '/', wait_until='commit', timeout=60000)
                    if r is not None and r.status in (401, 403, 429, 503):
                        raise Blocked('refused')
                    self.page.wait_for_timeout(2000)
                elif not box.count():
                    continue
                box.first.locator('..').click(timeout=8000)
                self.page.wait_for_timeout(500)
                return box
            except Blocked:
                raise
            except Exception:
                continue
        self._check()
        raise Failed('no search box')

    def section(self, name):
        """Address of the game's own section, '' when there is none."""
        words = re.sub('[™®©]', '', name).strip()
        # The search is literal: «Baldur's Gate 3» finds nothing while the section is «Baldurs Gate».
        short = re.sub(r"\s+(?:\d+|[IVX]+)$", '', words.split(':')[0]).strip()
        box = self._search_box()
        for query in dict.fromkeys((words, short)):
            _, games = self._answer(lambda r: r.url.endswith(GAMES) and query in _asked(r),
                                    lambda: box.last.fill(query, timeout=5000))
            slug = best_section(name, games)
            if slug:
                return slug + '/keys'
        return ''


def _asked(response):
    try:
        return response.request.post_data_json['filter'].get('name') or ''
    except Exception:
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


def offers(app, name, lots, cap=10):
    """Confirmed gifts: the cheapest `cap` for every country and all the lots that have been sold, they show the demand."""
    rows, taken = {}, {}
    for x in sorted((x for x in lots if isinstance(x.get('price'), (int, float)) and x['price'] > 0), key=lambda x: x['price']):
        seller = (x.get('seller') or {}).get('username')
        if not seller or not re.fullmatch(r'[a-f0-9]{12}-[\w-]+', x.get('slug') or ''):
            continue
        try:
            codes = countries(name, x.get('name') or '')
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


def search(site, section, query):
    """Lots of one section. A page shows 48 lots at most, so a long list is asked again for gifts only."""
    lots, complete = site.lots(section, query)
    for word in () if complete else ('gift', 'подарок', 'подарком'):       # the search does not join the forms of a word
        lots = lots + site.lots(section, f'{query} {word}')[0]
    return lots


def check(site, app, name, section=''):
    """Gifts of one game from the common Steam section and from its own one."""
    query = re.sub('[™®©]', '', name).strip()
    return offers(app, name, search(site, COMMON, query) + (search(site, section, query) if section else []))
