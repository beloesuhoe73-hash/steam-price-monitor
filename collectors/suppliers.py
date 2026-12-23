"""Supplier prices. Add a supplier by writing one function that yields the common rows:

    (app_id, edition_id, edition_name, is_main_edition, {region: price_usd})

and listing it in SUPPLIERS with the environment variable that holds its key.
Keys are only read here and only with GET requests: nothing can be bought.
"""
import time
from urllib.parse import urlencode

from .web import Failed, fetch_json

SKYZIRO = 'https://skyziro.com/api/v1/steam-gifts/catalog'


def skyziro(key, since=None, regions=None):
    """Whole catalogue, or only what changed after `since`. Yields (rows, server_time, removed)."""
    page = 1
    while True:
        query = {'editions': 1, 'limit': 100, 'page': page}
        if since:
            query['updated_since'] = since
        if regions:
            query['regions'] = ','.join(regions)
        reply = fetch_json(SKYZIRO + '?' + urlencode(query), timeout=60, headers={'Authorization': 'Bearer ' + key})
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


SUPPLIERS = {'SkyZiro': (skyziro, 'SKYZIRO_KEY')}
