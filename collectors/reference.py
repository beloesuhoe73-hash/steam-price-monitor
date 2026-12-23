"""Reference data: the central bank dollar rate and official Steam store prices."""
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
