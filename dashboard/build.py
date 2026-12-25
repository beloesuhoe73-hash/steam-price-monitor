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
    why = lambda app: None if app in games else 'market' if any(p for *_, p in stock.get(app, [])) else 'cost'
    return dict(at=store.get(db, 'top sellers:at'), **{where: [[*row, why(row[1])] for row in top]
                                                        for where, top in store.get(db, 'top sellers', {}).items()})


def idle(db, data, games, now=None):
    """Games a supplier sells and nobody offers on the marketplaces: they have no profit but must not be hidden."""
    out = []
    for app, suppliers in calc.supplier_prices(db, data.names, now)[0].items():
        if app in data.names and app not in games:
            cost = [[c, round(found[0][0], 2), found[0][1]] for c in ('RU', 'KZ', 'BY', 'CIS', 'UA') if (found := calc.cost_for(suppliers, c))]
            out.append(dict(app=app, name=data.names[app], top=data.top.get(app), mine=app in data.mine, cost=cost))
    return out


def payload(db, data, problems, now=None):
    out = calc.collect(db, data.names, data.mine, data.top, now)
    # The search knows the Russian name of a game and the names of the suppliers.
    rest = idle(db, data, out['games'], now)
    known = {**out['games'], **{g['app']: g for g in rest}}
    for app, title in data.also.items():
        if app in known:
            known[app]['alt'] = [title]
    for app, title in db.execute('SELECT DISTINCT app, edition FROM cost WHERE main=1 ORDER BY 1, 2').fetchall():
        if title and app in known and not base_edition(data.names[app], title):
            known[app].setdefault('alt', []).append(title)
    out.update(built=round(now or time.time()), problems=problems, fees=calc.FEES, costs=calc.COSTS, health=calc.sources(db, now),
               changes=calc.changes(db, data.names), compare=calc.compare(db, data.names, now),
               cost_changes=calc.cost_changes(db, data.names, now),
               listings=[[r['ggsel'], r['appid'], r['game'], '' if base_edition(r['game'], r['edition'] or r['game']) else r['edition']]
                         for r in data.listings],
               cost=calc.main_costs(db, data.mine, data.names),
               leaders=leaders(db, data.names, out['games'], now), idle=rest)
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
