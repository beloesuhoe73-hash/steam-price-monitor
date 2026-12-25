"""Reading titles, countries and prices. No network and no database here."""
import re
import unicodedata

REGIONS = {
    'RU': 'Россия', 'UA': 'Украина', 'KZ': 'Казахстан', 'BY': 'Беларусь', 'CIS': 'СНГ', 'UZ': 'Узбекистан',
    'TR': 'Турция', 'AR': 'Аргентина', 'DE': 'Германия', 'PL': 'Польша', 'GB': 'Великобритания',
    'CH': 'Швейцария', 'NO': 'Норвегия', 'EU': 'Европа', 'BR': 'Бразилия', 'MX': 'Мексика', 'CL': 'Чили',
    'CO': 'Колумбия', 'PE': 'Перу', 'UY': 'Уругвай', 'CR': 'Коста-Рика', 'US': 'США', 'CA': 'Канада',
    'IN': 'Индия', 'PK': 'Пакистан', 'BD': 'Бангладеш', 'LK': 'Шри-Ланка', 'ID': 'Индонезия',
    'MY': 'Малайзия', 'PH': 'Филиппины', 'SG': 'Сингапур', 'TH': 'Таиланд', 'VN': 'Вьетнам', 'CN': 'Китай',
    'HK': 'Гонконг', 'TW': 'Тайвань', 'JP': 'Япония', 'KR': 'Южная Корея', 'AE': 'ОАЭ',
    'SA': 'Саудовская Аравия', 'QA': 'Катар', 'KW': 'Кувейт', 'AU': 'Австралия', 'NZ': 'Новая Зеландия',
    'ZA': 'ЮАР',
}


def norm(s):
    s = unicodedata.normalize('NFKC', re.sub('[™®©]', '', s or '')).lower().replace('ё', 'е')
    return ' '.join(re.findall(r'[a-zа-я0-9]+', re.sub(r"['’`]", '', s)))


_NAMES = {norm(label): code for code, label in REGIONS.items()}
_NAMES.update({code.lower(): code for code in REGIONS})
_NAMES.update({
    'рф': 'RU', 'ру': 'RU', 'rus': 'RU', 'russia': 'RU', 'российская федерация': 'RU',
    'укр': 'UA', 'ukraine': 'UA', 'кз': 'KZ', 'казахстан кз': 'KZ', 'kazakhstan': 'KZ',
    'белоруссия': 'BY', 'belarus': 'BY', 'рб': 'BY', 'cis': 'CIS', 'страны снг': 'CIS',
    'tur': 'TR', 'turkey': 'TR', 'usa': 'US', 'страны европы': 'EU', 'europe': 'EU',
    'uk': 'GB', 'англия': 'GB', 'корея': 'KR', 'argentina': 'AR', 'евросоюз': 'EU', 'южная африка': 'ZA',
    'объединенные арабские эмираты': 'AE', 'китайская народная республика': 'CN',
})


def _one_region(s):
    x = norm(s)
    if x in _NAMES:
        return _NAMES[x]
    # «Укр. UA», «США USA», «RU Россия»: every word group must name the same country.
    words = x.split()
    for cut in range(1, len(words)):
        a, b = _NAMES.get(' '.join(words[:cut])), _NAMES.get(' '.join(words[cut:]))
        if a and a == b:
            return a
    return None


def regions(s):
    """Countries named by one option. An unknown part makes the whole option unknown."""
    s = re.sub(r'\([^()]*\)', ' ', s)                       # «СНГ (кроме RU, UA)»
    s = re.sub(r',?\s*(?:не|кроме|без)\s.*$', '', s, flags=re.I)   # «Беларусь+СНГ, не РФ»
    out = []
    for part in re.split(r'[+/,|&]|\s+и\s+', s):
        if not norm(part):
            continue
        code = _one_region(part)
        if not code:
            return []
        if code not in out:
            out.append(code)
    return out


# Two-letter codes that are also ordinary words («no», «in») are left out: a title is free text.
_IN_TITLE = {k: v for k, v in _NAMES.items() if len(k) > 2 or k in ('ru', 'рф', 'ру', 'kz', 'кз', 'by', 'рб', 'ua', 'tr')}
_IN_TITLE.update({'eu': 'EU', 'arg': 'AR', 'россии': 'RU', 'казахстана': 'KZ', 'беларуси': 'BY', 'украины': 'UA', 'турции': 'TR'})
# «СНГ: Азербайджан, Армения, …»: Steam has one price for them. In a free title such a word may mean one country only.
_NAMES.update(dict.fromkeys(('азербайджан', 'армения', 'грузия', 'кыргызстан', 'киргизия', 'молдова', 'республика молдова',
                             'таджикистан', 'туркменистан'), 'CIS'))
_COUNTRY = re.compile(r'\b(?:%s)\b' % '|'.join(sorted(map(re.escape, _IN_TITLE), key=len, reverse=True)))
_EXCEPT = r'(?<!\w)(?:кроме|без|не|недоступн\w*|except)\s'


def title_regions(title):
    """Countries named anywhere in a free title: «🌍 РФ + МИР», «для России | СНГ (без РФ)»."""
    s = unicodedata.normalize('NFKC', title)
    s = re.sub(r'[🙅⛔❌🚫][^\w]*', ' кроме ', s)
    s = re.sub(rf'[(\[][^()\[\]]*{_EXCEPT}[^()\[\]]*[)\]]', ' ', s, flags=re.I)
    s = re.sub(rf'{_EXCEPT}[\w\s+,/&()]*', ' ', s, flags=re.I)
    return list(dict.fromkeys(_IN_TITLE[m] for m in _COUNTRY.findall(norm(s))))


def region(s):
    found = regions(s)
    return found[0] if len(found) == 1 else None


def amount(s):
    """«1 234,50 ₽» -> kopecks."""
    m = re.fullmatch(r'\s*(\d{1,3}(?:[ \xa0\u202f]\d{3})+|\d+)(?:[.,](\d{1,2}))?\s*₽\s*', s or '')
    if not m:
        return None
    value = int(re.sub(r'\s', '', m[1])) * 100 + int((m[2] or '').ljust(2, '0'))
    return value if 0 < value <= 100_000_000 else None


STANDARD = re.compile(r'\b(?:standard|standart|стандартн\w*|базов\w*|обычн\w*|base)(?: (?:edition|издани\w*|верси\w*|game))?\b')
EDITION = re.compile(
    r'\b(?:deluxe|делюкс|ultimate|premium|gold|goty|complete|definitive|season|bundle|pack|edition|upgrade|'
    r'collection|trilogy|remaster\w*|director\w*|издани\w*|набор|комплект|dlc|дополнени\w*|expansion|pass|soundtrack|саундтрек)\b')
CHOICE = re.compile(r'\b(?:выбор|выбери\w*)(?: (?:издани\w*|верси\w*|регион\w*|стран\w*))?\b')
NOT_GIFT = re.compile(
    r'\b(?:ключ\w*|key|keys|аренд\w*|прокат\w*|аккаунт\w*|account|offline|офф?лайн|гостев\w*|пробн\w*|trial|guest|'
    r'предзаказ\w*|preorder|доплат\w*|рандом\w*|случайн\w*|random|валют\w*|пополнен\w*|подписк\w*|xbox|ps[45]|epic|gog|'
    r'любая игра|не подарок|не гифт|с заходом)\b')
NOISE = re.compile(
    r'^(?:(?:24 7|авто\w*|auto\w*|steam|стим|gift|gifts|гифт\w*|подар\w*|скидка|россия|рф|ru|sale|игра|купить) )+')
TAIL = re.compile(
    r'^(?:steam|стим|ru|рф|ру|росси\w*|авто\w*|auto\w*|gift\w*|подар\w*|гифт\w*|ua|kz|by|tr|global|мгновенн\w*|доставк\w*|'
    r'украин\w*|казахстан\w*|беларус\w*|турци\w*|аргентин\w*|все|весь|мир|пк|pc|регион\w*|снг|для|быстр\w*|гарантия|на|'
    r'за|в|игра|cis|kzt?|uah?|лучш\w*|низк\w*|моментальн\w*|24|0|экшен|приключен\w*|страна|любо\w*|без|вашу?|ваш)(?: |$)')
LEAD = re.compile(
    r'^(?:(?:24 7|от|на|в|для|and|и|топ|хит|new|sale|скидк\w*|купить|игр\w*|game|steam|стим|gift\w*|гифт\w*|подар\w*|пк|pc|'
    r'авто\w*|auto\w*|delivery|доставк\w*|выдач\w*|момент\w*|мгновенн\w*|быстр\w*|ссылк\w*|дешев\w*|standard|edition|'
    r'стандартн\w*|издани\w*|рф|ру|ru|росси\w*|кз|kz|казахстан\w*|снг|cis|рб|by|беларус\w*|укр\w*|ua|мир|весь|все|любо\w*|'
    r'регион\w*|global)(?: |$))*$')
SEQUEL = re.compile(r'^(?:\d{1,4}|i{2,3}|iv|vi{0,3}|ix|x)(?: |$)')


def renamer(names):
    """Function that puts the English name of a game instead of the Russian one: {russian: english}."""
    found = {''.join(norm(ru).split()): en for ru, en in names.items() if ru and norm(ru)}
    if not found:
        return lambda title: title
    words = sorted((norm(ru).split() for ru in names if ru and norm(ru)), key=lambda w: -len(' '.join(w)))
    any_name = re.compile(r'(?<!\w)(?:%s)(?!\w)' % '|'.join(
        r'[\W_]*'.join(re.escape(x).replace('е', '[её]') for x in w) for w in words), re.I)
    return lambda title: any_name.sub(lambda m: found[''.join(norm(m[0]).split())], title)


def after_name(name, title):
    """Text after the game name, or None if the title is about something else.

    Extra words that are neither delivery words nor an edition mean another product
    («Slay the Spire 2» for «Slay the Spire»)."""
    n, t = norm(name), norm(title)
    if not n:
        return None
    for s in (t, NOISE.sub('', t)):
        if s == n:
            return ''
        if s.startswith(n + ' '):
            tail = s[len(n) + 1:]
            # «24/7» after the name is a delivery note, any other number is a sequel.
            if SEQUEL.match(tail) and not tail.startswith('24 7'):
                return None
            rest = CHOICE.sub(' ', STANDARD.sub(' ', tail)).strip()
            rest = ' '.join(rest.split())
            if not rest or TAIL.match(rest) or EDITION.search(rest):
                return tail
            return None
    return None


def fragments(title):
    """Pieces of a title between decorations: «СКИДКА【PEAK】БОНУС»."""
    return re.split(r"[^\w\s:'’`&.,!–—-]+", unicodedata.normalize('NFKC', re.sub('[™®©]', '', title)))


def names_exactly(name, title):
    """False when the title is about another product: «God of War Ragnarök» for «God of War»,
    «The Longest Journey» for «Journey»."""
    n, tails = norm(name), []
    for part in map(norm, fragments(title)):
        m = re.search(rf'(?:^| ){re.escape(n)}(?: |$)', part)
        if m:
            if not LEAD.match(part[:m.start()].strip()):
                return False
            tails.append(' '.join(CHOICE.sub(' ', STANDARD.sub(' ', part[m.end():])).split()))
    return bool(tails) and all(not x or TAIL.match(x) for x in tails)


def base_edition(name, text):
    """True when an edition label means the plain game."""
    n, t = norm(name), norm(text)
    if t == n:
        return True
    if t.startswith(n + ' '):
        t = t[len(n) + 1:]
    elif EDITION.search(n):
        return False
    return not STANDARD.sub('', t).strip()


def tail_edition(tail):
    """'base', 'choice' or 'other' for the text after the game name."""
    if CHOICE.search(tail):
        rest = CHOICE.sub(' ', STANDARD.sub(' ', tail))
        return 'other' if EDITION.search(rest) else 'choice'
    return 'other' if EDITION.search(STANDARD.sub(' ', tail)) else 'base'


def says_gift(title, body=''):
    text = norm(title + ' ' + body[:1700])
    if re.search(r'\b(?:не|not) (?:(?:a|steam|стим|является|это) )*(?:гифт\w*|gift|подар\w*)\b', text):
        return False
    if re.search(r'\b(?:поставляется|выдается|получите|выдача|продается) (?:steam )?(?:ключ\w*|key|аккаунт\w*)\b', text):
        return False
    if NOT_GIFT.search(norm(title)):
        return False
    return bool(re.search(r'\b(?:гифт\w*|gift\w*|подар(?:ок|ком|ка|ки|ков)|подарен\w*)\b', text))


class Games:
    """Catalogue index: exact names first, then the longest matching name."""

    def __init__(self, names, also=None):
        self.names = dict(names)
        self.retitle = renamer({ru: self.names[app] for app, ru in (also or {}).items() if app in self.names})
        self.exact, self.first = {}, {}
        for app, name in self.names.items():
            n = norm(name)
            if len(n) < 2:
                continue
            self.exact.setdefault(n, []).append(app)
            self.first.setdefault(n.split()[0], []).append((n, app))
        for rows in self.first.values():
            rows.sort(key=lambda r: -len(r[0]))

    def by_name(self, text):
        found = self.exact.get(norm(text), [])
        return found[0] if len(found) == 1 else None

    def by_title(self, title):
        t = norm(title)
        for s in dict.fromkeys((t, NOISE.sub('', t))):
            if not s:
                continue
            hits = [(n, app) for n, app in self.first.get(s.split()[0], []) if s == n or s.startswith(n + ' ')]
            if not hits:
                continue
            longest = [app for n, app in hits if len(n) == len(hits[0][0])]
            if len(longest) != 1:
                return None
            return longest[0] if after_name(self.names[longest[0]], title) is not None else None
        return None

    def by_decorated(self, title):
        """«СКИДКА【PEAK】БОНУС»: look at every fragment between decorations.

        Exactly one game may be named, and nothing in the title may hint at an edition."""
        found = set()
        for part in fragments(title):
            n = norm(part)
            if len(n) < 4 or regions(part) or not NOISE.sub('', n + ' ').strip():
                continue
            app = self.by_title(part)
            if app:
                found.add(app)
        if len(found) != 1:
            return None
        app = found.pop()
        rest = norm(title).replace(norm(self.names[app]), ' ')
        return None if EDITION.search(STANDARD.sub(' ', rest)) else app
