"""SQLite storage: current offers, price history, supplier prices and the check queue."""
import json
import sqlite3
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS offers(
    site TEXT, lot TEXT, app TEXT, region TEXT, price INTEGER, seller TEXT, url TEXT, title TEXT,
    sales INTEGER, listed TEXT, trust INTEGER, seen REAL, section TEXT, PRIMARY KEY(site, lot, app, region)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS offers_app ON offers(app, region);
CREATE TABLE IF NOT EXISTS history(
    day TEXT, site TEXT, app TEXT, region TEXT, price INTEGER, sellers INTEGER,
    PRIMARY KEY(site, app, region, day)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS sales(day TEXT, lot TEXT, total INTEGER, PRIMARY KEY(lot, day)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS targets(
    site TEXT, key TEXT, app TEXT, tried REAL DEFAULT 0, ok REAL DEFAULT 0, state TEXT DEFAULT 'new',
    fails INTEGER DEFAULT 0, PRIMARY KEY(site, key)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS cost(
    supplier TEXT, app TEXT, sub TEXT, edition TEXT, main INTEGER, prices TEXT, seen REAL,
    PRIMARY KEY(supplier, app, sub)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS cost_log(
    ts REAL, supplier TEXT, app TEXT, sub TEXT, region TEXT, usd REAL,
    PRIMARY KEY(supplier, app, sub, region, ts)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS steam(
    app TEXT, cc TEXT, initial INTEGER, final INTEGER, discount INTEGER, currency TEXT, seen REAL,
    PRIMARY KEY(app, cc)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS cards(lot TEXT PRIMARY KEY, app TEXT, price REAL) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS runs(ts REAL, source TEXT, checked INTEGER, priced INTEGER, failed INTEGER, note TEXT);
"""
LOG_REGIONS = ('RU', 'KZ', 'UA', 'BY', 'CIS', 'TR', 'WW')


def connect(path):
    db = sqlite3.connect(path, timeout=60)
    db.executescript(SCHEMA)
    if 'section' not in {c[1] for c in db.execute('PRAGMA table_info(offers)')}:     # a base made before the column
        db.execute('ALTER TABLE offers ADD COLUMN section TEXT')
    return db


def get(db, key, default=None):
    row = db.execute('SELECT value FROM meta WHERE key=?', (key,)).fetchone()
    return json.loads(row[0]) if row else default


def put(db, key, value):
    with db:
        db.execute('REPLACE INTO meta VALUES(?,?)', (key, json.dumps(value)))


def replace_offers(db, site, where, args, rows, now=None):
    """Swap one checked page. Offers that are gone from the page disappear at once."""
    now = now or time.time()
    with db:
        db.execute(f'DELETE FROM offers WHERE site=? AND {where}', (site, *args))
        db.executemany('REPLACE INTO offers VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)', [
            (site, r['lot'], r['app'], r['region'], r['price'], r['seller'], r['url'], r['title'][:160],
             r.get('sales'), r.get('listed'), r.get('trust'), now, r.get('section')) for r in rows])


def follow_cards(db, app, chosen, gone, keep):
    """Cards of one game that the GGsel search has chosen. A new price means that the card must be read again now.

    `gone` are the cards that are not worth reading any more, those from the typed list (`keep`) always stay."""
    with db:
        before = dict(db.execute('SELECT lot, price FROM cards WHERE app=?', (app,)))
        for lot, price in chosen.items():
            db.execute("INSERT OR IGNORE INTO targets(site, key, app) VALUES('GGsel', ?, ?)", (lot, app))
            if lot in before and before[lot] != price:
                db.execute("UPDATE targets SET tried=0 WHERE site='GGsel' AND key=?", (lot,))
        db.executemany('REPLACE INTO cards VALUES(?,?,?)', [(lot, app, price) for lot, price in chosen.items()])
        old = [lot for lot in before if lot not in chosen and gone(lot) and lot not in keep]
        for lot in old:
            db.execute('DELETE FROM cards WHERE lot=?', (lot,))
            db.execute("DELETE FROM targets WHERE site='GGsel' AND key=?", (lot,))
            db.execute("DELETE FROM offers WHERE site='GGsel' AND lot=?", (lot,))
    return len(chosen.keys() - before.keys())


def finish_target(db, site, key, app, state, ok, now=None):
    now = now or time.time()
    with db:
        db.execute("""INSERT INTO targets VALUES(?,?,?,?,?,?,?)
            ON CONFLICT(site,key) DO UPDATE SET tried=excluded.tried, state=excluded.state, app=excluded.app,
              ok=CASE WHEN excluded.ok>0 THEN excluded.ok ELSE ok END,
              fails=CASE WHEN excluded.ok>0 THEN 0 ELSE fails+1 END""",
                   (site, key, app, now, now if ok else 0, state, 0 if ok else 1))


def due(db, site, hot, limit, hours, now=None, share=1 / 3):
    """Most overdue targets first. hours = (hot, priced, empty).

    A share of the run is kept for ordinary games, or a long hot list would never let them through."""
    now = now or time.time()
    priced = {a for a, in db.execute('SELECT DISTINCT app FROM offers WHERE site=?', (site,))}
    late = []
    for key, app, tried in db.execute('SELECT key, app, tried FROM targets WHERE site=?', (site,)):
        every = hours[0] if app in hot else hours[1] if app in priced else hours[2]
        ratio = (now - tried) / (every * 3600)
        if ratio >= 1:
            late.append((app not in hot, -min(ratio, 1000), key, app))
    late.sort()
    first = [x for x in late if not x[0]]
    rest = late[len(first):]
    keep = min(len(rest), int(limit * share))
    chosen = first[:limit - keep]
    return [(key, app) for _, _, key, app in chosen + rest[:limit - len(chosen)]]


def save_cost(db, supplier, rows, now=None):
    """rows: (app, sub, edition, is_main, {region: usd}). Logs only changed prices.

    Region WW is one price for the whole world, None next to it marks a country that is closed.
    An empty edition name means that the price may belong to an add-on."""
    now = now or time.time()
    changed = 0
    with db:
        for app, sub, edition, main, prices in rows:
            old = db.execute('SELECT prices FROM cost WHERE supplier=? AND app=? AND sub=?', (supplier, app, sub)).fetchone()
            before = json.loads(old[0]) if old else {}
            for code in LOG_REGIONS:
                if prices.get(code) and prices[code] != before.get(code):
                    changed += 1
                    db.execute('REPLACE INTO cost_log VALUES(?,?,?,?,?,?)', (now, supplier, app, sub, code, prices[code]))
            db.execute('REPLACE INTO cost VALUES(?,?,?,?,?,?,?)',
                       (supplier, app, sub, edition, int(main), json.dumps(prices), now))
    return changed


def snapshot(db, day, fresh_after):
    """Daily minimum per site, game and country, and lifetime sales per lot."""
    with db:
        db.execute("""REPLACE INTO history SELECT ?, site, app, region, MIN(price), COUNT(DISTINCT lower(seller))
            FROM offers WHERE seen>=? GROUP BY site, app, region""", (day, fresh_after))
        db.execute("""REPLACE INTO sales SELECT ?, lot, MAX(sales) FROM offers
            WHERE (site='GGsel' AND sales IS NOT NULL OR site='Playerok' AND sales>0) AND seen>=? GROUP BY lot""",
                   (day, fresh_after))


def log_run(db, source, checked, priced, failed, note=''):
    with db:
        db.execute('INSERT INTO runs VALUES(?,?,?,?,?,?)', (time.time(), source, checked, priced, failed, note[:200]))
        db.execute('DELETE FROM runs WHERE ts<?', (time.time() - 60 * 86400,))
