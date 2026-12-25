"""Collect prices once and rebuild the dashboard.

    python run.py --data ../elcom-data/data --state state

The log of a public repository is visible to everyone, so it only ever shows counts.
"""
import argparse
import csv
import json
import os
import random
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

from collectors import funpay, ggsel, playerok, reference
from collectors.suppliers import SUPPLIERS
from collectors.web import Blocked, Failed
from core import calc, store
from core.calc import ARCHIVE
from core.text import EDITION, Games, norm
from dashboard import build

MSK = timezone(timedelta(hours=3))
REFUSED = 'сайт ограничил доступ, пауза на час'


class Data:
    """Private inputs: catalogue, lot links, own listings. Never committed to this repository."""

    def __init__(self, root):
        self.root = Path(root)
        self.names = {r['appid']: r['name'].removeprefix("'") for r in self.rows('games.csv')}
        self.also = {r['appid']: r['also'] for r in self.rows('games.csv') if r.get('also')}     # Russian names
        self.ggsel, self.sections = json.loads((self.root / 'targets.json').read_text('utf8'))
        pairs = (x.split('=') for x in (self.root / 'top-steam.txt').read_text().split())
        self.top = {app: int(place) for place, app in pairs}
        self.listings = self.rows('mine.csv')
        self.mine = {r['appid'] for r in self.listings}
        self.archive = self.rows('cost-archive.csv')
        self.hot = (set(self.top) | self.mine) & set(self.names)

    def follow(self, leaders):
        """The top sellers of Steam replace the typed list: new ones join the catalogue, prices of the first are collected first."""
        if not leaders:
            return
        self.top = {app: place for place, app, _ in leaders['RU']}
        for top in leaders.values():
            for place, app, name in top:
                self.names.setdefault(app, name)
                if place <= 100:
                    self.hot.add(app)

    def adopt(self, db):
        """Games the suppliers have started to sell after the catalogue was made."""
        for app, title in db.execute('SELECT app, edition FROM cost WHERE main=1 ORDER BY supplier DESC'):
            if title and not EDITION.search(norm(title)):
                self.names.setdefault(app, title)

    def rows(self, name):
        if name in ('mine.csv', 'cost-archive.csv') and not (self.root / name).exists():
            return []
        with (self.root / name).open(encoding='utf-8-sig', newline='') as f:
            return list(csv.DictReader(f, delimiter=';'))


def paused(db, source):
    return store.get(db, 'pause:' + source, 0) > time.time()


def pause(db, source, hours=1):
    store.put(db, 'pause:' + source, time.time() + hours * 3600)


def seed(db, data):
    with db:
        db.executemany('INSERT OR IGNORE INTO targets(site,key,app) VALUES(?,?,?)',
                       [('GGsel', k, a) for k, a in data.ggsel.items() if a in data.names] +
                       [('FunPay', k, a) for k, a in data.sections.items() if a in data.names] +
                       [('Playerok', a, a) for a in data.names])
    # Lots saved before the stricter title rule: drop the ones that sell another game.
    if store.get(db, 'title rule', 0) < 2:
        wrong = [(lot, app) for lot, app, title in db.execute(
            "SELECT DISTINCT lot, app, title FROM offers WHERE site='Playerok'")
            if not playerok.right_game(data.names.get(app, ''), title)]
        with db:
            db.executemany("DELETE FROM offers WHERE site='Playerok' AND lot=? AND app=?", wrong)
        store.put(db, 'title rule', 2)
    # The old search missed most sellers: check every game again. Old prices stay until then.
    if store.get(db, 'playerok search', 0) < 1:
        with db:
            db.execute("UPDATE targets SET tried=0, ok=0, state='new', fails=0 WHERE site='Playerok'")
        store.put(db, 'playerok search', 1)
    # «СНГ | НЕДОСТУПНО В РФ (И РБ)» was read as an offer for Russia and Belarus.
    if store.get(db, 'playerok search', 0) < 2:
        with db:
            db.execute("""DELETE FROM offers WHERE site='Playerok' AND region IN ('RU', 'BY')
                AND (title LIKE '%НЕДОСТУПН%' OR title LIKE '%недоступн%')""")
        store.put(db, 'playerok search', 2)
    # Games with a Russian name were not recognized under the English one: ask about them again.
    if store.get(db, 'playerok search', 0) < 3 and data.also:
        with db:
            db.executemany("UPDATE targets SET tried=0, ok=0, state='new', fails=0 WHERE app=?", [(a,) for a in data.also])
        store.put(db, 'Playerok:sections', {a: x for a, x in store.get(db, 'Playerok:sections', {}).items() if a not in data.also})
        store.put(db, 'playerok search', 3)
    # Until the key of a supplier is installed its old prices are shown, clearly marked as an archive.
    have = {s.removesuffix(ARCHIVE) for s, in db.execute('SELECT DISTINCT supplier FROM cost')}
    games = {}
    for r in data.archive:
        if r['supplier'] not in have:
            games.setdefault((r['supplier'], r['date']), {}).setdefault(
                (r['appid'], r['edition']), {})[r['region']] = float(r['usd']) if r['usd'] else None
    for (supplier, day), prices in games.items():
        store.save_cost(db, supplier + ARCHIVE, [(app, 'archive', edition, True, p) for (app, edition), p in prices.items()],
                        datetime.fromisoformat(day).replace(tzinfo=MSK).timestamp())


def run_reference(db, data, args):
    if time.time() - store.get(db, 'rates:at', 0) > 6 * 3600:
        store.put(db, 'rates', reference.rates())
        store.put(db, 'rates:at', time.time())
    if time.time() - store.get(db, 'top sellers:at', 0) > 1800:
        try:
            store.put(db, 'top sellers', {'RU': reference.leaders('topsellers'), 'WW': reference.leaders('globaltopsellers')})
            store.put(db, 'top sellers:at', time.time())
        except (Failed, Blocked) as e:      # the last list is still worth showing, Steam prices matter more
            print('top sellers:', type(e).__name__)
    apps = [a for a, in db.execute('SELECT DISTINCT app FROM offers')]
    todo = {}
    for cc in reference.COUNTRIES:
        fresh = {a for a, in db.execute('SELECT app FROM steam WHERE cc=? AND seen>?', (cc, time.time() - 20 * 3600))}
        todo[cc] = [a for a in apps if a not in fresh][:800]
    done = 0
    with ThreadPoolExecutor(3) as pool:
        for cc, found in zip(todo, pool.map(reference.steam_prices, todo.values(), todo)):
            with db:
                db.executemany('REPLACE INTO steam VALUES(?,?,?,?,?,?,?)', [
                    (a, cc, *(v or (None, None, None, None)), time.time()) for a, v in found.items()])
            done += len(found)
    return done, done, 0


def run_supplier(name):
    read, variable = SUPPLIERS[name]

    def job(db, data, args):
        key = os.environ.get(variable)
        if not key:
            return None
        # The incremental feed was seen to miss small changes, so everything is read again several times a day.
        since = store.get(db, f'{name}:since')
        full = not since or time.time() - store.get(db, f'{name}:full', 0) > 5.5 * 3600
        started, count, stamp = time.time(), 0, None
        for rows, server_time, removed in read(key, None if full else since):
            stamp = stamp or server_time
            store.save_cost(db, name, rows)
            count += len(rows)
            with db:
                db.executemany('DELETE FROM cost WHERE supplier=? AND app=?', [(name, a) for a in removed])
        if full:
            known = db.execute('SELECT count(*) FROM cost WHERE supplier=?', (name,)).fetchone()[0]
            if count < known * .7:
                raise Failed('catalogue is much smaller than before')
            with db:
                db.execute('DELETE FROM cost WHERE supplier=? AND seen<?', (name, started - 3 * 86400))
            store.put(db, f'{name}:full', started)
        else:
            # Unchanged prices are confirmed by the feed as well.
            with db:
                db.execute('UPDATE cost SET seen=? WHERE supplier=?', (started, name))
        if stamp:
            store.put(db, f'{name}:since', stamp)
        if full:
            with db:
                db.execute('DELETE FROM cost WHERE supplier=?', (name + ARCHIVE,))
                db.execute('DELETE FROM cost_log WHERE supplier=?', (name + ARCHIVE,))
        return count, count, 0
    return job


def run_ggsel_search(db, data, args):
    """New competitor cards and changed prices. The cards themselves are read by run_ggsel."""
    games = Games(data.names, data.also)
    with db:
        db.executemany("INSERT OR IGNORE INTO targets(site, key, app) VALUES('GGsel search', ?, ?)", [(a, a) for a in data.names])
    todo = store.due(db, 'GGsel search', data.hot, args.ggsel_search, (1.8, 72, 72))
    stop, checked, found, failed = time.monotonic() + args.ggsel_search_minutes * 60, 0, 0, 0

    def one(target):
        app = target[1]
        if app not in data.names or time.monotonic() > stop:
            return app, None
        items, whole = [], True
        try:
            for name in (data.names[app], data.also.get(app)):
                if name:
                    more, full = ggsel.search(re.sub('[™®©]', '', name).strip(), 4 if app in data.hot else 2)
                    items, whole = items + more, whole and full
        except (Blocked, Failed) as e:
            return app, e
        return app, (items, whole)
    with ThreadPoolExecutor(args.ggsel_threads) as pool:
        for i in range(0, len(todo), 60):
            for app, got in pool.map(one, todo[i:i + 60]):
                if got is None:
                    continue
                if isinstance(got, Blocked):
                    return checked, found, failed, REFUSED
                checked += 1
                if isinstance(got, Failed):
                    failed += 1
                    store.finish_target(db, 'GGsel search', app, app, 'error', False)
                    if failed > 25 and failed > checked / 2:
                        raise got
                    continue
                items, whole = got
                shown = {str(x['id_goods']) for x in items}
                chosen = ggsel.choose(items, app, games, 14 if app in data.hot else 5)
                found += store.follow_cards(db, app, chosen, lambda lot: whole or lot in shown, data.ggsel)
                store.finish_target(db, 'GGsel search', app, app, 'found' if chosen else 'nothing suitable', True)
    return checked, found, failed


def run_ggsel(db, data, args):
    # The search has just told which prices moved, so the other cards can wait longer.
    todo = store.due(db, 'GGsel', data.hot, args.ggsel, (12, 24, 96))
    checked = priced = failed = streak = 0
    stop = time.monotonic() + args.minutes * 60

    def one(target):
        if time.monotonic() > stop:
            return target, None
        time.sleep(.3)
        try:
            return target, ggsel.fetch(target[0])
        except (Blocked, Failed) as e:
            return target, e
    with ThreadPoolExecutor(args.ggsel_threads) as pool:
        for i in range(0, len(todo), 60):
            for (key, app), got in pool.map(one, todo[i:i + 60]):
                if got is None:
                    continue
                if isinstance(got, Blocked):
                    return checked, priced, failed, REFUSED
                checked += 1
                try:
                    if isinstance(got, Failed):
                        raise got
                    rows, state = ggsel.parse(got, key, app, data.names[app], data.also.get(app, '')), 'priced'
                except ggsel.Reject as e:
                    rows, state = [], str(e)
                except (Failed, ValueError, KeyError, TypeError, AttributeError) as e:
                    failed, streak = failed + 1, streak + 1
                    store.finish_target(db, 'GGsel', key, app, 'error: ' + type(e).__name__, False)
                    continue
                streak = 0
                priced += bool(rows)
                store.replace_offers(db, 'GGsel', 'lot=?', (key,), rows)
                store.finish_target(db, 'GGsel', key, app, state, True)
            if streak > 25:
                raise Failed('many errors in a row')
    return checked, priced, failed


def run_funpay(db, data, args):
    games = Games(data.names, data.also)
    todo = [(k, a) for k, a in store.due(db, 'FunPay', data.hot, args.funpay, (6, 18, 48))]
    main = store.get(db, 'FunPay:main', 0) < time.time() - 1.5 * 3600
    checked = priced = failed = 0
    for section, app in ([(funpay.MAIN, None)] if main else []) + todo:
        try:
            rows = funpay.load(section)
            found = funpay.offers(section, rows, games, app)
            if section == funpay.MAIN:
                before = store.get(db, 'FunPay:main:size', 0)
                if len(rows) < before * .6:
                    raise Failed('page is much shorter than before')
                store.put(db, 'FunPay:main', time.time())
                store.put(db, 'FunPay:main:size', len(rows))
        except Blocked:
            return checked, priced, failed, REFUSED
        except Failed as e:
            checked += 1
            failed += 1
            if section != funpay.MAIN:
                store.finish_target(db, 'FunPay', section, app, 'error: ' + str(e), False)
            continue
        checked += 1
        # The section is a part of the lot key: one lot may be shown in two sections.
        for r in found:
            r['lot'] = section + ':' + r['lot']
        store.replace_offers(db, 'FunPay', "lot LIKE ?", (section + ':%',), found)
        if section != funpay.MAIN:
            store.finish_target(db, 'FunPay', section, app, 'priced' if found else 'nothing suitable', True)
        priced += bool(found)
        time.sleep(args.funpay_pause)
    return checked, priced, failed


def run_playerok(db, data, args):
    if not args.playerok:
        return None
    from playwright.sync_api import Error as PlaywrightError, sync_playwright
    # First the games people already sell elsewhere, then the rest of the catalogue.
    wanted = data.hot | {a for a, in db.execute("SELECT DISTINCT app FROM offers WHERE site IN ('GGsel', 'FunPay')")}
    untried = {a for a, in db.execute("SELECT app FROM targets WHERE site='Playerok' AND tried=0")}
    # A competitor may drop the price within hours, so the cards that look profitable are checked in every run.
    page = calc.collect(db, data.names)
    good = {r['app'] for r in page['rows'] if r['site'] == 'Playerok' and r['trust'] != 'check' and calc.pays(r, page['rate'])}
    late = db.execute("SELECT key, app FROM targets WHERE site='Playerok' AND tried<? ORDER BY tried", (time.time() - .9 * 3600,))
    first = [x for x in late if x[1] in good][:args.playerok * 2 // 3]
    rest = store.due(db, 'Playerok', wanted, args.playerok, (6, 24, 72), share=0 if wanted & untried else 1 / 3)
    todo = (first + [x for x in rest if x not in first])[:args.playerok]
    # The time limit may cut the list short: a mixed order lets both groups move.
    random.shuffle(todo)
    sections, ids = store.get(db, 'Playerok:sections', {}), store.get(db, 'Playerok:ids', {})
    path = db.execute('PRAGMA database_list').fetchone()[2]
    stop = time.monotonic() + args.playerok_minutes * 60
    queue, lock, halt = iter(todo), threading.Lock(), threading.Event()

    def tab():
        """One browser window with its own database connection."""
        own = store.connect(path)
        checked = priced = failed = streak = 0
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(channel='chrome')
                site = playerok.Site(browser.new_page(locale='ru-RU'), ids)
                while time.monotonic() < stop and not halt.is_set():
                    with lock:
                        _, app = next(queue, (None, None))
                    if app is None:
                        break
                    try:
                        if sections.get(app, ['', 0])[1] < time.time() - 30 * 86400:
                            sections[app] = [site.section(data.names[app]), time.time()]
                        rows = playerok.check(site, app, data.names[app], sections[app][0], data.also.get(app, ''))
                    except Blocked:
                        halt.set()
                        return checked, priced, failed, REFUSED
                    except (Failed, PlaywrightError):      # a stuck page must not close the whole window
                        checked, failed, streak = checked + 1, failed + 1, streak + 1
                        store.finish_target(own, 'Playerok', app, app, 'error', False)
                        if streak >= 5:
                            halt.set()
                            raise Failed('many errors in a row') from None
                        site.page.close()
                        site = playerok.Site(browser.new_page(locale='ru-RU'), ids)
                        continue
                    streak = 0
                    checked += 1
                    priced += bool(rows)
                    store.replace_offers(own, 'Playerok', 'app=?', (app,), rows)
                    store.finish_target(own, 'Playerok', app, app, 'priced' if rows else 'nothing suitable', True)
                browser.close()
            return checked, priced, failed
        finally:
            own.close()
    with ThreadPoolExecutor(args.playerok_tabs) as pool:
        jobs = [pool.submit(tab) for _ in range(args.playerok_tabs)]
    store.put(db, 'Playerok:sections', sections)
    store.put(db, 'Playerok:ids', ids)
    results = [x.result() for x in jobs]
    total = tuple(sum(r[i] for r in results) for i in range(3))
    return (*total, REFUSED) if halt.is_set() else total


def health(db):
    """(notes for the page, True when the run must turn red: a source is silent or lost half of its prices)."""
    out = []
    for site, hours in (('GGsel', 24), ('FunPay', 24), ('Playerok', 48)):
        now = db.execute('SELECT count(DISTINCT app) FROM offers WHERE site=? AND seen>?',
                         (site, time.time() - calc.FRESH[site] * 3600)).fetchone()[0]
        best = store.get(db, f'best:{site}', 0)
        # The mark fades by 2% a day so that a real decline does not stay red forever.
        last = store.get(db, f'best:{site}:at', time.time())
        best *= .98 ** ((time.time() - last) / 86400)
        if best > 50 and now < best * .5:
            out.append(f'{site}: цен стало вдвое меньше')
        store.put(db, f'best:{site}', max(now, best))
        store.put(db, f'best:{site}:at', time.time())
        last_ok = db.execute('SELECT max(ts) FROM runs WHERE source=? AND priced>0', (site,)).fetchone()[0]
        if last_ok and time.time() - last_ok > hours * 3600:
            out.append(f'{site}: нет новых цен больше {hours} ч.')
    red = bool(out)
    # GitHub switches the schedule of a public repository off after 60 days without commits.
    code = float(os.environ.get('CODE_DATE') or time.time())
    if time.time() - code > 45 * 86400:
        out.append('код сборщика не менялся больше 45 дней: через 60 дней GitHub отключит расписание')
    for name, (_, variable) in SUPPLIERS.items():
        seen = db.execute('SELECT max(seen) FROM cost WHERE supplier=?', (name,)).fetchone()[0]
        if not seen:
            out.append(f'{name}: закупка ещё не загружена')
        elif time.time() - seen > 12 * 3600:
            out.append(f'{name}: закупка не обновлялась больше 12 ч.')
            red = True
    return out, red


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--data', required=True)
    ap.add_argument('--state', default='state')
    ap.add_argument('--only', default='', help='comma separated sources')
    ap.add_argument('--ggsel', type=int, default=9000)
    ap.add_argument('--ggsel-threads', type=int, default=6)
    ap.add_argument('--ggsel-search', type=int, default=6000)
    ap.add_argument('--ggsel-search-minutes', type=float, default=12)
    ap.add_argument('--funpay', type=int, default=60)
    ap.add_argument('--funpay-pause', type=float, default=6, help='seconds between pages: the site asks to go slowly')
    ap.add_argument('--playerok', type=int, default=2500)
    ap.add_argument('--playerok-minutes', type=float, default=25)
    ap.add_argument('--playerok-tabs', type=int, default=2)
    ap.add_argument('--minutes', type=float, default=27, help='time limit of the GGsel cards')
    args = ap.parse_args()
    data = Data(args.data)
    state = Path(args.state)
    state.mkdir(parents=True, exist_ok=True)
    db = store.connect(state / 'monitor.sqlite')
    data.follow(store.get(db, 'top sellers'))
    data.adopt(db)
    seed(db, data)
    jobs = {**{n: run_supplier(n) for n in SUPPLIERS}, 'GGsel search': run_ggsel_search, 'GGsel': run_ggsel, 'FunPay': run_funpay,
            'Playerok': run_playerok, 'reference': run_reference}
    only = set(filter(None, args.only.split(',')))
    broken = []

    def work(name, db):
        if only and name not in only:
            return
        if paused(db, name):
            print(name, 'paused')
            return
        began = time.monotonic()
        try:
            result = jobs[name](db, data, args)
        except Blocked:
            result = 0, 0, 0, REFUSED
        except Exception as e:      # one source must not stop the others
            broken.append(name)
            note = str(e) if isinstance(e, Failed) else type(e).__name__
            store.log_run(db, name, 0, 0, 1, note)
            print(name, 'failed:', note)
            return
        if result is None:
            print(name, 'skipped')
            return
        store.log_run(db, name, *result)
        if len(result) > 3:
            pause(db, name)
        print(name, 'checked %d, with prices %d, errors %d' % result[:3], f'{time.monotonic() - began:.0f}s',
              'refused by the site, pause for an hour' if len(result) > 3 else '', flush=True)

    def aside(names):
        own = store.connect(state / 'monitor.sqlite')
        try:
            for name in names:
                work(name, own)
        finally:
            own.close()
    # Playerok needs a browser, GGsel has the most cards: these two run next to the other sources.
    long = [['Playerok'], ['GGsel search', 'GGsel']]
    with ThreadPoolExecutor(len(long)) as pool:
        sides = [pool.submit(aside, names) for names in long]
        for name in jobs:
            if name not in sum(long, []):
                work(name, db)
    for side in sides:
        side.result()
    store.snapshot(db, datetime.now(MSK).strftime('%Y-%m-%d'), time.time() - 24 * 3600)
    problems, red = health(db)
    data.follow(store.get(db, 'top sellers'))
    data.adopt(db)
    build.write(db, data, state / 'index.html', problems)
    db.execute('PRAGMA optimize')
    db.close()
    if broken or red:
        sys.exit('Attention: ' + (', '.join(broken) or 'see the collection screen of the dashboard'))


if __name__ == '__main__':
    main()
