"""Writes the dashboard: one page with the data inside."""
import json
import time
from pathlib import Path

from core import calc, store
from core.text import base_edition

TEMPLATE = Path(__file__).with_name('template.html')


def leaders(db, names, games, now=None):
    """Top sellers of Steam. The last value tells why a game has no profit figures: 'cost', 'market' or nothing."""
    stock = calc.supplier_prices(db, names, now)[0]
    return {place: dict(start=top['start'], games=[
        [*row, None if row[1] in games else 'market' if any(p for *_, p in stock.get(row[1], [])) else 'cost'] for row in top['games']])
        for place, top in store.get(db, 'leaders', {}).items()}


def payload(db, data, problems, now=None):
    out = calc.collect(db, data.names, data.mine, data.top, now)
    # Many games are listed under a Russian name: the names of the suppliers let the search find them in English too.
    for app, title in db.execute('SELECT DISTINCT app, edition FROM cost WHERE main=1 ORDER BY 1, 2').fetchall():
        if title and app in out['games'] and not base_edition(data.names[app], title):
            out['games'][app].setdefault('alt', []).append(title)
    out.update(built=round(now or time.time()), problems=problems, fees=calc.FEES, costs=calc.COSTS, health=calc.sources(db, now),
               changes=calc.changes(db, data.names), compare=calc.compare(db, data.names, now),
               cost_changes=calc.cost_changes(db, data.names, now),
               listings=[[r['ggsel'], r['appid'], r['game'], '' if base_edition(r['game'], r['edition'] or r['game']) else r['edition']]
                         for r in data.listings],
               cost=calc.main_costs(db, data.mine, data.names),
               leaders=leaders(db, data.names, out['games'], now))
    return out


def write(db, data, path, problems=()):
    page_data = payload(db, data, list(problems))
    rows = page_data['rows']
    # Column names once instead of in every row: the page is half the size.
    page_data['rows'] = [list(rows[0]), *(list(r.values()) for r in rows)] if rows else []
    text = json.dumps(page_data, ensure_ascii=False, separators=(',', ':'))
    page = TEMPLATE.read_text('utf8').replace('/*DATA*/null', text.replace('</', '<\\/'))
    path = Path(path)
    part = path.with_suffix('.part')
    part.write_text(page, 'utf8')
    part.replace(path)
