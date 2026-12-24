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
MANDARIN = 60138
MANDARIN_COUNT = 20
STOLEN_GIFT = 60153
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
                     'Под нарядной обёрткой спрятаны новогодние угощения.'),
    **{tid: (4719 + i, f'Новогодние сказки. Страница {i + 1} из 6',
             'Собери шесть страниц и отнеси их Деду Морозу.') for i, tid in enumerate(BOOK_PAGES)},
    STORYBOOK: (2261, 'Волшебная книга со сказками',
                'Старые добрые зимние сказки.'),
    STOLEN_GIFT: (3123, 'Похищенный подарок', 'Собери десять подарков и верни их Деду Морозу.'),
    MANDARIN: (36614, 'Золотой мандарин', 'Собери двадцать штук и отнеси под ёлку.'),
    YAGA_KEY: (YAGA_KEY, 'Ключ от сундука Бабы Яги',
               'Один из шести ключей от сундуков со сказками.'),
    SNOWFLAKE: (968, 'Снежинка', 'Удивительное дело — даже в пустыне не тает! Снеговик меняет снежинки на подарки.'),
    BANANA: (3571, 'Банан', 'Длинный, жёлтый и упругий.'),
    DAILY_GIFT: (3123, 'Новогодний подарок',
                 'Открой подарок в рюкзаке в мирной локации.'),
    60136: (2272, 'Письмо беженца', 'На конверте выведено: «Доброму беженцу в Вади-Хальфе».'),
    60137: (2272, 'Письмо из Хальфы', 'На конверте выведено: «Местному жителю в Вади-Хальфе».'),
    60122: (31276, 'Именная коробка', 'На крышке твоё имя. Покажи коробку Снеговику у ёлки.'),
    60123: (31277, 'Коробка с булочками', 'Под крышкой ещё тепло. Пахнет корицей и свежей сдобой.'),
}
DELIVERY_ITEMS = frozenset((60122, 60123, 60136, 60137, MANDARIN, STOLEN_GIFT, *BOOK_PAGES, *CAMP_TOYS))
BARMALEY_VACCINE = 4744  # Barmaley_Buff_NY, W.A.L-O
VACCINE_SECONDS = 600
VACCINE_CRIT_POINTS = 25
VACCINE_DESC = ('Снимает заморозку и обездвиживание, возвращает здоровье, выносливость и половину ОД. '
                'На десять минут придаёт сил в бою. Одна доза. Только для себя.')
CERTIFICATE = 60121
BAG_USE_ITEMS = frozenset((*TREE_GIFTS, FESTIVE_BUNDLE, DAILY_GIFT, CERTIFICATE))
CERT_PRICE = 3000  # hundredths of an ounce
CERT_NAME = 'Сертификат на специализацию'
CERT_DESC = ('Открывает у преподавателя дополнительное место для специализации. '
             'Сначала займите все доступные места, включая четвёртое.')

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


# Original holiday flavour (texts.xml 222–245, 493–494, 546–563, 46939, 49573).
_HOLIDAY_TEXT = {
    'dex': 'Игрушка придаст вам ловкости на некоторое время.',
    'per': 'Стоит подержать в руках эту взрывоопасную игрушку, и вы острее чувствуете опасность.',
    'str': 'Ещё одно блюдо традиционного новогоднего застолья. Как следует перекусив, вы чувствуете себя счастливым человеком.',
    'int': 'Плитка белого молочного шоколада. А ещё он для мозга полезен! Можно много запомнить.',
    'od': 'Делу — время, а потехе — час! Заведите будильник, и вы сможете сделать гораздо больше, не отвлекаясь по мелочам.',
    'xp': 'Освободите время и используйте его для получения дополнительного опыта.',
    'sta': 'Вкусная булочка домашнего приготовления. Напоминает о доме.',
    'ice': 'Приятно охлаждает в жару. В заботе о ближнем главное — не перестараться.',
    'drop': 'Когда вы развяжете этот мешок, хранящаяся в нём волшебная сила позволит найти ещё больше подарков.',
    'cp': 'Очень хрупкий стеклянный шар. Если его разбить, осколки могут нанести противнику критический урон.',
    'ce': 'Венок из кевларовой мишуры прикроет вас от вражеского огня.',
    'anti_xp': 'Лизните сосульку, и на время вам станет совсем не до учёбы.',
    'hp': 'Ничто так не поднимает здоровье, как хорошо прожаренная индейка.',
    'sp': 'Приятный на вкус тонизирующий напиток, поднимающий вашу выносливость.',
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
        return self.flavour or _HOLIDAY_TEXT[self.stat]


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

# The ordinary vendors still stock different historical grades by city.
FEAST_ANCHORS = {60100: frozenset((4919, 4923, 4927, 4931)),
                 60106: frozenset((4939, 4943, 4947, 4951))}
FEAST = tuple(FEAST_ANCHORS)
FEAST_ALIASES = {}
for tid, base, title, stat, value in ((60100, 4919, 'Индейка', 'hp', 93),
                                      (60106, 4939, 'Детское Шампанское', 'sp', 187)):
    DOSES[tid] = Dose(base, title, stat, value, 60, 0, 25, afro=100, daily=3)
    for old_id in range(tid + 1, tid + 6):
        FEAST_ALIASES[old_id] = tid
        DOSES[old_id] = replace(DOSES[tid], afro=0, quota=0)
FROST_HAT = 1008
# Season lifetime and character binding are independent. Purchased tree gifts
# stay tradable, while the certificate, vaccine and souvenir stay personal.
SEASONAL_PERSONAL = frozenset((*DOSES, *PARCELS, *CAMP_TOYS))
PERSONAL = SEASONAL_PERSONAL | {CERTIFICATE, BARMALEY_VACCINE, FROST_HAT}
NO_DISCARD = PERSONAL.union(TREE_GIFTS)


COLLECTIBLES = frozenset((MANDARIN, BANANA, YAGA_KEY))


def can_pick_up(type_id, owner, reason, cid, now, store=None):
    if type_id in CAMP_TOYS:
        import ny27_camps
        task = ny27_camps.toy_task(store, cid, now) if owner == cid and store else None
        return bool(task and reason == f"ny_toys:{task['q_id']}" and not store.items_of(cid, type_id=type_id))
    if type_id in BOOK_PAGES:
        import ny27_quests as story
        import ny27_store as ledger
        if not store or owner != cid or not enabled('quests', now):
            return False
        task = next((r for r in store.quests(cid) if r['type'] == story.BOOK_BIND), None)
        if not task or task['complete'] or reason not in (f"ny_story:{task['q_id']}", f"ny_page:{task['q_id']}"):
            return False
        return not store.items_of(cid, type_id=type_id) and not ledger.claimed(
            store.db, store.character(cid)['account_id'], ledger.book_day_key(True, now))
    if type_id in COLLECTIBLES or type_id == STOLEN_GIFT:
        if not store or owner != cid or not OPEN <= now < EXPIRY:
            return False
        if type_id == STOLEN_GIFT:
            import ny27_mansion
            task = ny27_mansion.mission(store, cid)
            return bool(task and not task['complete'] and reason in {
                f"ny_gift:{slot}:{task['q_id']}" for slot in range(10)})
        import ny27_quests
        return ny27_quests.active_drop(store, cid, type_id, reason)
    if type_id not in PERSONAL:
        return reason not in ('ny_story', 'ny_toys') or owner == cid
    return False


ONLINE = tuple(i for i, d in DOSES.items() if d.online_only)
