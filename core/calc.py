"""Data for the dashboard and how far a competitor price can be trusted.

Profit itself is calculated in dashboard/template.html, so that fees can be changed on the page."""
import json
import time
from collections import Counter, defaultdict
from datetime import date
from statistics import median

from .store import get
from .text import REGIONS, base_edition, norm

# GGsel: 5% category + 2.7% payment, the usual rate shown by SkyZiro, and 0.1% for a payout in crypto
# (the owner's figure). The others are estimates to confirm.
FEES = {
    'GGsel': {'market': 7.7, 'payout': 0.1, 'markup': False, 'parts': [['Комиссия GGsel', 5.0], ['Платёжный сервис', 2.7]]},
    'Playerok': {'market': 10.0, 'payout': 6.0, 'markup': False, 'guess': True},
    'FunPay': {'market': 9.0, 'payout': 3.0, 'markup': True, 'guess': True},      # the buyer pays the fee on top
}
COSTS = {'spread': 2.0, 'tax': 0.0, 'risk': 2.0, 'min_margin': 10.0, 'min_profit': 20.0}
FRESH = {'GGsel': 36, 'FunPay': 30, 'Playerok': 168}     # hours

COST_DAYS = 7      # an older supplier price is not used at all
ARCHIVE = ' (архив)'   # old prices typed in by hand, used only where no live supplier sells
STEAM = ('RU', 'KZ', 'UA')     # countries whose Steam prices are collected
WORLD = 'WW'       # one price for every country, the country itself is not confirmed


def trust(site_min, sellers, other_min, buy, steam, abroad=None):
    """('good' | 'fair' | 'check', reason). A lone high price is not a market.

    `abroad` is the lowest price of the game in the other countries."""
    if other_min and site_min > other_min * 1.3:
        return 'check', 'на другой площадке заметно дешевле'
    if steam and site_min > steam * (1.05 if sellers < 3 else 1.3):
        return 'check', 'дороже, чем в самом Steam'
    if site_min < buy * .5:
        return 'check', 'подозрительно дёшево'
    if sellers < 3 and site_min > buy * 1.8:
        return 'check', 'цена намного выше закупки, а продавцов мало'
    if site_min > max(buy * 3, buy + 300):
        return 'check', 'цена втрое выше закупки, так почти не бывает'
    # The supplier price must explain the gap: some countries really are dearer.
    if abroad and site_min > max(abroad * 2, abroad + 100) and buy < abroad * 1.3:
        return 'check', 'для другой страны эту игру продают вдвое дешевле'
    if steam and site_min > steam * 1.15:
        return 'fair', 'дороже, чем в самом Steam'
    if sellers >= 3:
        return 'good', f'продавцов: {sellers}'
    if sellers == 2 or other_min:
        return 'fair', 'мало продавцов'
    return 'check', 'один продавец, сравнить не с чем'


def pays(row, rate):
    """The usual goal is met one ruble below the competitor. The page counts the same with the fees set there."""
    fee, price = FEES[row['site']], row['price'] - 1
    share = fee['market'] / 100
    left = (1 / (1 + share) if fee['markup'] else 1 - share) * (1 - fee['payout'] / 100) - COSTS['risk'] / 100
    net = price * left - row['usd'] * rate * (1 + COSTS['spread'] / 100)
    return net >= COSTS['min_profit'] and net >= price * COSTS['min_margin'] / 100


def collect(db, names, mine=(), top=None, now=None):
    """Everything the dashboard needs, before fees are applied."""
    now = now or time.time()
    top = top or {}
    rates = json.loads((db.execute("SELECT value FROM meta WHERE key='rates'").fetchone() or ['{}'])[0])
    usd = rates.get('USD')
    offers = defaultdict(lambda: defaultdict(list))
    per_day = defaultdict(dict)      # {game: {site: sales a day}}, a site is there only when it shows its sales
    seen_lot = set()
    recent = _recent_sales(db)
    for site, lot, app, region, price, seller, url, sales, listed, seen, section in db.execute(
            'SELECT site, lot, app, region, price, seller, url, sales, listed, seen, section FROM offers'):
        if now - seen > FRESH[site] * 3600:
            continue
        offers[app, region][site].append((price / 100, seller, url, seen, lot, section or ''))
        if sales is not None and (site, lot, app) not in seen_lot:
            seen_lot.add((site, lot, app))
            per_day[app][site] = per_day[app].get(site, 0) + (recent.get(lot, _average(sales, listed, now)) if sales else 0)
    cost, chosen = supplier_prices(db, names, now)
    steam = {(a, c): (i, f, d, cur) for a, c, i, f, d, cur in
             db.execute('SELECT app, cc, initial, final, discount, currency FROM steam')}
    usual = {(s, a, r): u for s, a, sub, r, u in db.execute(
        'SELECT supplier, app, sub, region, MAX(usd) FROM cost_log WHERE ts>? GROUP BY 1, 2, 3, 4',
        (now - 60 * 86400,)) if chosen.get((s, a)) == sub}

    own = get(db, 'Playerok:sections', {})
    low = defaultdict(dict)
    for (app, region), sites in offers.items():
        low[app][region] = min(lot[0] for lots in sites.values() for lot in lots)

    rows = []
    for (app, region), sites in offers.items():
        prices = cost_for(cost.get(app, []), region)
        if not prices or not usd or app not in names:
            continue
        s = steam.get((app, region))
        # Steam does not sell the game in this country. It answers with nothing at all when only the page is left there.
        absent = s[1] is None if s else region in STEAM and any(steam.get((app, c), (0, None))[1] for c in STEAM)
        if absent:
            # Only a price for this very country proves the delivery, even if a worldwide one is lower.
            prices.sort(key=lambda p: p[2] or not p[3] or p[1].endswith(ARCHIVE))
        price_usd, supplier, world, sure = prices[0]
        discount = s[2] if s and s[2] else 0
        if not discount:
            normal = usual.get((supplier, app, WORLD if world else region), price_usd)
            discount = round(100 * (1 - price_usd / normal)) if price_usd < normal * .8 else 0
        steam_rub = s[1] / 100 * rates[s[3]] if s and s[1] and s[3] in rates else None
        abroad = min((v for r, v in low[app].items() if r != region), default=None)
        best = {}
        for site, lots in sites.items():
            lots.sort()
            sellers = {}
            for value, seller, *_ in lots:
                sellers.setdefault(seller.casefold(), value)
            best[site] = (lots[0], sorted(sellers.values()))
        for site, (first, ladder) in best.items():
            others = [b[0][0] for k, b in best.items() if k != site]
            level, why = trust(first[0], len(ladder), min(others, default=None), price_usd * usd, steam_rub, abroad)
            # Such games sell best of all, so they are hidden only when no supplier names this country.
            if absent and world:
                level, why = 'check', 'игры нет в Steam этой страны, гифт может не дойти'
            elif absent and level == 'good':
                level, why = 'fair', 'игры нет в Steam этой страны, но поставщик её туда продаёт'
            # A worldwide price far below the local one usually cannot be gifted to that country.
            local = [p[0] for p in prices if not p[2]] + ([steam_rub / usd] if steam_rub else [])
            if world and local and price_usd < min(local) * .7:
                level, why = 'check', 'цена «Весь мир» намного ниже местной, гифт может не дойти'
            if not sure:
                level, why = 'check', ('поставщик не продаёт игру в эту страну' if world and closed(cost[app], region)
                                       else 'издание у поставщика не проверено')
            rows.append(dict(
                app=app, region=region, site=site, usd=round(price_usd, 2), supplier=supplier, world=world,
                others=[[name, round(value, 2)] for value, name, *_ in prices[1:]],
                price=first[0], seller=first[1], url=first[2], seen=round(first[3]), sellers=len(ladder),
                next=ladder[1] if len(ladder) > 1 else None, other=min(others) if others else None,
                steam=round(steam_rub) if steam_rub else None, sale=discount, trust=level, why=why,
                # An older Playerok lot has no section of its own yet: most gifts are in the section of the game.
                section=first[4].split(':')[0] if site == 'FunPay' else
                (first[5] or own.get(app, [''])[0] or None) if site == 'Playerok' else None))
    apps = {r['app'] for r in rows}
    games = {a: dict(name=names[a], day=round(sum(per_day[a].values()), 3),
                     sold={s: round(v, 3) for s, v in per_day[a].items()}, top=top.get(a), mine=a in mine) for a in apps}
    return dict(rate=usd, games=games, rows=rows)


def sources(db, now=None):
    """State of every source for the health screen."""
    now = now or time.time()
    out = {}
    for name in ('GGsel', 'FunPay', 'Playerok'):
        targets, ok = db.execute('SELECT count(*), sum(ok>0) FROM targets WHERE site=?', (name,)).fetchone()
        apps = db.execute('SELECT count(DISTINCT app) FROM offers WHERE site=? AND seen>?',
                          (name, now - FRESH[name] * 3600)).fetchone()[0]
        reasons = db.execute("""SELECT state, count(*) FROM targets WHERE site=? AND state NOT IN ('new', 'priced')
            GROUP BY state ORDER BY 2 DESC LIMIT 8""", (name,)).fetchall()
        last = db.execute('SELECT ts, checked, priced, failed, note FROM runs WHERE source=? ORDER BY ts DESC LIMIT 1',
                          (name,)).fetchone()
        good = db.execute('SELECT max(ts) FROM runs WHERE source=? AND priced>0', (name,)).fetchone()[0]
        out[name] = dict(targets=targets, checked=ok or 0, games=apps, reasons=reasons, last=last, good=good)
    for name, games, seen, oldest in db.execute('SELECT supplier, count(DISTINCT app), max(seen), min(seen) FROM cost GROUP BY 1').fetchall():
        out[name] = dict(games=games, good=seen, oldest=oldest, supplier=True)
    return out


def supplier_prices(db, names, now=None):
    """({app: [(supplier, edition is confirmed, {region: usd})]}, {(supplier, app): edition id}).

    The edition is chosen by its name: the one a supplier marks as main can be a cut or a deluxe one. When no name fits
    («Crimson Desert Enhanced»), the main one is confirmed by the price of the plain game in Steam itself."""
    editions = defaultdict(list)
    for supplier, app, sub, edition, main, prices in db.execute(
            'SELECT supplier, app, sub, edition, main, prices FROM cost WHERE seen>?',
            ((now or time.time()) - COST_DAYS * 86400,)):
        plain = bool(edition and app in names and base_edition(names[app], edition))
        if plain or main:
            editions[supplier, app].append((plain, main, sub, json.loads(prices), norm(edition)))
    unnamed = {key: next(e for e in found if e[1]) for key, found in editions.items() if not any(e[0] for e in found)}
    official = _steam_usd(db) if unnamed else {}
    same = {(app, title) for (_, app), (_, _, _, prices, title) in unnamed.items()
            if len(near := [prices[c] / official[app, c] for c in STEAM if prices.get(c) and official.get((app, c))]) > 1
            and all(.9 < x < 1.12 for x in near)}
    for (supplier, app), (_, main, sub, prices, title) in unnamed.items():
        if (app, title) in same:
            editions[supplier, app] = [(True, main, sub, prices, title)]
    out, chosen = defaultdict(list), {}
    for (supplier, app), found in editions.items():
        plain, _, sub, prices, _ = max(found, key=lambda e: (e[0], bool(e[3]), e[1]))
        chosen[supplier, app] = sub
        out[app].append((supplier, plain, prices))
    return out, chosen


def _steam_usd(db):
    """{(app, country): price in dollars} of the plain game in the Steam store."""
    rates = get(db, 'rates', {})
    return {(a, c): p / 100 * rates[cur] / rates['USD'] for a, c, p, cur in
            db.execute('SELECT app, cc, final, currency FROM steam WHERE final>0') if cur in rates and rates.get('USD')}


def closed(suppliers, region):
    """A supplier with prices by country does not offer the plain game there: a worldwide gift would hardly work."""
    return any(sure and prices and WORLD not in prices and region not in prices for _, sure, prices in suppliers)


def cost_for(suppliers, region):
    """[(usd, supplier, worldwide, edition and country are confirmed)], live suppliers first, then by price.

    An unconfirmed price is used only when nothing better is known."""
    shut = closed(suppliers, region)
    found = []
    for supplier, sure, prices in suppliers:
        usd = prices[region] if region in prices else prices.get(WORLD)
        if usd:
            world = region not in prices
            found.append((usd, supplier, world, sure and not (world and shut)))
    found.sort(key=lambda x: (x[1].endswith(ARCHIVE), x[0]))
    return [x for x in found if x[3]] or found


def main_costs(db, apps, names, now=None):
    """Cheapest supplier for own games, also for those nobody else sells."""
    return {app: {r: best[0] for r in REGIONS if (best := cost_for(suppliers, r))}
            for app, suppliers in supplier_prices(db, names, now)[0].items() if app in apps}


def compare(db, names, now=None):
    """Suppliers against each other in every country, only games that two or more of them sell there."""
    stock = supplier_prices(db, names, now)[0]
    out = []
    for region in REGIONS:
        if region == WORLD:
            continue
        wins, gaps, common, doubt = Counter(), defaultdict(list), 0, 0
        for suppliers in stock.values():
            found = [x for x in cost_for(suppliers, region) if x[3] and not x[1].endswith(ARCHIVE)]
            if len(found) < 2:
                continue
            common += 1
            (low, name, world, _), rest = found[0], found[1][0]
            if low > rest * .999:      # the same price
                continue
            wins[name] += 1
            gaps[name].append((1 - low / rest) * 100)
            # Such a price may belong to another country, see collect().
            doubt += world and any(low < x[0] * .7 for x in found if not x[2])
        if common:
            leader = max(wins, key=wins.get, default=None)
            out.append(dict(region=region, common=common, wins=dict(wins), leader=leader, doubt=doubt,
                            gap=round(median(gaps[leader]), 1) if leader else 0))
    return out


def cost_changes(db, names, now=None, hours=48, limit=200):
    """Supplier prices that moved lately: the biggest move of a game, the edition used in the calculation."""
    now = now or time.time()
    chosen = supplier_prices(db, names, now)[1]
    logs = defaultdict(list)
    for supplier, app, sub, region, usd, ts in db.execute(
            'SELECT supplier, app, sub, region, usd, ts FROM cost_log ORDER BY ts'):
        if app in names and chosen.get((supplier, app)) == sub:
            logs[supplier, app, region].append((usd, ts))
    best = {}
    for (supplier, app, region), log in logs.items():
        if len(log) < 2 or now - log[-1][1] > hours * 3600 or abs(log[-1][0] - log[-2][0]) < .05:
            continue
        old, (new, ts) = log[-2][0], log[-1]
        move = abs(new / old - 1)
        if move > best.get((supplier, app), (0,))[0]:
            best[supplier, app] = move, [supplier, names[app], region, old, new, round(ts)]
    return [x for _, x in sorted(best.values(), key=lambda x: -x[0])[:limit]]


def changes(db, names, limit=300):
    """Lowest prices that moved between the last two days."""
    days = [d for d, in db.execute('SELECT DISTINCT day FROM history ORDER BY day DESC LIMIT 2')]
    if len(days) < 2:
        return []
    rows = db.execute("""SELECT a.site, a.app, a.region, b.price, a.price FROM history a
        JOIN history b USING(site, app, region) WHERE a.day=? AND b.day=? AND a.price<>b.price
        ORDER BY abs(a.price - b.price) * 1.0 / b.price DESC LIMIT ?""", (*days, limit))
    return [[site, names[app], region, old / 100, new / 100] for site, app, region, old, new in rows if app in names]


def _average(total, listed, now):
    try:
        days = max(1, (date.fromtimestamp(now) - date.fromisoformat(listed[:10])).days)
    except (TypeError, ValueError):
        return 0
    return total / days


def _recent_sales(db):
    """Sales per day over the last two weeks, for lots watched for at least three days."""
    out = {}
    for lot, a, b, x, y in db.execute("""SELECT lot, MIN(day), MAX(day), MIN(total), MAX(total) FROM sales
            WHERE day>=date('now', '-14 days') GROUP BY lot"""):
        days = (date.fromisoformat(b) - date.fromisoformat(a)).days
        if days >= 3:
            out[lot] = (y - x) / days
    return out
