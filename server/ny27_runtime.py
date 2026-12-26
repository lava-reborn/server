"""Event entry points shared by the chat, map heartbeat and interception."""
import asyncio
import math
import time

import new_year as ny
import ny27_arena as arena
import ny27_mansion as mansion
import storage
import ny27_camps as camps
import ny27_patrol as patrol
import ny27_quests as quests
import ny27_rewards as rewards
import ny27_store as ledger
from protocol import Str
import rooms

# Only the solo encounter is part of this season.
GROUP_ENCOUNTERS = False
PID = 2000000027
GROUP = 'Нужно 3–5 аккаунтов, уровни 6–18, разброс до 2. На каждом аккаунте нужно спасти Деда Мороза. Подойдите всей группой.'


def ready(s, *, trader_id=None):
    return (s and s.char_id and not s.closed and not s.combat.dead
            and getattr(s, 'training_effects', None) is None
            and (not s.inv.trade or (trader_id is not None and s.inv.trade.npc_id == trader_id
                                    and s.inv.trade_present(s.room)))
            and not s.combat.in_combat())


def at_mansion_hatch(s):
    return s.loc.id == quests.MANSION_TOWN and rewards.near(s, quests.MANSION_HATCH)


def at_bunker_return(s):
    return at_oasis(s) or (s.loc.id == arena.OASIS and rewards.near(s, quests.BUNKER_GATE))


def at_oasis(s):
    return s.loc.id == arena.OASIS and rewards.near(s, quests.SNEGUROCHKA)


class Runtime:
    def __init__(self, gmap, locations, online, store):
        self.map, self.rooms, self.online, self.store = gmap, locations, online, store
        # Keep the gathering place through battle, death and reconnect until town travel.
        self.clearing_visits = {}
        self.bot = patrol.Patrol()
        self.camp_schedule = camps.Schedule(store)
        self.field_camps = camps.FieldCamps(self)

    def position(self, now):
        if not GROUP_ENCOUNTERS or not ny.enabled('quests', now) or self.online.by_pid(PID):
            return None
        return self.bot.tick(now)

    def visible(self, s, at):
        if at and s in self.map.seen and s.on_map and not s.closed:
            x, y = s.current_pos()
            if math.hypot(x - at[0], y - at[1]) <= self.map.radius:
                return x, y

    def heartbeat(self):
        at = self.position(time.time())
        if not at:
            return
        x, y, segment = at
        a, b = patrol.CORNERS[(segment + 1) % 4]
        speed = 0 if self.bot.party or (x, y) == patrol.CORNERS[segment] else patrol.SPEED
        scale = speed / (math.hypot(a-x, b-y) or 1)
        fields = dict(id=PID, dx=x, dy=y, vx=(a-x)*scale, vy=(b-y)*scale, t=0,
                      end_x=a, end_y=b)
        for viewer in list(self.map.seen):
            pos = self.visible(viewer, at)
            if pos:
                told = self.map.told[viewer]
                if PID not in told:
                    told.add(PID)
                    rooms.send_to(viewer, 'newUser', dict(id=PID, dx=round(pos[0]-x), dy=round(pos[1]-y)))
                rooms.send_to(viewer, 'userMove', fields)

    def info(self, s):
        if self.visible(s, self.position(time.time())):
            s.send('userInfo_Player', id=PID, name=Str('Дед Мороз'), sex=0, res=Str('1'),
                   ail=0, ally=1, lvl=18, rep=[0], bg_rep=0, bg_pen=0, hl=0, pr=0)

    def pursue(self, s):
        now = time.time()
        at = self.position(now)
        pos = self.visible(s, at)
        if not pos or asyncio.get_running_loop().time() >= s.chase_until:
            s.lose_chase()
            return
        dx, dy = at[0]-pos[0], at[1]-pos[1]
        if math.hypot(dx, dy) > .3:
            s.step_on_map(dx, dy)
            s.chase_timer = asyncio.get_running_loop().call_later(.5, s.pursue)
            return
        s.lose_chase()
        s.answer(self.invite(s, 'frost', now))

    def hero(self, s, party, route):
        if (not ready(s) or s.party() is not party or not s.account
                or getattr(s, 'eden_sentence', None) or getattr(s, 'peer', None) == 'local-test-bot'):
            return None
        if route == 'frost':
            if not self.visible(s, self.position(time.time())):
                return None
            import event_access
            x, y = s.current_pos()
            if event_access.interception_blocked(self.store, x, y, self.rooms):
                return None
        else:
            if not at_oasis(s):
                return None
            x = y = 0
        if not quests.rescued(self.store, s.char_id):
            return None
        return patrol.Hero(s.char_id, s.account['id'], id(party), s.skill_level(), x, y, True)

    def invite(self, s, route, now):
        if not GROUP_ENCOUNTERS:
            return 'Групповые испытания недоступны.'
        party = s.party()
        if not party or party.leader != s.char_id or len(party.members) < 3:
            return 'Начать может лидер группы. ' + GROUP
        offer = getattr(party, 'ny_offer', None)
        if offer and offer[1] == s.char_id and now < offer[2]:
            return 'Группа уже собирается. После подтверждения — /нг старт.'
        leader = self.hero(s, party, route)
        if not leader or not 6 <= leader.level <= 18:
            return GROUP
        if route == 'frost' and not self.bot.contact(now, leader):
            return 'Перехват сейчас недоступен.'
        party.ny_offer = (route, s.char_id, now+30, {s.char_id})
        for cid in party.members[1:]:
            member = self.online.by_char.get(cid)
            if member:
                name = 'Дед Мороз' if route == 'frost' else 'Страж'
                member.answer(f'{name} — /нг да в течение 30 секунд для участия.')
        return 'После подтверждения участников — /нг старт. Окно 30 секунд.'

    def confirm(self, s, action, now):
        if not GROUP_ENCOUNTERS:
            return 'Групповые испытания недоступны.'
        party = s.party()
        offer = getattr(party, 'ny_offer', None)
        if not offer or now >= offer[2] or party.leader != offer[1]:
            return 'Нет действующего приглашения.'
        route, leader, _, ids = offer
        if action == 'да':
            if s.char_id in ids:
                return 'Участие уже подтверждено.'
            if len(ids) >= 5:
                return 'Уже собрано 5 участников.'
            if not self.hero(s, party, route):
                return GROUP
            ids.add(s.char_id)
            return 'Участие подтверждено.'
        if s.char_id != leader or not 3 <= len(ids) <= 5 or not ids.issubset(party.members):
            return GROUP
        players = [self.online.by_char.get(cid) for cid in sorted(ids)]
        heroes = [self.hero(member, party, route) for member in players]
        if not all(heroes) or not patrol.valid_group(heroes, leader, id(party)):
            return GROUP
        if route == 'frost' and not self.bot.start_fight(now, heroes):
            return 'Подойдите к Деду Морозу на расстояние до одной клетки.'
        party.ny_offer = None
        return self.launch(route, players, now)

    def launch(self, route, players, now):
        if route != 'santas' and not GROUP_ENCOUNTERS:
            return 'Групповые испытания недоступны.'
        if route == 'santas':
            if len(players) != 1:
                return 'В особняк можно войти только одному.'
            blocked = mansion.entry_error(self.store, players[0], now)
            if blocked:
                return blocked
            fight = mansion.Mansion(self, players[0], now)
            if fight.cleared == mansion.ALL:
                return 'Второй этаж уже пройден. Проверь мешки на первом этаже.'
        else:
            fight = arena.Fight(self, route, players, now)
        try:
            fight.open(players)
        except Exception:
            room = self.rooms.rooms.get(fight.key)
            if room:
                fight.finish(room)
                if not room.players:
                    self.rooms.rooms.pop(fight.key, None)
            elif route == 'frost':
                self.bot.finish(now)
            raise
        if route == 'santas':
            return ('Второй этаж. Обыщи мешки охраны и Злобного Санты.' if fight.upstairs else
                    'Первый этаж. Победи охрану и забери подарки из мешков.')
        return 'Испытание началось.'

    def command(self, s, args):
        action = args[0] if args else ''
        if action == 'ключи' and s.local_ny_commands():
            if (not ready(s) or s.on_map or s.loc.id != quests.YAGA_HUT
                    or not self.store.has_quest(s.char_id, quests.YAGA_KEYS)):
                return 'Возьми «Шесть ключей» у Антилопы возле избушки Бабы Яги.'
            n = quests.drop_collection(s.combat.rc, s, s.live_cell(), keys_only=True, test_keys=True)
            return f'В мешке под ногами ключей: {n}.' if n else 'Проверь рюкзак и мешки на земле.'
        if action == 'дальше':
            fight = getattr(s.room, 'ny_fight', None)
            now = time.time()
            if (not isinstance(fight, mansion.Mansion) or fight.cid != s.char_id
                    or fight.cleared & mansion.FIRST != mansion.FIRST or fight.upstairs or not fight.done
                    or not ready(s) or not ny.enabled('quests', now)):
                return 'Сначала зачистите первый этаж особняка.'
            return self.launch('santas', [s], now)
        if action == 'выход':
            fight = getattr(s.room, 'ny_fight', None)
            if not fight or s.combat.dead or not fight.done and s.combat.in_combat():
                return 'Выход недоступен.'
            if s.loc.id in arena.BUNKER_IDS:
                s.return_from_bunker()
            else:
                loc, pos, s.gx, s.gy = s.ny_origin
                s.go_to(loc, pos=pos)
            return 'Испытание покинуто.'
        if action not in ('санты', 'страж', 'да', 'старт', 'сдать'):
            return None
        now = time.time()
        if not ready(s) or not ny.enabled('quests', now):
            return 'Сейчас недоступно.'
        if action != 'сдать' and now >= ny.LAST_ENTRY:
            return 'Вход закрыт.'
        if action in ('да', 'старт'):
            return self.confirm(s, action, now)
        if not at_oasis(s):
            return 'Подойдите к Снегурочке на Снежной поляне.'
        if s.skill_level() < 6:
            return 'Испытания доступны с 6-го уровня.'
        if action == 'страж':
            return self.invite(s, 'guard', now)
        if action == 'сдать':
            with storage.atomic(self.store.db):
                if not self.store.lock_quest_character(s.char_id):
                    return 'Персонаж недоступен.'
                task = mansion.mission(self.store, s.char_id)
                if not task:
                    return 'Возьми у Деда Мороза задание «Похищенные подарки».'
                rank = mansion.attempt_level(self.store, s.char_id, s.skill_level())
                error = arena.turn_in_locked(self.store, s.char_id, rank, include_past=True)
                if error:
                    return error
                self.store.drop_quest(task['q_id'], s.char_id)
                return 'Подарки сданы. Снежинки в рюкзаке.'
        count = arena.gifts(self.store, s.char_id, ledger.day_of(now))
        if count < 0:
            return 'Сегодня уже сдано.'
        if count >= 10:
            return 'Подарки собраны. /нг сдать'
        return self.launch('santas', [s], now)
