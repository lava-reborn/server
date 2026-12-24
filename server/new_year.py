"""One season, immutable item IDs. Calendar time is independent of play time."""
from dataclasses import dataclass, replace
from functools import cached_property
from datetime import datetime, timedelta, timezone
import os
import time

MSK = timezone(timedelta(hours=3))


def midnight(y, m, d):
    return int(datetime(y, m, d, tzinfo=MSK).timestamp())


DAILY_GIFT = 60129
BANANA = 60134
SNOWMAN = 6540
SNOWFLAKE = 60135
TREE = 6538
SNOW_MAIDEN_OASIS = 1448
TREE_GIFTS = {
    60140: 'Голубой подарок с ёлки (10 ур.)',
    60141: 'Зелёный подарок с ёлки (12 ур.)',
    60142: 'Жёлтый подарок с ёлки (14 ур.)',
    60143: 'Красный подарок с ёлки (16 ур.)',
    60144: 'Золотой подарок с ёлки (18 ур.)',
}
TREE_GIFT_DESC = ('Внутри набор припасов с камнями или один редкий приз. '
                  'Подари или выбери «Использовать» в рюкзаке в мирной локации. Приз может стоить дешевле подарка.')
BANANA_COUNT = 20
YAGA_KEY = 36615  # Original SimpleObject/key_NY, already in the client.
YAGA_KEY_COUNT = 6
ICICLE = 60130
ICE_CREAM = 60133
FROZEN_TIME = 60139
BOOK_PAGES = tuple(range(60145, 60151))
STORYBOOK = 60151
FESTIVE_BUNDLE = 60152
FIELD_ELF_NAME_ID = 8200107
CAMP_TOYS = {3156: 'Игрушечный самолётик', 3157: 'Ёлочная игрушка'}
BOOK_ITEMS = frozenset((*BOOK_PAGES, STORYBOOK))
PARCELS = {
    FESTIVE_BUNDLE: (3123, 'Праздничный свёрток',
                     '15 личных угощений. Открой в рюкзаке в мирной локации до 1 марта.'),
    **{tid: (4719 + i, f'Зимние сказки. Страница {i + 1} из 6',
             'Собери 6 разных страниц и отнеси к ёлке до 1 марта.') for i, tid in enumerate(BOOK_PAGES)},
    STORYBOOK: (2261, 'Волшебная книга со сказками',
                'Дед Мороз на причале Вади-Хальфы даст 50 000 афро. После спасения можно выбрать золото раз за сезон. Одна сдача в сутки на аккаунт.'),
    YAGA_KEY: (YAGA_KEY, 'Ключ от сундука Бабы Яги',
               'Один из шести ключей от сундуков со сказками. При отмене задания ключи исчезнут.'),
    SNOWFLAKE: (968, 'Снежинка', 'Личная. Обменивается у Снеговика. Исчезнет 01.03.2027 в 00:00 МСК.'),
    BANANA: (3571, 'Банан', 'Собери 20 бананов для Деда Мороза. При отмене задания бананы исчезнут.'),
    DAILY_GIFT: (3123, 'Новогодний подарок',
                 'Забери у ёлки комплект из 13 угощений до 1 марта.'),
    60122: (31276, 'Именная коробка', 'Передайте Снеговику у новогодней ёлки.'),
    60123: (31277, 'Коробка с булочками', 'Передайте адресату из журнала заданий.'),
}
BARMALEY_VACCINE = 4744  # Barmaley_Buff_NY, W.A.L-O
VACCINE_SECONDS = 600
VACCINE_CRIT_POINTS = 25
VACCINE_DESC = ('Личная, без срока годности. Не выпадает при гибели. Только на себя в бою, 0 ОД. Снимает заморозку и обездвиживание, '
                'полностью восстанавливает HP и SP, возвращает половину максимальных ОД. '
                'На 10 минут поверх других эффектов даёт +10 ко всем пяти характеристикам, '
                '+100 брони, +100 HP и SP, +25 п. п. к шансу крита и антикрита в пределах боевых ограничений.')
CERTIFICATE = 60121
BAG_USE_ITEMS = frozenset((*TREE_GIFTS, FESTIVE_BUNDLE, CERTIFICATE))
CERT_PRICE = 3000  # hundredths of an ounce
CERT_NAME = 'Сертификат на специализацию'
CERT_DESC = ('Персональный. На аккаунт одна покупка и одна награда. После открытия 4-го места даёт ещё одно '
             'свободное место у преподавателя. Займите все открытые места. '
             'В рюкзаке выберите «Использовать» и подтвердите повторно. Без срока действия.')

@dataclass(frozen=True)
class NewYearEvent:
    """MSK calendar for the edition ending in the given year, independent of uptime."""
    year: int

    @cached_property
    def opens(self):
        return midnight(self.year - 1, 12, 20)

    @cached_property
    def sales_end(self):
        return midnight(self.year, 1, 26)

    @cached_property
    def ice_start(self):
        return midnight(self.year - 1, 12, 23)

    @cached_property
    def closes(self):
        return midnight(self.year, 3, 1)

    @cached_property
    def last_entry(self):
        return self.closes - 15 * 60

    def enabled(self, channel, now=None):
        end = {'sales': self.sales_end, 'quests': self.closes, 'patrol': self.last_entry,
               'ice': self.sales_end, 'treats': self.closes, 'exchange': self.closes,
               'rentals': self.closes}[channel]
        clock = time.time() if now is None else now
        start = self.ice_start if channel == 'ice' else self.opens
        if not start <= clock < end:
            return False
        default = '0' if channel == 'patrol' else '1'
        return os.getenv(f'LAVA_NY{self.year % 100:02d}_' + ('SALES' if channel in ('ice', 'treats') else channel.upper()), default) == '1'


EVENT = NewYearEvent(2027)
OPEN = EVENT.opens
SALES_END = EVENT.sales_end
REMOTE_CLAIM_START = midnight(EVENT.year, 1, 16)
CLOSE = EXCHANGE_END = EXPIRY = EVENT.closes
BUNKER_LAST_ENTRY = CLOSE - 30 * 60
LAST_ENTRY = EVENT.last_entry
enabled = EVENT.enabled
EXPIRED = 'Срок действия истёк 01.03.2027 в 00:00 МСК.'


def effect_end(source, deadline):
    return min(deadline, EXPIRY) if source in DOSES else deadline


# Original holiday flavour (texts.xml 222–245, 493–494, 546–563, 46939, 49573). The numbers
# below the flavour always come from the live dose, including gift variants.
_HOLIDAY_TEXT = {
    'dex': ('Игрушка придаст вам ловкости на некоторое время.', 'Ловкость'),
    'per': ('Стоит подержать в руках эту взрывоопасную игрушку, и вы острее чувствуете опасность.', 'Восприятие'),
    'str': ('Ещё одно блюдо традиционного новогоднего застолья. Хорошенько подкрепитесь, и сил прибавится!', 'Сила'),
    'int': ('Плитка белого молочного шоколада. И вкусно, и для мозга полезно!', 'Интеллект'),
    'od': ('Делу время, а потехе час! Заведите будильник, и вы успеете гораздо больше.', 'Очки действия'),
    'xp': ('Освободите время и используйте его для получения дополнительного опыта.', 'Опыт'),
    'sta': ('Вкусная булочка домашнего приготовления. Напоминает о доме.', 'Телосложение'),
    'ice': ('Приятно охлаждает в жару. В заботе о ближнем главное — не перестараться.', 'Мороженое'),
    'drop': ('Развяжите мешок, и его волшебная сила поможет вам найти больше подарков.', 'Шанс добычи'),
    'cp': ('Разбейте этот хрупкий стеклянный шар, чтобы чаще наносить критические удары.', 'Крит'),
    'ce': ('Венок из кевларовой мишуры прикроет вас от вражеского огня.', 'Антикрит'),
    'anti_xp': ('Лизните сосульку, и на время вам станет совсем не до учёбы.', 'Опыт'),
    'hp': ('Традиционное блюдо новогоднего застолья. Хватит и вам, и гостям!', 'Максимум HP'),
    'sp': ('Пара глотков шампанского, и настроение поднимается. Уже и без шапки на улицу можно!', 'Максимум SP'),
}


@dataclass(frozen=True)
class Dose:
    base: int
    title: str
    stat: str
    value: int
    minutes: int
    gold: int
    quota: int | None
    afro: int = 0
    daily: int = 1
    stock_anchor: int | None = None
    flavour: str = ""

    @property
    def online_only(self):
        return self.stat in ('xp', 'anti_xp', 'drop')

    @property
    def sale_key(self):
        # Only crit and evasion originally had separate afro and gold counters.
        return self.stat + '_afro' if self.afro and self.stat in ('cp', 'ce') else self.stat

    def description(self):
        bonus = 'мусора и патронов ×4' if self.stat == 'drop' else '%+d%s' % (
            self.value, '%' if self.stat in ('xp', 'anti_xp') else '')
        clock = 'только онлайн' if self.online_only else 'и после выхода из игры'
        if self.stat == 'ice':
            bonus = '+35 HP, +70 SP'
        extra = {
            'ice': 'Повторное применение обновляет таймер. ',
            'anti_xp': 'Несовместимо с другими эффектами опыта. ',
            'drop': ('Золото — шанс ×2,5, снаряжение и ценности караванов — ×2. '
                     'Без бонуса к заданиям и коллекциям. '),
            'hp': 'Увеличивает максимум без лечения. ',
            'sp': 'Увеличивает максимум без восстановления. ',
        }.get(self.stat, '')
        if self.stat in ('cp', 'ce'):
            bonus += ' ед.'
        intro, label = _HOLIDAY_TEXT[self.stat]
        return (f'{self.flavour or intro} {label} {bonus}, {self.minutes} мин ({clock}). {extra}'
                'До 01.03.2027.')


ATTRIBUTES = ('str', 'dex', 'sta', 'per', 'int')
STAT_ITEMS = (60113, 60112, 60132, 60131, 60114)


def sale_channel(dose):
    if dose.stat == 'ice':
        return 'ice'
    return 'treats' if dose.stat in ('hp', 'sp') else 'sales'


DOSES = {
    FROZEN_TIME: Dose(3114, 'Замёрзшее время', 'xp', 50, 30, 0, 0),
    ICE_CREAM: Dose(4919, 'Мороженое', 'ice', 35, 5, 0, None, afro=3, daily=10, stock_anchor=4919),
    60131: Dose(3470, 'Игрушка-ракета', 'per', 10, 60, 0, 25, afro=100, daily=2, stock_anchor=4182),
    60132: Dose(3470, 'Булочка', 'sta', 10, 60, 0, 25, afro=100, daily=2, stock_anchor=4182),
    ICICLE: Dose(3207, 'Сосулька', 'anti_xp', -100, 60, 0, None,
                 afro=50, daily=3, stock_anchor=4182),
    60112: Dose(3473, 'Игрушка зайца', 'dex', 10, 60, 0, 25, afro=100, daily=2, stock_anchor=4182),
    60113: Dose(3476, 'Оливье', 'str', 10, 60, 0, 25, afro=100, daily=2, stock_anchor=4182),
    60114: Dose(3470, 'Белый шоколад', 'int', 10, 60, 0, 25, afro=100, daily=2, stock_anchor=4182),
    60115: Dose(3897, 'Будильник', 'od', 30, 60, 0, 7, afro=100, daily=2, stock_anchor=4182),
    # Retain previously issued gold doses without selling or awarding new ones.
    60116: Dose(4183, 'Хрупкий шар', 'cp', 40, 60, 0, 0),
    60117: Dose(4185, 'Игрушка из кевлара', 'ce', 40, 60, 0, 0),
    60118: Dose(3114, 'Крепкий орешек', 'xp', 50, 40, 0, 22, afro=100, daily=2, stock_anchor=4182,
                flavour='Тому, кто расколет этот орех, по зубам окажутся все неприятности в новом году!'),
    60119: Dose(3789, 'Мешок Деда Мороза', 'drop', 4, 40, 0, 10, afro=200, daily=1, stock_anchor=4182),
    60124: Dose(4182, 'Хрупкий шар', 'cp', 50, 5, 0, 75, afro=100, daily=5),
    60125: Dose(4184, 'Игрушка из кевлара', 'ce', 50, 5, 0, 75, afro=100, daily=5),
}
# Previously issued gifts keep their IDs and follow the same effects without extra shop entries.
for old_id, current_id in ((60120, 60118), (60126, 60112), (60127, 60113), (60128, 60114)):
    DOSES[old_id] = replace(DOSES[current_id], gold=0, afro=0, quota=0, stock_anchor=None)

for index, (rank, base, minutes) in enumerate((
        ('МК I', 4919, 20), ('МК III', 4923, 40), ('МК V', 4927, 60),
        ('МК VII', 4931, 80), ('МК IX', 4935, 100), ('Плюс', 4936, 30))):
    DOSES[60100 + index] = Dose(base, 'Жареная курочка ' + rank, 'hp', 93,
                                minutes, 0, 25 if index < 4 else 0, afro=100 if index < 4 else 0, daily=3)
    DOSES[60106 + index] = Dose(base + 20, 'Шампанское ' + rank, 'sp', 187,
                                minutes, 0, 25 if index < 4 else 0, afro=100 if index < 4 else 0, daily=3)
PERSONAL = frozenset((*DOSES, *PARCELS, *CAMP_TOYS, CERTIFICATE, BARMALEY_VACCINE))
ONLINE = tuple(i for i, d in DOSES.items() if d.online_only)
