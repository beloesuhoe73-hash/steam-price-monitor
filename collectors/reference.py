"""Reference data: the central bank dollar rate and official Steam store prices."""
import json
import re
import time
from urllib.parse import quote

from .web import Failed, fetch, fetch_json

COUNTRIES = {'RU': 'ru', 'KZ': 'kz', 'UA': 'ua'}
HARDWARE = 10      # Steam Deck and the like


def rates():
    """Rubles per unit of currency."""
    page = fetch('https://www.cbr.ru/scripts/XML_daily.asp').decode('cp1251', 'replace')
    out = {'RUB': 1.0}
    for code, nominal, value in re.findall(
            r'<CharCode>(\w+)</CharCode>\s*<Nominal>(\d+)</Nominal>.*?<Value>([\d,]+)</Value>', page, re.S):
        out[code] = float(value.replace(',', '.')) / int(nominal)
    if not 20 < out.get('USD', 0) < 500:
        raise Failed('no dollar rate')
    return out


def leaders(cc):
    """Weekly top sellers of Steam in one country, '' is the whole world.

    {'start': first day of the week, 'games': [[place, app, name, place a week before or None]]}. Free games and
    hardware cannot be gifted, they are left out and the places keep their gaps."""
    ask = json.dumps(dict(country_code=cc, context=dict(language='english', country_code=cc or 'US'), page_start=0, page_count=100))
    data = fetch_json('https://api.steampowered.com/IStoreTopSellersService/GetWeeklyTopSellers/v1/?input_json=' + quote(ask))
    answer = (data or {}).get('response') or {}
    games = [[x['rank'], str(x['appid']), x['item']['name'], x.get('last_week_rank') or None] for x in answer.get('ranks', [])
             if x.get('appid') and (x.get('item') or {}).get('name') and not x['item'].get('is_free') and x['item'].get('type') != HARDWARE]
    if len(games) < 20:
        raise Failed('no top sellers')
    return dict(start=answer.get('start_date'), games=games)


def steam_prices(apps, cc):
    """{app: (initial, final, discount, currency) or None when the game is not sold in this country}."""
    out = {}
    for i in range(0, len(apps), 80):
        part = apps[i:i + 80]
        data = fetch_json('https://store.steampowered.com/api/appdetails?filters=price_overview'
                          f'&cc={COUNTRIES[cc]}&appids={",".join(part)}')
        for app in part:
            row = (data or {}).get(app)
            if not row:
                continue
            info = row.get('data')
            price = info.get('price_overview') if isinstance(info, dict) else None
            if price:
                out[app] = (price['initial'], price['final'], price['discount_percent'], price['currency'])
            elif not row.get('success'):
                out[app] = None
        time.sleep(1.6)
    return out
