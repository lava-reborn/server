"""One season, immutable item IDs. Calendar time is independent of play time."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import os
import time

MSK = timezone(timedelta(hours=3))


def midnight(y, m, d):
    return int(datetime(y, m, d, tzinfo=MSK).timestamp())


PARCELS = {
    60122: (31276, 'Именная коробка', 'Передайте Снеговику у новогодней ёлки.'),
    60123: (31277, 'Коробка с булочками', 'Передайте адресату из журнала заданий.'),
}
CERTIFICATE = 60121
CERT_PRICE = 3000  # hundredths of an ounce
CERT_NAME = 'Сертификат на специализацию'
CERT_DESC = ('Только для купившего персонажа. Передать нельзя. Один на аккаунт. После открытия 4-го места даёт ещё одно '
             'свободное место у преподавателя. Займите все открытые места. '
             'В мирной локации введите /нг купон. Без срока действия.')

OPEN = midnight(2026, 12, 20)
CLOSE = midnight(2027, 1, 16)
LAST_ENTRY = CLOSE - 900
EXCHANGE_END = CLOSE + 2 * 86400
EXPIRY = midnight(2027, 3, 1)
EXPIRED = 'Срок активации истёк 01.03.2027 в 00:00 МСК.'


def enabled(channel, now=None):
    end = {'sales': CLOSE, 'quests': CLOSE, 'patrol': LAST_ENTRY,
           'exchange': EXCHANGE_END}[channel]
    return (os.getenv('LAVA_NY27_' + channel.upper()) == '1'
            and OPEN <= (time.time() if now is None else now) < end)


@dataclass(frozen=True)
class Dose:
    base: int
    title: str
    stat: str
    value: int
    minutes: int
    gold: int
    quota: int
    plus: bool = False

    @property
    def online_only(self):
        return self.stat in ('xp', 'drop')

    def description(self):
        bonus = '×4' if self.stat == 'drop' else '+%d%s' % (
            self.value, '%' if self.stat == 'xp' else '')
        clock = 'только онлайн' if self.online_only else 'время идёт и после выхода из игры'
        extra = {
            'drop': 'Только обычные трофеи и патроны. Без золота, коллекций и квестовых наград. ',
            'hp': 'Увеличивает максимум без лечения. ',
            'sp': 'Увеличивает максимум без восстановления. ',
        }.get(self.stat, '')
        if self.stat in ('cp', 'ce'):
            bonus += ' ед.'
        return (f'{self.title} {bonus}, {self.minutes} мин ({clock}). {extra}'
                'Личное. Активировать до 01.03.2027 00:00 МСК.')


DOSES = {
    60112: Dose(3473, 'Заяц · ловкость', 'dex', 7, 60, 60, 2),
    60113: Dose(3476, 'Оливье · сила', 'str', 7, 60, 60, 2),
    60114: Dose(3470, 'Шоколад · интеллект', 'int', 7, 60, 60, 2),
    60115: Dose(3897, 'Будильник · ОД', 'od', 30, 120, 12, 10),
    60116: Dose(4183, 'Хрупкий шар · крит', 'cp', 40, 60, 140, 2),
    60117: Dose(4185, 'Венок · антикрит', 'ce', 40, 60, 140, 2),
    60118: Dose(3114, 'Орех · опыт', 'xp', 65, 30, 240, 7),
    60119: Dose(3789, 'Мешок · добыча', 'drop', 4, 40, 50, 7),
    60120: Dose(3114, 'Орешек Снегурочки · опыт', 'xp', 25, 30, 0, 0),
}
for index, (rank, base, hp, sp, minutes, price) in enumerate((
        ('МК I', 4919, 93, 187, 20, 10), ('МК III', 4923, 150, 300, 40, 48),
        ('МК V', 4927, 210, 420, 60, 110), ('МК VII', 4931, 270, 540, 80, 170),
        ('МК IX', 4935, 300, 600, 100, 240), ('Плюс', 4936, 375, 750, 30, 250))):
    DOSES[60100 + index] = Dose(base, 'Курочка ' + rank + ' · HP', 'hp', hp,
                                minutes, price, 6, rank == 'Плюс')
    DOSES[60106 + index] = Dose(base + 20, 'Шампанское ' + rank + ' · SP', 'sp', sp,
                                minutes, price, 6, rank == 'Плюс')
PERSONAL = frozenset((*DOSES, *PARCELS, CERTIFICATE))
ONLINE = tuple(i for i, d in DOSES.items() if d.online_only)
