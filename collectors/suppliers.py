"""Supplier prices. Add a supplier by writing one function that yields the common rows:

    (app_id, edition_id, edition_name, is_main_edition, {region: price_usd})

and listing it in SUPPLIERS with the environment variable that holds its key.
Keys are only read here and only with GET requests: nothing can be bought.
"""
import json
import os
import time
from urllib.parse import urlencode

from .web import Failed, fetch_json

SKYZIRO = 'https://skyziro.com/api/v1/steam-gifts/catalog'
GENGINE = 'https://api.g-engine.net/v2.1/gifts/apps'
# One closed country closes the whole group: a buyer from it could take the lot.
GROUPS = {'CIS': {'AM', 'AZ', 'GE', 'KG', 'MD', 'TJ', 'TM', 'UZ'}, 'EU': {'AT', 'BE', 'DE', 'ES', 'FR', 'IT', 'NL'}}


def skyziro(key, since=None, regions=None):
    """Whole catalogue, or only what changed after `since`. Yields (rows, server_time, removed)."""
    page = 1
    while True:
        query = {'editions': 1, 'limit': 100, 'page': page}
        if since:
            query['updated_since'] = since
        if regions:
            query['regions'] = ','.join(regions)
        # A permanent key works only from the address named in the cabinet: the proxy's one.
        reply = fetch_json(SKYZIRO + '?' + urlencode(query), timeout=60, headers={'Authorization': 'Bearer ' + key},
                           proxy=os.environ.get('GENGINE_PROXY'))
        data = reply.get('data')
        if reply.get('status') != 'SUCCESS' or not isinstance(data, dict):
            raise Failed('unexpected reply')
        rows = []
        for item in data.get('items') or []:
            # editions = null: the supplier did not answer for this game, keep the old price.
            for e in item.get('editions') or []:
                prices = {r['region']: r['price'] for r in e['regions'] if r.get('available') and r.get('price')}
                rows.append((str(item['app_id']), str(e['sub_id']), e['name'], bool(e.get('is_primary')), prices))
        yield rows, data.get('server_time'), [str(a) for a in data.get('removed_app_ids') or []]
        if page >= (data.get('totalPages') or 1):
            return
        page += 1
        time.sleep(.6)


def gengine(key, since=None):
    """One worldwide price per edition and a list of closed countries. The whole catalogue every time.

    The key works only from a known address, so the requests go through a proxy with a permanent one."""
    proxy = os.environ.get('GENGINE_PROXY')
    if not proxy:
        raise Failed('GENGINE_PROXY is not set')
    seen, offset = set(), 0
    while True:
        query = {'limit': 100, 'offset': offset, 'sort': json.dumps([{'field': 'id', 'direction': 'asc'}])}
        data = fetch_json(GENGINE + '?' + urlencode(query), timeout=60, headers={'X-API-Key': key}, proxy=proxy)
        items = data.get('items')
        if not isinstance(items, list) or not isinstance(data.get('total'), int):
            raise Failed('unexpected reply')
        rows = []
        for item in items:
            seen.add(item['id'])
            packages = item.get('packages') or []
            for p in packages:
                usd = [x['price'] for x in p.get('prices') or [] if x.get('zone') == 'global' and
                       x.get('currency', '').lower() == 'usd' and x.get('price') and not x.get('is_disabled')]
                shut = {r['cc'].upper() for x in [item, *(p.get('apps') or [])] for r in x.get('excluded_regions') or []}
                shut |= {group for group, countries in GROUPS.items() if shut & countries}
                rows.append((str(item['id']), str(p['id']), p['name'], len(packages) == 1 or p['name'] == item['name'],
                             {'WW': min(usd), **dict.fromkeys(sorted(shut))} if usd else {}))
        yield rows, None, []
        offset += 100
        if offset >= data['total'] or not items:
            break
        time.sleep(.6)
    if len(seen) < data['total'] * .98:
        raise Failed('catalogue is not complete')


SUPPLIERS = {'SkyZiro': (skyziro, 'SKYZIRO_KEY'), 'G-Engine': (gengine, 'GENGINE_KEY')}
