"""Reference data: the central bank dollar rate and official Steam store prices."""
import html
import re
import time

from .web import Failed, fetch, fetch_json

COUNTRIES = {'RU': 'ru', 'KZ': 'kz', 'UA': 'ua'}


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


def leaders(which):
    """The top sellers page of the Steam store as it is now: [[place, app, name]]. Free games and bundles are left out."""
    out, place = [], 0
    for start in (0, 100, 200):
        data = fetch_json(f'https://store.steampowered.com/search/results/?filter={which}&cc=ru&l=english&category1=998'
                          f'&count=100&start={start}&infinite=1&json=1')
        found = re.findall(r'<a href="https://store\.steampowered\.com/.*?</a>', (data or {}).get('results_html') or '', re.S)
        for row in found:
            place += 1
            app = re.search(r'data-ds-appid="(\d+)"', row)
            name = re.search(r'<span class="title">(.*?)</span>', row, re.S)
            price = re.search(r'data-price-final="(\d+)"', row)
            if app and name and price and int(price[1]) and app[1] not in {x[1] for x in out}:
                out.append([place, app[1], html.unescape(name[1]).strip()])
        if len(found) < 100:
            break
        time.sleep(1.6)
    if len(out) < 20:
        raise Failed('no top sellers')
    return out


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
