import json
import re
import time
from types import SimpleNamespace

import pytest

import run
from collectors import reference
from collectors.suppliers import gengine, skyziro
from collectors.web import Blocked, Failed, proxy_url
from core import calc, store
from dashboard import build

NOW = time.time()


@pytest.fixture
def db(tmp_path):
    base = store.connect(tmp_path / 'm.sqlite')
    store.put(base, 'rates', {'RUB': 1, 'USD': 80, 'KZT': .16})
    return base


def data(**names):
    return SimpleNamespace(names=names or {'1': 'Example Game', '2': 'Other'}, mine={'1'}, top={'1': 5}, hot={'1'}, also={}, listings=[
        {'ggsel': '10', 'appid': '1', 'game': 'Example Game', 'edition': ''}], ggsel={}, sections={}, archive=[])


def sell(db, site, prices, app='1', region='RU', now=NOW, **more):
    store.replace_offers(db, site, 'app=? AND region=?', (app, region), [
        dict(lot=f'{site}{app}{region}{i}', app=app, region=region, price=p * 100, seller=f's{i}', url='https://x.test/1',
             title='t', **more) for i, p in enumerate(prices)], now)


def cost(db, app='1', now=NOW, **usd):
    store.save_cost(db, 'SkyZiro', [(app, 'main', 'Example Game', True, usd)], now)


def rows(db):
    return {(r['app'], r['site'], r['region']): r for r in calc.collect(db, data().names, {'1'}, {'1': 5})['rows']}


def test_playerok_link_opens_the_section_of_the_lot(db):
    """An older lot has no section yet, then the own section of the game is used."""
    cost(db, RU=5, KZ=5, BY=5)
    store.put(db, 'Playerok:sections', {'1': ['example/keys', NOW]})
    sell(db, 'Playerok', [900], section='steam/games')
    sell(db, 'Playerok', [900], region='KZ')
    sell(db, 'GGsel', [900], region='BY')
    found = rows(db)
    assert [found['1', site, r]['section'] for site, r in (('Playerok', 'RU'), ('Playerok', 'KZ'), ('GGsel', 'BY'))] == [
        'steam/games', 'example/keys', None]


def test_old_base_gets_the_section_column(tmp_path):
    base = store.connect(tmp_path / 'old.sqlite')
    base.execute('ALTER TABLE offers DROP COLUMN section')
    base.close()
    base = store.connect(tmp_path / 'old.sqlite')
    sell(base, 'Playerok', [900], section='steam/games')
    assert base.execute('SELECT section FROM offers').fetchall() == [('steam/games',)]


def test_lonely_high_price_is_not_an_opportunity(db):
    """One site sells the same gift many times cheaper."""
    cost(db, RU=2)
    sell(db, 'FunPay', [2000, 2100, 2200])
    sell(db, 'GGsel', [100])
    assert rows(db)['1', 'FunPay', 'RU']['trust'] == 'check'


def test_inflated_lot_without_comparison_is_checked(db):
    """One or two sellers far above the supplier price."""
    cost(db, RU=10)
    sell(db, 'FunPay', [4500, 4600])
    assert rows(db)['1', 'FunPay', 'RU']['trust'] == 'check'


def test_three_sellers_are_a_market(db):
    cost(db, RU=10)
    sell(db, 'GGsel', [1300, 1310, 1350])
    r = rows(db)['1', 'GGsel', 'RU']
    assert (r['trust'], r['price'], r['next'], r['sellers']) == ('good', 1300, 1310, 3)


def test_old_offers_and_missing_costs_are_left_out(db):
    cost(db, RU=10)
    sell(db, 'GGsel', [1300], now=NOW - 40 * 3600)
    sell(db, 'GGsel', [500], app='2')
    assert rows(db) == {}


def test_cheapest_supplier_and_worldwide_price(db):
    cost(db, RU=10, KZ=8)
    store.save_cost(db, 'G-Engine', [('1', 'g', 'Example Game', True, {'WW': 9})], NOW)
    sell(db, 'GGsel', [1300, 1310, 1350])
    sell(db, 'GGsel', [1300, 1310, 1350], region='KZ')
    ru, kz = rows(db)['1', 'GGsel', 'RU'], rows(db)['1', 'GGsel', 'KZ']
    assert (ru['supplier'], ru['world'], ru['others']) == ('G-Engine', True, [['SkyZiro', 10]])
    assert (kz['supplier'], kz['world'], kz['others']) == ('SkyZiro', False, [['G-Engine', 9]])


def test_worldwide_price_far_below_the_local_one_is_checked(db):
    """The worldwide gift may not reach a country with much higher prices."""
    cost(db, UA=30)
    store.save_cost(db, 'G-Engine', [('1', 'g', 'Example Game', True, {'WW': 10})], NOW)
    sell(db, 'GGsel', [3000, 3100, 3200], region='UA')
    assert rows(db)['1', 'GGsel', 'UA']['trust'] == 'check'


def test_plain_edition_wins_over_the_one_marked_as_main(db):
    """A supplier marks a cut or a deluxe edition as main."""
    store.save_cost(db, 'SkyZiro', [('1', 'a', 'Example Game Part One', True, {'RU': 1}),
                                    ('1', 'b', 'Example Game', False, {'RU': 10}),
                                    ('2', 'c', 'Other Deluxe Edition', True, {'RU': 10})], NOW)
    sell(db, 'GGsel', [1300, 1310, 1350])
    sell(db, 'GGsel', [1300, 1310, 1350], app='2')
    got = rows(db)
    assert got['1', 'GGsel', 'RU']['usd'] == 10 and got['1', 'GGsel', 'RU']['trust'] == 'good'
    assert got['2', 'GGsel', 'RU']['trust'] == 'check'


def test_closed_country_and_unknown_edition(db):
    store.save_cost(db, 'G-Engine', [('1', 'g', 'Example Game', True, {'WW': 9, 'RU': None}), ('2', 'g', '', True, {'WW': 1})], NOW)
    for app, region in (('1', 'RU'), ('1', 'KZ'), ('2', 'RU')):
        sell(db, 'GGsel', [1300, 1310, 1350], app=app, region=region)
    got = rows(db)
    assert ('1', 'GGsel', 'RU') not in got and got['1', 'GGsel', 'KZ']['trust'] == 'good'
    assert got['2', 'GGsel', 'RU']['trust'] == 'check'
    # A confirmed price wins over a cheaper unknown one.
    store.save_cost(db, 'SkyZiro', [('2', 'main', 'Other', True, {'RU': 10})], NOW)
    assert rows(db)['2', 'GGsel', 'RU']['supplier'] == 'SkyZiro'


def test_country_closed_by_the_supplier(db):
    """A worldwide gift is not trusted where a supplier with country prices does not sell the game."""
    cost(db, KZ=10)
    store.save_cost(db, 'G-Engine', [('1', 'g', 'Example Game', True, {'WW': 9})], NOW)
    sell(db, 'GGsel', [1300, 1310, 1350])
    r = rows(db)['1', 'GGsel', 'RU']
    assert (r['trust'], r['why']) == ('check', 'поставщик не продаёт игру в эту страну')


def test_live_supplier_goes_before_the_archive(db):
    cost(db, RU=10)
    store.save_cost(db, 'G-Engine' + calc.ARCHIVE, [('1', 'g', 'Example Game', True, {'WW': 9})], NOW)
    sell(db, 'GGsel', [1300, 1310, 1350])
    assert rows(db)['1', 'GGsel', 'RU']['supplier'] == 'SkyZiro'


def test_saved_lots_of_other_games_are_dropped_once(db):
    d = data()
    for lot, title in (('1', 'Example Game Breakpoint | Steam Gift | РФ'), ('2', 'Example Game | Steam Gift | РФ'),
                       ('3', 'The Longest Example Game | Steam Gift | РФ')):
        store.replace_offers(db, 'Playerok', 'lot=?', (lot,), [dict(lot=lot, app='1', region='RU', price=1, seller='s', url='', title=title)])
    run.seed(db, d)
    assert [x for x, in db.execute('SELECT lot FROM offers')] == ['2']



def test_supplier_price_older_than_a_week_is_ignored(db):
    cost(db, RU=1, now=NOW - 8 * 86400)
    sell(db, 'GGsel', [1300, 1310, 1350])
    assert rows(db) == {}


def test_sale_is_seen_from_supplier_history(db):
    cost(db, RU=20, now=NOW - 86400)
    cost(db, RU=8)
    sell(db, 'GGsel', [1300, 1310, 1350])
    assert rows(db)['1', 'GGsel', 'RU']['sale'] == 60


def test_demand_uses_listing_age(db):
    cost(db, RU=10)
    day = time.strftime('%Y-%m-%d', time.gmtime(NOW - 10 * 86400))
    sell(db, 'GGsel', [1300], sales=50, listed=day)
    assert calc.collect(db, data().names)['games']['1']['day'] == pytest.approx(5, rel=.15)


def test_demand_of_every_site(db):
    """Deals of a Playerok lot count once for all its countries. No data is not the same as no sales."""
    cost(db, RU=10, KZ=10)
    day = time.strftime('%Y-%m-%dT00:00:00Z', time.gmtime(NOW - 10 * 86400))
    lots = [dict(lot='a', app='1', region=r, price=130000, seller='s', url='', title='t', sales=20, listed=day) for r in ('RU', 'KZ')]
    store.replace_offers(db, 'Playerok', 'app=?', ('1',), lots, NOW)
    sell(db, 'FunPay', [1300])
    game = calc.collect(db, data().names)['games']['1']
    assert game['sold'] == {'Playerok': pytest.approx(2, rel=.15)} and game['day'] == game['sold']['Playerok']
    sell(db, 'GGsel', [1300], sales=0)
    assert calc.collect(db, data().names)['games']['1']['sold']['GGsel'] == 0
    store.snapshot(db, '2026-12-25', NOW - 3600)
    assert db.execute('SELECT lot, total FROM sales ORDER BY 1').fetchall() == [('GGsel1RU0', 0), ('a', 20)]


def steam(db, final, app='1', cc='RU'):
    with db:
        db.execute('REPLACE INTO steam VALUES(?,?,?,?,?,?,?)', (app, cc, final and final * 100, final and final * 100, 0 if final else None,
                                                                'RUB' if final else None, NOW))


def test_game_missing_from_the_local_steam(db):
    """A worldwide price proves nothing there, a price for this very country does."""
    store.save_cost(db, 'G-Engine', [('1', 'g', 'Example Game', True, {'WW': 10})], NOW)
    sell(db, 'GGsel', [1300, 1310, 1350])
    assert rows(db)['1', 'GGsel', 'RU']['trust'] == 'good'
    steam(db, None)
    assert rows(db)['1', 'GGsel', 'RU']['trust'] == 'check'
    cost(db, RU=10.5)
    r = rows(db)['1', 'GGsel', 'RU']
    assert (r['supplier'], r['usd'], r['others']) == ('SkyZiro', 10.5, [['G-Engine', 10]]) and r['trust'] == 'fair' and 'поставщик' in r['why']


@pytest.mark.parametrize('price, level', [(1300, 'good'), (1000, 'fair'), (900, 'check')])
def test_market_dearer_than_steam(db, price, level):
    cost(db, RU=10)
    steam(db, price)
    sell(db, 'GGsel', [1300, 1310, 1350])
    assert rows(db)['1', 'GGsel', 'RU']['trust'] == level


def test_many_sellers_with_an_absurd_price(db):
    cost(db, RU=2.5, KZ=2.5)
    sell(db, 'FunPay', [3299, 5295, 7480])
    assert rows(db)['1', 'FunPay', 'RU']['trust'] == 'check'
    sell(db, 'FunPay', [550, 560, 570])
    assert rows(db)['1', 'FunPay', 'RU']['trust'] == 'good'
    sell(db, 'FunPay', [250, 260, 270], region='KZ')
    got = rows(db)
    assert got['1', 'FunPay', 'RU']['trust'] == 'check' and got['1', 'FunPay', 'KZ']['trust'] == 'good'


def test_queue_order(db):
    with db:
        db.executemany('INSERT INTO targets(site,key,app,tried) VALUES(?,?,?,?)', [
            ('GGsel', 'hot', '1', NOW - 3 * 3600), ('GGsel', 'fresh', '1', NOW - 60),
            ('GGsel', 'empty', '2', NOW - 40 * 3600), ('GGsel', 'never', '3', 0)])
    assert [k for k, _ in store.due(db, 'GGsel', {'1'}, 10, (2, 12, 72))] == ['hot', 'never']
    with db:
        db.executemany('INSERT INTO targets(site,key,app) VALUES(?,?,?)', [('GGsel', f'hot{i}', '1') for i in range(9)])
    assert 'never' in [k for k, _ in store.due(db, 'GGsel', {'1'}, 6, (2, 12, 72))]


def args(**more):
    return SimpleNamespace(**{'ggsel': 10, 'ggsel_search': 10, 'ggsel_search_minutes': 1, 'ggsel_threads': 2, 'funpay': 10, 'funpay_pause': 0, 'playerok': 0, 'minutes': 1, **more})


def found(lot, name, price, sold=0):
    return dict(id_goods=lot, name=name, price_wmr=price, cnt_sell=sold, is_active=True, sort=[lot])


def keys(db):
    return {k for k, in db.execute("SELECT key FROM targets WHERE site='GGsel'")}


def test_ggsel_search_adds_cards_and_notices_new_prices(db, monkeypatch):
    d = data()
    d.ggsel = {'5': '1'}
    d.names = {'1': 'Example Game'}
    run.seed(db, d)
    shelf = [found(5, 'Example Game Steam Gift', 900), found(6, 'Example Game Steam Gift Россия', 800),
             found(7, 'Example Game Deluxe Edition Steam Gift', 100), found(8, 'Example Game 2 Steam Gift', 90)]
    whole = [True]
    monkeypatch.setattr(run.ggsel, 'search', lambda name, pages: (shelf, whole[0]))

    def again():
        with db:
            db.execute("UPDATE targets SET tried=0 WHERE site='GGsel search'")
        return run.run_ggsel_search(db, d, args())
    assert again() == (1, 2, 0) and keys(db) == {'5', '6'}
    for key in keys(db):
        store.finish_target(db, 'GGsel', key, '1', 'priced', True)
    tried = lambda: dict(db.execute("SELECT key, tried>0 FROM targets WHERE site='GGsel'").fetchall())
    again()
    assert tried() == {'5': 1, '6': 1}
    shelf[1]['price_wmr'] = 700
    again()
    assert tried() == {'5': 1, '6': 0}
    # Not on the first pages: the card may still be there. Not in the whole answer: it is gone. The typed list stays.
    shelf.clear()
    whole[0] = False
    again()
    assert keys(db) == {'5', '6'}
    whole[0] = True
    again()
    assert keys(db) == {'5'}


def test_ggsel_search_stops_when_refused(db, monkeypatch):
    def no(name, pages):
        raise Blocked('x')
    monkeypatch.setattr(run.ggsel, 'search', no)
    d = data()
    d.ggsel = {'5': '1'}
    run.seed(db, d)
    assert run.run_ggsel_search(db, d, args())[3] == run.REFUSED and keys(db) == {'5'}


def test_playerok_queue_starts_again_once_and_keeps_prices(db):
    d = data()
    run.seed(db, d)
    sell(db, 'Playerok', [700])
    store.finish_target(db, 'Playerok', '1', '1', 'priced', True)
    run.seed(db, d)
    assert db.execute("SELECT ok>0 FROM targets WHERE key='1'").fetchone()[0]
    store.put(db, 'playerok search', 0)
    run.seed(db, d)
    assert db.execute("SELECT ok, state FROM targets WHERE key='1'").fetchone() == (0, 'new')
    assert db.execute('SELECT count(*) FROM offers').fetchone()[0] == 1


def test_games_with_a_russian_name_are_asked_about_again_once(db):
    d = data()
    run.seed(db, d)
    for app in ('1', '2'):
        store.finish_target(db, 'Playerok', app, app, 'nothing suitable', True)
    store.put(db, 'Playerok:sections', {'1': ['', NOW], '2': ['x/keys', NOW]})
    store.put(db, 'playerok search', 2)
    d.also = {'1': 'Пример игры'}
    run.seed(db, d)
    states = lambda: dict(db.execute("SELECT app, state FROM targets WHERE site='Playerok'").fetchall())
    assert states() == {'1': 'new', '2': 'nothing suitable'} and set(store.get(db, 'Playerok:sections')) == {'2'}
    store.finish_target(db, 'Playerok', '1', '1', 'priced', True)
    run.seed(db, d)
    assert states()['1'] == 'priced'


@pytest.mark.parametrize('ru, kz, sure', [(3360, 3360, True), (2400, 3360, False), (3360, None, False)])
def test_edition_with_another_title_is_confirmed_by_the_steam_price(db, ru, kz, sure):
    """«Crimson Desert Enhanced» costs as much as the plain game in Steam. One matching country may be a coincidence."""
    for supplier, usd in (('SkyZiro', {'RU': 42, 'KZ': 42}), ('G-Engine', {'WW': 41})):
        store.save_cost(db, supplier, [('1', 'main', 'Example Game Enhanced', True, usd), ('1', 'x', 'Example Game Deluxe Edition', False, usd)], NOW)
    store.put(db, 'rates', {'USD': 80, 'RUB': 1})
    db.executemany('REPLACE INTO steam VALUES(?,?,?,?,?,?,?)', [
        ('1', cc, x * 100, x * 100, 0, 'RUB', NOW) for cc, x in (('RU', ru), ('KZ', kz)) if x])
    got = calc.supplier_prices(db, {'1': 'Example Game'}, NOW)[0]['1']
    assert {name: ok for name, ok, _ in got} == {'SkyZiro': sure, 'G-Engine': sure}


class FakeBrowser:
    """Stands for playwright, its browser and its page."""
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def __getattr__(self, name):
        return self if name == 'chromium' else lambda *a, **k: self


@pytest.mark.parametrize('bad, expected', [(None, (30, 30, 0)), (Failed, None), (Blocked, None)])
def test_playerok_tabs_share_one_queue(db, monkeypatch, bad, expected):
    d = data(**{str(i): f'Game {i}' for i in range(30)})
    run.seed(db, d)
    monkeypatch.setattr('playwright.sync_api.sync_playwright', FakeBrowser)
    monkeypatch.setattr(run.playerok.Site, 'section', lambda self, name: 'x/keys')
    seen = []

    def check(site, app, name, section, also):
        seen.append(app)
        time.sleep(.002)
        if bad:
            raise bad('x')
        return [dict(lot='l' + app, app=app, region='RU', price=100, seller='s', url='', title=name)]
    monkeypatch.setattr(run.playerok, 'check', check)
    a = args(playerok=100, playerok_minutes=1, playerok_tabs=2)
    if bad is Failed:
        with pytest.raises(Failed):
            run.run_playerok(db, d, a)
        assert len(seen) <= 10
    elif bad is Blocked:
        assert run.run_playerok(db, d, a)[3] == run.REFUSED and len(seen) <= 2
    else:
        assert run.run_playerok(db, d, a) == expected
        assert sorted(seen) == sorted(d.names) and len(store.get(db, 'Playerok:sections')) == 30
        assert db.execute('SELECT count(*) FROM offers').fetchone()[0] == 30


def test_playerok_goes_on_after_a_stuck_page(db, monkeypatch):
    from playwright.sync_api import TimeoutError as Stuck
    d = data(**{str(i): f'Game {i}' for i in range(20)})
    run.seed(db, d)
    monkeypatch.setattr('playwright.sync_api.sync_playwright', FakeBrowser)
    monkeypatch.setattr(run.playerok.Site, 'section', lambda self, name: '')

    def check(site, app, name, section, also):
        if app in ('3', '9'):
            raise Stuck('30000ms exceeded')
        return []
    monkeypatch.setattr(run.playerok, 'check', check)
    assert run.run_playerok(db, d, args(playerok=100, playerok_minutes=1, playerok_tabs=2)) == (20, 0, 2)


def test_playerok_page_without_a_body_is_a_failure():
    class Page:
        def locator(self, css):
            return self

        def inner_text(self, timeout):
            raise RuntimeError('timeout')
    with pytest.raises(Failed):
        run.playerok.Site(Page())._check()


def test_refusal_keeps_what_was_collected(db, monkeypatch):
    d = data()
    d.ggsel = {'5': '1', '6': '1'}
    run.seed(db, d)
    sell(db, 'GGsel', [700])
    monkeypatch.setattr(run.time, 'sleep', lambda s: None)

    def refuse(key):
        raise Blocked
    monkeypatch.setattr(run.ggsel, 'fetch', refuse)
    assert run.run_ggsel(db, d, args())[3] == run.REFUSED
    assert db.execute('SELECT count(*) FROM offers').fetchone()[0] == 1


def test_error_keeps_the_price_but_unsuitable_card_removes_it(db, monkeypatch):
    d = data()
    d.ggsel = {'5': '1'}
    monkeypatch.setattr(run.time, 'sleep', lambda s: None)

    def fail(key):
        raise Failed('x')
    for fetch, left in ((fail, 1), (lambda key: {'retval': 0, 'product': {'id': 5, 'is_available': 0}}, 0)):
        with db:
            db.execute('DELETE FROM targets')
        run.seed(db, d)
        store.replace_offers(db, 'GGsel', 'lot=?', ('5',), [dict(lot='5', app='1', region='RU', price=1, seller='s', url='', title='')])
        monkeypatch.setattr(run.ggsel, 'fetch', fetch)
        run.run_ggsel(db, d, args())
        assert db.execute('SELECT count(*) FROM offers').fetchone()[0] == left


def test_supplier_pages(monkeypatch):
    def reply(url, **kw):
        assert kw['headers'] == {'Authorization': 'Bearer secret'} and 'secret' not in url
        page = int(re.search(r'page=(\d+)', url)[1])
        items = [{'app_id': page, 'editions': None if page == 2 else [
            {'sub_id': 5, 'name': 'Game', 'is_primary': True, 'regions': [
                {'region': 'RU', 'available': True, 'price': 2.5}, {'region': 'KZ', 'available': False, 'price': 1}]}]}]
        return {'status': 'SUCCESS', 'data': {'items': items, 'totalPages': 2, 'server_time': 'now', 'removed_app_ids': [9]}}
    monkeypatch.setattr('collectors.suppliers.fetch_json', reply)
    monkeypatch.setattr('collectors.suppliers.time.sleep', lambda s: None)
    pages = list(skyziro('secret'))
    assert pages[0] == ([('1', '5', 'Game', True, {'RU': 2.5})], 'now', ['9']) and pages[1][0] == []


def gengine_item(app, name='Game', price=9, closed=(), **more):
    return {'id': app, 'name': name, 'type': 'game', 'excluded_regions': [{'cc': c, 'name': c, 'flag_url': ''} for c in closed],
            'packages': [{'id': app * 10, 'name': name, 'apps': [],
                          'prices': [{'zone': 'global', 'currency': 'usd', 'price': price}] if price else []}], **more}


def test_gengine_pages(monkeypatch):
    def reply(url, **kw):
        assert kw['headers'] == {'X-API-Key': 'secret'} and kw['proxy'] == 'h:1:u:p' and 'secret' not in url
        items = [[gengine_item(1, closed=['RU', 'BY']), gengine_item(2, price=None)], [gengine_item(3, closed=['KG'])]]
        items = items[int(re.search(r'offset=(\d+)', url)[1]) // 100]
        items[0]['packages'].append({'id': 5, 'name': 'Game Upgrade', 'prices': [{'zone': 'global', 'currency': 'usd', 'price': 1}]})
        return {'total': 103, 'items': items + [gengine_item(100 + i) for i in range(98 if len(items) == 2 else 2)]}
    monkeypatch.setattr('collectors.suppliers.fetch_json', reply)
    monkeypatch.setattr('collectors.suppliers.time.sleep', lambda s: None)
    with pytest.raises(Failed):
        list(gengine('secret'))
    monkeypatch.setenv('GENGINE_PROXY', 'h:1:u:p')
    first, second = [rows for rows, _, _ in gengine('secret')]
    assert first[:3] == [('1', '10', 'Game', True, {'WW': 9, 'BY': None, 'RU': None}),
                         ('1', '5', 'Game Upgrade', False, {'WW': 1, 'BY': None, 'RU': None}), ('2', '20', 'Game', True, {})]
    assert second[0] == ('3', '30', 'Game', True, {'WW': 9, 'CIS': None, 'KG': None})


def test_gengine_incomplete_catalogue(monkeypatch):
    monkeypatch.setenv('GENGINE_PROXY', 'h:1')
    monkeypatch.setattr('collectors.suppliers.fetch_json', lambda url, **kw: {'total': 90, 'items': [gengine_item(1)]})
    with pytest.raises(Failed):
        list(gengine('secret'))


def test_proxy_address():
    assert proxy_url(' 1.2.3.4:80:me:p@s:/s\n') == 'http://me:p%40s%3A%2Fs@1.2.3.4:80'
    assert proxy_url('1.2.3.4:80') == 'http://1.2.3.4:80'
    assert proxy_url('http://me:x@1.2.3.4:80') == 'http://me:x@1.2.3.4:80'


def test_supplier_replaces_the_archive(db, monkeypatch):
    store.save_cost(db, 'SkyZiro' + run.ARCHIVE, [('1', 'archive', 'Game', True, {'RU': 1})])
    store.save_cost(db, 'G-Engine' + run.ARCHIVE, [('1', 'archive', 'Game', True, {'WW': 1})])
    monkeypatch.setitem(run.SUPPLIERS, 'SkyZiro', (lambda key, since: [([('1', '5', 'Game', True, {'RU': 2.5})], 'now', [])], 'KEY'))
    monkeypatch.setenv('KEY', 'x')
    run.run_supplier('SkyZiro')(db, None, None)
    assert db.execute('SELECT supplier FROM cost ORDER BY 1').fetchall() == [('G-Engine' + run.ARCHIVE,), ('SkyZiro',)]


def test_health_reports_a_sharp_drop(db):
    store.put(db, 'best:GGsel', 500)
    store.put(db, 'best:GGsel:at', time.time())
    assert any('GGsel' in p for p in run.health(db)[0]) and run.health(db)[1]


def test_page_profit_and_safety(db, tmp_path):
    """The page is opened in a browser: numbers, fees and hostile titles."""
    api = pytest.importorskip('playwright.sync_api')
    cost(db, RU=10)
    sell(db, 'GGsel', [1300, 1310, 1350])
    d = data()
    d.names = {'1': '</script><img src=x onerror=window.hacked=1>'}
    db.execute('UPDATE cost SET edition=?', (d.names['1'],))
    build.write(db, d, tmp_path / 'index.html')
    with api.sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome')
        page = browser.new_page()
        errors = []
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.goto((tmp_path / 'index.html').as_uri())
        got = page.evaluate('calc(D.rows[0])')
        # 1299 * (1 - 7.7%) * (1 - 0.1%) - reserve 2% - 10 * 80 * 1.02
        assert got['net'] == pytest.approx(1299 * (.923 * .999 - .02) - 816)
        assert got['zero'] == pytest.approx(816 / .902077) and got['pass']
        # Every ruble of the price is explained, and the name opens the lots of the marketplace.
        assert page.evaluate('costs(calc(D.rows[0])).reduce((s,x)=>s+x[2],0)') == pytest.approx(1299 - got['net'])
        assert [x[0] for x in page.evaluate('costs(calc(D.rows[0]))')] == [
            'Себестоимость', 'Комиссия GGsel', 'Платёжный сервис', 'Вывод денег', 'Резерв на возвраты']
        assert page.evaluate("results('GGsel','SPORE™ - A&B')") == 'https://ggsel.net/search/SPORE%20%2D%20A%26B'
        assert page.evaluate("results('FunPay','Rust','1053')") == 'https://funpay.com/lots/1053/'
        # The first screen: the country and site map leads to the list of positions.
        assert page.locator('.game .place.yes').count() == 1 and page.locator('.game .place').count() == 3
        page.get_by_role('button', name='Все страны и поставщики').click()
        assert '$10.00' in page.locator('.game table').inner_text()
        page.get_by_role('button', name='GGsel, Россия: 1, показать').click()
        assert page.get_by_role('tab', name='Что продавать').get_attribute('aria-selected') == 'true'
        page.locator('#settings summary').click()
        page.get_by_label('Налог, % от цены').fill('40')
        assert not page.evaluate('calc(D.rows[0]).pass')
        for name in ('Проверить', 'Мои товары', 'Поставщики', 'Изменения цен', 'Состояние сбора', 'Куда заходить'):
            page.get_by_role('tab', name=name).click()
        page.get_by_role('button', name='Вернуть исходные').click()
        page.get_by_role('tab', name='Что продавать').click()
        page.get_by_role('button', name='Таблица').click()
        assert page.locator('tbody .geo-row').count() == 1
        page.locator('[data-sort=buy]').click()
        assert page.locator('th[aria-sort=ascending]').inner_text().startswith('Себестоимость')
        page.get_by_label('Чистая прибыль от, ₽').fill('100000')
        assert page.locator('tbody .geo-row').count() == 0
        page.get_by_role('button', name='Сбросить фильтры').click()
        assert page.locator('tbody .geo-row').count() == 1
        assert not errors and page.evaluate('window.hacked') is None
        browser.close()


def test_any_profit_counts_and_every_expense_is_shown(db, tmp_path):
    """There is no goal: one ruble left after all expenses is a profit, and a goal saved in the browser is forgotten."""
    api = pytest.importorskip('playwright.sync_api')
    for app, usd in (('1', 11.4), ('2', 11.6)):
        cost(db, app=app, RU=usd)
        sell(db, 'GGsel', [1041, 1050, 1060], app=app)
    build.write(db, data(), tmp_path / 'index.html')
    with api.sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome')
        page = browser.new_page()
        errors = []
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.goto((tmp_path / 'index.html').as_uri())
        page.evaluate("localStorage.setItem('elcom3',JSON.stringify({costs:{min_margin:10,min_profit:20,risk:2}}))")
        page.reload()
        tiles = page.locator('.game .place:has(.spend)').all_inner_texts()
        assert len(tiles) == 2 and '✓ в плюс' in tiles[0] and 'в убыток' in tiles[1]
        for words in ('Цена продажи', '1 040 ₽', 'Себестоимость', '−930 ₽', 'Комиссия GGsel', 'Платёжный сервис', 'Вывод денег', 'Резерв на возвраты', 'Чистая прибыль', '+8 ₽'):
            assert words in tiles[0].replace('\xa0', ' '), words
        assert 'цел' not in page.locator('main').inner_text().lower() and page.locator('#fields input').count() == 9
        assert not errors
        browser.close()


def test_hidden_doubtful_country_does_not_lift_the_game(db, tmp_path):
    api = pytest.importorskip('playwright.sync_api')
    cost(db, app='1', RU=10, KZ=10)
    cost(db, app='2', RU=10)
    db.execute("UPDATE cost SET edition='Other' WHERE app='2'")
    sell(db, 'GGsel', [1000, 1010, 1050], app='1')
    sell(db, 'GGsel', [9000], app='1', region='KZ')
    sell(db, 'GGsel', [1200, 1210, 1250], app='2')
    build.write(db, data(), tmp_path / 'index.html')
    with api.sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome')
        page = browser.new_page()
        page.goto((tmp_path / 'index.html').as_uri())
        page.get_by_role('tab', name='Что продавать').click()
        assert page.locator('.item h3').all_inner_texts() == ['Other', 'Example Game']
        browser.close()


def test_every_profitable_country_is_in_sight_by_profit(db, tmp_path):
    """No country goes first by itself, and a lone seller abroad is marked but not hidden."""
    api = pytest.importorskip('playwright.sync_api')
    regions = ('RU', 'KZ', 'TR', 'CN', 'IN', 'US', 'EU', 'AR', 'BR')
    cost(db, **{r: 10 for r in regions})
    for i, region in enumerate(regions):
        price = 1100 + 10 * i
        sell(db, 'GGsel', [price] if region == 'EU' else [price, price + 5, price + 9], region=region)
    build.write(db, data(), tmp_path / 'index.html')
    store.put(db, 'top sellers', {'RU': [[2, '1', 'Example Game']], 'WW': []})
    store.put(db, 'top sellers:at', NOW)
    build.write(db, data(), tmp_path / 'index.html')
    with api.sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome')
        page = browser.new_page()
        errors = []
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.goto((tmp_path / 'index.html').as_uri())
        want = ['Бразилия', 'Аргентина', 'Европа !', 'США', 'Индия', 'Китай', 'Турция', 'Казахстан', 'Россия']
        first = lambda place: [x.split('\n')[0].strip() for x in page.locator(place).all_inner_texts()]
        assert first('.game .place .geo') == want
        page.locator('.game .place .geo', has_text='Турция').click()
        assert 'GGsel · Турция' in page.locator('.game .place').first.inner_text()
        page.get_by_role('button', name='Все страны и поставщики').click()
        assert [x.split()[0] for x in first('.game tbody tr')[:2]] == ['Бразилия', 'Аргентина'] and page.locator('.game tbody tr').count() == 9
        page.get_by_role('tab', name='Что продавать').click()
        assert first('.item .geo[aria-pressed]') == want and 'Бразилия · цена продажи' in page.locator('.item').inner_text()
        page.get_by_role('button', name='Таблица').click()
        assert page.locator('.geo-row').count() == 9
        page.get_by_role('tab', name='Лидеры Steam').click()
        text = page.locator('tbody tr').inner_text()
        assert 'Бразилия' in text and 'Ещё 8 стран с прибылью: Аргентина' in text and 'Россия' in text and not errors
        browser.close()


def test_countries_of_a_game_in_one_block(db, tmp_path):
    """Profitable countries are in sight, the others open with a button, in the table and in a card."""
    api = pytest.importorskip('playwright.sync_api')
    cost(db, RU=10, KZ=10, UA=30)
    for region in ('RU', 'KZ', 'UA'):
        sell(db, 'GGsel', [1300, 1310, 1350], region=region)
    build.write(db, data(), tmp_path / 'index.html')
    with api.sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome')
        page = browser.new_page()
        errors = []
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.goto((tmp_path / 'index.html').as_uri())
        page.get_by_role('tab', name='Что продавать').click()
        assert page.locator('.item').count() == 1 and page.locator('.geo[aria-pressed]').count() == 2
        page.get_by_role('button', name='Остальные страны (1): в убыток 1').click()
        page.get_by_role('button', name='Украина').click()
        assert 'Украина · цена продажи' in page.locator('.item').inner_text() and '−' in page.locator('.money b.bad').inner_text()
        page.get_by_role('button', name='Таблица').click()
        assert page.locator('.group').count() == 1 and page.locator('.geo-row').count() == 2
        rest = page.get_by_role('button', name='Остальные страны (1): в убыток 1')
        rest.click()
        assert page.locator('.geo-row').count() == 3 and 'в убыток' in page.locator('.geo-row').last.inner_text()
        rest.click()
        assert page.locator('.geo-row').count() == 2 and not errors
        browser.close()


def steam_answer(url):
    """130 places of the store page: a free game, a bundle of two and a repeated game among them."""
    start = int(url.split('start=')[1].split('&')[0])
    row = lambda n: (f'<a href="https://store.steampowered.com/app/{n}/" data-ds-appid="{"1,2" if n == 5 else 1002 if n == 7 else 1000 + n}">'
                     f'<span class="title">Tom &amp; Jerry {n}</span><div data-price-final="{0 if n == 1 else 500}"></div></a>')
    return {'results_html': '\n'.join(row(n) for n in range(start + 1, min(start + 100, 130) + 1))}


def test_steam_leaders_without_free_games_and_hardware(monkeypatch):
    monkeypatch.setattr(reference.time, 'sleep', lambda s: None)
    monkeypatch.setattr(reference, 'fetch_json', lambda url: steam_answer(url))
    got = reference.leaders('topsellers')
    assert got[0] == [2, '1002', 'Tom & Jerry 2'] and got[-1] == [130, '1130', 'Tom & Jerry 130']
    assert len(got) == 127 and not {1, 5, 7} & {x[0] for x in got}
    for bad in ({}, {'results_html': ''}, None):
        monkeypatch.setattr(reference, 'fetch_json', lambda url: bad)
        with pytest.raises(Failed):
            reference.leaders('topsellers')


def test_leaders_survive_a_failure_of_steam(db, monkeypatch):
    monkeypatch.setattr(reference, 'rates', lambda: {'USD': 80})
    monkeypatch.setattr(reference, 'steam_prices', lambda apps, cc: {})
    monkeypatch.setattr(reference.time, 'sleep', lambda s: None)
    monkeypatch.setattr(reference, 'fetch_json', steam_answer)
    run.run_reference(db, None, None)
    kept = store.get(db, 'top sellers')
    assert set(kept) == {'RU', 'WW'}
    store.put(db, 'top sellers:at', 0)
    monkeypatch.setattr(reference, 'fetch_json', lambda url: {})
    run.run_reference(db, None, None)
    assert store.get(db, 'top sellers') == kept


def test_leaders_page(db, tmp_path):
    api = pytest.importorskip('playwright.sync_api')
    cost(db, RU=10)
    sell(db, 'GGsel', [1300, 1310, 1350])
    store.save_cost(db, 'G-Engine', [('7', 'main', 'Bought Only', True, {'RU': 5})], NOW)
    build.write(db, data(), tmp_path / 'empty.html')
    store.put(db, 'top sellers', {'RU': [[2, '1', 'Example Game'], [3, '7', 'Bought Only'], [9, '8', '<b>Nobody']], 'WW': [[4, '8', 'Nobody']]})
    store.put(db, 'top sellers:at', NOW)
    d = data()
    run.Data.follow(d, store.get(db, 'top sellers'))
    assert d.names['7'] == 'Bought Only' and d.hot >= {'1', '7', '8'} and d.top == {'1': 2, '7': 3, '8': 9}
    build.write(db, d, tmp_path / 'index.html')
    with api.sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome')
        page = browser.new_page()
        errors = []
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.goto((tmp_path / 'empty.html').as_uri())
        page.get_by_role('tab', name='Лидеры Steam').click()
        page.get_by_text('Список лидеров появится после ближайшего сбора').wait_for(timeout=1000)
        page.goto((tmp_path / 'index.html').as_uri())
        page.get_by_role('tab', name='Лидеры Steam').click()
        lines = page.locator('tbody tr').all_inner_texts()
        for line, words in zip(lines, (('№2 Example Game', '✓ в плюс'), ('№3 Bought Only', 'нет конкурентов'), ('№9 <b>Nobody', 'нет закупки')), strict=True):
            assert all(w in line for w in words), line
        page.get_by_label('неликвид').uncheck()
        assert page.locator('tbody tr').count() == 1
        page.get_by_role('button', name='Все страны и цены').click()
        assert page.locator('.game').count() == 1
        page.get_by_role('tab', name='Лидеры Steam').click()
        page.get_by_label('неликвид').check()
        page.get_by_role('button', name='Топ мира').click()
        assert '№4 Nobody' in page.locator('tbody').inner_text() and not errors
        browser.close()


def test_search_always_answers(db, tmp_path):
    """Signs do not matter, and a game that does not fit the screen is named with the reason."""
    api = pytest.importorskip('playwright.sync_api')
    names = {'1': 'Battlefield™ 6', '2': "Baldur's Gate 3", '3': 'Rust', '4': 'The Crust', '5': 'ShredDead', '6': 'Хогвартс. Наследие'}
    for app, usd, price in (('1', 10, 1300), ('2', 30, 1300), ('3', 10, 1300), ('4', 10, 1400), ('5', 10, 1400), ('6', 10, 1400)):
        cost(db, app=app, RU=usd)
        db.execute('UPDATE cost SET edition=? WHERE app=?', (names[app], app))
        sell(db, 'GGsel', [price, price + 10, price + 50], app=app)
    db.execute("UPDATE cost SET edition='Hogwarts Legacy' WHERE app='6'")
    d = data()
    d.names = names
    build.write(db, d, tmp_path / 'index.html')
    with api.sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome')
        page = browser.new_page()
        errors = []
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.goto((tmp_path / 'index.html').as_uri())
        field, found = page.get_by_role('searchbox', name='Поиск'), page.locator('.found')
        for text in ('battlefield 6', 'BATTLEFIELD6', '6 battlefield', '1', 'https://store.steampowered.com/app/1/x'):
            field.fill(text)
            assert page.locator('.game').count() == 1 and 'Battlefield' in page.locator('.game').inner_text(), text
        for text in ('hogwarts legacy', 'хогвартс'):
            field.fill(text)
            assert page.locator('.game').count() == 1 and 'Наследие' in page.locator('.game').inner_text(), text
        page.get_by_role('tab', name='Что продавать').click()
        field.fill('rust')
        assert page.locator('.item h3').all_inner_texts() == ['Rust', 'The Crust'] and not found.count()
        field.fill('baldurs gate')
        assert page.locator('.item').count() == 1 and not found.count()
        page.get_by_label('неликвид').uncheck()
        assert not page.locator('.item').count() and 'скрыта вашими фильтрами' in found.inner_text()
        found.get_by_role('button').click()
        assert page.locator('.item').count() == 1 and page.get_by_label('неликвид').is_checked()
        field.fill('battlefield')
        page.get_by_label('Чистая прибыль от, ₽').fill('100000')
        assert 'скрыта вашими фильтрами' in found.inner_text()
        found.get_by_role('button').click()
        assert page.locator('.item').count() == 1
        field.fill('no such game')
        page.get_by_text('Такой игры в дашборде нет').wait_for(timeout=1000)
        for text in ('?', 'red dead'):
            field.fill(text)
            assert not page.locator('.item, .found').count(), text
        field.fill('   ')
        assert page.locator('.item').count() == 6 and not errors
        browser.close()


def test_games_without_profit_have_their_own_flag(db, tmp_path):
    """Nothing disappears by itself: loss-making games and those nobody offers are listed after the profitable ones."""
    api = pytest.importorskip('playwright.sync_api')
    for app, usd in (('1', 10), ('2', 30), ('3', 10)):
        cost(db, app=app, RU=usd)
    cost(db, app='4', US=10)
    for app, region in (('1', 'RU'), ('2', 'RU'), ('4', 'US')):
        sell(db, 'GGsel', [1300, 1310, 1350], app=app, region=region)
    d = data()
    d.names = {'1': 'Profit', '2': 'Loss', '3': 'Unsold', '4': 'Far away'}
    build.write(db, d, tmp_path / 'index.html')
    with api.sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome')
        page = browser.new_page()
        errors = []
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.goto((tmp_path / 'index.html').as_uri())
        page.get_by_role('tab', name='Куда заходить').click()
        names = lambda: page.locator('.game .who b').all_inner_texts()
        assert names() == ['Profit', 'Far away', 'Loss', 'Unsold']
        page.get_by_label('Страна').select_option('near')
        good, dead = page.get_by_label('прибыльные', exact=True), page.get_by_label('неликвид')
        assert good.is_checked() and dead.is_checked()
        assert names() == ['Profit', 'Loss', 'Far away', 'Unsold']
        good.uncheck()
        assert names() == ['Loss', 'Far away', 'Unsold']
        page.get_by_role('tab', name='Что продавать').click()
        assert page.locator('.item h3').all_inner_texts() == ['Loss']
        good.check()
        assert page.locator('.item h3').all_inner_texts() == ['Profit', 'Loss']
        dead.uncheck()
        assert page.locator('.item h3').all_inner_texts() == ['Profit']
        page.get_by_role('tab', name='Куда заходить').click()
        assert names() == ['Profit']
        good.uncheck()
        page.get_by_text('Включите хотя бы один флажок').wait_for(timeout=1000)
        assert not errors
        browser.close()


def test_new_games_of_suppliers_join_the_catalogue(db):
    store.save_cost(db, 'SkyZiro', [('7', 'main', 'New Game', True, {'RU': 5}), ('8', 'main', 'Other Deluxe Edition', True, {'RU': 5}), ('1', 'main', 'Renamed', True, {'RU': 5})], NOW)
    d = run.Data.__new__(run.Data)
    d.names = {'1': 'Example Game'}
    d.adopt(db)
    assert d.names == {'1': 'Example Game', '7': 'New Game'}


def test_changes_between_days(db):
    sell(db, 'GGsel', [100])
    store.snapshot(db, '2026-12-01', 0)
    sell(db, 'GGsel', [80])
    store.snapshot(db, '2026-12-02', 0)
    assert calc.changes(db, {'1': 'Game'}) == [['GGsel', 'Game', 'RU', 100, 80]]
    assert json.dumps(calc.sources(db))


def test_suppliers_side_by_side(db):
    names = {'1': 'A', '2': 'B', '3': 'C'}
    store.save_cost(db, 'SkyZiro', [(a, 's', names[a], True, {'RU': 10, 'KZ': 20}) for a in names], NOW)
    store.save_cost(db, 'G-Engine', [('1', 'g', 'A', True, {'WW': 9}), ('2', 'g', 'B', True, {'WW': 11, 'KZ': None})], NOW)
    got = {x['region']: x for x in calc.compare(db, names)}
    assert (got['RU']['common'], got['RU']['wins'], got['RU']['doubt']) == (2, {'G-Engine': 1, 'SkyZiro': 1}, 0)
    # Closed for the second supplier, and a worldwide price far below the local one is doubtful.
    assert got['KZ'] == dict(region='KZ', common=1, wins={'G-Engine': 1}, leader='G-Engine', doubt=1, gap=55)
    assert 'TR' not in got


def test_supplier_price_moves(db):
    cost(db, now=NOW - 3 * 86400, RU=10, KZ=10)
    assert calc.cost_changes(db, {'1': 'Example Game'}) == []
    cost(db, now=NOW - 3600, RU=9, KZ=5)
    assert calc.cost_changes(db, {'1': 'Example Game'}) == [['SkyZiro', 'Example Game', 'KZ', 10, 5, round(NOW - 3600)]]
    assert calc.cost_changes(db, {'1': 'Example Game'}, NOW + 3 * 86400) == []


def test_open_page_notices_new_prices(db, tmp_path):
    api = pytest.importorskip('playwright.sync_api')
    cost(db, RU=10)
    sell(db, 'GGsel', [1300, 1310, 1350])
    build.write(db, data(), tmp_path / 'index.html')
    version, loads = ['1'], []

    def answer(route):
        if route.request.url.endswith('page.bin'):
            return route.fulfill(headers={'etag': version[0]})
        loads.append(1)
        route.fulfill(content_type='text/html', body=(tmp_path / 'index.html').read_text('utf8'))

    with api.sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome')
        page = browser.new_page()
        page.route('https://page.test/**', answer)
        page.goto('https://page.test/')
        page.wait_for_load_state('networkidle')
        back = "document.dispatchEvent(new Event('visibilitychange'))"
        page.evaluate(back)
        page.wait_for_timeout(200)
        assert page.get_by_text('Появились свежие цены').count() == 0
        version[0] = '2'
        page.evaluate(back)
        page.get_by_text('Появились свежие цены').wait_for(timeout=3000)
        assert len(loads) == 1
        # The password is remembered on this device: the page opens the new prices itself.
        page.evaluate("localStorage.setItem('page-password', 'x')")
        with page.expect_navigation():
            page.evaluate(back)
        assert len(loads) == 2
        browser.close()


def test_playerok_finishes_important_games_first(db, monkeypatch):
    d = data(**{str(i): f'Game {i}' for i in range(12)})
    d.hot = {'1', '2', '3', '4'}
    run.seed(db, d)
    monkeypatch.setattr('playwright.sync_api.sync_playwright', FakeBrowser)
    monkeypatch.setattr(run.playerok.Site, 'section', lambda self, name: '')
    seen = []
    monkeypatch.setattr(run.playerok, 'check', lambda site, app, name, section, also: seen.append(app) or [])
    small = args(playerok=4, playerok_minutes=1, playerok_tabs=1)
    run.run_playerok(db, d, small)
    assert set(seen) == d.hot
    run.run_playerok(db, d, small)
    assert len(set(seen)) == 8


def test_playerok_checks_profitable_cards_in_every_run(db, monkeypatch):
    d = data(**{str(i): f'Game {i}' for i in range(8)})
    d.hot = {'5', '6', '7'}
    run.seed(db, d)
    for app, price in (('1', 900), ('2', 410)):          # the second one leaves no profit
        store.save_cost(db, 'SkyZiro', [(app, 'main', f'Game {app}', True, {'RU': 5})])
        sell(db, 'Playerok', [price, price + 10, price + 20], app=app)
    with db:
        db.execute("UPDATE targets SET tried=? WHERE site='Playerok'", (time.time() - 2 * 3600,))
    monkeypatch.setattr('playwright.sync_api.sync_playwright', FakeBrowser)
    monkeypatch.setattr(run.playerok.Site, 'section', lambda self, name: '')
    seen = []
    monkeypatch.setattr(run.playerok, 'check', lambda site, app, name, section, also: seen.append(app) or [])
    run.run_playerok(db, d, args(playerok=4, playerok_minutes=1, playerok_tabs=1))
    assert seen == ['1']


def test_no_answer_about_the_price_means_not_sold_there(db):
    """Steam keeps the page of the game open in Russia but shows no price, while other countries have one."""
    cost(db, RU=5, KZ=5)
    store.save_cost(db, 'G-Engine', [('2', 'main', 'Other', True, {'WW': 5})])
    for app in '12':
        sell(db, 'Playerok', [900, 910, 920], app=app)
    assert rows(db)['1', 'Playerok', 'RU']['trust'] == rows(db)['2', 'Playerok', 'RU']['trust'] == 'good'
    with db:
        db.executemany('REPLACE INTO steam VALUES(?,?,?,?,?,?,?)', [(a, 'KZ', 1, 600000, 0, 'KZT', NOW) for a in '12'])
    found = rows(db)
    assert found['1', 'Playerok', 'RU']['trust'] == 'fair' and found['2', 'Playerok', 'RU']['trust'] == 'check'


class Answers:
    """A page that gives prepared answers, the last one again and again."""
    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def goto(self, *a, **k):
        return None

    def wait_for_timeout(self, ms):
        pass

    def locator(self, css):
        return self

    def inner_text(self, timeout):
        return 'Playerok'

    def evaluate(self, script, args):
        self.asked.append(args)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, tuple) else (200, json.dumps(answer))


def test_playerok_reads_a_long_list_to_the_end():
    page = Answers({'id': 'g'}, {'items': [{'slug': 'accounts', 'id': 'a'}, {'slug': 'keys', 'id': 'k'}]},
                   {'items': [{'id': '1'}, {'id': '2'}], 'hasNextPage': True, 'endCursor': 'next'}, {'items': [{'id': '2'}, {'id': '3'}]})
    ids = {}
    site = run.playerok.Site(page, ids)
    assert [x['id'] for x in site.lots('rust/keys', 'Rust')] == ['1', '2', '3']
    assert ids == {'rust/keys': ['g', 'k']}
    first, second = (a[1] for a in page.asked[2:])
    assert first['filter'] == {'gameIds': ['g'], 'gameCategoryIds': ['k'], 'searchQuery': 'Rust'}
    assert second['page'] == first['page'] | {'cursor': 'next'}


def test_playerok_asks_again_after_a_hanging_answer():
    ids = {'steam/games': ['g', 'k']}
    page = Answers(RuntimeError('timeout'), {'items': []})
    assert run.playerok.Site(page, ids).lots('steam/games', 'Rust') == [] and len(page.asked) == 2
    for answer, error in ((RuntimeError('timeout'), Failed), ((500, 'oops'), Failed), ((200, '<html>'), Failed),
                          ((200, '{"items": 1}'), Failed), ((429, ''), Blocked), ((200, '<title>Just a moment</title>'), Blocked)):
        with pytest.raises(error):
            run.playerok.Site(Answers(answer), ids).lots('steam/games', 'Rust')


def test_playerok_section_that_is_gone():
    assert run.playerok.Site(Answers((404, ''))).lots('old/keys', 'Old') == []
    with pytest.raises(Failed):
        run.playerok.Site(Answers((404, ''))).lots('steam/games', 'Old')
