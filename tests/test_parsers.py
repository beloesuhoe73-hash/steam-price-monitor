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


def page(title='Example Game Steam Gift', **fields):
    fields = {'Регион': 'Россия', 'Способ получения': 'Подарок', 'Платформа': 'Steam', **fields}
    return '\n'.join(['999 ₽', title, 'Купить', *(x for pair in fields.items() for x in pair)])


def test_playerok():
    assert playerok.parse('Example Game', 'Example Game Steam Gift', page(), 'Shop') == ('RU', 99900, 'Shop')
    for fields in ({'Регион': 'Любой'}, {'Издание': 'Deluxe'}, {'Платформа': 'Xbox'}, {'Способ получения': 'Ключ'}):
        with pytest.raises(playerok.Skip):
            playerok.parse('Example Game', 'Example Game Steam Gift', page(**fields), 'Shop')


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
