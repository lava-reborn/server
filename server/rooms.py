"""Rooms: the places where more than one player can stand at once.

A room is one location shared by everyone in it, and the global map is a room
of its own. Rooms own what used to live in each Session -- the inhabitants and
who else is present -- and they fan frames out to their subscribers.

One axiom drives the whole design: to the client, id 0 is always "me"
(Gamer.as:31 sets Gamer.ID = 0; PlayerRegister.getPlayer and
Location.getWalker both resolve a falsy id to the gamer). So a single fact --
"player 1000017 walked this path" -- is a different frame for every receiver:
id=0 to 1000017 itself, id=1000017 to everyone else. broadcast() therefore
takes the frame per viewer and rewrites the viewer's own id to 0.

Ids are global and stable. PlayerRegister.removePlayer never deletes a Player
entity (only NPCs and mobs go), so once a client has seen an id it keeps that
entity for the rest of its session; the same id must mean the same person for
as long as the server runs, and never collide with an NPC. NPCs take one
counter shared by every room, players take 1_000_000 + character id.
"""
import asyncio
import logging
from collections import namedtuple

import camp_elites
import disconnected
import eden

import names
import travel
import world
import ny27_quests
import mobs
import movement
from protocol import FrameBatch, Str

log = logging.getLogger("lava")

# Entity ids: 0 is always the viewer, so anything placed in the world starts
# above that. Players sit far above the NPC counter so the two never meet.
FIRST_NPC_ID = 100
PLAYER_ID_BASE = 1_000_000

# What userInfo_Player for a stranger says about health, until characters
# carry real statistics. usrUp is what fills the bars over a player's head
# (Entity.userUpdate); without it they stay empty.
HP_MAX = 100
SP_MAX = 100


def player_id(char_id):
    return PLAYER_ID_BASE + char_id


def is_player_id(entity_id):
    return entity_id >= PLAYER_ID_BASE


class IdAllocator:
    """Hands out NPC ids, once each, for the life of the process."""

    def __init__(self, first=FIRST_NPC_ID):
        self._next = first

    def npc(self):
        out = self._next
        self._next += 1
        return out


# One inhabitant of a location: the hex it stands on, the creature type from
# the location file, and the root class the client builds for it (rtype).
NPC = namedtuple("NPC", "cell type_id root")


def viewer_frame(cmd, params):
    """A frame function showing the viewer as id 0.

    Integer references matching the viewer become 0 (Gamer.as:31). Timing
    metadata is a duration, even when it happens to match that id.
    """
    # Find candidate fields once per fact. Give each viewer a fresh mapping
    # because quest and training filters can change the outgoing parameters.
    fields = dict(params)
    if (cmd == 'userMove' and tuple(fields) == ('id', 'path', 'step_ms')
            and type(fields['id']) is int and type(fields['path']) is list):
        # A training filter or custom transport may edit its own copy.
        path = fields['path'].copy()
        def move_for(viewer):
            result = fields.copy()
            result['path'] = path.copy()
            if viewer.pid == fields['id']:
                result['id'] = 0
            return cmd, result
        return move_for
    # Each ranged shot has one entity reference per message. Avoid building
    # a lookup table for status, damage and other scalar fields per bullet.
    if cmd == 'faShot' or cmd == 'faHit':
        key = 'id' if cmd == 'faShot' else 'target'
        entity = fields.get(key)
        if type(entity) is int:
            def shot_for(viewer):
                result = fields.copy()
                if viewer.pid == entity:
                    result[key] = 0
                return cmd, result
            return shot_for
    references = {}
    for key, value in fields.items():
        if isinstance(value, int) and not isinstance(value, bool) and key != 'recovery_ms':
            references.setdefault(value, []).append(key)

    def fn(viewer):
        result = fields.copy()
        if references:
            for key in references.get(viewer.pid, ()):
                result[key] = 0
        return cmd, result
    return fn


def broadcast_shots(room, messages):
    """One synchronous TCP write per viewer, only for ordinary combat sockets."""
    players = list(room.players) if getattr(room.broadcast, '__func__', None) is Room.broadcast else []
    if (len(players) < 3 or len(messages) > 128 or
            any(cmd not in ('faShot', 'faHit', 'faWall', 'faMiss') for cmd, _ in messages)
            or not all(getattr(type(s), 'can_group_shots', None) and s.can_group_shots()
                       for s in players)):
        for message in messages:
            room.broadcast(message)
        return
    # viewer_frame changes integer fields only for matching ids. Include
    # every such value (also wall hexes), even if some variants are equal.
    ids = {v for _, fields in messages for v in fields.values() if isinstance(v, int)}
    render = [viewer_frame(*msg) for msg in messages]
    variants = {}
    batch = FrameBatch()
    for sess in players:
        pid = sess.pid
        key = pid if pid in ids else None
        if key not in variants:
            parts = []
            for fn in render:
                cmd, fields = fn(sess)
                parts.append((cmd, fields, batch.frame(cmd, fields)))
            variants[key] = parts, b''.join(data for _, _, data in parts)
        _deliver_to(sess, sess.send_grouped_shots, *variants[key])


def send_to(sess, command, params, *, batch=None):
    """Fanout delivery: a stale recipient cannot abort another player's action."""
    shared = getattr(type(sess), 'send_batched', None) if batch is not None else None
    if shared is not None:
        return _deliver_to(sess, shared, sess, command, params, batch)
    return _deliver_to(sess, lambda: sess.send(command, **params))


def send_npc_info_to(sess, npc_id):
    """NPC details use the same per-recipient transport guard as other frames."""
    return _deliver_to(sess, lambda: sess.send_npc_info(npc_id))


def _deliver_to(sess, deliver, *args):
    writer = sess.writer
    failed = getattr(sess, '_failed_fanout_writer', None)
    if failed is writer:
        return False
    # asyncio usually absorbs a socket write error and closes its transport
    # instead of raising from StreamWriter.write (notably on Linux).
    closing = getattr(writer, 'is_closing', None)
    if closing is not None and closing():
        sess._failed_fanout_writer = writer
        return False
    try:
        deliver(*args)
    except OSError as exc:
        # Let the connection's finally clean up outside the current fanout.
        # Session.close here would recursively broadcast presence/departure.
        sess._failed_fanout_writer = writer
        log.info("recipient %s disconnected: %s", getattr(sess, 'peer', None), exc)
        try:
            writer.close()
        except OSError:
            # Teardown of the same failed socket must not re-raise into the
            # fanout either. Programming errors are deliberately not hidden.
            log.debug("failed recipient transport was already unusable", exc_info=True)
        return False
    if failed is not None:
        sess._failed_fanout_writer = None  # a lingering session resumed on a new socket
    return True


class Room:
    """One location, shared. Subscribers are sessions standing in it."""

    def __init__(self, loc, ids, mob_types, key=None):
        self.loc = loc
        # What Rooms files it under (travel.room_key, or a pack's key from
        # encounters.py): where a bag on its ground is written down as lying
        # (combat.RoomCombat.place), so that a restart can put it back.
        self.key = loc.id if key is None else key
        # entity id -> NPC, allocated once: every player in this room sees the
        # same trader under the same id, and a second visit finds it unchanged.
        self.npcs = {}
        # The entity ids of a boss's escort (data/placements.json "escort"):
        # killed, they come back with the boss's next arrival, not on the
        # respawn timer (combat.RoomCombat.keep_hours).
        self.escorts = set()
        # sessions present, in order of arrival (dict as an ordered set)
        self.players = {}
        # War state and the fight itself live in combat.RoomCombat, made on
        # the first entry; ws is what lcall reports, and lch;ws=1/0 switch it.
        self.ws = False
        self.combat = None
        skipped = stood_in = filled = 0
        elite_index = 0
        # An empty slot (type 0) names nobody: the dead server chose who
        # stood there. In the few battle files world.camp_fill lists --
        # Вади-Хальфа's camps and quest places, a designed table -- it says
        # who, slot by slot; anywhere else the slot stays empty, as before.
        fill = list(world.camp_fill(loc.id)) if loc.war else []
        for cell, type_id in loc.spawns:
            if type_id == 0 and fill:
                type_id = fill.pop(0)
                filled += 1
            # A creature the client has no record of cannot be drawn or named.
            # res misses in its copy of mobs.xml and the art resolves to
            # mobs/undefined.xml, and worse, the name id reaches the client
            # unknown, which fetches a string batch and puts the login screen
            # back on top of the game. 670 of the type ids used by locations
            # are absent from mobs.xml, so this is not a rare corner.
            if type_id not in mob_types or not names.known(type_id):
                # In a battle location a known creature of the same faction
                # and level stands in (world.substitute, a designed table):
                # only there, and only for hostiles, so that no shopkeeper
                # is invented and no peaceful place gains a fighter.
                stand_in = world.substitute(type_id) if loc.war else None
                if (stand_in is None or stand_in not in mob_types
                        or mob_types[stand_in][0] != world.MOB
                        or not names.known(stand_in)):
                    skipped += 1
                    continue
                type_id = stand_in
                stood_in += 1
            root, name, _art = mob_types[type_id]
            # The file lists everyone who ever stood here, seasonal stalls
            # and clan-event vendors included; world.belongs_here says who
            # belongs to the place itself.
            if not world.belongs_here(type_id, name, root, loc.war, loc.id):
                skipped += 1
                continue
            replacement = camp_elites.replacement(loc.id, type_id, elite_index)
            if camp_elites.applies(loc.id, type_id):
                elite_index += 1
            type_id = replacement
            self.npcs[ids.npc()] = NPC(cell, type_id, world.entity_root(type_id, root))
        # Then whoever data/placements.json puts down here, under ids of the
        # same counter: to the client an inhabitant is an inhabitant. They
        # were put here on purpose, so belongs_here is not asked of them;
        # what it guards against -- a box that is loot, a fighter in a place
        # at peace -- check_placements refuses before the server starts.
        # One the client cannot draw or name is still left out, as above,
        # and so is a creature out of the game (world.retired_creatures),
        # which check_placements refuses too: a row naming one would have
        # to get past both.
        placed = 0
        import boundary_world
        # Installed XML already includes the source room's filtered native
        # and hand-placed inhabitants. Do not add the latter a second time.
        for rec in (() if boundary_world.row(loc.id) else world.placed_in(loc.id)):
            type_id = int(rec.get("type", 0))
            if type_id not in mob_types or not names.known(type_id) \
                    or world.retired_creature(type_id):
                skipped += 1
                continue
            x, y = rec["cell"]
            root = mob_types[type_id][0]
            eid = ids.npc()
            replacement = camp_elites.replacement(loc.id, type_id, elite_index)
            if camp_elites.applies(loc.id, type_id):
                elite_index += 1
            type_id = replacement
            self.npcs[eid] = NPC(int(y) * loc.width + int(x), type_id,
                                 world.entity_root(type_id, root))
            if rec.get("escort"):
                self.escorts.add(eid)
            placed += 1
        log.info("  ..    room %s (%s) holds %d inhabitants%s%s%s%s",
                 loc.title, loc.file, len(self.npcs),
                 ", %d unknown to the client" % skipped if skipped else "",
                 ", %d stood in by kin (designed)" % stood_in if stood_in else "",
                 ", %d empty slots filled (designed)" % filled if filled else "",
                 ", %d put down by hand" % placed if placed else "")

    def npc(self, entity_id):
        return self.npcs.get(entity_id)

    def player(self, pid):
        for sess in self.players:
            if sess.pid == pid:
                return sess
        return None

    def broadcast(self, frame, exclude=None):
        """Send one fact to everyone here, shaped for each receiver.

        frame is either a callable viewer -> (cmd, params) | None, or a plain
        (cmd, params) pair, which then goes through viewer_frame so the
        receiver's own id reads as 0.
        """
        if callable(frame):
            fn, batch = frame, FrameBatch()
        else:
            fn = viewer_frame(*frame)
            if frame[0] == 'userMove' and 'step_ms' in frame[1]:
                batch = FrameBatch()
            else:
                batch = None if any(isinstance(v, list) for v in frame[1].values()) else FrameBatch()
        for sess in list(self.players):
            if sess is exclude:
                continue
            out = fn(sess)
            if out:
                send_to(sess, out[0], out[1], batch=batch)

    def snapshot_for(self, sess):
        """Everything already here, for someone who just arrived.

        Two passes for the inhabitants, and the order is what makes them
        visible. A positioned lch builds the figure at once, and the figure
        resolves its art from persType, which only userInfo supplies. Place
        first and it asks for mobs/undefined.xml once, never retries, and
        leaves a placeholder cone standing there. So each placement is
        followed immediately by that inhabitant's details.

        Other players are placed with rtype=-1: PlayerRegister.createPlayer
        builds a Player for anything outside 0..7, and for an id it already
        knows, -1 makes addPlayer ask for that player's gear again. Their
        details are not pushed: the new Player entity sends getInfo;type=0
        and ss_get;slot=3 of its own accord (Entity.as:38-41, Player.as:11-18),
        and the answers go back to whoever asked.
        """
        for npc_id, npc in self.npcs.items():
            if not ny27_quests.visible(sess, npc.type_id, npc.cell):
                continue
            mob = self.combat.mobs.get(npc_id) if self.combat is not None else None
            cell = mob.cell if mob is not None and mob.alive else npc.cell
            sess.send("lch", newUser=npc_id, pos=cell, rtype=npc.root)
            sess.send_npc_info(npc_id)
            if mob is not None and mob.alive:
                self.send_walk_snapshot(sess, npc_id, mob)
        for other in self.players:
            if other is not sess:
                cell = other.live_cell()
                sess.send("lch", newUser=other.pid, pos=cell, rtype=-1)
                if getattr(other, 'peer', None) == 'local-test-bot':
                    from training.api import local_player_info
                    local_player_info(sess, other)
                else:
                    sess.send("usrUp", **player_health(other))
                self.send_walk_snapshot(sess, other.pid, other)
                # A late viewer missed faAim. Only replay the live pose to
                # that viewer, without exposing AP or restarting any timer.
                fighter = getattr(other, 'combat', None)
                pose = getattr(fighter, 'aim_pose', None)
                if pose and fighter.aim is not None and not fighter.dead and not fighter.aim.cancelled():
                    sess.send("faAim", id=other.pid, pos=cell, ang=pose[0], num_shots=pose[1])

    def send_walk_snapshot(self, viewer, eid, actor):
        """Resume an existing edge with the same index as its placement."""
        if actor.walk is None:
            return
        cells, began = actor.walk
        elapsed = movement.elapsed_ms(asyncio.get_running_loop().time(), began)
        clock = getattr(self, 'motion', None)
        state = clock.walks.get(id(actor)) if clock is not None else None
        index = state.index if state is not None else min(len(cells) - 1, elapsed // mobs.HEX_MS)
        if index + 1 < len(cells):
            viewer.send("userMove", id=eid, path=cells[index:],
                        step_ms=min(mobs.HEX_MS - 1, max(0, elapsed - index * mobs.HEX_MS)))

    def enter(self, sess):
        """Arrival, after the client's lenter: snapshot to the newcomer,
        the newcomer to everyone else. The client adds its own figure itself
        (Master.lenter -> currentLocation.addGamer), so the newcomer never
        hears about its own id."""
        if sess in self.players:
            return
        self.players[sess] = True
        self.snapshot_for(sess)
        self.broadcast(("lch", dict(newUser=sess.pid, pos=sess.pos, rtype=-1)),
                       exclude=sess)
        log.info("  ..    %s enters %s (%d here)",
                 sess.nick, self.loc.title, len(self.players))

    def leave(self, sess):
        """Departure for any reason: map, /goto, logout, a dropped socket.

        Only the others are told. The leaver's client kills its Location on
        the next gmap or lenter and removes every entity itself
        (Location.kill), and a lostUser about oneself would be looked up in
        the register as a stranger.
        """
        if self.players.pop(sess, None) is None:
            return
        if getattr(self, 'motion', None) is not None:
            self.motion.forget(sess)
        self.broadcast(("lch", dict(lostUser=sess.pid)))
        log.info("  ..    %s leaves %s (%d left)",
                 sess.nick, self.loc.title, len(self.players))


class Rooms:
    """key -> Room, created on first entry and kept.

    The key is the location id for anything that stands in one place, and
    (id, gx, gy) for the scenes that do not: one rock tile of the rim is the
    location of hundreds of cells, and keyed by id alone the whole western
    wall would be a single room -- two players a hundred cells apart would
    see each other, stand on each other and shoot each other.

    In the original every placement of a tile had its own location id. Those
    ids are lost and inventing them would put us at odds with the client,
    which is told the file's id and looks up the artwork by it. But the room
    is ours: the client never learns which one it is in, only what is in it,
    so the split costs nothing on the wire.
    """

    def __init__(self, mob_types, ids=None):
        self.mob_types = mob_types
        self.ids = ids or IdAllocator()
        self.rooms = {}

    def get(self, key, *, restore_caravan=True):
        room = self.rooms.get(key)
        if room is None:
            loc_id = key[0] if isinstance(key, tuple) else key
            room = self.rooms[key] = Room(world.location(loc_id), self.ids,
                                          self.mob_types, key)
            import transmutation
            transmutation.prepare_room(room, self.ids)
        manager = getattr(self, 'caravans', None)
        if manager is not None and restore_caravan:
            manager.restore_room(room)
        return room


def placement_problems(mob_types, table=None):
    """["loc N: why"] for every row of data/placements.json (or of the table
    given, location id -> rows, as world.placements returns it) that cannot
    stand in its room. Empty when all of them can.

    A row names a creature the client has a record and a name of (the same
    test the file's own spawns are put to: an unknown one costs the player
    the login screen); not a loot box or a heap of ore (world.creature_role
    "object"), which the client would draw with a health bar and nothing
    would loot; not a hostile creature in a location at peace, where nobody
    can fight it (world.belongs_here leaves those out of the files too); not
    a creature out of the game (data/retired.json, world.retired_creatures:
    the premium masters and the rest of the owner's cut of (P)). Its cell is
    on the grid, walkable, and not an exit, where it would stand in the way
    out, nor where the file or another row already has somebody. A row
    marked escort is a fighter in a location whose file has a boss to come
    with. And it says why it is there, the way every hand-kept row does.
    """
    import boundary_world
    if table is None:
        # Compiled instances include these old actors in their XML, or
        # intentionally replace the owner's retired outer palm cells.
        # Check their authoritative compiled spawns, not the former positions.
        out = boundary_world.validation_problems(mob_types)
        table = {ident:rows for ident,rows in world.placements().items() if boundary_world.row(ident) is None}
    else:
        out = []
    for loc_id, rows in sorted(table.items()):
        try:
            loc = world.location(int(loc_id))
        except (KeyError, OSError, ValueError, AttributeError) as exc:
            out.append("loc %s: no location to put anybody in (%s)" % (loc_id, exc))
            continue
        taken = {cell for cell, _t in loc.spawns}
        sides = travel.exit_sides(loc)
        for rec in rows:
            try:
                type_id = int(rec["type"])
                x, y = (int(v) for v in rec["cell"])
            except (KeyError, TypeError, ValueError):
                out.append("loc %s: a row without a type and a cell [x, y]: %r" % (loc_id, rec))
                continue
            what = "loc %s: %d on %d,%d" % (loc_id, type_id, x, y)
            if type_id not in mob_types or not names.known(type_id):
                out.append("%s: a creature the client has no record or name of" % what)
                continue
            root = mob_types[type_id][0]
            if world.retired_creature(type_id):
                out.append("%s: a creature out of the game (data/retired.json)" % what)
            if world.creature_role(type_id) == "object" \
                    and not (eden.inside(loc) and type_id in eden.PALMS):
                out.append("%s: a loot box or a heap of ore, not an inhabitant" % what)
            if root == world.MOB and not loc.war:
                out.append("%s: a hostile creature in a location at peace" % what)
            cell = y * loc.width + x
            if not (0 <= x < loc.width and 0 <= y < loc.height):
                out.append("%s: off the %dx%d grid" % (what, loc.width, loc.height))
            elif cell in loc.obstacles:
                out.append("%s: on an obstacle" % what)
            elif cell in sides:
                out.append("%s: on an exit" % what)
            elif cell in taken:
                out.append("%s: where somebody already stands" % what)
            taken.add(cell)
            if not str(rec.get("why") or "").strip():
                out.append("%s: no why" % what)
            if "escort" in rec:
                if not isinstance(rec["escort"], bool):
                    out.append("%s: escort is true or false, not %r" % (what, rec["escort"]))
                elif rec["escort"] and root != world.MOB:
                    out.append("%s: an escort that does not fight" % what)
                elif rec["escort"] and not any(world.creature_role(t) == "boss"
                                               for _c, t in loc.spawns):
                    out.append("%s: an escort in a location with no boss to come with" % what)
    return out


def check_placements(mob_types, table=None):
    """Raise ValueError naming every row that cannot stand (placement_problems).
    The server asks this before its first socket (server.main), so a table
    that would put somebody nowhere, or somewhere the client cannot draw
    him, does not start the game; a room is only built on its first entry,
    too late to say no."""
    problems = placement_problems(mob_types, table)
    if problems:
        raise ValueError("data/placements.json: " + "; ".join(problems))


class GlobalMapRoom:
    """The map as a room: who is on it, and who can see whom.

    Every other player on the map has a one-second timer on the client
    (MapObject.checkLive) that only a userMove resets: after 3 s of silence
    the figure fades, after 6 s it is removed without a word. So each viewer
    is sent a userMove for every visible player on a fixed beat, moving or
    not, and the beat has to be under 3 s.

    That silence is also the only goodbye: userLost is never sent. The
    client does act on it -- GlobalMap.userLost takes the player out of its
    list and kills the figure's timer -- but the figure on the map
    (DisplayGlobalMap) and the name in the list beside it
    (GlobalMapInterface) listen for the timer's "lost" alone, and nothing
    hears the "removePlayer" userLost ends in. So a userLost left the
    figure standing where the player went in, frozen, until the viewer's
    own next gmap built the map anew, and the player's next newUser drew a
    second one beside it: the doubled players of the map. With no more
    userMove about him, the timer's "lost" takes the figure, the name and
    the player together, 6-7 s after the last one.
    """
    HEARTBEAT = 2.0

    def __init__(self, radius):
        self.radius = radius
        # session -> the set of sessions it is being shown now: introduced
        # and beaten a userMove every HEARTBEAT
        self.seen = {}
        # session -> the player ids introduced to it since its gmap, whose
        # figures its client may still hold (see _introduce)
        self.told = {}
        # session -> the leg its viewers were last sent (moved), while it has
        # one: what their clients are extrapolating the figure along
        self.legs = {}
        self._timer = None

    def enter(self, sess, *, resumed=False):
        """After gmap: the newcomer and its neighbours learn of each other."""
        if sess in self.seen and not resumed:
            return
        self.seen[sess] = set()
        # A gmap is a new GlobalMap on the client (Master.gmap), holding
        # nobody yet.
        self.told[sess] = set()
        self._refresh()
        if self._timer is None:
            self._arm()

    def leave(self, sess):
        """Into a cell, /goto, /home, a resurrection, a pack on the way,
        logout, a dropped socket: whoever could see the leaver stops hearing
        of him, and their clients take the figure off by themselves (see
        the class docstring)."""
        if self.seen.pop(sess, None) is None:
            return
        self.told.pop(sess, None)
        # Every way out drops the leg before it gets here
        # (Session.cancel_travel), and a figure left on one would walk on
        # for the seconds the viewers' timers take: it stops where the leg
        # has brought it, with the zero speed an arrival sends.
        stop = None
        leg = self.legs.pop(sess, None)
        if leg is not None:
            started, sx, sy, vx, vy = leg[:5]
            dt = max(0, asyncio.get_running_loop().time() - started)
            x, y = sx + vx * dt, sy + vy * dt
            end = leg[5] if len(leg) > 5 else None
            speed2 = vx * vx + vy * vy
            if end is not None and (not speed2 or dt * speed2 >= (end[0] - sx) * vx + (end[1] - sy) * vy):
                x, y = end
            stop = dict(id=sess.pid, dx=x, dy=y, vx=0, vy=0, t=0)
        for other, shown in self.seen.items():
            if sess in shown:
                shown.discard(sess)
                if stop is not None and not other.closed and other.on_map:
                    x, y = other.current_pos()
                    # enter_cell may already have rounded sess.gx/gy. Check
                    # the actual departing point, not that replacement cell.
                    dx, dy = x - stop['dx'], y - stop['dy']
                    if dx * dx + dy * dy <= self.radius * self.radius:
                        send_to(other, "userMove", stop)
        if not self.seen and self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def moved(self, sess):
        """A new leg or an arrival: whoever sees sess gets the vector now
        rather than on the next beat, so the figure turns when the player
        does."""
        if sess in self.seen:
            if sess.leg:
                self.legs[sess] = sess.leg + (getattr(sess, '_map_leg_end', None),)
            else:
                self.legs.pop(sess, None)
        for other, shown in self.seen.items():
            if sess in shown and not self._send_move(other, sess):
                shown.discard(sess)

    def chat(self, sess, raw):
        """Location chat on the map reaches nearby map players only.

        ChatPan.initialize lists globalMap.playerList while on the map.
        Use the same radius as map visibility, with current interpolated
        positions rather than the last heartbeat's cached seen sets. The
        sender prints its own line on cmdAck, so never echo it here.
        """
        if sess not in self.seen or sess.closed or not sess.on_map:
            return
        for other in self.seen:
            if self.can_see(other, sess):
                send_to(other, "userMsg", dict(group=0, nick=Str(sess.nick),
                           entry=Str(raw), **{"from": sess.pid}))

    # --- internals -------------------------------------------------------
    def visible_positions(self, viewer, other):
        """Sample and authorize one pair; outgoing coordinates use this same sample."""
        if (viewer is other or viewer not in self.seen or other not in self.seen
                or viewer.closed or not viewer.on_map or not other.on_map
                or other.closed and not disconnected.retained_on_map(other)):
            return None
        ax, ay = viewer.current_pos()
        bx, by = other.current_pos()
        dx, dy = ax - bx, ay - by
        if dx * dx + dy * dy <= self.radius * self.radius:
            return ax, ay, bx, by
        return None

    def can_see(self, viewer, other):
        """Authorize against live positions, never the heartbeat's cached set."""
        return self.visible_positions(viewer, other) is not None

    def _within(self, a, b):
        ax, ay = a.current_pos()
        bx, by = b.current_pos()
        dx, dy = ax - bx, ay - by
        return dx * dx + dy * dy <= self.radius * self.radius

    def _refresh(self):
        """Bring each viewer's shown set in line with who is in radius:
        introduced when newly visible, and simply no longer beaten once out
        of it, which is how the client is told (see the class docstring)."""
        # Closed, or off the map by now, and still here: a way out that did
        # not call leave(). Beaten on, he would stand on every viewer's map
        # where he left it for as long as they looked.
        for gone in [s for s in self.seen if not s.on_map
                     or s.closed and not disconnected.retained_on_map(s)]:
            self.leave(gone)
        for viewer, shown in self.seen.items():
            visible = {o for o in self.seen if self.can_see(viewer, o)}
            for other in visible - shown:
                self._introduce(viewer, other)
            shown.clear()
            shown.update(visible)

    def _introduce(self, viewer, other):
        """newUser carries an offset the client SUBTRACTS from its own cell
        (GlobalMap.newUser: x = gamer.x - dx), so the offset is viewer minus
        other, in whole cells. The absolute position and speed follow at once
        in a userMove, which is also what starts the client's liveness
        timer for the figure.

        newUser goes once per viewer's gmap, though. It always adds a figure
        (GlobalMap.addPlayer), and one of the same player can still be
        standing there -- gone from sight a moment ago, fading, its timer
        not yet run out -- and would be drawn twice. userMove alone adds a
        player the client has none of under that id and moves the one it
        has otherwise (GlobalMap.userMove), so every later introduction is
        that frame alone, right whether the timer has gone off or not."""
        positions = self.visible_positions(viewer, other)
        if positions is None:
            return
        told = self.told.setdefault(viewer, set())
        if other.pid not in told:
            told.add(other.pid)
            vx, vy, ox, oy = positions
            send_to(viewer, "newUser", dict(id=other.pid,
                        dx=int(round(vx - ox)), dy=int(round(vy - oy))))
        self._send_move(viewer, other, positions=positions)

    def _send_move(self, viewer, other, *, positions=None):
        """userMove on the map is absolute: dx/dy are the cell, fractional in
        flight, vx/vy cells per second. t is read and never used.

        _introduce supplies its authorized snapshot so newUser and userMove
        describe the same point, without another boundary-crossing sample.
        """
        if positions is None:
            positions = self.visible_positions(viewer, other)
        if positions is None:
            return False
        _vx, _vy, x, y = positions
        speed_x, speed_y = (other.leg[3], other.leg[4]) if other.leg else (0, 0)
        fields = dict(id=other.pid, dx=x, dy=y, vx=speed_x, vy=speed_y, t=0)
        end = getattr(other, '_map_leg_end', None) if other.leg else None
        if end is not None:
            if (x, y) == end:
                fields.update(vx=0, vy=0)
            else:
                fields.update(end_x=end[0], end_y=end[1])
        return send_to(viewer, "userMove", fields)

    def _arm(self):
        self._timer = asyncio.get_running_loop().call_later(
            self.HEARTBEAT, self._tick)

    def _tick(self):
        self._timer = None
        self._refresh()
        for viewer, shown in self.seen.items():
            for other in shown:
                self._send_move(viewer, other)
        if self.seen:
            self._arm()
            if getattr(self, 'ny', None):
                self.ny.heartbeat()


class Directory:
    """Who is online, by character: the registry behind private chat,
    getInfo about a stranger and the world channel."""

    def __init__(self):
        self.by_char = {}

    def add(self, sess):
        """Register a session for its character.

        The same character on two sockets would share one player id, and to
        every other client that is one entity, so the earlier socket is
        closed: the later login wins, as it did on the original.
        """
        old = self.by_char.get(sess.char_id)
        if old is not None and old is not sess:
            log.info("  ..    %s logged in again, dropping the older socket",
                     sess.nick)
            if hasattr(old, "evict_replaced"):
                old.evict_replaced("other_device")
            else:
                old.close()
        self.by_char[sess.char_id] = sess

    def remove(self, sess):
        if self.by_char.get(sess.char_id) is sess:
            del self.by_char[sess.char_id]

    def by_pid(self, pid):
        return self.by_char.get(pid - PLAYER_ID_BASE)

    def by_nick(self, nick):
        """Private chat addresses by name (ChatPan.sendMessage cuts the
        'private Nick: ' prefix and sends to=@Nick@); the id never travels."""
        for sess in self.by_char.values():
            if sess.nick == nick:
                return sess
        want = nick.casefold()
        for sess in self.by_char.values():
            if sess.nick.casefold() == want:
                return sess
        return None

    def __iter__(self):
        return iter(list(self.by_char.values()))


def player_info(sess):
    """userInfo_Player about a stranger, as Entity.userInfo and Player.userInfo
    read it: name is text, not a string id (Entity.as:66-70); sex picks the
    body and res the portrait, both from the same avatars/list.xml row; ally
    must be truthy; afro, gold and transport are read only by Gamer.userInfo
    for id 0 and are not sent for anyone else."""
    pers = sess.active
    ch = sess.character()
    return dict(id=sess.pid, name=Str(pers["name"]), sex=pers["sex"],
                res=Str(str(pers["res"])), ail=0, ally=1, lvl=ch.level,
                rep=[ch.rep], bg_rep=ch.bg_rep, bg_pen=ch.bg_pen, hl=0,
                pr=ch.premium_level())


def player_health(sess):
    """usrUp about a stranger: their real bars, from their own Character."""
    return dict(id=sess.pid, **sess.character().vitals())
