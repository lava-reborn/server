"""Snegurochka services. The quest is a request, never proof of a kill."""
import asyncio
import math
import time
from typing import NamedTuple

import rooms

import new_year as ny
import ny27_arena as arena
import ny27_bunker as rules
import ny27_quests as quests
import ny27_runtime as runtime
import ny27_store as ledger
import storage


READY_SECONDS = 120


class Offer(NamedTuple):
    qid: int
    party: object
    ids: tuple
    run: rules.BunkerRun
    revision: int
    deadline: float
    requests: dict


def refresh_gate(s):
    if (getattr(getattr(s, 'loc', None), 'id', None) != arena.OASIS or getattr(s, 'on_map', True)
            or not hasattr(s, 'cmd_q_status')):
        return
    s._quest_status_snapshot = None
    for kind in (quests.BUNKER_LEAD, quests.BUNKER_READY, quests.BUNKER_SOLO):
        rooms._deliver_to(s, s.cmd_q_status, {'q_type': kind})


def waiting(offer, players):
    return [s.nick for s in players[1:] if getattr(s, 'bunker_ready', None) is not offer]


def announce(offer, players, *, initial=False):
    names = waiting(offer, players)
    left = max(0, math.ceil(offer.deadline - time.monotonic()))
    message = (f'Ждём подтверждения у входа в бункер от {", ".join(names)}. Осталось {left} сек.'
               if names else 'Все готовы. Командир может отправить отряд у входа в бункер.')
    for member in players:
        prompt = (f'{players[0].nick} собирает отряд. Подойди к двери бункера и подтверди готовность. '
                  f'Осталось {left} сек.' if initial and member is not players[0] else message)
        rooms._deliver_to(member, member.answer, prompt)


def expire_offer(rt, offer):
    remaining = offer.deadline - time.monotonic()
    if remaining > 0:
        asyncio.get_running_loop().call_later(remaining, expire_offer, rt, offer)
        return
    players = tuple(rt.online.by_char.get(cid) for cid in offer.ids)
    lead = players[0]
    if not offer.requests and not rt.store.quest(offer.qid):
        return
    if (getattr(lead, 'bunker_offer', None) is offer and offer.party.roster_revision == offer.revision
            and all(players) and not waiting(offer, players)):
        return
    removed = set()
    with storage.atomic(rt.store.db):
        # Remember exact quest ids even if the participant left the room or disconnected.
        for cid, qid in sorted({**offer.requests, offer.ids[0]: offer.qid}.items()):
            kind = quests.BUNKER_LEAD if cid == offer.ids[0] else quests.BUNKER_READY
            if rt.store.lock_quest_character(cid):
                row = rt.store.quest(qid)
                if row and row['char_id'] == cid and row['type'] == kind:
                    rt.store.drop_quest(qid, cid)
                    removed.add(cid)
    for member in players:
        if not member:
            continue
        if getattr(member, 'bunker_offer', None) is offer:
            member.bunker_offer = None
        if getattr(member, 'bunker_ready', None) is offer:
            member.bunker_ready = None
        request = getattr(member, 'bunker_request', None)
        if request and request[1] is offer:
            member.bunker_request = None
        if member.char_id in removed:
            rooms._deliver_to(member, member.cmd_q_list, {})
        if offer.ids[0] in removed and member.party() is offer.party:
            rooms._deliver_to(member, member.answer, 'Время сбора истекло. Начните новый сбор у входа в бункер.')


def rewarded_today(store, s):
    return ledger.claimed(store.db, s.account['id'], 'barmaley_' + str(ledger.day_of(time.time())))


def enlisted(store, s):
    # A player who has earned today's reward can still help another squad.
    return store.has_quest(s.char_id, quests.BUNKER_CLAIM) or rewarded_today(store, s)


def available(s, store, kind):
    party = s.party()
    if not rules.entry_open(time.time()) or not rules.band(s.skill_level()):
        return False
    if kind == quests.BUNKER_SOLO:
        return not party and enlisted(store, s)
    if not party or len(party.members) < 2 or s.char_id not in party.members:
        return False
    if kind == quests.BUNKER_LEAD:
        # Keep the lead action visible for oversized groups so they see the actual limit.
        return (party.leader == s.char_id or not store.has_quest(party.leader, kind)
                or store.has_quest(s.char_id, kind))
    return party.leader != s.char_id and store.has_quest(party.leader, quests.BUNKER_LEAD)


GROUP_LIMIT = 'В бункер могут войти не больше 5 бойцов. Уменьшите отряд и начните сбор заново.'


def roster(rt, party, *, gathering=None):
    if party and len(party.members) > 5:
        raise ValueError(GROUP_LIMIT)
    if not party or not 2 <= len(party.members) <= 5 or not rules.entry_open(time.time()):
        raise ValueError('Нужен отряд из 2–5 человек до закрытия входа.')
    players = tuple(rt.online.by_char.get(cid) for cid in party.members)
    return check_players(rt, players, party, gathering=gathering)


def check_players(rt, players, party=None, *, gathering=None):
    room = getattr(players[0], 'room', None)
    for member in players:
        if member and room and member.room is not room and getattr(member.loc, 'id', None) == arena.OASIS:
            band = next((b for b in rules.BUNKERS if getattr(member.room, 'key', None) == (arena.OASIS, b[2])), None)
            if band:
                raise ValueError(f'{member.nick} на другой поляне ({band[0]}–{band[1]} ур.).')
    if (room is None or room.loc.id != arena.OASIS
            or any(getattr(member, 'room', None) is not room for member in players)):
        raise ValueError('Соберите весь отряд у двери бункера на Снежной поляне.')
    for s in players:
        # During assembly only the caller must be at the door. Check everyone again on departure.
        if (gathering is None or s is gathering) and not runtime.rewards.near(s, quests.BUNKER_GATE):
            raise ValueError(f'{s.nick}, подойди к двери бункера.' if s is gathering else f'У двери ждут {s.nick}.')
        if (not runtime.ready(s) or s.party() is not party or not s.account
                or s.on_map or s.resume_loading
                or s not in s.room.players or s.ny_key is not None
                or getattr(s, 'eden_sentence', None) or s.peer == 'local-test-bot'):
            raise ValueError(f'{s.nick} пока не готов к походу. Завершите бой или торговлю.')
    if not party and not enlisted(rt.store, players[0]):
        raise ValueError('Возьми у Снегурочки задание «Защита Администрации».')
    if len({s.account['id'] for s in players}) != len(players):
        raise ValueError('В отряде допускается один персонаж с каждого аккаунта.')
    run = rules.BunkerRun.from_roster({s.char_id: s.skill_level() for s in players})
    return players, run


def assembly(rt, s):
    party = s.party()
    players, run = roster(rt, party, gathering=None if s.char_id == party.leader else s)
    record = getattr(players[0], 'bunker_offer', None)
    if record:
        if time.monotonic() >= record.deadline and waiting(record, players):
            raise ValueError("Время сбора истекло. Начните новый сбор.")
        row = rt.store.quest(record.qid)
        if (record.party is party and record.revision == party.roster_revision
                and tuple(party.members) == record.ids and record.run == run
                and row and row['char_id'] == party.leader and row['type'] == quests.BUNKER_LEAD):
            return record, players, run
    raise ValueError('Сбор изменился. Командиру нужно отменить задание и начать сбор заново.')


def solo(rt, s):
    if s.party() or not rules.entry_open(time.time()):
        raise ValueError('Для одиночного входа выйди из отряда.')
    return check_players(rt, (s,))


def on_take(rt, s, kind, qid):
    if kind == quests.BUNKER_SOLO:
        players, run = solo(rt, s)
    elif kind == quests.BUNKER_LEAD:
        party = s.party()
        if party.leader != s.char_id:
            s._bunker_signup = True
            s.answer('Сбор начинает командир. После приглашения подтверди готовность у двери.')
            return
        players, run = roster(rt, party, gathering=s)
        s.bunker_offer = Offer(qid, party, tuple(party.members), run,
                               party.roster_revision, time.monotonic() + READY_SECONDS, {})
    else:
        offer, players, run = assembly(rt, s)
        if time.monotonic() >= offer.deadline:
            raise ValueError('Время подтверждения истекло. Для смены решения покинь отряд.')
        s.bunker_ready = None
        s.bunker_request = (qid, offer)
    paid = rewarded_today(rt.store, s)
    if len(players) > 1:
        mode = {2: 'Два бойца', 3: 'Три бойца', 4: 'Четыре бойца', 5: 'Пять бойцов'}[len(players)]
        highest, _ = run.difficulty
        s.answer(f'{mode}. Противники {highest}-го уровня. '
                 'Для зачёта нанеси урон Бармалею или лечи товарищей в бою с ним. '
                 'Нужен вклад от 1% суммы здоровья и выносливости Бармалея.')
    if paid:
        s.answer('Сегодня награда уже начислена. Можно помочь отряду без повторной награды.')
    elif not rt.store.has_quest(s.char_id, quests.BUNKER_CLAIM):
        s.answer('Вы участвуете в походе без награды.')
    else:
        level, percent = run.personal_reward(s.char_id)
        payout = rules.BunkerReward(0, level, percent)
        s.answer(f'За победу — {payout.afro} афро, патронов — {payout.ammo.rounds}, '
                 f'аптечек — {payout.base_supplies[1][1]}. '
                 'Одна награда в сутки на аккаунт. Сброс в 00:00 МСК.')


def after_take(rt, s, previous):
    offer = getattr(s, 'bunker_offer', None)
    request = getattr(s, 'bunker_request', None)
    if offer is not None and offer is not previous[0]:
        asyncio.get_running_loop().call_later(max(0, offer.deadline - time.monotonic()), expire_offer, rt, offer)
    elif request and request is not previous[1]:
        offer = request[1]
        offer.requests[s.char_id] = request[0]
        if not previous[2]:
            return
    else:
        return
    players = tuple(rt.online.by_char.get(cid) for cid in offer.ids)
    if all(players):
        announce(offer, players, initial=offer is getattr(s, 'bunker_offer', None))
        for member in players[1:]:
            refresh_gate(member)


def validate(rt, s, kind, qid):
    if kind == quests.BUNKER_SOLO:
        return solo(rt, s)
    if kind == quests.BUNKER_LEAD and s.party() and s.party().leader != s.char_id:
        raise ValueError('Отправить отряд может только командир. Подтверди готовность у двери.')
    offer, players, run = assembly(rt, s)
    if kind == quests.BUNKER_READY:
        request = getattr(s, 'bunker_request', None)
        if not request or request[0] != qid or request[1] is not offer or s is players[0]:
            raise ValueError('Сбор изменился. Отмени подтверждение и возьми его заново.')
    elif s is not players[0] or qid != offer.qid:
        raise ValueError('Отряд отправляет только командир.')
    elif any(getattr(member, 'bunker_ready', None) is not offer for member in players[1:]):
        raise ValueError('Ждём подтверждения от ' + ', '.join(waiting(offer, players)) + '.')
    return offer, players, run


def committed(rt, s, kind, snapshot):
    if kind == quests.BUNKER_SOLO:
        try:
            players, run = solo(rt, s)
            if snapshot != (players, run):
                raise ValueError('Условия входа изменились. Подтверди вход ещё раз.')
            Encounter(rt, players, run).open(players)
        except ValueError as exc:
            s.answer(str(exc))
        return
    offer, players, run = snapshot
    if kind == quests.BUNKER_READY:
        offer.requests.pop(s.char_id, None)
        s.bunker_ready = offer
        s.bunker_request = None
        rooms._deliver_to(s, s.cmd_q_list, {})
        announce(offer, players)
        return
    s.bunker_offer = None
    try:
        if (s.party() is not offer.party or s.party().roster_revision != offer.revision
                or roster(rt, s.party()) != (players, run) or s is not players[0]
                or any(getattr(m, 'bunker_ready', None) is not offer for m in players[1:])):
            raise ValueError('Сбор изменился. Начните заново.')
        Encounter(rt, players, run).open(players)
    except ValueError as exc:
        s.answer(str(exc))


def pending(store, cid):
    return store.db.execute(
        'SELECT b.* FROM ny27_bunker_claims b JOIN characters c ON c.id=b.char_id '
        'AND c.account_id=b.account_id WHERE b.char_id=? ORDER BY b.day LIMIT 1', (cid,)).fetchone()


def save_victory(fight, store):
    earned = set()
    completed = {}
    with storage.atomic(store.db):
        for cid in sorted(fight.bunker_recipients):
            if not store.lock_quest_character(cid):
                continue
            qid = fight.missions.get(cid)
            task = store.quest(qid) if qid else None
            if (not task or task['char_id'] != cid or task['type'] != quests.BUNKER_CLAIM
                    or task['complete'] or pending(store, cid)):
                continue
            reward = fight.run.reserve_reward_locked(store, cid, won_at=fight.bunker_won_at)
            if reward:
                earned.add(cid)
                store.update_quest(qid, {'kill_num': [1]}, True)
                completed[cid] = qid
                store.db.execute(
                    'INSERT INTO ny27_bunker_claims(account_id,char_id,day,victory,level,reward_percent)'
                    ' VALUES(?,?,?,?,?,?)', (ledger.account(store.db, cid), cid,
                    ledger.day_of(fight.bunker_won_at), reward.victory, reward.level, reward.reward_percent))
    return frozenset(earned), completed


def claim(s, store, qid, day):
    # The caller locks the character and buffers outgoing frames until commit.
    aid = ledger.account(store.db, s.char_id)
    row = pending(store, s.char_id)
    if not row or row['day'] != day or not ny.enabled('quests') or not runtime.ready(s):
        return False
    reward = rules.BunkerReward(row['victory'], row['level'], row['reward_percent'])
    pieces = list(reward.base_supplies)
    if reward.bonus and not ledger.grant_locked(
            store.db, aid, s.char_id, f'bunker_due_{reward.victory}:{reward.level}', reward.level):
        raise ValueError('Duplicate bunker milestone')
    if reward.vaccine_id:
        pieces.append((reward.vaccine_id, 1))
    if store.db.execute('DELETE FROM ny27_bunker_claims WHERE account_id=? AND char_id=? AND day=?',
                        (aid, s.char_id, day)).rowcount != 1:
        raise ValueError('Stale bunker claim')
    if reward.snowflakes and not ledger.grant_locked(
            store.db, aid, s.char_id, f'bunker_snow_{day}', reward.level):
        raise ValueError('Duplicate bunker snowflakes')
    for tid, count in pieces:
        s.inv.give_pieces(tid, count)
    ch = s.character()
    ch.add_money(reward.afro, 0)
    with store.booked_as('quest', quests.BUNKER_CLAIM):
        ch.save(store)
    store.drop_quest(qid, s.char_id)
    s.push_money()
    s.count_bag()
    if reward.bonus:
        s.answer('У Снегурочки для тебя ещё одно задание.')
    s.answer(f'Победа №{reward.victory}. Получено {reward.afro} афро, снежинок — {reward.snowflakes}.')
    return True


class Encounter(arena.Fight):
    def __init__(self, rt, players, run):
        super().__init__(rt, 'bunker', players, time.time())
        self.run = run
        self.missions = {s.char_id: r['q_id'] for s in players for r in rt.store.quests(s.char_id)
                         if r['type'] == quests.BUNKER_CLAIM and not r['complete']
                         and not rewarded_today(rt.store, s)}
        self.key = (run.bunker[0], id(self))
        self.waves = rules.WaveProgress()
        self.ceiling = 2 * (110 + 15 * min(self.levels.values()))

    def open(self, players):
        import combat
        from progression import hex_neighbours
        room = self.runtime.rooms.get(self.key)
        loc = room.loc
        cells = [loc.entry_cell()]
        for cell in cells:
            if len(cells) >= len(players):
                break
            for other in hex_neighbours(cell, loc.width, loc.height):
                if other not in loc.obstacles and other not in cells:
                    cells.append(other)
        if len(cells) < len(players) or not rules.wave_positions(loc, 1, cells[:len(players)]):
            self.runtime.rooms.rooms.pop(self.key, None)
            raise ValueError('Бункер временно недоступен.')
        room.npcs.clear()
        room.ny_fight = self
        combat.room_combat(room, self.runtime.store)
        self.timeout = asyncio.get_running_loop().call_later(45, self.check_loaded, room)
        try:
            for s, cell in zip(players, cells):
                s.ny_origin = (s.loc.id, s.live_cell(), s.gx, s.gy)
                s.ny_key = self.key
                s.go_to(loc.id, pos=cell)
                if s.loc.id != loc.id or s.ny_key != self.key:
                    raise ValueError('Перенос прерван.')
        except Exception:
            self.check_loaded(room)
            raise

    def check_loaded(self, room):
        if self.started or self.done:
            return
        self.finish(room)
        for cid in self.levels:
            member = self.runtime.online.by_char.get(cid)
            if member and member.ny_key == self.key:
                if member.loc.id == arena.OASIS:
                    member.ny_key = member.ny_origin = None
                else:
                    member.return_from_bunker()
        if not room.players:
            self.runtime.rooms.rooms.pop(self.key, None)

    def remove(self, rc):
        for mob in list(rc.mobs.values()):
            self.despawn(rc, mob)

    def victory(self, rc, mob):
        import combat
        if self.done or mob.hp > 0 or rc.mobs.get(mob.eid) is not mob:
            return
        if self.bunker_won_at is not None:
            self.finish(rc.room)
            return
        if mob is self.mob:
            return super().victory(rc, mob)
        self.despawn(rc, mob)
        if not rc.mobs:
            if self.waves.wave == len(rules.WAVES):
                now = time.time()
                if not ny.enabled('quests', now):
                    self.finish(rc.room)
                    return
                return self.complete_bunker(rc, now)
            message = self.waves.cleared(self.waves.wave, combat.now())
            if message:
                for s in list(rc.room.players):
                    s.answer(message)
        return True

    def finish(self, room):
        if not self.done and self.bunker_won_at is not None:
            self.bunker_recipients, completed = save_victory(self, self.runtime.store)
            # Only explain a missed threshold to eligible participants, never helpers.
            for cid in self.missions.keys() - self.bunker_qualified:
                task = self.runtime.store.quest(self.missions[cid])
                if not task or task['char_id'] != cid or task['type'] != quests.BUNKER_CLAIM or task['complete']:
                    continue
                member = self.runtime.online.by_char.get(cid)
                if member and not member.closed and (member in room.players or (
                        cid in self.fallen_members and cid not in self.fallen_offline_until)):
                    rooms._deliver_to(member, member.answer,
                                      'Вклад в бой с Бармалеем меньше 1%. Победа не засчитана. '
                                      'Задание осталось у тебя. Попробуй ещё раз.')
            for cid, qid in completed.items():
                member = self.runtime.online.by_char.get(cid)
                if member:
                    rooms._deliver_to(member, member.cmd_q_di, {'q_id': qid})
        super().finish(room)

    def spawn_wave(self, rc, positions):
        from copy import copy
        import mobs
        import rooms
        import world
        high = max(self.levels.values())
        row = mobs.LEVELS[str(high)]
        for role, cell in positions:
            kind, name = {'rookie': (570, 8200104), 'wolf': (159, 8200105),
                          'barmaley': (4945, 8200106)}[role]
            eid = self.runtime.rooms.ids.npc()
            mob = mobs.Mob(eid, kind, cell)
            mob.bunker_name = name
            st = mob.stats = copy(mob.stats)
            st.level = high
            st.role = "mob"
            st.can_attack = True
            scale = 3 if role == 'barmaley' else 1
            st.hp_max = mob.hp = row['hp'] * scale
            st.sp_max = mob.sp = row['sp'] * scale
            st.ap_max = mob.ap = row['ap']
            st.hit, st.dodge, st.armor = row['hit'], row['dodge'], row['armor']
            rules.prepare_guard(self.run, mob, role)
            if role == 'barmaley':
                self.mob = mob
            rc.mobs[eid] = mob
            rc.room.npcs[eid] = rooms.NPC(cell, kind, world.MOB)
            for s in list(rc.room.players):
                if rooms.send_to(s, 'lch', dict(newUser=eid, pos=cell, rtype=world.MOB)):
                    rooms.send_npc_info_to(s, eid)

    def step(self, rc, t):
        if self.done:
            return
        if self.bunker_won_at is not None or not ny.enabled('quests'):
            self.finish(rc.room)
            return
        fighters = [f for f in rc.fighters() if f.present(rc) and not f.dead]
        cells = [f.cell for f in fighters]
        if not self.started:
            if {f.sess.char_id for f in fighters if not f.sess.closed} != set(self.levels):
                return
            positions = rules.wave_positions(rc.room.loc, 1, cells)
            if not positions:
                return
            self.spawn_wave(rc, zip(rules.WAVES[0], positions))
            self.started = True
            self.timeout.cancel()
            for fighter in fighters:
                fighter.sess.answer('Пираты к северу от входа. Осмотрись слева и справа.')
        elif not fighters:
            rules.finish_if_defeated(rc)
            return
        elif not rc.mobs:
            positions = self.waves.spawn_if_ready(t, rc.room.loc, cells)
            if positions:
                self.spawn_wave(rc, positions)
        for mob in list(rc.mobs.values()):
            if not self.done and mob.alive and not rules.try_bunker_medkit(rc, mob, t):
                mob.think(rc, t)
