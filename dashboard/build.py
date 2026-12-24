"""Writes the dashboard: one page with the data inside."""
import json
import time
from pathlib import Path

from core import calc
from core.text import base_edition

TEMPLATE = Path(__file__).with_name('template.html')


def payload(db, data, problems, now=None):
    out = calc.collect(db, data.names, data.mine, data.top, now)
    out.update(built=round(now or time.time()), problems=problems, fees=calc.FEES, costs=calc.COSTS, health=calc.sources(db, now),
               changes=calc.changes(db, data.names), compare=calc.compare(db, data.names, now),
               cost_changes=calc.cost_changes(db, data.names, now),
               listings=[[r['ggsel'], r['appid'], r['game'], '' if base_edition(r['game'], r['edition'] or r['game']) else r['edition']]
                         for r in data.listings],
               cost=calc.main_costs(db, data.mine, data.names))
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
