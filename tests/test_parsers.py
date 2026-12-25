"""Made-up cards in the format of the real sites."""
import pytest

from collectors import funpay, ggsel, playerok
from core import text as t


def variant(text, change=0, kind='RUB', **more):
    return {'text': text, 'modify_type': kind, 'modify_value': change, 'visible': 1, 'rest': None, **more}


def group(label, *variants, required=1):
    return {'label': label, 'required': required, 'variants': list(variants)}


def card(title, *options, info='Игра придёт как Steam Gift', price=100, **more):
    return {'retval': 0, 'product': {
        'id': 7, 'name': title, 'info': info, 'price': price, 'currency': 'RUB', 'is_available': 1,
        'options': list(options), 'seller': {'name': 'Shop'}, 'statistics': {'sales': 30}, 'release_date': '2026-12-01',
        **more}}


def parse(data, name='Example Game'):
    return {r['region']: r['price'] / 100 for r in ggsel.parse(data, '7', '1', name)}


COUNTRIES = group('Регион', variant('Россия'), variant('Казахстан', 10), variant('СНГ (кроме RU, UA)', 20, '%'))


def test_ggsel_countries():
    assert parse(card('Example Game Steam Gift АВТО', COUNTRIES)) == {'RU': 100, 'KZ': 110, 'CIS': 120}


def test_ggsel_edition_choice_uses_the_plain_one():
    editions = group('Издание', variant('Example Game', 5), variant('Example Game Deluxe', 900))
    assert parse(card('Example Game +ВЫБОР ИЗДАНИЯ · STEAM RU', editions, COUNTRIES))['RU'] == 105


def test_ggsel_edition_and_country_in_one_list():
    both = group('Вариант', variant('Example Game (Россия)', 1), variant('Example Game Deluxe (Россия)', 0),
                 variant('Example Game (Казахстан)', 3))
    assert parse(card('Example Game Steam Gift', both)) == {'RU': 101, 'KZ': 103}


@pytest.mark.parametrize('title, options, reason', [
    ('Example Game Deluxe Edition Steam Gift', [COUNTRIES], 'another edition'),
    ('Example Game 2 Steam Gift', [COUNTRIES], 'another game'),
    ('Example Game Steam ключ', [COUNTRIES], 'not a gift'),
    ('Example Game Steam Gift', [], 'country not stated'),
    ('Example Game +ВЫБОР ИЗДАНИЯ', [group('Издание', variant('Example Game Gold')), COUNTRIES], 'no plain edition'),
    ('Example Game Steam Gift', [COUNTRIES, group('Скорость', variant('Срочно', 50))], 'extra paid option'),
])
def test_ggsel_unsuitable(title, options, reason):
    with pytest.raises(ggsel.Reject, match=reason):
        parse(card(title, *options))


def test_ggsel_hidden_and_sold_out_options_are_ignored():
    regions = group('Регион', variant('Россия', visible=0), variant('Казахстан', 10), variant('Украина', rest=0))
    assert parse(card('Example Game Steam Gift', regions)) == {'KZ': 110}


def lot(n, title, price='100', **attr):
    data = ''.join(f' data-f-{k}="{v}"' for k, v in attr.items())
    return (f'<a href="https://funpay.com/lots/offer?id={n}" class="tc-item"{data}><div class="tc-desc-text">{title}</div>'
            f'<div class="media-user-name">Shop{n}</div><div class="tc-price"><div>{price} <span class="unit">₽</span></div></div></a>')


def confirmed(section, app, *lots):
    games = t.Games({'1': 'Example Game', '2': 'Example Game 2', '3': 'PEAK'})
    return {(r['lot'], r['app'], r['region'], r['price']) for r in
            funpay.offers(section, funpay.items(''.join(lots)), games, app)}


def test_funpay_common_section():
    got = confirmed(funpay.MAIN, None,
                    lot(1, '🔥Example Game🔥 Steam Gift, Россия', '1 234.50', region='Россия'),
                    lot(2, 'Example Game 2 Gift, Россия', region='Россия'),
                    lot(3, 'СКИДКА 🟥【PEAK】🟥 БОНУС, Россия', region='Россия'),
                    lot(4, 'Example Game Deluxe Edition, Россия', region='Россия'),
                    lot(5, 'Example Game', region=''),
                    lot(6, '🎁【 EXAMPLE GAME - RAIDERS OF THE LOST LANDS 】🎁 ПОДАРОК STEAM, Россия', region='Россия'))
    assert got == {('1', '1', 'RU', 123450), ('2', '2', 'RU', 10000), ('3', '3', 'RU', 10000)}


def test_funpay_section_without_type_and_platform():
    """Such sections used to be dropped as a whole."""
    got = confirmed('9', '1', lot(1, 'Example Game подарком', region='Казахстан', method='Подарком'),
                    lot(2, 'Example Game', region='Казахстан', method='Ключом'),
                    lot(3, 'Example Game 2 подарком', region='Казахстан', method='Подарком'))
    assert got == {('1', '1', 'KZ', 10000)}


@pytest.mark.parametrize('name, title, codes', [
    ('Ready or Not', '⭐️ Ready or Not — 🎁 Steam Gift — 🌎 Россия + СНГ', ['RU', 'CIS']),
    ('Deliverance II', '🎮 Deliverance 2 🎮|🎁Steam Gift🎁|🎯РФ+МИР🎯', ['RU']),
    ('Example Game', '🎁STEAM ПОДАРКОМ | Example Game | ТОЛЬКО РФ🎁', ['RU']),
    ('Example Game', 'РОССИЯ/БЕЛАРУСЬ] Example Game | 🎁 Steam Gift🎁', ['RU', 'BY']),
    ('Example Game', 'Example Game (без РФ и РБ) | STEAM GIFT 🎁 | Казахстан и СНГ', ['KZ', 'CIS']),
    ('Example Game', '🎁 Example Game | Standard Edition | Steam Gift | Регион: СНГ ⛔ не для РФ', ['CIS']),
    ('Example Game', 'Example Game 🚀Steam подарок💎СНГ(CIS)(🙅‍♂️РФ)💎', ['CIS']),
    ('Example Game', '🎁STEAM ПОДАРКОМ | Example Game | СНГ | НЕДОСТУПНО В РФ (И РБ)🎁', ['CIS']),
    ('Example Game', '🎁STEAM ПОДАРКОМ | Example Game | СНГ (НЕДОСТУПНО В РФ И РБ)🎁', ['CIS']),
    ('Dead by Daylight', 'Dead by Daylight💙 STEAM GIFT💙 РФ', ['RU']),
    ('Weird: Definitive Edition', 'Weird: Definitive Edition | STEAM GIFT | Россия', ['RU'])])
def test_playerok_title(name, title, codes):
    assert playerok.countries(name, title) == codes


@pytest.mark.parametrize('title, reason', [
    ('Example Game 2 | Steam Gift | Россия', 'another game'),
    ('Example Game: Home Invasion | Steam Gift | Россия', 'another game'),
    ('Example Game | Россия | Deluxe Edition | Steam Gift', 'another edition'),
    ('Example Game + 3 DLC🎁Steam Gift🎁РФ', 'another edition'),
    ('🔥Example Game🔥 Steam Gift | Россия | смена региона', 'another edition'),
    ('Example Game 🔑 Ключ Steam | Россия', 'not a gift'),
    ('Example Game | Steam РФ + ПОДАРОК', 'not a gift'),
    ('Example Game | Steam Gift | ЛЮБОЙ РЕГИОН, КРОМЕ РОССИИ', 'country not stated')])
def test_playerok_unsuitable(title, reason):
    with pytest.raises(playerok.Skip, match=reason):
        playerok.countries('Example Game', title)


def feed(n, title='Example Game | Steam Gift | РФ+СНГ', price=500, seller='Shop'):
    return {'slug': f'{n:012x}-example-game', 'name': title, 'price': price, 'seller': {'username': seller}}


def test_playerok_offers():
    rows = playerok.offers('1', 'Example Game', [feed(1, price=700), feed(1, price=700), feed(2, price=499.5), feed(3, seller=''),
                                                 feed(4, price=None), feed(5, 'Example Game ключ РФ'), {'slug': 'bad'}])
    assert [(r['region'], r['price']) for r in rows] == [('RU', 49950), ('CIS', 49950), ('RU', 70000), ('CIS', 70000)]
    assert rows[0]['url'] == 'https://playerok.com/products/000000000002-example-game'
    assert len(playerok.offers('1', 'Example Game', [feed(i) for i in range(30)], cap=3)) == 6


def test_playerok_keeps_every_sold_lot():
    """The dear lots that sell show the demand, the rest above the limit are noise."""
    lots = [feed(i, price=100 + i) | {'dealsCounter': 7 if i == 9 else 0, 'createdAt': '2026-12-01T10:00:00Z'} for i in range(10)]
    rows = [r for r in playerok.offers('1', 'Example Game', lots, cap=3) if r['region'] == 'RU']
    assert [(r['price'], r['sales']) for r in rows] == [(10000, 0), (10100, 0), (10200, 0), (10900, 7)]
    assert rows[0]['listed'][:10] == '2026-12-01'


@pytest.mark.parametrize('name, title, right', [
    ('Journey', 'The Longest Journey | Steam Gift | Россия', False),
    ('REPLACED', '🎁 The Farmer Was Replaced | Steam Gift | РОССИЯ', False),
    ('Gnomes', "🎁STEAM ПОДАРКОМ | Burglin' Gnomes | РФ+КЗ🎁", False),
    ('Journey', '🎁 Journey | Steam Gift | Россия', True),
    ('The Alters', '🔥 Подарок Steam от The Alters 🔥 Россия', True),
    ('Bodycam', 'AUTO DELIVERY - BODYCAM 🎁 РОССИЯ | STEAM ПОДАРОК', True)])
def test_words_before_the_name(name, title, right):
    assert playerok.right_game(name, title) is right


def test_playerok_section():
    games = [{'name': n, 'slug': s, 'categories': [{'slug': k}]} for n, s, k in (
        ('Baldurs Gate', 'baldurs-gate', 'keys'), ('Example', 'example', 'keys'), ('Example Game', 'example-game', 'keys'),
        ('Example Game Mobile', 'mobile', 'keys'), ('Deliverance 2', 'deliverance-2', 'coins'), ('Steam', 'steam', 'keys'))]
    found = [playerok.best_section(n, games) for n in ("Baldur's Gate 3", 'Example Game II', 'Deliverance II', 'Steam World')]
    assert found == ['baldurs-gate', 'example-game', '', '']


def test_playerok_searches_the_own_section_too():
    asked = []

    class Site:
        def lots(self, section, query):
            asked.append((section, query))
            lot = feed(len(asked)) | {'game': {'slug': section.split('/')[0]}, 'category': {'slug': section.split('/')[1]}}
            return [lot]
    rows = playerok.check(Site(), '1', 'Example Game™', 'example/keys')
    assert asked == [('steam/games', 'Example Game'), ('example/keys', 'Example Game')]
    assert [r['section'] for r in rows if r['region'] == 'RU'] == ['steam/games', 'example/keys']
    assert playerok.place(feed(1)) is None and playerok.place({'game': {'slug': 'a?b'}, 'category': {'slug': 'keys'}}) is None


@pytest.mark.parametrize('text, codes', [
    ('Укр. UA', ['UA']), ('СНГ+Беларусь', ['CIS', 'BY']), ('Беларусь+СНГ, не РФ', ['BY', 'CIS']),
    ('Любой регион', []), ('Турция/Аргентина', ['TR', 'AR']), ('Россия + весь мир', []),
])
def test_regions(text, codes):
    assert t.regions(text) == codes


def test_same_name_is_not_guessed():
    assert t.Games({'1': 'Prey', '2': 'PREY'}).by_name('prey') is None


@pytest.mark.parametrize('name, title, same', [
    ("Tom Clancy's Ghost Recon®", "🎁 (PC) TOM CLANCY’S GHOST RECON BREAKPOINT | STEAM GIFT", False),
    ('God of War', 'God of War Ragnarök | STEAM GIFT', False),
    ('Among Us', '✅ Among Us VR за 10 минут (Steam Россия)', False),
    ('Among Us', '✅ Among Us за 10 минут (Steam Россия)', True),
    ('SPORE™', '24/7⚡️ SPORE™ | 🌍РФ+МИР | 🎁Steam', True),
    ('Red Dead Redemption', '〘✦〙RED DEAD REDEMPTION STANDARD〖✦〗RU〖✦〗STEAM ПОДАРОК', True)])
def test_title_names_exactly_this_game(name, title, same):
    assert t.names_exactly(name, title) == same


@pytest.mark.parametrize('title, english', [
    ('🎁 Хаус Флиппер 2 | Steam Gift', '🎁 House Flipper 2 | Steam Gift'),
    ('ХАУС   ФЛИППЕР RU', 'House Flipper RU'),
    ('Призрак Цусимы: Режиссерская версия', "Ghost of Tsushima DIRECTOR'S CUT"),
    ('Хаус Флиппера', 'Хаус Флиппера'),
    ('Rust', 'Rust'),
])
def test_russian_names_become_english(title, english):
    names = {'Хаус Флиппер': 'House Flipper', 'Хаус Флиппер 2': 'House Flipper 2',
             'Призрак Цусимы: Режиссёрская версия': "Ghost of Tsushima DIRECTOR'S CUT", '': 'x'}
    assert t.renamer(names)(title) == english
    assert t.renamer({'': 'x'})(title) == title


def test_every_site_knows_both_names():
    english, russian = "Marvel's Spider-Man 2", 'Marvel Человек-Паук 2'
    titles = [f'{n} | Steam Gift | Казахстан' for n in (english, russian, russian + ' ключ')]
    assert len(playerok.offers('1', english, [feed(i, x) for i, x in enumerate(titles)], also=russian)) == 2
    asked = []

    class Site:
        def lots(self, section, query):
            asked.append((section, query))
            return []
    playerok.check(Site(), '1', english, 'marvel/keys', russian)
    assert asked == [('steam/games', english), ('steam/games', russian), ('marvel/keys', english), ('marvel/keys', russian)]
    record = card(russian + ' Steam Gift', COUNTRIES, group('Издание', variant(russian), variant(russian + ' Deluxe', 50)))
    assert {r['region'] for r in ggsel.parse(record, '7', '1', english, russian)} == {'RU', 'KZ', 'CIS'}
    rows = funpay.items(''.join(lot(i, x, region='Казахстан') for i, x in enumerate((russian + ', Казахстан', english + ', Казахстан'))))
    assert {r['app'] for r in funpay.offers(funpay.MAIN, rows, t.Games({'1': english}, {'1': russian}))} == {'1'}
    assert len(funpay.offers(funpay.MAIN, rows, t.Games({'1': english}, {'1': russian}))) == 2


@pytest.mark.parametrize('option, codes', [
    ('СНГ: Азербайджан, Армения, Грузия, Кыргызстан, Молдова, Таджикистан, Туркменистан, Узбекистан', ['CIS', 'UZ']),
    ('СНГ: Армения, Азербайджан, Туркменистан и Узбекистан', ['CIS', 'UZ']),
    ('Беларусь, Армения, Республика Молдова', ['BY', 'CIS']),
    ('Евросоюз € (страны, официально входящие в ЕС)', ['EU']),
    ('Китайская Народная Республика', ['CN']),
    ('Любой регион', []),
])
def test_long_names_of_countries(option, codes):
    assert t.regions(option) == codes


def test_ggsel_search_reads_every_page(monkeypatch):
    asked = []

    def answer(url, data, **kw):
        asked.append(data.get('search_after'))
        start = (data.get('search_after') or [0])[0]
        return {'data': {'items': [{'id_goods': n, 'sort': [n]} for n in range(start + 1, min(start + 60, 130) + 1)]}}
    monkeypatch.setattr(ggsel, 'fetch_json', answer)
    monkeypatch.setattr(ggsel.time, 'sleep', lambda s: None)
    items, whole = ggsel.search('x', 4)
    assert len(items) == 130 and whole and asked == [None, [60], [120]]
    assert ggsel.search('x', 2)[1] is False
    monkeypatch.setattr(ggsel, 'fetch_json', lambda *a, **k: {'data': None})
    with pytest.raises(ggsel.Failed):
        ggsel.search('x')


def test_ggsel_cards_worth_reading():
    games = t.Games({'1': 'Example Game', '2': 'Example Game Online', '3': 'Other'}, {'1': 'Пример игры'})
    card = lambda lot, name, price, sold=0: dict(id_goods=lot, name=name, price_wmr=price, cnt_sell=sold, is_active=True)
    items = [card(1, 'Example Game Steam Gift', 500), card(2, 'Example Game | STEAM GIFT | АВТО', 400), card(3, 'Пример игры Steam Gift', 450),
             card(4, 'Example Game Steam Gift Турция', 900), card(5, 'Example Game STEAM РОССИЯ', 990, 77),
             card(6, 'Example Game Online Steam Gift', 10), card(7, 'Example Game - DLC Steam Gift', 10),
             card(8, 'Example Game Steam ключ', 10), card(9, 'Example Game 2 Steam Gift', 10)]
    assert set(ggsel.choose(items, '1', games, 10)) == {'1', '2', '3', '4', '5'}
    # The best sold one shows the demand, then the cheapest without a country and the cheapest for a country.
    assert list(ggsel.choose(items, '1', games, 3)) == ['5', '2', '3']


@pytest.mark.parametrize('title, label, code', [
    ('Example Game * STEAM GIFT РОССИЯ АВТОДОСТАВКА', None, 'RU'), ('Example Game STEAM GIFT РФ + СНГ', None, None),
    ('Example Game STEAM GIFT РОССИЯ', 'Ваш регион', None)])
def test_ggsel_country_in_a_plain_title(title, label, code):
    options = [{'label': label, 'required': 1, 'variants': [{'text': 'Да', 'visible': 1, 'modify_value': 0}]}] if label else []
    record = {'retval': 0, 'product': dict(id=7, is_available=1, name=title, info='', currency='RUB', price=100, options=options, seller={'name': 's'})}
    if code:
        assert [r['region'] for r in ggsel.parse(record, '7', '1', 'Example Game')] == [code]
    else:
        with pytest.raises(ggsel.Reject, match='country'):
            ggsel.parse(record, '7', '1', 'Example Game')
