#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""A main.swf that lays itself out across a wide window and keeps its frame whole.

    python3 tools/widescreen.py <main.swf> <out.swf> [--max 3840x2160]
    python3 tools/widescreen.py <main.swf> --check

Client patches applied without altering the original artwork:

1. The layout ceiling. SceneShifter.setMCSize clamps the size it hands every
   interface to maxW x maxH = 1280 x 1024 (SceneShifter.as:43-44). Past that
   the scene stops growing and sits in the middle of a black field. The two
   integer pushes behind those fields are rewritten -- found through the
   class's own constant pool, not by offset, so the patch refuses a file it
   does not recognise instead of writing into the wrong place.

2. The frame. Past 1280 the interface does lay itself out to the window
   (LocationInterface.resizeStage, GlobalMapInterface.resizeStage), but the
   art was drawn for 1280 at most: the top bar is two 640-pixel strips of pipe
   masked to half the width each, and the bottom bar is a 1010-pixel corner
   piece whose plate and pipe run out 820 and 520 pixels from the right edge.
   On a 2560 window that leaves black holes between the pieces.

   The holes are tiled with the pieces' own art. On the first resize a slice
   of plain pipe or plate is copied out of the piece into a BitmapData, and
   an empty clip underneath the piece's own content is filled with it,
   repeated, from where the art ends to where it has to reach. The clips live
   inside the pieces, so the pieces' masks, mirroring and depths apply to the
   fill exactly as they do to the art. At 1280 and below nothing is drawn and
   the client looks as it always did.

   The code goes in as one DoAction at the end of the first frame, after the
   classes' DoInitAction tags: it wraps resizeStage on both prototypes. That
   has to happen before any interface is built, because
   LEventDispatcher.addEventListener stores handler[event] at the moment of
   registration, not a name to look up later.

3. The doubled «+N опыта». SpecSkillMessages, the service that prints a
   skill's experience, is built with every Gamer and subscribes to the
   skills five seconds later, on a Timeout nobody cancels
   (SpecSkillMessages.as:13-30). A Gamer killed inside those five seconds --
   a location left for the map within them -- kills a service that has not
   subscribed yet, so its kill() removes nothing; the Timeout then fires and
   subscribes the orphan to the skills of whoever is master.gamer by then,
   for good. Every such quick visit adds one more listener, and one more
   copy of every «Медицина: +74 опыта» from then on (a player counted three).

   The same wrapping as the frame's, on SpecSkillMessages.prototype.init:
   the original runs only while master.gamer.ssMessages is this very
   service, which a Gamer's kill() has already deleted for an orphan.

   Initial progress is silent too. PersAttributes.rp_info first loads the
   saved values, then enables its four progress-event forwarders. A saved
   specialization at level one otherwise looks like a gain from zero when
   login takes longer than the service's five-second subscription delay.
   Character redraws still run; subsequent gains and combat queues keep
   their original handlers. Each new character object gets its own baseline.

4. The doubled services. NPC.userInfo pushes «Прописка» onto supportList
   whenever can_set_home is set, and Healer.userInfo pushes «Лечение» after
   it, but the list is made once, in the constructor (NPC.as:19-24, 44-50,
   Healer.as:13-20). The server answers every getInfo with a fresh
   userInfo, so Ибн Сина seen on entering the market and clicked once
   offered two of each.

   The same wrapping again, on NPC.prototype.userInfo: the list starts
   empty, then the original fills it from this frame alone. Healer's
   super.userInfo lands in the wrapper, so its «Лечение» still comes after
   «Прописка», once.

5. A silent «Прописка». Attendance.cmdAck is empty (Attendance.as:46-48):
   the server registers the home and acks it, and the player sees nothing.
   A refusal already shows, through ErrorReport's own cmdAck listener. The
   wrapper on Attendance.prototype.cmdAck puts up the top line the client
   uses for its own notices (ItemActivator.as:82-84), for two seconds, when
   a SET_HOME comes back with res=0.

6. Online players. A compact plate with a people icon, the live count and
   an arrow, just left of the exit button, on both world interfaces. The
   plate is the popup's own dark frame (below), two rows of it with a rivet
   at either end; the icon is the one of data/client/online-panel.png, cut
   out at build time with its plate made transparent; count and arrow are
   muted beige, the arrow down while the list is closed and up while open.
   XMLConnection.Send opts in with hello;online=2; sendNotification caches
   online;count=N;names=|..| before a scene exists and refreshes the count
   when players enter or leave. Resize builds the counter once and anchors
   its right edge; it widens with the count. Below 1200 pixels it uses the
   upper lip of the bar, clear of the gold balance. No timers or per-scene
   connection listeners survive a scene change.

   A click on the counter drops the list of everybody online under it:
   hello;online=2 asks the server for the names with each count. The popup
   is built from the original's own pieces -- the settings window's frame
   (shape 581) and texture (596), exported under new names and sliced into
   nine parts, the hotkey list's scrollPan2, mail_btn for the envelopes,
   closeWindow_btn_ -- in the colours of the settings rows. An envelope or
   a nick hands the name to ChatPan.selectPrivateUserNick, the client's
   own way into a private, which keeps the draft; one already addressed
   to that nick only gets the focus. Every popup has a name of its own and
   is taken down explicitly: the listeners its buttons and scroll pane
   register (EMouse, Key, Mouse) go with it, and one left behind by a
   scene change removes itself on the next click.

7. Gold-only repairs. Item.getProp supplies the gold price converted to afro
   when RepairInterface is open and the requested afro cost is zero. This
   fixes the slot, drag preview, bag labels and both repair-all totals.
   Outside repair, the zero afro price still prevents buying or selling
   gold-only equipment for afro. No item data is modified. Gold payment
   uses Math.round to the nearest hundredth, with the original 0.01 minimum.

8. Location viewports larger than the map. The original ViewFrame bounds
   leave small scenes free to drift outside the viewport. Location frames
   center a short axis and clamp a long one to the declared map bounds.
   An opaque backing keeps the launcher's loading screen out of the gaps.
   SourceLibrary parks its artwork at y=1800; hide the library explicitly
   so large windows cannot expose the stored copies below the interface.

   A location entered straight from another one (a quest way, a caravan,
   /goto) loses its map mask. SceneShifter.locationScene removes the old
   panel and attaches the new one as the same "lp" on the same depth in one
   call; the new ViewFrame's setMask runs, yet by the next frame the player
   no longer clips cont_mc, and the whole map covers the lower-depth chat.
   The script still sees the mask in place. Through the global map the new
   panel comes 100 ms later and keeps its mask. Measured in Flash 32: a
   setMask repeated right after locationScene is lost as well, the same
   call one frame later holds. The wrapper repeats it for two frames.

9. The old site's links. «Пополнить счет» (frame_top.gold_btn) opened a
   profile page on lava-online.ru, which is gone, and «Помощь» (help_btn,
   with its blinking helpAlert_mc) dropped a list of the old site's FAQ,
   rules and forum pages: both buttons are hidden on both world
   interfaces. So are the two hints that pointed at them once a session
   (showTooltip, then showHelpTooltip five seconds later): showTooltip only
   lowers the flag. «Форум» on the bottom bar (goToForum) and in the help
   menu, should it ever open (HelpDropList.forum), open FORUM_URL.

   The rest of the buttons that opened the same profile page
   (SceneShifter.getProfileUrl) are hidden after their panel's init, and
   their handlers do nothing should anything still call them: «Изменить
   внешность» in the inventory (EquipInterface.changeSkin_btn,
   showSkinPage), the top-up buttons of the bank, the trade window and the
   gold exchange (addGold_btn: addGold, goToUserPage, addGold) and the
   resurrection window's (addMoney_btn with its addMoney_txt, which uiUpd
   shows again whenever the gold changes, so uiUpd hides them too). The
   location's «Пополнение счета» message near a trader
   (LocationInterface.showGoldMessage), whose click went to the same page,
   is not shown.

   The right-click menu: the first frame hides Flash's own items and puts
   one of its own there, «www.lava-online.ru», which opens the old site.
   The injected code runs after it in the same frame and empties
   _level0.menu.customItems; the built-in items stay hidden.

10. No old login screen after the game. When the connection closes -- a
   kick from the panel or a reset password, the server restarting, the
   network -- Master.onClose runs finish(), and finish() ends in
   SceneShifter.enterScene(): the original's login frame, with fields for a
   password the launcher has already given. Started by the launcher (the
   film comes from its own server, LAUNCHER_ORIGIN), the client instead
   tells it why -- BYE_URL, why=kick with the panel's admin, seconds and
   reason as Session.kickban received them, or why=lost -- and closes
   (fscommand quit, BYE_QUIT_AFTER at the latest, whatever the launcher
   answers). The launcher, waiting on the projector, comes back and says
   it (launcher/Launcher.cs, Goodbye). The text goes as UTF-8: the client
   runs with System.useCodepage on, which would send the system's code
   page, so it is switched off around the one sendAndLoad. Anywhere else
   -- a projector opened by hand, a browser -- the original's onClose runs
   as before, since its login frame is all there is to go back to.

11. A corpse that swallows the click. lch;dead=<id> lays the figure down
   (DisplayLocScene.dead: behavior DIE, nick gone, glow off), but its
   SpriteFocus stays until lch;lostUser, CORPSE_DELAY = 2.5 s later
   (DisplayLocScene.removePlayer). All that time the body is still what
   the cursor points at, and still the selected target: a click on it, or
   on the bag lying under it, goes out as a blow or a shot at the dead
   (CursorManager.__onMouseUp: flared == selected -> forceMode), and the
   server answers with error 12, «Объект не найден».

   The wrapper on DisplayLocScene.prototype.dead lets the original lay the
   body down, then takes its focus away through CursorManager.removeFocus,
   the same call removePlayer makes (target list, selection, flared, the
   sprite's listeners), wipes the selection glow select() put on the
   figure, and asks SpriteFocusManager.checkOvered again, so whatever lies
   under the pointer -- a bag, another creature -- is the target at once,
   without waiting for the mouse to move. Never for the gamer's own figure.
   The body still lies and fades as before. Char.behavior never leaves DIE
   (Char.as), so a figure once dead is never clickable again anyway.

   removePlayer then calls removeFocus a second time, for a sprite that has
   none. TargetList.removeTarget looks the missing id up, gets null, and
   splice(null, 1) cuts the first entry -- somebody else's target, the
   one [ and ] or the next kill would go to (SpriteFocusManager's own
   lookup gives undefined, and splice(undefined, 1) cuts nothing; both
   measured in Flash 32). CursorManager.prototype.removeFocus is wrapped
   to do nothing for a sprite without a focus.

   Location.lch releases the walker's busy cell at death and cancels its
   movement timer. Removing focus alone does not let a player walk onto a
   bag under the body: LocationGrid still treats busy cells as blocked in
   battle. A marker prevents duplicate deaths from clearing a new
   occupant. Location.removePlayer preserves the current busy flag when
   removing such a corpse, since it no longer owns that cell. The body and
   its walker stay until lostUser; the gamer's own death stays unchanged.

12. No way to the global map out of a sublocation. A mine or a cellar
   (Location.isSubLocation: a geoID with z != 0) is left through its door,
   and LocationInterface.battleMode keeps the exit button off there
   (`enabled = !isSubLocation`). But init() calls battleMode and then, as
   its last line, `exitLoc_btn.enabled = !master.gamer.prepare` with no
   word about sublocations, so on entering one the button is lit until the
   next lch;ws. A press sends chWorld, the server refuses it. toGlobal()
   itself checks only enabledExitLoc and toGMEnabled, and the CHANGE_WORLD
   hot key calls it too (initHotKey), so the key sent chWorld from a
   sublocation whatever the button showed.

   The wrapper on LocationInterface.prototype.init runs the original, then
   turns the button off in a sublocation; elsewhere the original's
   prepare rule stands. The wrapper on LocationInterface.prototype.toGlobal
   does nothing in a sublocation and runs the original anywhere else. Both
   listeners (the button's RELEASE_EVENT, the hot key) are registered in
   init with this.toGlobal, read after the wrap, so both go through it.

13. The global map's scroll box. DisplayLandscape.drawArea asks for the
   tiles n = floor(W / 512) + 1 columns and m = floor(H / 512) + 1 rows
   either side of the player's tile, and one more to the right and below
   (W x H is the map frame, the window less 50 x 200; tiles are 256 px at
   both scales). Then it fixes the scroll box at five tiles from two
   before the player's, whatever the window (DisplayLandscape.as:29-37,
   55-59). Once the frame is as wide as that box, boundOX stops holding
   the view (it acts only while left < right, ViewFrame.as:264), so edge
   scrolling and dragging run past the tiles asked for; once it is taller,
   boundOY presses the view's bottom against the box's, and at 3840x2160
   the map is not centred and its top 168 px show a row never asked for.
   Near the edge of the picture the block asked for runs off it as well:
   the full scale has tiles 180..202 by 48..68 and no others (MAP_TILES),
   and at Abri, tile 182, a frame of n = 4 asks for columns 178..187, the
   first two of which are grey.

   The wrapper on DisplayLandscape.prototype.drawArea works one axis at a
   time. Where the frame's mask is narrower than the five tiles --
   boundOX's own test -- the original's five tiles stand, so a window
   below 1330 x 1480, 1280 x 1024 among them, scrolls exactly as before:
   at the full scale they always lie on the picture, since the server
   keeps the player on tiles 182..197 by 50..66 (world.MAP_X, MAP_Y).
   Elsewhere it takes the block the original asks for, 2n + 2 tiles from
   c - n, and where that runs off the picture moves it back on by whole
   tiles; the original then runs with x or y moved by as many tiles'
   worth of cells, so it asks for the moved block, which still holds the
   player's tile. The box is that block, or the five tiles, cut down to
   the picture. The view then stays on tiles that are there and were asked
   for, and centres on the player wherever the picture lets it, at every
   size up to the 3840 x 2160 ceiling. Should what is left be no wider
   than the mask -- a picture no wider than the frame, which the game's
   tiles and that ceiling never make; boundOX idles on a box exactly the
   mask's width as well -- the box is the mask and two pixels, centred on
   it, so that boundOX and boundOY still act and hold the view there. On
   an axis where the player's tile is off the picture nothing is moved or
   cut: the box is the block asked for, or the five tiles. setScrollArea
   only stores the numbers (ViewFrame.as:89-103), so the second call
   replaces the first before anything reads them.

   A resize alone calls neither in the original: tiles and box stayed as
   the old frame had them until the next change of tile or scale, so a
   window widened on the map -- or a frame made taller by a smaller chat,
   GlobalMapInterface.chatRes -- had a box narrower than its mask, the
   bounds idle and the drag rectangle inside out. A second wrapper on
   GlobalMapInterface.prototype.resizeStage runs the first (the original,
   then the frame's fill), then drawArea once more for the place it last
   drew, which the drawArea wrapper keeps on the landscape, and then the
   frame's boundOX and boundOY, which pull the view into the new box.
   Before the first drawArea -- init sizes the frame before it sets the
   scale -- and once the map is killed, it does nothing more.

Every opcode emitted here is read back out of the written file and compared
with what was meant (see verify()) -- the lesson of make_wrapper.py, where an
opcode assembled from memory once sprayed the downloads folder with copies of
main.swf.
"""
import argparse
import os
from pathlib import Path
import struct
import sys
import zlib

MARK = "__wideFrame"            # the injected DoAction is recognised by this

# --- SWF container ----------------------------------------------------------

def read_swf(path):
    data = open(path, "rb").read()
    sig = data[:3]
    if sig not in (b"CWS", b"FWS"):
        raise SystemExit("%s: not an uncompressed or zlib SWF" % path)
    body = zlib.decompress(data[8:]) if sig == b"CWS" else data[8:]
    return data[3], body


def write_swf(path, version, body):
    out = b"CWS" + bytes([version]) + struct.pack("<I", len(body) + 8)
    open(path, "wb").write(out + zlib.compress(body, 9))


def header_len(body):
    nbits = body[0] >> 3
    return (5 + 4 * nbits + 7) // 8 + 4


def split_tags(body):
    """[(code, payload, long_header)] for the top-level tags, End included.

    The header form is kept per tag: some players insist on the long form for
    bitmap tags even when the length would fit in six bits, and a file that
    went in working should come out with every untouched tag byte-identical.
    """
    i, out = header_len(body), []
    while i < len(body):
        (th,) = struct.unpack_from("<H", body, i)
        i += 2
        code, ln = th >> 6, th & 0x3F
        long_header = ln == 0x3F
        if long_header:
            (ln,) = struct.unpack_from("<I", body, i)
            i += 4
        out.append((code, body[i:i + ln], long_header))
        i += ln
        if code == 0:
            break
    return out


def join_tags(head, tags):
    out = bytearray(head)
    for code, payload, long_header in tags:
        if long_header or len(payload) >= 0x3F:
            out += struct.pack("<HI", (code << 6) | 0x3F, len(payload))
        else:
            out += struct.pack("<H", (code << 6) | len(payload))
        out += payload
    return bytes(out)


# --- the layout ceiling -----------------------------------------------------

def constant_pool(actions):
    """The first ConstantPool in an action stream, as a list of strings."""
    i = 0
    while i < len(actions):
        op = actions[i]
        if op < 0x80:
            i += 1
            continue
        (ln,) = struct.unpack_from("<H", actions, i + 1)
        if op == 0x88:
            (n,) = struct.unpack_from("<H", actions, i + 3)
            pool, j = [], i + 5
            for _ in range(n):
                e = actions.index(b"\x00", j)
                pool.append(actions[j:e].decode("utf-8"))
                j = e + 1
            return pool
        i += 3 + ln
    return []


def patch_ceiling(tags, max_w, max_h):
    """Rewrite `var maxW = ...; var maxH = ...` in SceneShifter's class init.

    The compiler emits each field initialiser as one Push of (register 2 --
    the prototype --, constant name, integer value) followed by SetMember.
    Exactly that shape is looked for, and exactly one of each must be found.
    """
    for k, (code, payload, long_header) in enumerate(tags):
        if code != 59:
            continue
        actions = payload[2:]
        pool = constant_pool(actions)
        if "maxW" not in pool or "maxH" not in pool or "setMCSize" not in pool:
            continue
        buf = bytearray(payload)
        done = {}
        for name, value in (("maxW", max_w), ("maxH", max_h)):
            idx = pool.index(name)
            if idx > 0xFF:
                raise SystemExit("constant %s past constant8 range" % name)
            probe = bytes([0x96, 0x09, 0x00, 0x04, 0x02, 0x08, idx, 0x07])
            at = [i for i in range(len(buf)) if buf[i:i + 8] == probe]
            if len(at) != 1:
                raise SystemExit("%s: expected one initialiser, found %d" % (name, len(at)))
            old = struct.unpack_from("<i", buf, at[0] + 8)[0]
            struct.pack_into("<i", buf, at[0] + 8, value)
            done[name] = (old, value)
        tags[k] = (code, bytes(buf), long_header)
        return done
    raise SystemExit("SceneShifter's class init was not found -- not the LAVA client?")


# --- a small AVM1 assembler -------------------------------------------------

class Reg(int):
    """A register reference inside Push."""


UNDEF = object()

OPS = {
    "end": 0x00, "subtract": 0x0B, "multiply": 0x0C, "divide": 0x0D,
    "not": 0x12, "pop": 0x17,
    "getvar": 0x1C, "gettime": 0x34, "delete": 0x3A, "definelocal": 0x3C, "callfunc": 0x3D, "return": 0x3E,
    "add2": 0x47, "less2": 0x48, "equals2": 0x49, "getmember": 0x4E,
    "setmember": 0x4F, "callmethod": 0x52, "newmethod": 0x53,
    "modulo": 0x3F, "duplicate": 0x4C, "stackswap": 0x4D, "enumerate2": 0x55,
    "typeof": 0x44, "try": 0x8F, "initarray": 0x42, "initobject": 0x43, "newobject": 0x40,
}


def push_payload(values):
    out = bytearray()
    for v in values:
        if v is UNDEF:
            out += b"\x03"
        elif v is None:
            out += b"\x02"
        elif isinstance(v, bool):
            out += b"\x05" + bytes([1 if v else 0])
        elif isinstance(v, Reg):
            out += b"\x04" + bytes([int(v)])
        elif isinstance(v, int):
            out += b"\x07" + struct.pack("<i", v)
        elif isinstance(v, str):
            out += b"\x00" + v.encode("utf-8") + b"\x00"
        else:
            raise TypeError(v)
    return bytes(out)


class Asm:
    """Straight-line AVM1 with forward labels and nested functions."""

    def __init__(self):
        self.parts = []            # bytes, or ("branch", op, label)
        self.labels = {}

    def op(self, name):
        self.parts.append(bytes([OPS[name]]))
        return self

    def push(self, *values):
        p = push_payload(values)
        self.parts.append(b"\x96" + struct.pack("<H", len(p)) + p)
        return self

    def var(self, name):
        return self.push(name).op("getvar")

    def member(self, *names):
        for n in names:
            self.push(n).op("getmember")
        return self

    def label(self, name):
        self.labels[name] = len(self.parts)
        self.parts.append(b"")
        return self

    def iftrue(self, label):
        self.parts.append(("branch", 0x9D, label))
        return self

    def geturl(self, url, target):
        """GetURL (0x83): url and target, each NUL-terminated -- the form
        the first frame's own «www.lava-online.ru» item uses.
        fscommand(x) is GetURL("FSCommand:" + x, "")."""
        p = url.encode("utf-8") + b"\0" + target.encode("utf-8") + b"\0"
        self.parts.append(b"\x83" + struct.pack("<H", len(p)) + p)
        return self

    def function(self, params, body):
        """DefineFunction (0x9B), anonymous: leaves the function on the stack."""
        code = body.assemble()
        p = b"\x00" + struct.pack("<H", len(params))
        for name in params:
            p += name.encode("utf-8") + b"\x00"
        p += struct.pack("<H", len(code))
        self.parts.append(b"\x9B" + struct.pack("<H", len(p)) + p + code)
        return self

    def assemble(self):
        size = [5 if isinstance(x, tuple) else len(x) for x in self.parts]
        offset, at = [], 0
        for s in size:
            offset.append(at)
            at += s
        out = bytearray()
        for k, x in enumerate(self.parts):
            if isinstance(x, tuple):
                _, opcode, label = x
                target = offset[self.labels[label]]
                rel = target - (offset[k] + 5)
                out += bytes([opcode]) + struct.pack("<Hh", 2, rel)
            else:
                out += x
        return bytes(out)


def new(asm, path, cls, argc):
    """new path.cls(<argc arguments already on the stack>)."""
    asm.push(argc)
    first, rest = path[0], path[1:]
    asm.var(first)
    for name in rest:
        asm.member(name)
    return asm.push(cls).op("newmethod")


def call_method(asm, obj_var, method, argc):
    return asm.push(argc).var(obj_var).push(method).op("callmethod").op("pop")


# --- the frame: which slices, and where they go -----------------------------

# Every slice is (x, y, w, h, kind) in the piece's own coordinates. kind 0
# repeats the slice as it is; 1 lays it mirrored and straight in turn along
# x, 2 the same along y. Mirrored pairs join without a seam by construction,
# which is what a painted texture with no period of its own needs. The plate
# has one -- its planks repeat every 300 px, measured on the art -- and is
# repeated as is, in phase with the art, so the joins fall on real plank
# joints the way they do in the original.
PLAIN, MIRROR_X, MIRROR_Y = 0, 1, 2

DESIGN_W = 1280                 # the width the art was drawn for
STRIP_END = 640                 # top strips: the pipe stops here
# The last 120 px of the pipe, laid mirrored first: the fill begins with the
# art's own last column, so even the join where the art ends does not show.
STRIP_SLICE = (STRIP_END - 120, 0, 120, 63, MIRROR_X)
CORNER_PLATE_END = 820          # bottom corner: the plate stops here
CORNER_PIPE_END = 520           # ... and the pipe under it here
PLATE_PERIOD = 300
CORNER_PLATE = (CORNER_PLATE_END % PLATE_PERIOD, 141, PLATE_PERIOD, 31, PLAIN)
CORNER_PIPE = (281, 172, 120, 18, MIRROR_X)
# At 1280 the corner piece covers [270, 1280] and its plate starts at
# 1280 - 820 = 460, under the weapon panel. The fill starts there too, so the
# left half of the bar is built exactly as it is at 1280.
BOTTOM_START = DESIGN_W - CORNER_PLATE_END
# Side posts: 955 px of art from y = 63, and the bottom corners' own posts
# start at h - 339. Where the two ends meet depends on the window's height,
# and both ends fade out over their last rows, so a fill that only bridged
# the measured gap left a dark slit at other heights. It runs instead from
# well inside the art (underneath it: the fill sits below the piece's own
# content) down to where frame_mask stops everything, h - 200 -- under the
# corner, which is drawn on top. Wherever the art is opaque it hides the
# fill; wherever either end fades, the post goes on.
SIDE_FROM = 900
SIDE_SLICE = (0, 340, 58, 120, MIRROR_Y)
SIDE_REACH = 63 + 200           # the fill ends at h minus this, post coords
# Chat tab bar: `right` is a 1385 px dark strip ending in a cap, under a mask
# fixed at x 35..1151 that the client never resizes (ChatPan.as:1097 sets the
# width of a `mask` that does not exist). Past the art's width the cap slides
# in and out of that mask, and the strip stops short of the tabs. The strip
# is redrawn underneath at its real length, and the original is hidden.
CHAT_LEFT = 35
CHAT_CAP = 40                   # the cap and a little strip before it
CHAT_SLICE = (-398, 0, 120, 43, MIRROR_X)
CHAT_CAP_SLICE = (-CHAT_CAP, 0, CHAT_CAP, 43, PLAIN)


def draws(sl):
    """Bitmap size, and matrix (a, d, tx, ty) plus clip box for each draw."""
    x, y, w, h, kind = sl
    if kind == PLAIN:
        return (w, h), [(1, 1, -x, -y, 0, 0, w, h)]
    if kind == MIRROR_X:
        return (2 * w, h), [(-1, 1, x + w, -y, 0, 0, w, h),
                            (1, 1, w - x, -y, w, 0, w, h)]
    return (w, 2 * h), [(1, -1, -x, y + h, 0, 0, w, h),
                        (1, 1, -x, h - y, 0, h, w, h)]


def fn_draw():
    """_global.__wideDraw(bd, host, a, d, tx, ty, cx, cy, cw, ch)."""
    a = Asm()
    a.push("m").var("ty").var("tx").var("d").push(0, 0).var("a")
    new(a, ["flash", "geom"], "Matrix", 6).op("definelocal")
    a.push("r").var("ch").var("cw").var("cy").var("cx")
    new(a, ["flash", "geom"], "Rectangle", 4).op("definelocal")
    a.push("c")
    new(a, ["flash", "geom"], "ColorTransform", 0).op("definelocal")
    # bd.draw(host, m, c, "normal", r)
    a.var("r").push("normal").var("c").var("m").var("host")
    call_method(a, "bd", "draw", 5)
    return a


def fn_fill():
    """_global.__wideFill(mc, bd, x0, y0, x1, y1): bd repeated over the box."""
    a = Asm()
    a.var("x0").var("x1").op("less2").op("not").iftrue("done")
    a.var("y0").var("y1").op("less2").op("not").iftrue("done")
    a.push("m").var("y0").var("x0").push(1, 0, 0, 1)
    new(a, ["flash", "geom"], "Matrix", 6).op("definelocal")
    a.push(False, True).var("m").var("bd")
    call_method(a, "mc", "beginBitmapFill", 4)
    a.var("y0").var("x0")
    call_method(a, "mc", "moveTo", 2)
    for xs, ys in (("x1", "y0"), ("x1", "y1"), ("x0", "y1"), ("x0", "y0")):
        a.var(ys).var(xs)
        call_method(a, "mc", "lineTo", 2)
    call_method(a, "mc", "endFill", 0)
    a.label("done")
    return a


def slice_into(a, key, sl):
    """host[key] = the slice as a BitmapData, made once per piece."""
    (bw, bh), plan = draws(sl)
    a.var("host").push(key).op("getmember").push(UNDEF).op("equals2").op("not")
    a.iftrue("have_" + key)
    a.push("bd", 0, True, bh, bw)
    new(a, ["flash", "display"], "BitmapData", 4).op("definelocal")
    for (ma, md, tx, ty, cx, cy, cw, ch) in plan:
        a.push(ch, cw, cy, cx, ty, tx, md, ma).var("host").var("bd")
        a.push(10, "__wideDraw").op("callfunc").op("pop")
    a.var("host").push(key).var("bd").op("setmember")
    a.label("have_" + key)


def fresh_clip(a, where="host"):
    """var mc = where.createEmptyMovieClip("__wide", -16384): under the art."""
    a.push("mc", -16384, "__wide", 2).var(where)
    a.push("createEmptyMovieClip").op("callmethod").op("definelocal")


def fill_call(a, key, x0, y0, x1, y1, src="host"):
    """__wideFill(mc, src[key], x0, y0, x1, y1). A bound is a number, or a
    function emitting code that leaves the number on the stack."""
    for v in (y1, x1, y0, x0):
        if callable(v):
            v(a)
        else:
            a.push(v)
    a.var(src).push(key).op("getmember").var("mc")
    a.push(6, "__wideFill").op("callfunc").op("pop")


def expr(*code):
    """w - 460 and the like, written ('w', '-', 460)."""
    def emit(a):
        a.var(code[0])
        for k in range(1, len(code), 2):
            a.push(code[k + 1])
            a.op({"+": "add2", "-": "subtract", "/": "divide"}[code[k]])
    return emit


def guard_host(a):
    a.var("host").push(UNDEF).op("equals2").iftrue("out")


def only_wide(a):
    a.push(DESIGN_W).var("w").op("less2").op("not").iftrue("out")


def fn_strip():
    """_global.__wideStrip(host, w, h): a top strip, pipe from 640 to w/2."""
    a = Asm()
    guard_host(a)
    slice_into(a, "__wS", STRIP_SLICE)
    fresh_clip(a)
    only_wide(a)
    # to w/2 and a few pixels past: the mask stops it at w/2 either way, and
    # rounding must not leave a hairline between the two halves
    fill_call(a, "__wS", STRIP_END, 0, expr("w", "/", 2, "+", 4), STRIP_SLICE[3])
    a.label("out")
    return a


def fn_corner():
    """_global.__wideCorner(host, w, h): bottom plate and pipe, leftwards."""
    a = Asm()
    guard_host(a)
    # both slices before the fill clip exists, or the second copy would
    # pick up the first fill
    slice_into(a, "__wP", CORNER_PLATE)
    slice_into(a, "__wQ", CORNER_PIPE)
    fresh_clip(a)
    only_wide(a)
    end = expr("w", "-", BOTTOM_START)
    fill_call(a, "__wP", CORNER_PLATE_END, CORNER_PLATE[1], end,
              CORNER_PLATE[1] + CORNER_PLATE[3])
    fill_call(a, "__wQ", CORNER_PIPE_END, CORNER_PIPE[1], end,
              CORNER_PIPE[1] + CORNER_PIPE[3])
    a.label("out")
    return a


def fn_side():
    """_global.__wideSide(host, w, h): a side post, downwards to the corner."""
    a = Asm()
    guard_host(a)
    slice_into(a, "__wV", SIDE_SLICE)
    fresh_clip(a)
    fill_call(a, "__wV", 0, SIDE_FROM, SIDE_SLICE[2], expr("h", "-", SIDE_REACH))
    a.label("out")
    return a


def fn_chat():
    """_global.__wideChat(chat, w): the tab bar strip at its real length."""
    a = Asm()
    a.push("cp").var("chat").member("channelPan").op("definelocal")
    a.var("cp").push(UNDEF).op("equals2").iftrue("out")
    a.push("host").var("cp").member("right").op("definelocal")
    guard_host(a)
    slice_into(a, "__wC", CHAT_SLICE)
    slice_into(a, "__wE", CHAT_CAP_SLICE)
    fresh_clip(a, "cp")
    a.push(DESIGN_W).var("w").op("less2").op("not").iftrue("narrow")
    a.var("host").push("_visible", False).op("setmember")
    a.push("rx").var("host").member("_x").op("definelocal")
    fill_call(a, "__wC", CHAT_LEFT, 0, expr("rx", "-", CHAT_CAP), 43)
    fill_call(a, "__wE", expr("rx", "-", CHAT_CAP), 0, expr("rx"), 43)
    a.push(True).iftrue("out")
    a.label("narrow")
    a.var("host").push("_visible", True).op("setmember")
    a.label("out")
    return a


FORUM_URL = "https://forum.lava-reborn.ru/"


def fn_open_forum(close_menu=False):
    """this.getURL(FORUM_URL, "_blank"); the help menu closes itself first."""
    a = Asm()
    if close_menu:
        call_method(a, "this", "openClose", 0)
    a.push("_blank", FORUM_URL, 2).var("this").push("getURL").op("callmethod").op("pop")
    return a


# The launcher's own web server, which the film comes from when the launcher
# started it (launcher/LocalServer.cs), and where it hears the client's last
# word (patch 10).
LAUNCHER_ORIGIN = "http://127.0.0.1:"
BYE_URL = "/exe/lavaclient/bye"
BYE_QUIT_AFTER = 3000


def fn_bye_quit():
    """fscommand("quit"): the projector closes, and the launcher waiting on
    it comes back."""
    a = Asm()
    a.geturl("FSCommand:quit", "")
    return a


def fn_bye_kick():
    """Session.kickban(obj): what the panel said is kept for the launcher
    (fn_bye_close), then the original puts up its window as before."""
    a = Asm()
    a.var("_global").push("__byeKick").var("obj").member("param").op("setmember")
    a.var("obj").push(1).var("this").push("__byeKickOrig").op("callmethod").op("pop")
    return a


def fn_bye_close():
    """Master.onClose(): under the launcher, tell it why and close; else the
    original (back to the login frame)."""
    a = Asm()
    a.push(LAUNCHER_ORIGIN, 1).var("_root").member("_url").push("indexOf").op("callmethod")
    a.push(0).op("equals2").iftrue("ours")
    a.push(0).var("this").push("__byeOrig").op("callmethod").op("pop")
    a.push(True).iftrue("out")
    a.label("ours")
    # Once: a socket that closes twice says goodbye once.
    a.var("_global").member("__byeSent").iftrue("out")
    a.var("_global").push("__byeSent", True).op("setmember")
    a.push("__byeLv").push(0, "LoadVars").op("newobject").op("definelocal")
    a.var("_global").member("__byeKick").push(UNDEF).op("equals2").iftrue("lost")
    a.var("__byeLv").push("why", "kick").op("setmember")
    for field in ("admin", "seconds", "reason"):
        a.var("__byeLv").push(field).var("_global").member("__byeKick", field).op("setmember")
    a.push(True).iftrue("send")
    a.label("lost")
    a.var("__byeLv").push("why", "lost").op("setmember")
    a.label("send")
    a.var("__byeLv").push("onLoad").var("_global").member("__byeQuit").op("setmember")
    a.var("System").push("useCodepage", False).op("setmember")
    a.push("POST").var("__byeLv").push(BYE_URL, 3).var("__byeLv").push("sendAndLoad")
    a.op("callmethod").op("pop")
    a.var("System").push("useCodepage", True).op("setmember")
    # Closed whatever the launcher answers, or if it does not.
    a.push(BYE_QUIT_AFTER).var("_global").member("__byeQuit").var("_global")
    new(a, ("lol", "utils"), "Timeout", 3).op("pop")
    a.label("out")
    return a


def fn_site_hide(original, params, members):
    """The original, then this.<member>._visible = false for each member:
    the buttons that opened the old site's profile page."""
    a = Asm()
    for name in reversed(params):
        a.var(name)
    a.push(len(params)).var("this").push(original).op("callmethod").op("pop")
    for member in members:
        a.var("this").member(member).push("_visible", False).op("setmember")
    return a


def fn_site_nothing():
    """A handler that opened the old site: now it does nothing."""
    return Asm()


def fn_site_quest_text():
    """Keep quest text/substitutions, without legacy profile/top-up anchors."""
    a = Asm()
    for marker in ('%startPutGold%', '%endPutGold%', '%startProfile%', '%endProfile%'):
        a.push('strIn').push('', marker).var('strIn').push(3)
        a.var('lol').member('utils', 'ParseString').push('replaceAll').op('callmethod').op('definelocal')
    a.var('strIn').push(1).var('this').push('__siteQuestTextOrig').op('callmethod').op('return')
    return a


def fn_site_context():
    """Block the obsolete web profile, retaining inspect/trade/party/chat."""
    a = Asm()
    a.var('obj').member('data', 'function_str').push('actionProfile').op('equals2').op('not').iftrue('native')
    a.var('this').member('clickContext').var('this').push('selectItem', 3)
    a.var('obj').member('target').push('removeEventListener').op('callmethod').op('pop')
    a.push(UNDEF).op('return')
    a.label('native').var('obj').push(1).var('this').push('__siteContextOrig').op('callmethod').op('return')
    return a


def fn_no_gold_tooltip():
    """showTooltip without its hints: «Пополнить счет» and «Помощь» point at
    buttons that are hidden (fn_frame). The flag still goes down, as the
    original lowers it, so nothing asks again."""
    a = Asm()
    a.var("lol").member("core", "SceneShifter", "_ref").push("addGoldTooltip_bool", False).op("setmember")
    return a


def fn_frame():
    """_global.__wideFrame(ui, w, h): every piece of one interface."""
    a = Asm()
    a.var("h").var("w").var("ui").push(3, "__wideLocationBack").op("callfunc").op("pop")
    for piece, fn in (("frame_top_left", "__wideStrip"),
                      ("frame_top_right", "__wideStrip"),
                      ("frame_right_corner", "__wideCorner"),
                      ("frame_left", "__wideSide"),
                      ("frame_right", "__wideSide")):
        a.var("h").var("w").var("ui").member(piece).push(3, fn).op("callfunc").op("pop")
    a.var("w").var("ui").push(2, "__onlinePanel").op("callfunc").op("pop")
    # «Пополнить счет» and «Помощь» led to the old site.
    a.var("ui").member("frame_top", "gold_btn").push("_visible", False).op("setmember")
    a.var("ui").member("help_btn").push("_visible", False).op("setmember")
    a.var("ui").member("helpAlert_mc").push("_visible", False).op("setmember")
    return a


def fn_location_back():
    """Opaque scene backing ending above the chat, which has a lower depth."""
    a = Asm()
    a.var("ui").member("locationFrame").push(UNDEF).op("equals2").iftrue("out")
    a.push("h").var("h").push(144).op("subtract").op("definelocal")
    a.push("mc", -16384, "__wideLocationBack", 2).var("ui")
    a.push("createEmptyMovieClip").op("callmethod").op("definelocal")
    a.push(100, 0x10151B)
    call_method(a, "mc", "beginFill", 2)
    a.push(0, 0)
    call_method(a, "mc", "moveTo", 2)
    for x, y in (("w", None), ("w", "h"), (None, "h"), (None, None)):
        a.var(y) if y else a.push(0)
        a.var(x) if x else a.push(0)
        call_method(a, "mc", "lineTo", 2)
    call_method(a, "mc", "endFill", 0)
    a.label("out")
    return a


def fn_location_bound(axis):
    """Clamp by map bounds, centering maps smaller than the view on each axis.

    Only LocationInterface.locationFrame opts in. Other ViewFrame users
    retain the original behavior, including windows and the global map
    (whose scroll box patch 13 sets instead, fn_map_scroll).
    """
    low, high = ("left", "right") if axis == "X" else ("top", "bottom")
    prop = "_x" if axis == "X" else "_y"
    a = Asm()
    a.var("this").member("_parent", "locationFrame").var("this").op("equals2")
    a.op("not").iftrue("original")
    a.var("this").member("setArea").op("not").iftrue("original")
    a.push("lo").var("this").member(low).op("definelocal")
    a.push("hi").var("this").member(high).op("definelocal")
    a.push("pos").var("this").member("cont_mc", prop).op("definelocal")
    a.var("lo").var("hi").op("less2").iftrue("clamp")
    a.push("pos").var("lo").var("hi").op("add2").push(2).op("divide").op("definelocal")
    a.push(True).iftrue("apply")
    a.label("clamp")
    # A previous zero scroll span makes ViewFrame.x/yPosition return NaN.
    a.var("pos").push(1, "isNaN").op("callfunc").op("not").iftrue("finite")
    a.push("pos").var("hi").op("definelocal")
    a.label("finite")
    a.push("pos").var("pos").var("hi").push(2).var("Math").push("min").op("callmethod")
    a.var("lo").push(2).var("Math").push("max").op("callmethod").op("definelocal")
    a.label("apply")
    # A slide targeting a point outside the camera range never reaches its
    # endpoint. Stop it when clamping, or it pulls every manual scroll back
    # to the boundary on the next frame (ViewFrame.slideContX/slideContY).
    a.var("this").member("cont_mc", prop).var("pos").op("equals2").iftrue("position")
    a.push("slideCont" + axis)
    call_method(a, "this", "deleteEnterFrame", 1)
    a.label("position")
    a.var("this").member("cont_mc").push(prop).var("pos").op("setmember")
    a.push(UNDEF).op("return")
    a.label("original")
    call_method(a, "this", "__wideBound" + axis + "Orig", 0)
    return a


# The global map's scroll box (patch 13), as DisplayLandscape.drawArea sets
# it: MAP_BOX tiles each way, from MAP_BOX_BACK before the player's tile.
MAP_BOX = 5
MAP_BOX_BACK = 2

# The tiles the global map has, per scale: (first column, first row, the
# column past the last, the row past the last). SSEmulator.getGMTURL names
# a tile <row * 256 + column>.jpg in globalmap/full at the full scale and
# <row * 32 + column>.jpg in globalmap/client at the small one.
#   full:  the original game's 272, columns 182..197 by rows 50..66, in
#          client/base.txt (with one stray more, 163,57, alone far to the
#          west), and the ring of 211 around them in client/files/globalmap/
#          full (0a11de7): 180..202 by 48..68, all 483 of them there.
#   small: the whole 32 x 32 grid, all 1024 in client/base.txt.
# test_widescreen.py checks both against those two lists.
MAP_TILES = {"full": (180, 48, 203, 69), "small": (0, 0, 32, 32)}
MAP_OPEN = 1 << 24      # tiles: a picture's edge farther than any frame goes


def fn_map_scroll(tiles=None, shift=True, centre=True):
    """DisplayLandscape.drawArea(x, y, centerPers) (patch 13). On each axis
    the mask still fits in five tiles keeps them; on the others the block
    of tiles the original asks for, computed as it computes it and moved
    back onto the picture where it runs off. Then the original, with x or y
    moved to ask for the moved block, and the box once more: the five
    tiles or the block, cut down to the picture, or a box that holds the
    view centred on that when it is narrower than the mask.

    tiles (MAP_TILES when None), shift and centre are there so that
    test_widescreen.py can build broken versions; the client gets the
    defaults."""
    tiles = MAP_TILES if tiles is None else tiles
    a = Asm()
    # the place, for a resize to draw again (fn_map_resize)
    a.var("this").push("__mapX").var("x").op("setmember")
    a.var("this").push("__mapY").var("y").op("setmember")
    a.push("s").var("this").member("cellSize").op("definelocal")
    a.push("ui").var("lol").member("core", "SceneShifter", "gmapScreen").op("definelocal")
    a.push("view").push(0).var("ui").push("getFrameSize").op("callmethod").op("definelocal")
    a.push("frame").var("ui").member("globalMapFrame").op("definelocal")
    # the picture at this scale, told apart as getGMTURL tells the folders
    for scale in ("small", "full"):
        if scale == "full":
            a.var("this").member("mapScaleType").push("full").op("equals2")
            a.op("not").iftrue("picked")
        for name, value in zip(("loX", "loY", "hiX", "hiY"), tiles[scale]):
            a.push(name, value).op("definelocal")
    a.label("picked")
    for axis, coord, size, mask in (("X", "x", "width", "_width"),
                                    ("Y", "y", "height", "_height")):
        c, lo, hi, m = "c" + axis, "lo" + axis, "hi" + axis, "mask" + axis
        start, span, end, back = "from" + axis, "span" + axis, "end" + axis, "back" + axis
        at, length = "at" + axis, "len" + axis
        a.push(m).var("frame").member("mask_mc", mask).op("definelocal")
        # the player's tile: Math.floor(this.mapScale * x / s)
        a.push(c).var("this").member("mapScale").var(coord).op("multiply")
        a.var("s").op("divide").push(1).var("Math").push("floor").op("callmethod")
        a.op("definelocal")
        # a player off the picture: no edges on this axis
        a.var(c).var(lo).op("less2").iftrue("open" + axis)
        a.var(c).var(hi).op("less2").iftrue("shut" + axis)
        a.label("open" + axis)
        a.push(lo, -MAP_OPEN).op("definelocal")
        a.push(hi, MAP_OPEN).op("definelocal")
        a.label("shut" + axis)
        # the original's box, in tiles
        a.push(start).var(c).push(MAP_BOX_BACK).op("subtract").op("definelocal")
        a.push(span, MAP_BOX).op("definelocal")
        a.push(back, 0).op("definelocal")
        # boundOX acts only while the mask is narrower than the box
        a.var(m).push(MAP_BOX).var("s").op("multiply").op("less2").iftrue("cut" + axis)
        # n = Math.floor(0.5 * width / s) + 1, the 0.5 written as s * 2:
        # halving is exact, so the quotient rounds the same
        a.push("n").var("view").member(size).var("s").push(2).op("multiply")
        a.op("divide").push(1).var("Math").push("floor").op("callmethod")
        a.push(1).op("add2").op("definelocal")
        a.push(start).var(c).var("n").op("subtract").op("definelocal")
        a.push(span).var("n").push(2).op("multiply").push(2).op("add2").op("definelocal")
        if shift:
            # back onto the picture, by whole tiles:
            # back = from - Math.max(Math.min(from, hi - span), lo)
            a.push(back).var(start).var(lo)
            a.var(start).var(hi).var(span).op("subtract")
            a.push(2).var("Math").push("min").op("callmethod")
            a.push(2).var("Math").push("max").op("callmethod")
            a.op("subtract").op("definelocal")
            a.push(start).var(start).var(back).op("subtract").op("definelocal")
        a.label("cut" + axis)
        # cut down to the picture: from .. end
        a.push(end).var(start).var(span).op("add2").var(hi)
        a.push(2).var("Math").push("min").op("callmethod").op("definelocal")
        a.push(start).var(start).var(lo).push(2).var("Math").push("max").op("callmethod")
        a.op("definelocal")
        a.push(at).var(start).var("s").op("multiply").op("definelocal")
        a.push(length).var(end).var(start).op("subtract").var("s").op("multiply")
        a.op("definelocal")
        if centre:
            # no wider than the mask -- boundOX acts only while mask < box,
            # so a box exactly the mask's width is centred too: from
            # Math.floor(((from + end) * s - mask) / 2) - 1, whole pixels,
            # mask + 2 long, so that left < right and the bounds still act
            a.var(m).var(length).op("less2").iftrue("fits" + axis)
            a.push(at).var(start).var(end).op("add2").var("s").op("multiply")
            a.var(m).op("subtract").push(2).op("divide")
            a.push(1).var("Math").push("floor").op("callmethod").push(1).op("subtract")
            a.op("definelocal")
            a.push(length).var(m).push(2).op("add2").op("definelocal")
            a.label("fits" + axis)
    # the original, x and y moved by the tiles the block was moved by;
    # subtract turns a string coordinate into a number (add2 would join)
    a.var("centerPers")
    for coord, back in (("y", "backY"), ("x", "backX")):
        a.var(coord).var(back).var("s").op("multiply").var("this").member("mapScale")
        a.op("divide").op("subtract")
    a.push(3).var("this").push("__mapScrollOrig").op("callmethod").op("pop")
    # frame.setScrollArea(atX, atY, lenX, lenY)
    for name in ("lenY", "lenX", "atY", "atX"):
        a.var(name)
    call_method(a, "frame", "setScrollArea", 4)
    return a


def fn_map_resize():
    """GlobalMapInterface.resizeStage(obj) (patch 13): the original, which
    sizes the frame, then drawArea once more for the place it last drew,
    so that the tiles and the box follow the new frame, and the bounds,
    which pull the view into the new box. Nothing before the first
    drawArea, which the scale sets up, or once the map is gone."""
    a = Asm()
    a.var("obj").push(1).var("this").push("__mapResizeOrig").op("callmethod").op("pop")
    a.push("land").var("this").member("displayMap", "landscape").op("definelocal")
    a.var("land").member("__mapX").push(UNDEF).op("equals2").iftrue("out")
    a.var("land").member("__mapY").var("land").member("__mapX")
    call_method(a, "land", "drawArea", 2)
    a.push("frame").var("this").member("globalMapFrame").op("definelocal")
    call_method(a, "frame", "boundOX", 0)
    call_method(a, "frame", "boundOY", 0)
    a.label("out")
    return a


def fn_source_library():
    """The hidden source clips remain usable by BitmapData.draw/loadBitmap."""
    a = Asm()
    call_method(a, "this", "__wideCreateOrig", 0)
    a.var("this").member("_lib").push("_visible", False).op("setmember")
    return a


def fn_location_scene():
    """SceneShifter.locationScene(): the original, then the mask again."""
    tick = Asm()
    tick.push("f").var("this").member("_parent", "locationFrame").op("definelocal")
    tick.var("f").member("mask_mc").push(1).var("f").member("cont_mc")
    tick.push("setMask").op("callmethod").op("pop")
    tick.var("this").push("left").var("this").member("left").push(1)
    tick.op("subtract").op("setmember")
    tick.push(0).var("this").member("left").op("less2").iftrue("out")
    call_method(tick, "this", "removeMovieClip", 0)
    tick.label("out")
    a = Asm()
    call_method(a, "this", "__wideSceneOrig", 0)
    a.push("ui").var("this").member("locationScreen").op("definelocal")
    a.var("ui").push(UNDEF).op("equals2").iftrue("out")
    a.push("mc", 0).var("ui").push("getNextHighestDepth").op("callmethod")
    a.push("__wideRemask", 2).var("ui").push("createEmptyMovieClip").op("callmethod")
    a.op("definelocal")
    a.var("mc").push("left", 2).op("setmember")
    a.var("mc").push("onEnterFrame").function((), tick).op("setmember")
    a.label("out")
    return a


def fn_wrapper(call):
    """resizeStage(obj): the original first, then the fill."""
    a = Asm()
    a.var("obj").push(1).var("this").push("__wideOrig").op("callmethod").op("pop")
    a.var("obj").push(UNDEF).op("equals2").iftrue("out")
    if call == MARK:
        a.var("obj").member("h").var("obj").member("w").var("this")
        a.push(3, MARK).op("callfunc").op("pop")
    else:
        a.var("obj").member("w").var("this")
        a.push(2, call).op("callfunc").op("pop")
    a.label("out")
    return a


def fn_messages():
    """SpecSkillMessages.init(): the original, unless this service is an
    orphan -- not the one master.gamer holds, because the Gamer it was made
    with is dead and deleted it (Gamer.as:361-368). Written as
    `if (Master.getInstance().gamer.ssMessages == this) this.__wideOrig()`."""
    a = Asm()
    a.var("this")
    a.push(0).var("lol").member("core", "Master").push("getInstance").op("callmethod")
    a.member("gamer", "ssMessages")
    a.op("equals2").op("not").iftrue("out")
    a.push(0).var("this").push("__wideOrig").op("callmethod").op("pop")
    a.label("out")
    return a


def fn_progress_snapshot():
    """Load the initial rp_info silently before enabling progress events.

    SpecObject starts value_bonus at zero, so a saved level of one emits
    INCREASE_SPEC_LEVEL even on the first snapshot. The five-second delay
    in SpecSkillMessages.init is not a loading barrier.
    """
    a = Asm()
    a.var("obj").push(1).var("this").push("__progressInfoOrig").op("callmethod").op("pop")
    a.var("this").push("__progressLoaded", True).op("setmember")
    return a


def refresh_weight_panels(a):
    """One deferred recount for a burst of item packets; never per-frame polling."""
    a.push(0).var('_global').push('__igScheduleWeight').op('callmethod').op('pop')


def fn_weight_item_info(dynamic=False):
    """Size/static weight arrive after addItem; no new requests or listeners."""
    a = Asm()
    if dynamic:
        a.var("obj").push(1).var("this").push("__weightDynamicOrig").op("callmethod").op("pop")
        a.var('obj').member('param', 'size').push(UNDEF).op('equals2').op('not').iftrue('weight_changed')
        a.var('obj').member('param', 'use_count').push(UNDEF).op('equals2').iftrue('out')
        a.label('weight_changed')
    else:
        a.var("rootID").var("obj").push(2).var("this").push("__weightStaticOrig").op("callmethod").op("pop")
        a.var("obj").member("param", "weight").push(UNDEF).op("equals2").iftrue("out")
    refresh_weight_panels(a)
    a.label("out")
    return a


def fn_walk_refused():
    """Native refusal consumes its callback once; release the old destination."""
    a = Asm()
    a.var("obj").push(1).var("this").push("__walkRefuseOrig").op("callmethod").op("pop")
    a.push("walker").var("obj").member("param", "id").push(1).var("this").push("getWalker").op("callmethod").op("definelocal")
    a.var("walker").op("not").iftrue("out")
    a.var("walker").push("finishPos").var("walker").member("numPos").op("setmember")
    a.label("out")
    return a


def fn_walk_request():
    """Reject the already requested destination before native pathfinding.

    movePlayer already has this guard, but only after findPath. Keep its
    original finishPos semantics and bypass both the search and the send.
    A server stop clears finishPos separately, so retries after actions work.
    """
    a = Asm()
    a.var("cell").op("not").iftrue("original")
    a.var("cell").member("num").var("this").member("gamer", "walker", "finishPos").op("equals2").op("not").iftrue("original")
    a.push(UNDEF).op("return")
    a.label("original")
    a.var("spliceNum").var("cell").push(2).var("this").push("__walkRequestOrig").op("callmethod").op("return")
    return a


def fn_walk_path():
    """Plan a click from the current edge's end, without another path search."""
    a = Asm()
    a.push("walker").var("this").member("gamer", "walker").op("definelocal")
    a.var("walker").member("__walkActive").op("not").iftrue("original")
    a.var("walker").member("path").op("not").iftrue("original")
    a.var("walker").member("path", "length").push(1).op("less2").iftrue("original")
    a.var("cell0").member("num").var("walker").member("numPos").op("equals2").op("not").iftrue("original")
    a.push("anchor").var("walker").member("path", 0).op("definelocal")
    a.var("anchor").member("num").var("cell1").member("num").op("equals2").op("not").iftrue("search")
    a.var("anchor").push(1).op("initarray").op("return")
    a.label("search")
    a.push("tail").var("cell1").var("anchor").push(2).var("this").push("__walkPathOrig").op("callmethod").op("definelocal")
    a.var("tail").op("not").iftrue("failed")
    a.var("anchor").push(1).var("tail").push("unshift").op("callmethod").op("pop")
    a.label("failed")
    a.var("tail").op("return")
    a.label("original")
    a.var("cell1").var("cell0").push(2).var("this").push("__walkPathOrig").op("callmethod").op("return")
    return a


def fn_walk_frame():
    """Apply one authoritative route to the owner or an observing player."""
    a = Asm()
    a.push("p").var("obj").member("param").op("definelocal")
    a.push("walker").var("p").member("id").push(1).var("this").push("getWalker").op("callmethod").op("definelocal")
    a.var("walker").op("not").iftrue("original")
    a.var("walker").push("__walkElapsed").var("p").member("step_ms").op("setmember")
    a.var("p").member("step_ms").push(UNDEF).op("equals2").iftrue("original")
    a.var("walker").member("numPos").var("p").member("path", 0).op("equals2").iftrue("original")
    # A delayed observer may still be on an older edge. Move its collision
    # marker as well as its picture before starting the accepted route.
    a.var("p").member("path", 0).push(1).var("walker").push("breakMove").op("callmethod").op("pop")
    a.label("original")
    a.var("obj").push(1).var("this").push("__walkFrameOrig").op("callmethod").op("pop")
    a.var("p").member("id").iftrue("out")
    a.var("p").member("ap").push(UNDEF).op("equals2").iftrue("out")
    a.var("this").member("master", "gamer", "apManager").push("ap").var("p").member("ap").op("setmember")
    a.label("out")
    return a


def fn_walk_create():
    """Splice an unchanged edge in place, preserving its coordinates and timer."""
    a = Asm()
    a.push("phase").var("this").member("__walkElapsed").op("definelocal")
    a.var("this").push("__walkElapsed", UNDEF).op("setmember")
    a.var("this").push("__walkNextAt", UNDEF).op("setmember")
    a.var("this").member("__walkActive").op("not").iftrue("create")
    a.var("this").member("path").op("not").iftrue("create")
    a.var("this").member("path", "length").push(1).op("less2").iftrue("create")
    a.var("_path").member("length").push(2).op("less2").iftrue("create")
    a.var("_path").member(0, "num").var("this").member("numPos").op("equals2").op("not").iftrue("create")
    a.var("_path").member(1, "num").var("this").member("path", 0, "num").op("equals2").op("not").iftrue("create")
    a.push("first").push(0).var("_path").push("shift").op("callmethod").op("definelocal")
    a.var("this").push("path").var("_path").op("setmember")
    a.var("this").push("completedPath").var("first").push(1).op("initarray").op("setmember")
    a.var("this").push("__walkNextAt").var("this").member("startTime").push(200).op("add2").op("setmember")
    a.push(UNDEF).op("return")
    a.label("create")
    a.var("phase").push(UNDEF).op("equals2").iftrue("start")
    a.var("phase").push(0).op("less2").iftrue("start")
    a.var("phase").push(200).op("less2").op("not").iftrue("start")
    a.var("this").push("__walkNextAt").op("gettime").var("phase").op("subtract").op("setmember")
    a.label("start")
    a.var("_path").push(1).var("this").push("__walkCreateOrig").op("callmethod").op("pop")
    return a


def fn_walk_start():
    """Anchor steps to one route clock; interval overshoot must not accumulate."""
    a = Asm()
    a.push("began").var("this").member("__walkNextAt").op("definelocal")
    a.var("this").push("__walkActive", True).op("setmember")
    a.push(0).var("this").push("__walkStartOrig").op("callmethod").op("pop")
    a.var("began").push(UNDEF).op("equals2").iftrue("first")
    a.var("this").push("startTime").var("began").op("setmember")
    a.label("first")
    a.var("this").push("finishTime", 200).op("setmember")
    a.var("this").push("__walkNextAt").var("this").member("startTime").push(200).op("add2").op("setmember")
    a.var("began").push(UNDEF).op("equals2").iftrue("out")
    a.push(0).var("this").push("moveDirectionInc").op("callmethod").op("pop")
    a.label("out")
    return a


def fn_run_position():
    """Running faces the actual edge; aiming retains its original rotation."""
    a = Asm()
    a.push("walker").var("obj").member("walker").op("definelocal")
    a.push("figure").var("walker").member("id").push(1).var("this").push("getWalker").op("callmethod").op("definelocal")
    a.var("figure").op("not").iftrue("original")
    a.var("figure").member("behavior").push("run").op("equals2").op("not").iftrue("face")
    a.var("figure").member("__direction").var("walker").member("direction").op("equals2").iftrue("original")
    a.label("face")
    a.var("figure").member("rotate").push(1).var("figure").push("deleteEnterFrame").op("callmethod").op("pop")
    a.var("figure").push("__direction").var("walker").member("direction").op("setmember")
    a.label("original")
    a.var("obj").push(1).var("this").push("__runPositionOrig").op("callmethod").op("pop")
    return a


def fn_walk_increment():
    """A late frame may reach an edge's end, but never overshoot its cell."""
    a = Asm()
    a.push("elapsed").op("gettime").var("this").member("startTime").op("subtract").op("definelocal")
    a.var("elapsed").push(0).op("less2").op("not").iftrue("ceiling")
    a.push("elapsed", 0).op("definelocal")
    a.label("ceiling")
    a.var("this").member("finishTime").var("elapsed").op("less2").op("not").iftrue("move")
    a.push("elapsed").var("this").member("finishTime").op("definelocal")
    a.label("move")
    a.push("delta").var("elapsed").var("this").member("moveTime").op("subtract").op("definelocal")
    a.var("this").push("moveTime").var("elapsed").op("setmember")
    a.var("this").member("y").var("this").member("vy").var("delta").op("multiply").op("add2")
    a.var("this").member("x").var("this").member("vx").var("delta").op("multiply").op("add2")
    a.push(2).var("this").push("setPosition").op("callmethod").op("pop")
    return a


def fn_walk_finish():
    """A stopped route must not donate its stale clock to a later walk."""
    a = Asm()
    a.var("this").push("__walkActive", False).op("setmember")
    a.var("this").push("__walkNextAt", UNDEF).op("setmember")
    a.push(0).var("this").push("__walkFinishOrig").op("callmethod").op("pop")
    return a


def fn_aim_position():
    """Stop animation before faAim dispatches the pose and WeaponPan's bar."""
    a = Asm()
    a.var("obj").member("param", "pos").push(UNDEF).op("equals2").iftrue("aim")
    a.push("walker").var("obj").member("param", "id").push(1).var("this").push("getWalker").op("callmethod").op("definelocal")
    a.var("walker").op("not").iftrue("aim")
    a.var("walker").member("numPos").var("obj").member("param", "pos").op("equals2").op("not").iftrue("stop")
    a.var("walker").member("path").op("not").iftrue("aim")
    a.push(1).var("walker").member("path", "length").op("less2").op("not").iftrue("aim")
    a.label("stop")
    a.var("obj").member("param", "pos").push(1).var("walker").push("breakMove").op("callmethod").op("pop")
    a.var("walker").push("finishPos").var("walker").member("numPos").op("setmember")
    for field, busy in (("prevNumPos", False), ("numPos", True)):
        a.var("walker").member(field).push(1).var("this").push("getCellFromNumber").op("callmethod")
        a.push("busy", busy).op("setmember")
    # breakMove emits finishPart and adjusts predicted AP. Restore the
    # accepted server value before the aim bar; observers keep their own AP.
    a.var("obj").member("param", "id").iftrue("aim")
    a.var("obj").member("param", "ap").push(UNDEF).op("equals2").iftrue("aim")
    a.var("this").member("master", "gamer", "apManager").push("ap").var("obj").member("param", "ap").op("setmember")
    a.label("aim")
    a.var("obj").push(1).var("this").push("__aimPositionOrig").op("callmethod").op("pop")
    return a


def fn_weight_snapshot():
    """Refresh existing weight displays after authoritative rp_info, no polling/listeners."""
    a = Asm()
    a.var("obj").push(1).var("this").push("__weightInfoOrig").op("callmethod").op("pop")
    for panel in ("equip", "trade", "bank", "barter", "mail"):
        a.push("pan").var("lol").member("core", "SceneShifter", "_ref", "UIPanels",
                                      panel, "instance", "content", "weightPan").op("definelocal")
        a.var("pan").op("not").iftrue("skip_" + panel)
        a.push(0).var("pan").push("calcMaxWeight").op("callmethod").op("pop")
        a.label("skip_" + panel)
    return a


def fn_weight_limit():
    """The server supplies the total and fixed residence weight in grams."""
    a = Asm()
    a.push(0).var("this").push("__weightLimitOrig").op("callmethod").op("pop")
    a.push("attrs").push(0).var("lol").member("core", "Master")
    a.push("getInstance").op("callmethod").member("gamer", "attributes").op("definelocal")
    a.var("this").push("maxWeight").var("attrs").member("max_weight").op("setmember")
    a.var("attrs").member("__residenceBonus").push(UNDEF).op("equals2").iftrue("legacy")
    a.var("this").member("maxWeight_txt").push("text")
    a.var("attrs").member("max_weight").var("attrs").member("__residenceBonus").op("subtract")
    a.push(1000).op("divide").push(" кг").op("add2").op("setmember")
    a.var("attrs").member("__residenceStatus").iftrue("active")
    a.var("this").member("bonusWeight_txt").push("text", "").op("setmember")
    a.push(1, 1).var("this").member("premium_mc").push("gotoAndStop").op("callmethod").op("pop")
    a.push(True).iftrue("hint")
    a.label("active")
    a.var("this").member("bonusWeight_txt").push("text", "+")
    a.var("attrs").member("__residenceBonus").push(1000).op("divide").op("add2").push(" кг").op("add2").op("setmember")
    a.var("attrs").member("__residenceStatus").push(1).op("add2").push(1)
    a.var("this").member("premium_mc").push("gotoAndStop").op("callmethod").op("pop")
    a.label("hint")
    a.var("this").member("premium_mc").push("__residenceHint").var("attrs").member("__residenceText").op("setmember")
    over = Asm()
    over.var("this").member("__residenceHint").push(1).var("lol").member("gpui","HintManager")
    over.push("showHint").op("callmethod").op("pop")
    a.var("this").member("premium_mc").push("onRollOver").function((),over).op("setmember")
    a.push(True).iftrue("done")
    a.label("legacy")  # unpatched servers still expose their original labels
    a.push(0).var("lol").member("core","Master").push("getInstance").op("callmethod").member("gamer","premium").iftrue("done")
    a.var("this").member("bonusWeight_txt").push("text", "").op("setmember")
    a.push(1,1).var("this").member("premium_mc").push("gotoAndStop").op("callmethod").op("pop")
    a.label("done")
    return a


def fn_residence_snapshot():
    a = Asm()
    a.push("old").var("this").member("__residenceStatus").op("definelocal")
    a.var("obj").member("param","residence_level").push(UNDEF).op("equals2").iftrue("original")
    for field,source in (("Status","level"),("Until","until"),("Bonus","bonus"),("Text","text"),("Days","days"),("Now","now")):
        a.var("this").push("__residence"+field).var("obj").member("param","residence_"+source).op("setmember")
    a.var("this").push("__residenceAt").op("gettime").op("setmember")
    a.push(0).var("lol").member("core","Master").push("getInstance").op("callmethod").member("gamer")
    a.push("premium").var("this").member("__residenceStatus").op("setmember")
    a.label("original")
    a.var("obj").push(1).var("this").push("__residenceInfoOrig").op("callmethod").op("pop")
    a.var("old").push(UNDEF).op("equals2").iftrue("done")
    a.var("old").var("this").member("__residenceStatus").op("equals2").iftrue("done")
    a.push(0).push(0).var("lol").member("core","quests","QuestInspector")
    a.push("getInstance").op("callmethod").push("requestAllNPC").op("callmethod").op("pop")
    a.label("done")
    return a


def fn_residence_take():
    """One modal for a destructive P -> VNJ upgrade; cancellation sends nothing."""
    a = Asm()
    a.var("questTask").member("typeID").push(2130).op("equals2").op("not").iftrue("send")
    a.push("attrs").push(0).var("lol").member("core","Master").push("getInstance").op("callmethod").member("gamer","attributes").op("definelocal")
    a.var("attrs").member("__residenceStatus").push(1).op("equals2").op("not").iftrue("send")
    a.var("this").member("__residencePending").op("not").iftrue("ask")
    a.var("lol").member("core","SceneShifter","_ref","UIPanels","query","instance").iftrue("done")
    a.label("ask")
    for field,var in (("__residencePending","questTask"),("__residenceIndex","objIdx")):
        a.var("this").push(field).var(var).op("setmember")
    a.var("this").push("__residenceNPC").var("this").member("quester","id").op("setmember")
    a.var("this").push("__residenceFrom").var("attrs").member("__residenceUntil").op("setmember")
    a.push("dialog").push("query",1).var("lol").member("core","SceneShifter").push("openNewWindow").op("callmethod").member("content").op("definelocal")
    a.var("dialog").push("label","Заменить прописку на ВНЖ? Оставшиеся дни прописки сгорят. Будет списано 30 G, новый срок — 30 дней. ")
    a.var("attrs").member("__residenceText").op("add2").op("setmember")
    a.var("this").push("__residenceAnswer").function(("event",),fn_residence_answer()).op("setmember")
    a.var("this").member("__residenceAnswer").var("this").push("click",3).var("dialog").push("addEventListener").op("callmethod").op("pop")
    a.push(True).iftrue("done")
    a.label("send")
    a.var("objIdx").var("questTask").push(2).var("this").push("__residenceTakeOrig").op("callmethod").op("pop")
    a.label("done")
    return a


def fn_residence_answer():
    a = Asm()
    a.var("this").member("__residenceAnswer").var("this").push("click",3).var("event").member("target").push("removeEventListener").op("callmethod").op("pop")
    a.push("query",1).var("lol").member("core","SceneShifter").push("closeWindow").op("callmethod").op("pop")
    a.push("task").var("this").member("__residencePending").op("definelocal")
    a.var("this").push("__residencePending",UNDEF).op("setmember")
    a.var("event").member("success").op("not").iftrue("done")
    a.var("task").op("not").iftrue("done")
    a.var("this").member("quester","id").var("this").member("__residenceNPC").op("equals2").op("not").iftrue("done")
    a.var("this").member("currentQuests").var("task").member("qID").op("getmember").var("task").op("equals2").op("not").iftrue("done")
    a.var("this").push("__residenceConfirmedQ").var("task").member("qID").op("setmember")
    a.var("this").member("__residenceIndex").var("task").push(2).var("this").push("__residenceTakeOrig").op("callmethod").op("pop")
    a.var("this").push("__residenceConfirmedQ",UNDEF).op("setmember")
    a.label("done")
    return a


def fn_residence_send():
    a = Asm()
    a.var("mess").member("name").push("q_co").op("equals2").op("not").iftrue("send")
    a.push("inspector").var("lol").member("core","quests","QuestInspector","sInstance").op("definelocal")
    a.var("inspector").op("not").iftrue("send")
    a.var("inspector").member("__residenceConfirmedQ").push(UNDEF).op("equals2").iftrue("send")
    a.var("inspector").member("__residenceConfirmedQ").var("mess").member("propList","q_id").op("equals2").op("not").iftrue("send")
    a.var("inspector").member("__residenceNPC").var("mess").member("propList","mob").op("equals2").op("not").iftrue("send")
    a.var("inspector").member("__residenceFrom").push("residence_from",2).var("mess").push("addProp").op("callmethod").op("pop")
    a.var("inspector").push("__residenceConfirmedQ",UNDEF).op("setmember")
    a.label("send")
    a.var("mess").push(1).var("this").push("__residenceSendOrig").op("callmethod").op("return")
    return a


def fn_residence_home_label():
    a = Asm()
    a.var("id").push(1).var("this").push("__residenceHomeOrig").op("callmethod").op("pop")
    a.var("id").push(0).op("equals2").op("not").iftrue("done")
    a.var("this").push("_name","Место возрождения").op("setmember")
    a.var("this").push("_desc","Выбор места возрождения после смерти. Платная прописка и ВНЖ оформляются отдельными квестами у Саида.").op("setmember")
    a.label("done")
    return a


def fn_residence_rent_request():
    """One in-flight rental per client; rejected scene filters do not lock it."""
    a = Asm()
    a.var("this").member("__rentalPending").iftrue("done")
    a.var("this").push("__rentalPending",True).op("setmember")
    a.push("mess").var("day").var("typeID").var("this").member("lessorID")
    new(a,("lol","server","mess"),"CSM_TS_on_conv",3).op("definelocal")
    a.var("mess").push(1).var("this").member("XMC").push("Send").op("callmethod").iftrue("sent")
    a.var("this").push("__rentalPending",False).op("setmember")
    a.push(True).iftrue("done")
    a.label("sent")
    a.var("this").member("getTransportAck").var("this").push("cmdAck",3)
    a.var("lol").member("server","XMLCCallStack").push("addCall").op("callmethod").op("pop")
    a.label("done")
    return a


def fn_residence_rent_ack():
    a = Asm()
    a.var("this").push("__rentalPending",False).op("setmember")
    a.var("obj").push(1).var("this").push("__residenceRentAckOrig").op("callmethod").op("pop")
    return a


def fn_residence_player_info():
    a = Asm()
    a.var("this").member("attributes").push("__rentalType").var("obj").member("param","rental_type").op("setmember")
    a.var("this").member("attributes").push("__rentalUntil").var("obj").member("param","rental_until").op("setmember")
    a.var("obj").push(1).var("this").push("__residencePlayerOrig").op("callmethod").op("pop")
    return a


def rental_vehicle_base(a, name):
    """Push the physical vehicle ID for the two status-only rental offers."""
    a.var(name).push(17).op("equals2").iftrue(name + "_base")
    a.var(name).push(18).op("equals2").iftrue(name + "_base")
    a.var(name).push(True).iftrue(name + "_ready")
    a.label(name + "_base").var(name).push(13).op("subtract")
    a.label(name + "_ready")


def fn_residence_rent_print():
    a = Asm()
    a.var("this").push("maxValue",365).op("setmember")
    # Switching away from an exhausted status quota must restore a valid day.
    # A limited offer with no remaining quota will clamp it back to zero below.
    a.var("this").member("rightNum").push(1).op("less2").op("not").iftrue("minimum_ready")
    a.var("this").push("rightNum",1).op("setmember")
    a.label("minimum_ready")
    a.push("type").var("this").member("newSlot","item_mc","item","typeID").op("definelocal")
    a.var("type").push(17).op("equals2").iftrue("limited")
    a.var("type").push(18).op("equals2").op("not").iftrue("print")
    a.label("limited")
    a.push("attrs").push(0).var("lol").member("core","Master").push("getInstance").op("callmethod").member("gamer","attributes").op("definelocal")
    a.var("attrs").member("__residenceUntil").op("not").iftrue("print")
    a.push("base").var("attrs").member("__residenceNow")
    a.op("gettime").var("attrs").member("__residenceAt").op("subtract").push(1000).op("divide").op("add2").op("definelocal")
    a.push("rentedType").var("attrs").member("__rentalType").op("definelocal")
    rental_vehicle_base(a, "type")
    rental_vehicle_base(a, "rentedType")
    a.op("equals2").op("not").iftrue("count")
    a.var("base").var("attrs").member("__rentalUntil").op("less2").op("not").iftrue("count")
    a.push("base").var("attrs").member("__rentalUntil").op("definelocal")
    a.label("count")
    a.push("days").var("attrs").member("__residenceUntil").var("base").op("subtract").push(86400).op("divide")
    a.push(1).var("Math").push("ceil").op("callmethod").op("definelocal")
    a.var("days").push(0).op("less2").op("not").iftrue("assign")
    a.push("days",0).op("definelocal")
    a.label("assign").var("this").push("maxValue").var("days").op("setmember")
    # The old slider divides by maxValue. A zero quota uses rightNum=0,
    # but keeps a nonzero slider range so clicking arrows cannot make NaN.
    a.var("days").iftrue("range_ready")
    a.var("this").push("maxValue",1).op("setmember")
    a.label("range_ready")
    a.var("days").var("this").member("rightNum").op("less2").op("not").iftrue("print")
    a.var("this").push("rightNum").var("days").op("setmember")
    a.label("print")
    a.var("this").push("leftNum").var("this").member("maxValue").var("this").member("rightNum").op("subtract").op("setmember")
    a.push(0).var("this").push("__residencePrintOrig").op("callmethod").op("pop")
    return a


def fn_residence_rent_get():
    a = Asm()
    a.push("item").var("this").member("newSlot","item_mc","item").op("definelocal")
    a.var("item").op("not").iftrue("original")
    a.push("need","premium").push(1).var("item").push("getProp").op("callmethod").op("definelocal")
    a.push(0).var("lol").member("core","Master").push("getInstance").op("callmethod").member("gamer","premium")
    a.var("need").op("less2").op("not").iftrue("original")
    a.var("need").push(1).op("equals2").iftrue("registration")
    a.push("Для аренды Хаммера требуется действующий ВНЖ.").push(True).iftrue("alert")
    a.label("registration").push("Для аренды УАЗа требуется действующая прописка или ВНЖ.")
    a.label("alert").push(1).var("this").push("newAlert").op("callmethod").op("pop")
    a.push(True).iftrue("done")
    a.label("original")
    a.push(0).var("this").push("printTxt").op("callmethod").op("pop")
    a.var("item").op("not").iftrue("replace")
    a.var("this").member("rightNum").push(1).op("less2").op("not").iftrue("has_days")
    a.push("Продление превысит срок статуса. Дождитесь окончания аренды или оформите новый статус после истечения текущего.",1).var("this").push("newAlert").op("callmethod").op("pop")
    a.push(True).iftrue("done")
    a.label("has_days")
    a.push("rentedType").var("this").member("gamer","playerInfo","transport","typeID").op("definelocal")
    a.push("selectedType").var("item").member("typeID").op("definelocal")
    rental_vehicle_base(a, "rentedType")
    rental_vehicle_base(a, "selectedType")
    a.op("equals2").op("not").iftrue("replace")
    a.var("this").member("rightNum").push(0).op("equals2").iftrue("done")
    a.var("item").push(1).var("this").push("_getTransport").op("callmethod").op("pop")
    a.push(True).iftrue("done")
    a.label("replace")
    a.push(0).var("this").push("__residenceRentOrig").op("callmethod").op("pop")
    a.label("done")
    return a


def fn_weight_get():
    """A transfer always reads the latest limit even before a UI redraw."""
    a = Asm()
    a.push(0).var("this").push("calcMaxWeight").op("callmethod").op("pop")
    a.var("this").member("maxWeight").op("return")
    return a


def fn_progress_event(original):
    """Forward progress only after this PersAttributes has a baseline.

    Keep rp_info's assignments and UPDATE_PARAMS intact. Filtering at
    showMessage would leave false login events in the combat queues.
    """
    a = Asm()
    a.var("this").member("__progressLoaded").op("not").iftrue("out")
    a.var("obj").push(1).var("this").push(original).op("callmethod").op("pop")
    a.label("out")
    return a


def fn_services():
    """NPC.userInfo(obj): `this.supportList = []; this.__wideOrig(obj)`,
    so a repeated userInfo rebuilds the services instead of adding to them."""
    a = Asm()
    a.var("this").push("supportList").push(0).op("initarray").op("setmember")
    a.var("obj").push(1).var("this").push("__wideOrig").op("callmethod").op("pop")
    return a


def fn_repair_initialize():
    """Retain the repair-only valuation from the static item frame."""
    a = Asm()
    a.var("obj").push(1).var("this").push("__repairInitializeOrig")
    a.op("callmethod").op("pop")
    a.var("this").push("repair_cost").var("obj").member("repair_cost").op("setmember")
    return a


def fn_armor_skills():
    """No armour-level warning; weapon skill warnings include temporary bonuses.

    Specialisation/attribute checks stay in their original methods. Other
    skill warnings retain effective levels; item static data is not changed.
    """
    a = Asm()
    a.var("this").member("currDDOperation", "fromItem", "rootID")
    a.push(1).op("equals2").iftrue("armour")
    a.var("this").member("currDDOperation", "fromItem", "rootID")
    a.push(0).op("equals2").iftrue("weapon")
    a.var("this").member("currDDOperation", "fromItem", "rootID")
    a.push(5).op("equals2").iftrue("weapon")
    a.var("titleArr").var("arr").push(2).var("this")
    a.push("__armorSkillsOrig").op("callmethod").op("return")
    a.label("armour").push("").op("return")
    a.label("weapon").push("attributes").push(0).var("lol").member("core", "Master")
    a.push("getInstance").op("callmethod").member("gamer", "attributes").op("definelocal")
    a.push("result", "").op("definelocal")
    a.push("i", 0).op("definelocal")
    a.label("loop")
    a.var("i").var("arr").member("length").op("less2").op("not").iftrue("done")
    a.push("needed").var("arr").var("i").op("getmember").op("definelocal")
    a.var("needed").op("not").iftrue("next")
    a.push("skill").var("attributes").member("skillArray").var("i").op("getmember").op("definelocal")
    a.push("level").var("skill").member("level").op("definelocal")
    a.label("compare").var("level").var("needed").op("less2").op("not").iftrue("next")
    a.push("result").var("result").push("<b>").op("add2")
    a.var("titleArr").var("i").op("getmember").op("add2")
    a.push(" не ниже ").op("add2").var("needed").op("add2")
    a.push("</b>\r").op("add2").op("definelocal")
    a.label("next").push("i").var("i").push(1).op("add2").op("definelocal")
    a.push(True).iftrue("loop")
    a.label("done").var("result").op("return")
    return a


def fn_repair_cost():
    """Item.getProp: value gold-only items in afro in SS_REPAIR only.

    All RepairInterface slot, drag, double-click and bulk calculations,
    plus ItemContainer's bag prices, read cost through this method.
    StaffInterface.kill clears ssType; shops keep the original purchase
    prices. Confirmed G sales use gold_commerce_client's separate payout.
    """
    a = Asm()
    a.push("value").var("prop").push(1).var("this")
    a.push("__repairGetPropOrig").op("callmethod").op("definelocal")
    a.var("prop").push("cost").op("equals2").op("not").iftrue("original")
    a.var("lol").member("gpui", "StaffInterface", "ssType")
    a.push("repair").op("equals2").op("not").iftrue("original")
    a.push("matched").push("repair_cost", 1).var("this")
    a.push("__repairGetPropOrig").op("callmethod").op("definelocal")
    a.var("matched").op("not").iftrue("fallback")
    a.var("matched").op("return")
    a.label("fallback").var("value").iftrue("original")
    a.push("gold").push("g_cost", 1).var("this")
    a.push("__repairGetPropOrig").op("callmethod").op("definelocal")
    a.var("gold").op("not").iftrue("original")
    a.var("gold").var("lol").member("core", "GConstatns", "gold_repair_mod")
    a.op("multiply").push(100).op("divide").op("return")
    a.label("original").var("value").op("return")
    return a


def fn_repair_gold():
    """RepairInterface.calcGoldCostFromAfroCost: nearest cent, at least one."""
    a = Asm()
    a.push("gold").var("afro_cost")
    a.var("lol").member("core", "GConstatns", "gold_repair_mod")
    a.op("divide").push(100).op("multiply")
    a.push(1).var("Math").push("round").op("callmethod").op("definelocal")
    a.var("gold").push(1).op("less2").op("not").iftrue("out")
    a.push("gold", 1).op("definelocal")
    a.label("out").var("gold").push(100).op("divide").op("return")
    return a


HOME_SET = "Теперь вы будете возрождаться в этой локации"

ONLINE_WIDTH = 76
ONLINE_BITMAP = "__lavaOnlineIcon"
ONLINE_OLD_BITMAPS = ("__lavaOnlinePlate",)    # what earlier patches exported
ONLINE_ASSET = Path(__file__).resolve().parent.parent / "data/client/online-panel.png"
ONLINE_ICON = (12, 5, 18, 18)   # the people icon inside the plate: x, y, w, h
ONLINE_RIGHT = 300             # Leave room for ReFlash and Exit.
ONLINE_INLINE_MIN = 1440        # Keep the inline plate clear of gold controls
                                # and the ReFlash / Exit pair.
ONLINE_TEXT_RGB = 0xCFC6AE      # muted beige, the icon's own tone
# The plate is the popup's frame cut inside its shadow (the plate runs
# x 8..488, y 5..462 of the art), in five rows: the top edge, some plain
# plate, the band with the corner rivets, plain plate again, the bottom
# edge, so each rivet sits halfway up its end. (key suffix, art y, height):
ONLINE_ROWS = (("t", 5, 4), ("f", 400, 3), ("r", 9, 8), ("f", 400, 3), ("b", 458, 4))
ONLINE_H = sum(h for _, _, h in ONLINE_ROWS)      # 22, the narrow bar's lip
ONLINE_LABEL_X, ONLINE_ARROW_W, ONLINE_CAP = 33, 10, 22
ONLINE_COLUMNS = (("l", 8), ("m", 40), ("r", 466))    # (suffix, art x)


def fn_online_art():
    """_global.__onlineArt(host): the settings window's frame and texture as
    BitmapData slices, made once a session from art attached for a moment."""
    a = Asm()
    a.var("_global").member("__onlineSlices").push(UNDEF).op("equals2").op("not").iftrue("done")
    a.push("S")
    new(a, ("_global",), "Object", 0).op("definelocal")
    for name, _ in LIST_ART:
        a.push(0).var("host").push("getNextHighestDepth").op("callmethod")
        a.push(name, name, 3).var("host").push("attachMovie").op("callmethod").op("pop")
    for key, art, x, y, w, h in LIST_SLICES:
        a.push("bd", 0, True, h, w)
        new(a, ("flash", "display"), "BitmapData", 4).op("definelocal")
        a.push(h, w, 0, 0, -y, -x, 1, 1).var("host").member(art).var("bd")
        a.push(10, "__wideDraw").op("callfunc").op("pop")
        a.var("S").push(key).var("bd").op("setmember")
    for name, _ in LIST_ART:
        a.push(0).var("host").member(name).push("removeMovieClip").op("callmethod").op("pop")
    a.var("_global").push("__onlineSlices").var("S").op("setmember")
    a.label("done")
    a.var("_global").member("__onlineSlices").op("return")
    return a


def fn_online_refresh():
    """The count, the arrow and a plate as wide as they need, right-anchored."""
    E, R = ONLINE_CAP, expr("W", "-", ONLINE_CAP)
    a = Asm()
    a.push("panel").var("ui").member("__onlinePanel").op("definelocal")
    a.var("panel").push(UNDEF).op("equals2").iftrue("out")
    a.push("value", "...").op("definelocal")
    a.var("_global").member("__onlineCount").push(UNDEF).op("equals2").iftrue("draw")
    a.push("value").var("_global").member("__onlineCount").op("definelocal")
    a.label("draw")
    a.var("panel").push("hintTitle_str", "Игроков в сети: ").var("value").op("add2").op("setmember")
    a.push("label").var("panel").member("label").op("definelocal")
    a.var("label").push("text").var("value").op("setmember")
    # AutoSize geometry is delayed by a frame in AVM1: size by digit count.
    a.push("lw").var("value").push(1, "String").op("callfunc").member("length")
    a.push(8).op("multiply").push(4).op("add2").op("definelocal")
    a.var("label").push("_width").var("lw").op("setmember")
    a.push("ax").var("lw").push(ONLINE_LABEL_X + 3).op("add2").op("definelocal")
    # The right rivet starts 11 in from the edge; the arrow stops 5 before.
    a.push("W").var("ax").push(ONLINE_ARROW_W + 16).op("add2").op("definelocal")
    a.var("panel").member("__w").var("W").op("equals2").iftrue("drawn")
    a.var("panel").push("__w").var("W").op("setmember")
    a.push("S").var("ui").push(1, "__onlineArt").op("callfunc").op("definelocal")
    a.push("mc", 0, "bg", 2).var("panel").push("createEmptyMovieClip").op("callmethod").op("definelocal")
    y0 = 0
    for row, _, h in ONLINE_ROWS:
        for col, box in (("m", (E, y0, R, y0 + h)), ("l", (0, y0, E, y0 + h)),
                         ("r", (R, y0, expr("W"), y0 + h))):
            fill_call(a, "c" + row + col, *box, src="S")
        y0 += h
    a.label("drawn")
    # The arrow says what a click does: down opens, up closes.
    a.push("mc", 3, "arrow", 2).var("panel").push("createEmptyMovieClip").op("callmethod").op("definelocal")
    a.var("mc").push("_x").var("ax").op("setmember")
    a.var("mc").push("_y", ONLINE_H // 2 - 2).op("setmember")
    # Whole pixel rows, 10 to 2 wide: an antialiased triangle and its mirror
    # image do not rasterize alike, rows do. Up is the same rows reversed.
    a.push(100, ONLINE_TEXT_RGB)
    call_method(a, "mc", "beginFill", 2)
    a.var("ui").member("__onlineOpen", "_name").push(UNDEF).op("equals2").iftrue("down")
    for label, order in (("up", (4, 3, 2, 1, 0)), ("down", (0, 1, 2, 3, 4))):
        if label == "down":
            a.label("down")
        for y, i in enumerate(order):
            x0, x1 = i, ONLINE_ARROW_W - i
            for k, (x, yy) in enumerate(((x0, y), (x1, y), (x1, y + 1), (x0, y + 1), (x0, y))):
                a.push(yy, x)
                call_method(a, "mc", "moveTo" if k == 0 else "lineTo", 2)
        if label == "up":
            a.push(True).iftrue("drawn_arrow")
    a.label("drawn_arrow")
    call_method(a, "mc", "endFill", 0)
    a.var("panel").push("_x").var("panel").member("__right").var("W").op("subtract")
    a.push(1).var("Math").push("round").op("callmethod").op("setmember")
    a.label("out")
    return a


def fn_online_panel():
    """The popup's frame as a plate, the original icon, live text and tooltip."""
    a = Asm()
    a.var("ui").member("__onlinePanel").push(UNDEF).op("equals2").op("not").iftrue("place")
    a.push("panel")
    a.push(0).var("ui").push("getNextHighestDepth").op("callmethod")
    a.push("__onlinePanel", 2).var("ui").push("createEmptyMovieClip").op("callmethod")
    a.op("definelocal")
    a.var("_global").member("__onlineBitmap").push(UNDEF).op("equals2").op("not").iftrue("bitmap")
    a.var("_global").push("__onlineBitmap", ONLINE_BITMAP, 1)
    a.var("flash").member("display", "BitmapData").push("loadBitmap").op("callmethod").op("setmember")
    a.label("bitmap")
    a.push("icon", 1, "icon", 2).var("panel").push("createEmptyMovieClip").op("callmethod").op("definelocal")
    a.push(0).var("_global").member("__onlineBitmap")
    call_method(a, "icon", "attachBitmap", 2)
    # The icon's own pixels start a pixel into its square: just past the
    # left rivet, centred on the plate.
    a.var("icon").push("_x", 14).op("setmember")
    a.var("icon").push("_y", 3).op("setmember")
    a.push(18, 12, 2, ONLINE_LABEL_X, 2, "label")
    call_method(a, "panel", "createTextField", 6)
    a.push("label").var("panel").member("label").op("definelocal")
    for key, value in (("selectable", False), ("embedFonts", False),
                       ("autoSize", False), ("wordWrap", False)):
        a.var("label").push(key, value).op("setmember")
    a.push("fmt")
    new(a, ("_global",), "TextFormat", 0).op("definelocal")
    for key, value in (("font", "Tahoma"), ("size", 13), ("bold", True),
                       ("color", ONLINE_TEXT_RGB), ("align", "center")):
        a.var("fmt").push(key, value).op("setmember")
    a.var("fmt")
    call_method(a, "label", "setNewTextFormat", 1)
    a.var("panel").push("tabEnabled", False).op("setmember")
    over = Asm()
    over.var("this").push("__hover", True).op("setmember")
    over.push(ONLINE_H).var("this").member("_ymouse").op("subtract")
    over.var("this").member("_ymouse").var("this").member("hintTitle_str").push(3)
    over.var("lol").member("gpui", "HintManager").push("showHint").op("callmethod").op("pop")
    out = Asm()
    out.var("this").member("__hover").op("not").iftrue("done")
    out.var("this").push("__hover", False).op("setmember")
    out.push(0).var("lol").member("gpui", "HintManager").push("closeHint").op("callmethod").op("pop")
    out.label("done")
    toggle = Asm()
    toggle.push(0).var("lol").member("gpui", "HintManager").push("closeHint").op("callmethod").op("pop")
    toggle.var("this").member("_parent").push(1, "__onlineToggle").op("callfunc").op("pop")
    for event, handler in (("onRollOver", over), ("onRollOut", out), ("onUnload", out),
                           ("onRelease", toggle)):
        a.var("panel").push(event).function((), handler).op("setmember")
    a.label("place")
    a.push("panel").var("ui").member("__onlinePanel").op("definelocal")
    # Narrow windows have only the 22-pixel lip above the gold controls;
    # wide ones centre the plate where the bar is tallest.
    a.var("panel").push("_y", 0).op("setmember")
    a.var("w").push(ONLINE_INLINE_MIN).op("less2").iftrue("anchor")
    a.var("panel").push("_y", 21).op("setmember")
    a.label("anchor")
    a.var("panel").push("__right").var("w").push(ONLINE_RIGHT).op("subtract").op("setmember")
    a.var("ui").push(1, "__onlineRefresh").op("callfunc").op("pop")
    return a


def fn_online_send():
    """Opt in on hello; keep Send's boolean result and its normal filtering."""
    a = Asm()
    a.var("mess").member("name").push("hello").op("equals2").op("not").iftrue("send")
    a.var("_global").push("__onlineCount", UNDEF).op("setmember")
    a.var("_global").push("__onlineNames", UNDEF).op("setmember")
    a.push(2, "online")
    call_method(a, "mess", "addProp", 2)
    a.label("send")
    a.var("mess").push(1).var("this").push("__onlineSendOrig").op("callmethod").op("return")
    return a


def fn_online_notification():
    """Cache the push independently of either location/map scene's lifetime."""
    a = Asm()
    a.var("cmd").member("messID").push("online").op("equals2").op("not").iftrue("dispatch")
    a.var("_global").push("__onlineCount").var("cmd").member("params", "count").op("setmember")
    a.var("_global").push("__onlineNames").var("cmd").member("params", "names").op("setmember")
    a.push("scene").var("lol").member("core", "SceneShifter", "_ref", "currentScene").op("definelocal")
    a.var("scene").push(1, "__onlineRefresh").op("callfunc").op("pop")
    a.var("scene").push(1, "__onlineUpdate").op("callfunc").op("pop")
    a.label("dispatch")
    a.var("cmd").push(1).var("this").push("__onlineNotifyOrig").op("callmethod").op("pop")
    return a


# --- the list of players under the counter ----------------------------------

LIST_FRAME = "__lavaOnlineFrame"    # the settings window's frame, shape 581
LIST_INNER = "__lavaOnlineInner"    # the settings window's texture, shape 596
LIST_ART = ((LIST_FRAME, 581), (LIST_INNER, 596))
LIST_EDGE = 22                      # frame border: plate, rivet and shadow
LIST_PAD = 4
LIST_ROW_W, LIST_ROW_H, LIST_PITCH = 176, 23, 27    # SettingsInterface rows
LIST_BAR = 19                       # scrollPan2's vBar draws x -1..15, 3 from the rows
LIST_ROWS = (3, 8)                  # visible rows: fewest, most
LIST_W = 2 * LIST_EDGE + LIST_PAD + LIST_ROW_W + LIST_BAR + 3
LIST_ROW_RGB, LIST_TEXT_RGB, LIST_KANT_RGB = 0x6D6B65, 0x3A3936, 0x524F49
# (key, art, x, y, w, h): slices of the 496x471 frame art. Its plate runs
# x 8..488, y 5..464 with a rivet in each corner; the edges come from the
# solid band under the window's hole (y 378..464).
LIST_SLICES = (("tl", LIST_FRAME, 0, 0, 22, 22), ("tr", LIST_FRAME, 474, 0, 22, 22),
               ("bl", LIST_FRAME, 0, 449, 22, 22), ("br", LIST_FRAME, 474, 449, 22, 22),
               ("t", LIST_FRAME, 40, 0, 16, 22), ("b", LIST_FRAME, 40, 449, 16, 22),
               ("l", LIST_FRAME, 0, 400, 22, 16), ("r", LIST_FRAME, 474, 400, 22, 16),
               ("in", LIST_INNER, 300, 90, 200, 200),
               # the counter's plate, row by row and column by column
               ) + tuple(("c" + row + col, LIST_FRAME, x, y, 16 if col == "m" else 22, h)
                         for row, y, h in ONLINE_ROWS
                         for col, x in ONLINE_COLUMNS)


def emit(a, v):
    """A number, or a function emitting code that leaves one on the stack."""
    if callable(v):
        v(a)
    else:
        a.push(v)


def rect(a, clip, w, h, rgb, alpha=100):
    """clip: a filled w x h rectangle at its origin."""
    a.push(alpha, rgb)
    call_method(a, clip, "beginFill", 2)
    for k, (x, y) in enumerate(((0, 0), (w, 0), (w, h), (0, h), (0, 0))):
        emit(a, y)
        emit(a, x)
        call_method(a, clip, "moveTo" if k == 0 else "lineTo", 2)
    call_method(a, clip, "endFill", 0)


def fn_online_toggle():
    """_global.__onlineToggle(ui): the counter opens and closes the list."""
    a = Asm()
    a.var("ui").member("__onlineOpen", "_name").push(UNDEF).op("equals2").iftrue("open")
    a.var("ui").push(1, "__onlineClose").op("callfunc").op("pop")
    a.push(UNDEF).op("return")
    a.label("open")
    a.push(UNDEF).var("ui").push(2, "__onlineShow").op("callfunc").op("pop")
    return a


def fn_online_update():
    """_global.__onlineUpdate(ui): new names into an open list, same scroll."""
    a = Asm()
    a.var("ui").member("__onlineOpen", "_name").push(UNDEF).op("equals2").iftrue("out")
    a.push("y").var("ui").member("__onlineOpen", "pan", "yPosition").op("definelocal")
    a.var("ui").push(1, "__onlineClose").op("callfunc").op("pop")
    a.var("y").var("ui").push(2, "__onlineShow").op("callfunc").op("pop")
    a.label("out")
    return a


def fn_online_close():
    """_global.__onlineClose(ui): the popup and everything it registered."""
    a = Asm()
    a.push("p").var("ui").member("__onlineOpen").op("definelocal")
    a.var("ui").push("__onlineOpen", UNDEF).op("setmember")
    a.var("p").member("_name").push(UNDEF).op("equals2").iftrue("out")
    a.var("p").member("__watch").push("wheel").var("p").member("pan", "mouseListener").op("setmember")
    a.var("p").member("__watch", "inside").op("not").iftrue("cursor")
    a.push(False).var("ui").push(2, "__onlineCursor").op("callfunc").op("pop")
    a.label("cursor")
    # While the references are live: a removed clip's reference equals
    # every other dead one, and would take other listeners with it.
    a.var("p").member("__watch").push(1, "__onlineForget").op("callfunc").op("pop")
    call_method(a, "p", "removeMovieClip", 0)
    a.var("ui").push(1, "__onlineRefresh").op("callfunc").op("pop")
    a.label("out")
    return a


def fn_online_forget():
    """_global.__onlineForget(watch): unregister what one popup registered.

    References alone are enough, so this also cleans up after a popup whose
    scene is gone: the dispatchers compare listeners by identity."""
    a = Asm()
    a.var("watch").push(1).var("Mouse").push("removeListener").op("callmethod").op("pop")
    a.var("watch").member("wheel").push(UNDEF).op("equals2").iftrue("nowheel")
    a.var("watch").member("wheel").push(1).var("Mouse").push("removeListener").op("callmethod").op("pop")
    a.label("nowheel")
    # The pane and its inner frame both listen to Key, ViewFrame's way:
    # added twice, and each call takes one copy.
    for k, path in enumerate((("pan",), ("pan_frame",))):
        a.label("keys%d" % k)
        a.var("watch").member(*path).push(1).var("Key").push("removeListener").op("callmethod")
        a.iftrue("keys%d" % k)
    a.push("dc").var("lol").member("gpui", "controls", "GPUIButton", "prototype", "doubleClick")
    a.op("definelocal")
    a.push("i", 0).op("definelocal")
    a.label("loop")
    a.var("i").var("watch").member("buttons", "length").op("less2").op("not").iftrue("out")
    a.var("dc").var("watch").member("buttons").var("i").op("getmember").push("onDoubleClick", 3)
    a.var("lol").member("utils", "EMouse").push("removeEventListener").op("callmethod").op("pop")
    a.push("i").var("i").push(1).op("add2").op("definelocal")
    a.push(True).iftrue("loop")
    a.label("out")
    a.var("watch").push("buttons", 0).op("initarray").op("setmember")
    return a


def fn_online_watch():
    """watch.onMouseDown: a click outside the popup and the counter closes it."""
    a = Asm()
    a.push("p").var("this").member("p").op("definelocal")
    a.var("p").member("_name").push(UNDEF).op("equals2").op("not").iftrue("alive")
    a.var("this").push(1, "__onlineForget").op("callfunc").op("pop")
    a.push(UNDEF).op("return")
    a.label("alive")
    a.var("this").push("wheel").var("p").member("pan", "mouseListener").op("setmember")
    for target in (("p",), ("p", "_parent", "__onlinePanel")):
        a.push(True).var("_root").member("_ymouse").var("_root").member("_xmouse").push(3)
        a.var(target[0]).member(*target[1:]).push("hitTest").op("callmethod")
        a.iftrue("inside")
    a.var("p").member("_parent").push(1, "__onlineClose").op("callfunc").op("pop")
    a.label("inside")
    return a


def fn_online_watch_move():
    """watch.onMouseMove: the location's own cursor is off over the popup.

    CursorManager finds sprites under the mouse from a Mouse listener, past
    any clip on top; the client's modal windows switch it off through
    sceneEnabled. The popup does the same while the mouse is over it, and
    gives it back on leaving unless a modal window holds the scene."""
    a = Asm()
    a.push("p").var("this").member("p").op("definelocal")
    a.var("p").member("_name").push(UNDEF).op("equals2").iftrue("out")
    a.push("inside").push(True).var("_root").member("_ymouse").var("_root").member("_xmouse")
    a.push(3).var("p").push("hitTest").op("callmethod").op("definelocal")
    a.var("inside").var("this").member("inside").op("equals2").iftrue("out")
    a.var("this").push("inside").var("inside").op("setmember")
    a.var("inside").var("p").member("_parent").push(2, "__onlineCursor").op("callfunc").op("pop")
    a.label("out")
    return a


def fn_online_cursor():
    """_global.__onlineCursor(ui, hidden): the location's cursor off or back."""
    a = Asm()
    a.push("cm").var("ui").member("displayLoc", "cursorManager").op("definelocal")
    a.var("cm").push(UNDEF).op("equals2").iftrue("out")
    a.var("hidden").op("not").iftrue("back")
    a.push(False, 1).var("cm").push("activate").op("callmethod").op("pop")
    a.push(UNDEF).op("return")
    a.label("back")
    a.var("lol").member("core", "SceneShifter", "_ref", "flagSceneEnabled").iftrue("out")
    a.push(True, 1).var("cm").push("activate").op("callmethod").op("pop")
    a.label("out")
    return a


def fn_online_pick():
    """Envelope or nick: close the list and prepare a private in the chat."""
    a = Asm()
    a.push("nick").var("this").member("__nick").op("definelocal")
    a.var("this").member("__ui").push(1, "__onlineClose").op("callfunc").op("pop")
    a.push("chat").var("lol").member("core", "SceneShifter", "chat").op("definelocal")
    # Already "private <nick>:": the client's own call would turn it into
    # "to <nick>:" (ChatPan.selectUserNickBase), so only focus the line.
    a.push("private ").var("nick").op("add2").push(":").op("add2")
    a.push(1).var("chat").member("chatInput", "text").push("indexOf").op("callmethod")
    a.push(0).op("equals2").op("not").iftrue("select")
    call_method(a, "chat", "gotoLastSymbol", 0)
    a.push(UNDEF).op("return")
    a.label("select")
    a.var("nick")
    call_method(a, "chat", "selectPrivateUserNick", 1)
    return a


def fn_online_hover(on):
    a = Asm()
    a.var("this").member("_parent", "hi").push("_visible", on).op("setmember")
    return a


def fn_online_show():
    """_global.__onlineShow(ui, y): build the popup under the counter."""
    E = LIST_EDGE
    W_E, H_E = expr("W", "-", E), expr("H", "-", E)
    a = Asm()
    a.push("panel").var("ui").member("__onlinePanel").op("definelocal")
    a.var("panel").push(UNDEF).op("equals2").iftrue("out")
    a.push("names").var("_global").member("__onlineNames").op("definelocal")
    a.var("names").push(UNDEF).op("equals2").iftrue("out")
    a.push("me").var("lol").member("core", "Master", "sInstance", "gamer", "playerInfo", "name")
    a.op("definelocal")
    # Own name first, then the server's order.
    a.push("list", 0).op("initarray").op("definelocal")
    for k, own in ((1, True), (2, False)):
        a.push("i", 0).op("definelocal")
        a.label("sort%d" % k)
        a.var("i").var("names").member("length").op("less2").op("not").iftrue("sorted%d" % k)
        a.var("names").var("i").op("getmember").var("me").op("equals2")
        if own:
            a.op("not")
        a.iftrue("next%d" % k)
        a.var("names").var("i").op("getmember").push(1).var("list").push("push").op("callmethod").op("pop")
        a.label("next%d" % k)
        a.push("i").var("i").push(1).op("add2").op("definelocal")
        a.push(True).iftrue("sort%d" % k)
        a.label("sorted%d" % k)
    a.push("n").var("list").member("length").op("definelocal")
    # As many rows as fit between the counter and the chat.
    # The frame's own shadow is 5 above its plate and 8 right of it.
    a.push("top").var("panel").member("_y").push(ONLINE_H + 3 - 5).op("add2").op("definelocal")
    a.push("rows", LIST_ROWS[1]).op("definelocal")
    a.push("room").var("lol").member("core", "SceneShifter", "chat", "_y").var("top").op("subtract")
    a.push(2 * E + 2 * LIST_PAD + 4).op("subtract").push(LIST_PITCH).op("divide")
    a.push(1).var("Math").push("floor").op("callmethod").op("definelocal")
    a.var("room").var("rows").op("less2").op("not").iftrue("fits")
    a.push("rows").var("room").op("definelocal")
    a.var("rows").push(LIST_ROWS[0]).op("less2").op("not").iftrue("fits")
    a.push("rows", LIST_ROWS[0]).op("definelocal")
    a.label("fits")
    # Rows run to the right edge when there is nothing to scroll.
    a.push("rw", LIST_ROW_W).op("definelocal")
    a.push("pw", LIST_ROW_W + 3).op("definelocal")
    a.var("n").var("rows").op("less2").op("not").iftrue("many")
    a.push("rows").var("n").op("definelocal")
    a.label("many")
    a.var("rows").var("n").op("less2").iftrue("scrolls")
    a.push("rw", LIST_ROW_W + LIST_BAR).op("definelocal")
    a.push("pw").var("rw").op("definelocal")
    a.label("scrolls")
    a.push("lh").var("rows").push(LIST_PITCH).op("multiply")
    a.push(LIST_PITCH - LIST_ROW_H).op("subtract").op("definelocal")
    a.push("W", LIST_W).op("definelocal")
    a.push("H").var("lh").push(2 * E + 2 * LIST_PAD).op("add2").op("definelocal")
    # A name of its own: a stale reference never finds the next popup.
    a.var("_global").member("__onlineSeq").push(UNDEF).op("equals2").op("not").iftrue("counted")
    a.var("_global").push("__onlineSeq", 0).op("setmember")
    a.label("counted")
    a.var("_global").push("__onlineSeq").var("_global").member("__onlineSeq").push(1).op("add2")
    a.op("setmember")
    a.push("p")
    a.push(0).var("ui").push("getNextHighestDepth").op("callmethod")
    a.push("__onlinePopup").var("_global").member("__onlineSeq").op("add2")
    a.push(2).var("ui").push("createEmptyMovieClip").op("callmethod").op("definelocal")
    a.var("ui").push("__onlineOpen").var("p").op("setmember")
    a.push("x").var("panel").member("_x").var("panel").member("__w").op("add2")
    a.var("W").op("subtract").push(8).op("add2").op("definelocal")
    a.var("x").push(8).op("less2").op("not").iftrue("left")
    a.push("x", 8).op("definelocal")
    a.label("left")
    a.var("p").push("_x").var("x").push(1).var("Math").push("round").op("callmethod").op("setmember")
    a.var("p").push("_y").var("top").push(1).var("Math").push("round").op("callmethod").op("setmember")
    a.push("S").var("p").push(1, "__onlineArt").op("callfunc").op("definelocal")
    a.push("mc", 0, "frame", 2).var("p").push("createEmptyMovieClip").op("callmethod").op("definelocal")
    for key, box in (("in", (E, E, W_E, H_E)), ("t", (E, 0, W_E, E)),
                     ("b", (E, H_E, W_E, expr("H"))), ("l", (0, E, E, H_E)),
                     ("r", (W_E, E, expr("W"), H_E)), ("tl", (0, 0, E, E)),
                     ("tr", (W_E, 0, expr("W"), E)), ("bl", (0, H_E, E, expr("H"))),
                     ("br", (W_E, H_E, expr("W"), expr("H")))):
        fill_call(a, key, *box, src="S")
    a.push(100, LIST_KANT_RGB, 2)
    call_method(a, "mc", "lineStyle", 3)
    for k, (x, y) in enumerate(((E, E), (W_E, E), (W_E, H_E), (E, H_E), (E, E))):
        emit(a, y)
        emit(a, x)
        call_method(a, "mc", "moveTo" if k == 0 else "lineTo", 2)
    call_method(a, "mc", "lineStyle", 0)
    # The frame takes the clicks that miss a row or button, so the map
    # under it gets none (its ground answers onPress, GlobalMapInterface's
    # map too); the location's sprites listen to Mouse instead, see
    # __onlineWatchMove.
    a.var("mc").push("onPress").var("_global").member("__onlineNothing").op("setmember")
    a.var("mc").push("useHandCursor", False).op("setmember")
    # What the popup registers, kept apart from it for __onlineForget.
    a.push("watch")
    new(a, ("_global",), "Object", 0).op("definelocal")
    a.var("watch").push("p").var("p").op("setmember")
    a.var("watch").push("buttons", 0).op("initarray").op("setmember")
    a.var("watch").push("onMouseDown").var("_global").member("__onlineWatch").op("setmember")
    a.var("watch").push("onMouseMove").var("_global").member("__onlineWatchMove").op("setmember")
    a.var("p").push("__watch").var("watch").op("setmember")
    # The hotkey list's scroll pane.
    a.push("pan", 2, "pan", "scrollPan2", 3).var("p").push("attachMovie").op("callmethod").op("definelocal")
    a.var("pan").push("_x", E + LIST_PAD).op("setmember")
    a.var("pan").push("_y", E + LIST_PAD).op("setmember")
    a.var("watch").push("pan").var("pan").op("setmember")
    a.var("watch").push("pan_frame").var("pan").member("frame").op("setmember")
    for bar in ("vBar", "hBar"):
        for b in ("upButton", "downButton", "sliderButton"):
            a.var("pan").member(bar, b).push(1).var("watch").member("buttons")
            a.push("push").op("callmethod").op("pop")
    call_method(a, "pan", "fillContent", 0)
    a.push("c").var("pan").member("_content").op("definelocal")
    a.push("fmt")
    new(a, ("_global",), "TextFormat", 0).op("definelocal")
    for key, value in (("font", "Tahoma"), ("size", 11), ("color", LIST_TEXT_RGB)):
        a.var("fmt").push(key, value).op("setmember")
    a.push("i", 0).op("definelocal")
    a.label("row")
    a.var("i").var("n").op("less2").op("not").iftrue("rows_done")
    a.push("nick").var("list").var("i").op("getmember").op("definelocal")
    a.push("r").var("i").push("r").var("i").op("add2").push(2).var("c")
    a.push("createEmptyMovieClip").op("callmethod").op("definelocal")
    a.var("r").push("_y").var("i").push(LIST_PITCH).op("multiply").op("setmember")
    a.push("mc", 0, "bg", 2).var("r").push("createEmptyMovieClip").op("callmethod").op("definelocal")
    rect(a, "mc", expr("rw"), LIST_ROW_H, LIST_ROW_RGB)
    a.push("hi", 1, "hi", 2).var("r").push("createEmptyMovieClip").op("callmethod").op("definelocal")
    rect(a, "hi", expr("rw"), LIST_ROW_H, 0xFFFFFF, 12)
    a.var("hi").push("_visible", False).op("setmember")
    a.push(LIST_ROW_H - 4).var("rw").push(34).op("subtract").push(3, 6, 2, "t", 6)
    a.var("r").push("createTextField").op("callmethod").op("pop")
    a.push("t").var("r").member("t").op("definelocal")
    a.var("t").push("selectable", False).op("setmember")
    a.var("fmt")
    call_method(a, "t", "setNewTextFormat", 1)
    a.var("t").push("text").var("nick").op("setmember")
    a.push("m", 3, "m", "mail_btn", 3).var("r").push("attachMovie").op("callmethod").op("definelocal")
    a.var("m").push("_x").var("rw").push(25).op("subtract").op("setmember")
    a.var("m").push(1).var("watch").member("buttons").push("push").op("callmethod").op("pop")
    a.var("nick").var("me").op("equals2").op("not").iftrue("other")
    a.var("t").push("text").var("nick").push(" (вы)").op("add2").op("setmember")
    a.var("m").push("enabled", False).op("setmember")
    # GPUIButton's own dimming is faint on this dark button; fade it too.
    a.var("m").push("_alpha", 45).op("setmember")
    a.push(True).iftrue("next")
    a.label("other")
    for target in ("m", "mc"):
        a.var(target).push("__nick").var("nick").op("setmember")
        a.var(target).push("__ui").var("ui").op("setmember")
    a.var("_global").member("__onlinePick").var("m").push("release", 3)
    a.var("m").push("addEventListener").op("callmethod").op("pop")
    for event, handler in (("onRelease", "__onlinePick"), ("onRollOver", "__onlineOver"),
                           ("onRollOut", "__onlineOut"), ("onDragOut", "__onlineOut")):
        a.var("mc").push(event).var("_global").member(handler).op("setmember")
    a.label("next")
    a.push("i").var("i").push(1).op("add2").op("definelocal")
    a.push(True).iftrue("row")
    a.label("rows_done")
    a.var("lh").var("pw").push(2)
    a.var("pan").push("setSize").op("callmethod").op("pop")
    a.var("y").push(UNDEF).op("equals2").iftrue("scrolled")
    a.var("y").push(0, 2)
    a.var("pan").push("setPosition").op("callmethod").op("pop")
    a.label("scrolled")
    # The settings window's close cross, over the top right rivet.
    a.push("x", 4, "x", "closeWindow_btn_", 3).var("p").push("attachMovie").op("callmethod")
    a.op("definelocal")
    a.var("x").push("_x").var("W").push(E + 2).op("subtract").op("setmember")
    a.var("x").push("_y", 6).op("setmember")
    a.var("x").push("__ui").var("ui").op("setmember")
    a.var("x").push(1).var("watch").member("buttons").push("push").op("callmethod").op("pop")
    a.var("_global").member("__onlineCross").var("x").push("release", 3)
    a.var("x").push("addEventListener").op("callmethod").op("pop")
    a.var("watch").push(1).var("Mouse").push("addListener").op("callmethod").op("pop")
    a.var("ui").push(1, "__onlineRefresh").op("callfunc").op("pop")
    a.label("out")
    return a


def fn_online_cross():
    a = Asm()
    a.var("this").member("__ui").push(1, "__onlineClose").op("callfunc").op("pop")
    return a


def online_list_art(tags, used):
    """Shapes 581 and 596 in sprites of their own, exported for attachMovie.

    Each sprite places its shape so that the shape's bounds start at 0,0."""
    bounds = {}
    for code, payload, _ in tags:
        if code in (2, 22, 32, 83):
            ident = struct.unpack_from("<H", payload)[0]
            nbits = payload[2] >> 3
            bits = "".join("{:08b}".format(b) for b in payload[2:2 + (5 + 4 * nbits + 7) // 8])
            vals = [int(bits[5 + i * nbits:5 + (i + 1) * nbits], 2) for i in range(4)]
            vals = [v - (1 << nbits) if v >> (nbits - 1) else v for v in vals]
            bounds[ident] = (vals[0], vals[2])        # xmin, ymin in twips
    missing = [shape for _, shape in LIST_ART if shape not in bounds]
    if missing:
        raise SystemExit("the settings window's shapes %s were not found -- not the LAVA client?"
                         % missing)
    out = []
    for name, shape in LIST_ART:
        ident = next(i for i in range(1, 65536) if i not in used)
        used.add(ident)
        tx, ty = (-v for v in bounds[shape])
        n = max(abs(tx), abs(ty)).bit_length() + 1
        bits = "00" + "{:05b}".format(n) + "".join(
            "{:0{}b}".format(v & ((1 << n) - 1), n) for v in (tx, ty))
        bits += "0" * (-len(bits) % 8)
        matrix = bytes(int(bits[i:i + 8], 2) for i in range(0, len(bits), 8))
        place = bytes([0x06]) + struct.pack("<HH", 1, shape) + matrix
        body = (struct.pack("<H", (26 << 6) | 0x3F) + struct.pack("<I", len(place)) + place
                + struct.pack("<H", 1 << 6) + struct.pack("<H", 0))
        out.append((39, struct.pack("<HH", ident, 1) + body, True))
        out.append((56, struct.pack("<HH", 1, ident) + name.encode() + b"\0", False))
    return out


def fn_home_ack():
    """Attendance.cmdAck(obj): the original, then for a home registered
    (`this.id == Attendance.SET_HOME && obj.param.res == 0`) the same top
    line ItemActivator raises, closed by the same Timeout."""
    a = Asm()
    a.var("obj").push(1).var("this").push("__wideOrig").op("callmethod").op("pop")
    a.var("this").member("id").var("lol").member("core", "player", "Attendance", "SET_HOME")
    a.op("equals2").op("not").iftrue("out")
    a.var("obj").member("param", "res").push(0).op("equals2").op("not").iftrue("out")
    a.push("topSimple", 1).var("lol").member("core", "SceneShifter")
    a.push("openNewAlert").op("callmethod")
    a.push("label", HOME_SET).op("setmember")
    a.push("topQuery", 2000).var("lol").member("core", "SceneShifter", "closeAlert")
    a.var("lol").member("core", "SceneShifter")
    new(a, ("lol", "utils"), "Timeout", 4).op("pop")
    a.label("out")
    return a


def fn_corpse_dead():
    """DisplayLocScene.dead(obj): the original, then for anyone but the
    gamer `w = this.getWalker(obj.dead); this.cursorManager.removeFocus(w);
    w.filters = []; this.cursorManager.sfManager.checkOvered()` (patch 11)."""
    a = Asm()
    a.var("obj").push(1).var("this").push("__corpseDeadOrig").op("callmethod").op("pop")
    a.var("obj").member("dead").var("lol").member("core", "player", "Gamer", "ID")
    a.op("equals2").iftrue("out")
    a.push("w").var("obj").member("dead").push(1).var("this").push("getWalker")
    a.op("callmethod").op("definelocal")
    a.var("w").push(UNDEF).op("equals2").iftrue("out")
    a.var("w").var("this").member("gamer_mc").op("equals2").iftrue("out")
    a.var("w").push(1).var("this").member("cursorManager").push("removeFocus")
    a.op("callmethod").op("pop")
    a.var("w").push("filters", 0).op("initarray").op("setmember")
    a.push(0).var("this").member("cursorManager", "sfManager").push("checkOvered")
    a.op("callmethod").op("pop")
    a.label("out")
    return a


def fn_corpse_focus():
    """CursorManager.removeFocus(targ): the original only for a sprite that
    still has a focus, so removePlayer after dead cuts nobody else's."""
    a = Asm()
    a.var("targ").push(1).var("this").member("sfManager").push("getFocus").op("callmethod")
    a.push(UNDEF).op("equals2").iftrue("out")
    a.var("targ").push(1).var("this").push("__corpseFocusOrig").op("callmethod").op("pop")
    a.label("out")
    return a


def fn_corpse_location():
    """Location.lch: release a dead walker's cell before notifying the scene.

    clearMove cancels a pending finishPart which would occupy a cell again.
    Keep the walker for the death animation and the original lostUser cleanup.
    The marker makes repeated dead frames harmless if somebody has since
    stepped onto the cell. The gamer's own death follows the original path.
    """
    a = Asm()
    a.push("id").var("obj").member("param", "dead").op("definelocal")
    a.var("id").push(UNDEF).op("equals2").iftrue("original")
    a.var("id").var("lol").member("core", "player", "Gamer", "ID")
    a.op("equals2").iftrue("original")
    a.push("walker").var("this").member("playerList").var("id").op("getmember")
    a.member("walker").op("definelocal")
    a.var("walker").push(UNDEF).op("equals2").iftrue("original")
    a.var("walker").member("__corpseCellReleased").iftrue("original")
    a.push(0).var("walker").push("clearMove").op("callmethod").op("pop")
    a.var("walker").push("__corpseCellReleased", True).op("setmember")
    a.var("walker").member("numPos").push(1).var("this").push("getCellFromNumber")
    a.op("callmethod").push("busy", False).op("setmember")
    a.label("original")
    a.var("obj").push(1).var("this").push("__corpseLocationOrig").op("callmethod").op("pop")
    return a


def fn_corpse_remove():
    """Location.removePlayer: a released corpse no longer owns its cell.

    Preserve busy across the original cleanup: another walker may have
    entered and/or left since dead. Live departures keep the original rule.
    """
    a = Asm()
    a.push("walker").var("this").member("playerList").var("id").op("getmember")
    a.member("walker").op("definelocal")
    a.var("walker").member("__corpseCellReleased").op("not").iftrue("original")
    a.push("cell").var("walker").member("numPos").push(1).var("this")
    a.push("getCellFromNumber").op("callmethod").op("definelocal")
    a.push("busy").var("cell").member("busy").op("definelocal")
    a.label("original")
    a.var("id").push(1).var("this").push("__corpseRemoveOrig").op("callmethod").op("pop")
    a.var("cell").push(UNDEF).op("equals2").iftrue("out")
    a.var("cell").push("busy").var("busy").op("setmember")
    a.label("out")
    return a


def fn_sublocation_init():
    """LocationInterface.init(): the original, then
    `if (this.currentLocation.isSubLocation) this.exitLoc_btn.enabled = false`
    (patch 12)."""
    a = Asm()
    a.push(0).var("this").push("__subInitOrig").op("callmethod").op("pop")
    a.var("this").member("currentLocation", "isSubLocation").op("not").iftrue("out")
    a.var("this").member("exitLoc_btn").push("enabled", False).op("setmember")
    a.label("out")
    return a


def fn_sublocation_global():
    """LocationInterface.toGlobal(): nothing in a sublocation, the
    original anywhere else (patch 12)."""
    a = Asm()
    a.var("this").member("currentLocation", "isSubLocation").iftrue("out")
    a.push(0).var("this").push("__subGlobalOrig").op("callmethod").op("pop")
    a.label("out")
    return a


def fn_quick_med_pick():
    """Prefer ordinary medicine in peace; only battle medicine in room war.

    Compare numeric restoration for the requested resource explicitly:
    PersEquip.addHealItem sorts stamina entries lexically. Keep existing
    medicine/bag priorities. Manual inventory use is untouched.
    """
    a = Asm()
    a.push("master").push(0).var("_global").member("lol", "core", "Master")
    a.push("getInstance").op("callmethod").op("definelocal")
    a.push("location").var("master").member("currentLocation").op("definelocal")
    a.push("gamer").var("master").member("gamer").op("definelocal")
    a.push("medicine").var("gamer").member("attributes", "skillArray").push(2).op("getmember").member("level").op("definelocal")
    a.push("war").var("location").member("warStatus").op("definelocal")
    a.push("best", None).op("definelocal")
    a.push("bestRank", -1).op("definelocal")
    a.push("bestAmount", 0).op("definelocal")
    a.push("i").var("entries").member("length").push(1).op("subtract").op("definelocal")
    a.label("loop")
    a.var("i").push(0).op("less2").iftrue("out")
    a.push("entry").var("entries").var("i").op("getmember").op("definelocal")
    a.push("item").var("entry").member("item").op("definelocal")
    a.push("amount").var("resource").push(1).var("item").push("getProp").op("callmethod").push(1).op("multiply").op("definelocal")
    a.push(0).var("amount").op("less2").op("not").iftrue("next")
    for field in ("bonus_act_time", "str_bonus", "dex_bonus", "sta_bonus", "per_bonus", "int_bonus"):
        a.push(field, 1).var("item").push("getProp").op("callmethod").iftrue("next")
    a.push("_effects", 1).var("item").push("getProp").op("callmethod").member("length").iftrue("next")
    a.push("use_count", 1).var("item").push("getProp").op("callmethod").op("not").iftrue("next")
    a.push("cost").push("heal_cost", 1).var("item").push("getProp").op("callmethod").op("definelocal")
    a.push("rank", 0).op("definelocal")
    a.var("war").op("not").iftrue("peace")
    a.var("cost").op("not").iftrue("next")
    a.var("gamer").member("apManager", "maxAP").var("cost").op("less2").iftrue("next")
    a.push(True).iftrue("compare")
    a.label("peace")
    a.var("cost").iftrue("bag")
    a.push("rank", 2).op("definelocal")
    a.label("bag")
    a.var("item").push(1).var("equip").member("bag").push("chekExist").op("callmethod").op("not").iftrue("compare")
    a.push("rank").var("rank").push(1).op("add2").op("definelocal")
    a.label("compare")
    # Residence is P-only. All medicines can require a skill level.
    a.push("premium", 1).var("item").push("getProp").op("callmethod").op("not").iftrue("skill")
    a.var("gamer").member("premium").op("not").iftrue("next")
    a.label("skill")
    a.push("required", "need_skills", 1).var("item").push("getProp").op("callmethod")
    a.push(2).op("getmember").op("definelocal")
    a.var("required").op("not").iftrue("eligible")
    a.var("medicine").var("required").op("less2").iftrue("next")
    a.label("eligible")
    a.var("bestRank").var("rank").op("less2").iftrue("select")
    a.var("rank").var("bestRank").op("less2").iftrue("next")
    a.var("bestAmount").var("amount").op("less2").op("not").iftrue("next")
    a.label("select")
    a.push("best").var("entry").op("definelocal")
    a.push("bestRank").var("rank").op("definelocal")
    a.push("bestAmount").var("amount").op("definelocal")
    a.label("next")
    a.push("i").var("i").push(1).op("subtract").op("definelocal")
    a.push(True).iftrue("loop")
    a.label("out")
    a.var("best").op("return")
    return a


def fn_quick_med_use(array, original):
    """Pass one eligible entry to the original handler, then restore its array."""
    a = Asm()
    a.push("saved").var("this").member(array).op("definelocal")
    resource = "max_h_rest" if array == "healArr" else "max_st_rest"
    a.push("picked").push(resource).var("saved").var("this").push(3, "__quickMedPick").op("callfunc").op("definelocal")
    a.var("picked").op("not").iftrue("out")
    a.var("this").push(array).var("picked").push(1).op("initarray").op("setmember")
    a.push(0).var("this").push(original).op("callmethod").op("pop")
    a.var("this").push(array).var("saved").op("setmember")
    a.label("out")
    return a


def fn_panel_hotkey_filter():
    """CharInterface selects persInfo, missing from the original filters."""
    a = Asm()
    a.var("str").push("persInfo").op("equals2").op("not").iftrue("original")
    events = ("FILTER0", "FILTER1", "FILTER2", "FILTER3", "FILTER4",
              "PERS_INFO", "CANCEL", "CHAT_IN_FOCUS", "COPY_LOG", "CTRL", "SHIFT")
    for event in reversed(events):
        a.var("lol").member("services", "HotKeyEvent", event)
    a.push(len(events)).op("initarray").op("return")
    a.label("original")
    a.var("str").push(1).var("this").push("__panelFilterOrig").op("callmethod").op("return")
    return a


def fn_location_ui_teardown():
    """Close child panels while their content can still release hotkeys.

    SceneShifter removes the location MovieClip before removeAllWindow;
    at that point EquipInterface.kill cannot remove its equipment filter.
    """
    a = Asm()
    a.push(0).var("lol").member("core", "SceneShifter").push("removeAllWindow").op("callmethod").op("pop")
    a.push(0).var("this").push("__panelTeardownOrig").op("callmethod").op("pop")
    return a


def fn_global_hotkey_cleanup():
    """The original GlobalMapInterface unregisters location, not global."""
    a = Asm()
    a.push(0).var("this").push("__globalKeysKillOrig").op("callmethod").op("pop")
    a.push("global", 1).var("lol").member("core", "SceneShifter", "hotKeyManager")
    a.push("removeFilter").op("callmethod").op("pop")
    return a


def fn_panel_kill_pending(original):
    """Closing an animated panel before its deferred init must cancel init.

    The parent slides out for more frames after content.kill. Otherwise
    CharInterface/EquipInterface.init can add a filter after kill removed it.
    """
    a = Asm()
    for field in ("methodTable", "__methodTable"):
        a.var("this").push(field, 0).op("initarray").op("setmember")
    a.var("this").push("onEnterFrame", UNDEF).op("setmember")
    a.push(0).var("this").push(original).op("callmethod").op("pop")
    return a


def fn_event_sound_play():
    """Use the numeric effects volume, including the first cached playback."""
    a = Asm()
    a.push(0).var("this").push("__eventPlayOrig").op("callmethod").op("pop")
    a.var("this").member("_sound").op("not").iftrue("out")
    a.push("gameSoundVolume", 1).var("lol").member("gpui", "UserSettings")
    a.push("getSetting").op("callmethod")
    a.push(1).var("this").member("_sound").push("setVolume").op("callmethod").op("pop")
    a.var("this").member("__volumeRegistered").iftrue("out")
    a.var("_global").member("__gameVolumeSounds").push(UNDEF).op("equals2").op("not").iftrue("register")
    a.var("_global").push("__gameVolumeSounds", 0).op("initarray").op("setmember")
    a.label("register")
    a.var("this").push(1).var("_global").member("__gameVolumeSounds").push("push").op("callmethod").op("pop")
    a.var("this").push("__volumeRegistered", True).op("setmember")
    a.label("out")
    return a


def fn_track_request():
    a = Asm()
    a.var("this").push("__wantedTrack").var("name").op("setmember")
    a.var("name").push(1).var("this").push("__trackRequestOrig").op("callmethod").op("pop")
    return a


def fn_track_loaded():
    """Delayed music from an older scene must not replace the latest request."""
    a = Asm()
    a.var("obj").member("target", "name").var("this").member("__wantedTrack")
    a.op("equals2").op("not").iftrue("out")
    a.var("obj").push(1).var("this").push("__trackLoadedOrig").op("callmethod").op("pop")
    a.label("out")
    return a


def fn_music_volume():
    """Stop a pending fade from undoing the slider, and restore the latest track."""
    a = Asm()
    a.push("wanted").var("this").member("__wantedTrack").op("definelocal")
    a.push(0).var("vol").op("less2").op("not").iftrue("original")
    a.var("this").member("muteFlag").iftrue("original")
    a.var("wanted").push(UNDEF).op("equals2").iftrue("original")
    a.var("wanted").var("this").member("currentTrackName").op("equals2").iftrue("original")
    # Muted in one location, unmuted after entering another: do not restart
    # the old currentTrackName, which has not yet been replaced while muted.
    a.var("this").push("muteFlag", True).op("setmember")
    a.var("wanted").push(1).var("this").push("playSoundTrack").op("callmethod").op("pop")
    a.push(True).iftrue("apply")
    a.label("original")
    a.var("vol").push(1).var("this").push("__musicVolumeOrig").op("callmethod").op("pop")
    a.label("apply")
    a.var("this").member("currentTrackName").push(UNDEF).op("equals2").iftrue("out")
    a.push("track").var("this").member("currentTrackName").push(1)
    a.var("this").member("trackLib").push("getSound").op("callmethod").op("definelocal")
    a.push(0).var("track").member("sfx").push("kill").op("callmethod").op("pop")
    a.var("vol").push(1).var("track").push("setVolume").op("callmethod").op("pop")
    a.push(0).var("vol").op("less2").iftrue("out")
    a.push(0).var("track").push("stop").op("callmethod").op("pop")
    a.label("out")
    return a


def fn_apply_game_volume():
    """Changing the slider also updates effects already loaded or playing."""
    a = Asm()
    a.push("sounds").var("_global").member("__gameVolumeSounds").op("definelocal")
    a.var("sounds").op("not").iftrue("out")
    a.push("volume", "gameSoundVolume", 1).var("lol").member("gpui", "UserSettings")
    a.push("getSetting").op("callmethod").op("definelocal")
    a.push("i", 0).op("definelocal")
    a.label("loop")
    a.var("i").var("sounds").member("length").op("less2").op("not").iftrue("out")
    a.var("volume").push(1).var("sounds").var("i").op("getmember").member("_sound")
    a.push("setVolume").op("callmethod").op("pop")
    a.push("i").var("i").push(1).op("add2").op("definelocal")
    a.push(True).iftrue("loop")
    a.label("out")
    return a


def fn_game_volume_slider():
    a = Asm()
    a.var("obj").push(1).var("this").push("__gameSliderOrig").op("callmethod").op("pop")
    a.var("obj").member("target", "data").push("game").op("equals2").op("not").iftrue("out")
    a.push(0, "__applyGameVolume").op("callfunc").op("pop")
    a.label("out")
    return a


def fn_sound_volume_setting():
    a = Asm()
    a.var("value").var("scroll").push(2).var("this").push("__soundVolumeOrig").op("callmethod").op("pop")
    a.var("scroll").member("data").push("game").op("equals2").op("not").iftrue("out")
    a.push(0, "__applyGameVolume").op("callfunc").op("pop")
    a.label("out")
    return a


def fn_hotkey_reconcile(original, releasing=False):
    """Discard keys whose key-up Windows consumed (layout switch/Alt-Tab).
    Notify listeners too: clearing the stack alone leaves hand-scroll active.
    Keep filters, text focus, bindings and keys still physically held intact.
    """
    a = Asm()
    a.push("old").var("this").member("keyStack").op("definelocal")
    a.push("seen", 0).op("initarray").op("definelocal")
    a.push("released", 0).op("initarray").op("definelocal")
    a.var("this").push("keyStack", 0).op("initarray").op("setmember")
    a.var("this").push("keyPressStack", 0).op("initarray").op("setmember")
    a.push("i", 0).op("definelocal")
    a.var("old").op("not").iftrue("done")
    a.label("loop")
    a.var("i").var("old").member("length").op("less2").op("not").iftrue("done")
    a.push("code").var("old").var("i").op("getmember").op("definelocal")
    a.var("seen").push("code").var("code").op("add2").op("getmember").iftrue("next")
    a.var("seen").push("code").var("code").op("add2").push(True).op("setmember")
    a.var("code").push(1).var("Key").push("isDown").op("callmethod").op("not").iftrue("released")
    a.var("this").member("keyPressStack").push("code").var("code").op("add2").var("code").op("setmember")
    a.var("code").push(1).var("this").member("keyStack").push("push").op("callmethod").op("pop")
    a.push(True).iftrue("next")
    a.label("released")
    if releasing:
        # The original onKeyUp delivers this release itself; do not duplicate it.
        a.var("code").push(0).var("Key").push("getCode").op("callmethod").op("equals2").iftrue("next")
    a.var("code").push(1).var("released").push("push").op("callmethod").op("pop")
    a.label("next")
    a.push("i").var("i").push(1).op("add2").op("definelocal")
    a.push(True).iftrue("loop")
    a.label("done")
    # Rebuild all held-key state before notifying UI listeners. In particular,
    # LocationInterface.keyRelease_func must disable ViewFrame's handDrag.
    a.push("i", 0).op("definelocal")
    a.label("notify")
    a.var("i").var("released").member("length").op("less2").op("not").iftrue("original")
    a.push("type", "KEY_RELEASE", "code").var("released").var("i").op("getmember")
    a.push(2).op("initobject").push(1).var("this").push("dispatchEvent").op("callmethod").op("pop")
    a.push("i").var("i").push(1).op("add2").op("definelocal")
    a.push(True).iftrue("notify")
    a.label("original")
    a.push(0).var("this").push(original).op("callmethod").op("pop")
    return a


def fn_upgrade_description():
    """Create only the selected recipe's missing preview after a bag update.

    The original NPC builds previews only when opening the service. A newly
    upgraded piece may unlock another recipe without that output existing yet.
    Prices come from the NPC recipe, including zero-cost weapon upgrades.
    """
    a = Asm()
    a.push(0).var("this").member("visavisPan").push("fillContent").op("callmethod").op("pop")
    a.var("item").op("not").iftrue("done")
    a.push("upgrade").var("this").member("upgrade").op("definelocal")
    a.var("upgrade").op("not").iftrue("done")
    a.push("npc").var("upgrade").member("visavisID").push(1).var("upgrade").member("master")
    a.push("getPlayer").op("callmethod").op("definelocal")
    a.var("npc").op("not").iftrue("done")
    a.push("i", 0).op("definelocal")
    a.label("recipe")
    a.var("i").var("upgrade").member("neededList", "length").op("less2").op("not").iftrue("done")
    a.var("upgrade").member("neededList").var("i").op("getmember")
    a.var("item").member("typeID").op("equals2").op("not").iftrue("next")
    a.push("cost").var("npc").member("upgradeCosts").var("i").op("getmember").op("definelocal")
    a.var("cost").push(UNDEF).op("equals2").iftrue("next")
    a.push("type").var("upgrade").member("upgradedList").var("i").op("getmember").op("definelocal")
    a.var("type").push(UNDEF).op("equals2").iftrue("next")
    a.push("created", False).op("definelocal")
    a.label("search")
    a.push("previews").var("type").push(1).var("upgrade").member("visavisBag")
    a.push("getItemsByType").op("callmethod").op("definelocal")
    a.push("j", 0).op("definelocal")
    a.label("preview")
    a.var("j").var("previews").member("length").op("less2").op("not").iftrue("missing")
    a.push("after").var("previews").var("j").op("getmember").op("definelocal")
    a.var("after").member("tradeID").var("i").op("equals2").iftrue("show")
    a.push("j").var("j").push(1).op("add2").op("definelocal")
    a.push(True).iftrue("preview")
    a.label("missing")
    a.var("created").iftrue("next")
    a.push("created", True).op("definelocal")
    a.var("type").var("i").push(2).var("npc").push("createUpgradeItem").op("callmethod").op("pop")
    a.push(True).iftrue("search")
    a.label("show")
    # Supply the price before UpgradeItem.init reads _cost, even if the
    # output's static properties/art are still arriving asynchronously.
    a.var("after").member("item").push("cost").var("cost").op("setmember")
    a.var("after").var("item").push(2).var("this").push("createUpgradeItem").op("callmethod").op("pop")
    a.label("next")
    a.push("i").var("i").push(1).op("add2").op("definelocal")
    a.push(True).iftrue("recipe")
    a.label("done")
    a.push(0, 0, 2).var("this").member("visavisPan").push("setPosition").op("callmethod").op("pop")
    return a


def fn_quest_send_call():
    """Do not lose a read request when a scene filter temporarily rejects it."""
    a = Asm()
    a.push("cls").var("lol").member("core", "quests", "QuestInspector").op("definelocal")
    a.var("cls").member("callCount").var("cls").member("packageLength").op("less2").op("not").iftrue("out")
    a.push("queue").var("cls").member("callStack").op("definelocal")
    a.var("queue").member("length").op("not").iftrue("out")
    # Reserve the slot during Send's synchronous onSend dispatch as well.
    a.var("cls").push("callCount").var("cls").member("callCount").push(1).op("add2").op("setmember")
    a.var("queue").push(0).op("getmember").push(1).var("this").member("XMC").push("Send").op("callmethod").iftrue("sent")
    a.var("cls").push("callCount").var("cls").member("callCount").push(1).op("subtract").op("setmember")
    a.push(True).iftrue("out")
    a.label("sent")
    a.push(0).var("queue").push("shift").op("callmethod").op("pop")
    a.label("out")
    return a


def fn_quest_refresh_npcs():
    """Restart NPC reads with one timer; preserve pending reads and action acks."""
    a = Asm()
    a.var("this").member("updateTimerID").push(UNDEF).op("equals2").iftrue("refresh")
    a.var("this").member("updateTimerID").push(1, "clearInterval").op("callfunc").op("pop")
    a.label("refresh")
    a.var("this").push("updateTimerID", UNDEF).op("setmember")
    a.push(0).var("this").push("__questRefreshNPCOrig").op("callmethod").op("pop")
    return a


def fn_quest_filter_resume():
    """Resume pending reads after the connection's scene filter is updated."""
    a = Asm()
    a.push(0).var("this").push("__questFilterOrig").op("callmethod").op("pop")
    a.push("inspector").var("lol").member("core", "quests", "QuestInspector", "sInstance").op("definelocal")
    a.var("inspector").op("not").iftrue("out")
    a.push(0).var("inspector").push("sendCall").op("callmethod").op("pop")
    a.label("out")
    return a


def item_highlight_snapshot(a):
    """Keep actual hover/selection state, including hover on the info button."""
    a.push("highlight").var("this").member("bg_mc", "bg", "_currentframe").push(2).op("equals2").op("definelocal")
    a.var("this").member("toggled").op("not").iftrue("highlight_saved")
    a.push("highlight", True).op("definelocal")
    a.label("highlight_saved")


def item_highlight_restore(a):
    # Use the original setter so both the background and info button follow.
    a.var("highlight").push(1).var("this").push("__set__toggled_frame").op("callmethod").op("pop")


def fn_annotation_requirements_read():
    """Show declared spec zero in the existing row; leave bonuses untouched."""
    a = Asm()
    a.push("result").var("titleArr").var("arr").push(2).var("this").push("__requirementsReadOrig").op("callmethod").op("definelocal")
    a.var("this").member("item").op("not").iftrue("out")
    a.var("arr").op("not").iftrue("out")
    a.var("titleArr").var("this").member("specTitle").op("equals2").op("not").iftrue("out")
    a.var("arr").push("need_specs", 1).var("this").member("item").push("getProp").op("callmethod").op("equals2").op("not").iftrue("out")
    a.push("i", 0).op("definelocal")
    a.label("loop")
    a.var("i").var("arr").member("length").op("less2").op("not").iftrue("out")
    a.push("value").var("arr").var("i").op("getmember").op("definelocal")
    a.var("value").push(UNDEF).op("equals2").iftrue("next")
    a.var("value").push(0).op("equals2").op("not").iftrue("next")
    a.var("result").iftrue("append")
    a.push("result", "").op("definelocal")
    a.label("append")
    a.push("result").var("result").var("titleArr").var("i").op("getmember").op("add2").push(" 0\r").op("add2").op("definelocal")
    a.label("next")
    a.push("i").var("i").push(1).op("add2").op("definelocal")
    a.push(True).iftrue("loop")
    a.label("out")
    a.var("result").op("return")
    return a


def fn_item_info_refresh():
    """Rebuild the info button once per style change, retaining its handlers."""
    a = Asm()
    item_highlight_snapshot(a)
    a.var("this").member("__itemInfoBase").push(UNDEF).op("equals2").op("not").iftrue("base_saved")
    a.push("base", "info_btn").op("definelocal")
    for link in ("list_info_btn", "list_info_btn_gold", "list_info_btn_premium"):
        a.var("this").member("btnLinkID").push(link).op("equals2").iftrue("list")
    a.push(True).iftrue("save_base")
    a.label("list")
    a.push("base", "list_info_btn").op("definelocal")
    a.label("save_base")
    a.var("this").push("__itemInfoBase").var("base").op("setmember")
    a.label("base_saved")
    a.var("this").member("info_btn", "_name").push(UNDEF).op("equals2").iftrue("old_removed")
    a.push(0).var("this").member("info_btn").push("removeMovieClip").op("callmethod").op("pop")
    a.label("old_removed")
    a.var("this").push("btnLinkID").var("this").member("__itemInfoBase").op("setmember")
    a.push(0).var("this").push("__itemInfoAttachOrig").op("callmethod").op("pop")
    item_highlight_restore(a)
    return a


def fn_item_frame_refresh():
    """Refresh asynchronous item backgrounds only when their style changes."""
    a = Asm()
    a.var("obj").push(1).var("this").push("__itemFrameUpdateOrig").op("callmethod").op("pop")
    a.var("this").member("attachBackEnabled").op("not").iftrue("out")
    a.var("this").member("item").op("not").iftrue("out")
    a.var("this").member("bg_mc").op("not").iftrue("out")
    a.push("root").var("this").member("item", "rootID").op("definelocal")
    a.push("quest", "quest", 1).var("this").member("item").push("getProp").op("callmethod").op("definelocal")
    a.var("quest").op("not").iftrue("style")
    a.push("root").var("lol").member("core", "objects", "Item", "QUEST").op("definelocal")
    a.label("style")
    a.push("key").var("root").push(":").op("add2")
    a.push("premium", 1).var("this").member("item").push("getProp").op("callmethod").op("add2")
    a.push(":").op("add2")
    a.push("g_cost", 1).var("this").member("item").push("getProp").op("callmethod").op("not").op("not").op("add2").op("definelocal")
    a.var("key").var("this").member("__itemFrameStyle").op("equals2").iftrue("out")
    item_highlight_snapshot(a)
    a.var("root").push(1).var("this").push("attachBack").op("callmethod").op("pop")
    # Initial attachBtn is deferred by ExtItemContainer's constructor. If
    # already attached, recolor it now; otherwise let that deferred call run.
    a.var("this").member("info_btn", "_name").push(UNDEF).op("equals2").iftrue("no_button")
    a.push(0).var("this").push("attachBtn").op("callmethod").op("pop")
    a.label("no_button")
    item_highlight_restore(a)
    a.var("this").push("__itemFrameStyle").var("key").op("setmember")
    a.label("out")
    return a


def fn_action_cancel():
    """Clear only the old time bar; never touch cmdAck's FIFO or fire hooks."""
    a = Asm()
    a.push("p").var("obj").member("param").op("definelocal")
    a.push("id").var("p").member("id").op("definelocal")
    a.var("id").iftrue("position")
    a.push("id", 0).op("definelocal")
    a.label("position")
    a.var("p").member("pos").push(UNDEF).op("equals2").iftrue("aim")
    a.push("walker").var("id").push(1).var("this").push("getWalker").op("callmethod").op("definelocal")
    a.var("walker").op("not").iftrue("out")
    a.var("p").member("pos").push(1).var("walker").push("breakMove").op("callmethod").op("pop")
    # Location.movePlayer suppresses clicks matching finishPos. The old
    # destination is no longer pending after this authoritative stop.
    a.var("walker").push("finishPos").var("walker").member("numPos").op("setmember")
    for field, busy in (("prevNumPos", False), ("numPos", True)):
        a.var("walker").member(field).push(1).var("this").push("getCellFromNumber").op("callmethod")
        a.push("busy", busy).op("setmember")
    a.label("aim")
    a.var("p").member("stop_aim").op("not").iftrue("bar")
    a.push("type", "cancelAim", "id").var("id").push(2).op("initobject")
    a.push(1).var("this").push("dispatchEvent").op("callmethod").op("pop")
    a.label("bar")
    a.var("id").iftrue("out")
    a.var("p").member("release").op("not").iftrue("event")
    a.push(0).var("this").member("master", "gamer", "itemActivator").push("breakAction").op("callmethod").op("pop")
    a.label("event")
    # userMove has already cleared the bar and started the new route.
    # breakAction only releases the item latch; do not dispatch movement twice.
    a.var("p").member("moving").iftrue("out")
    a.push("type", "moveWalker", "id", 0, 2).op("initobject")
    a.push(1).var("this").push("dispatchEvent").op("callmethod").op("pop")
    a.label("out")
    return a


def fn_action_start():
    """Start the accepted medicine's bar after old-action cancellation."""
    a = Asm()
    a.push("item").var("obj").member("param", "heal_obj").push(1)
    a.var("_global").member("lol", "core", "objects", "ItemFactory")
    a.push("getItem").op("callmethod").op("definelocal")
    a.var("item").op("not").iftrue("out")
    a.push("type", "HEAL", "param").var("item")
    a.push("confirmed", True, "duration").var("obj").member("param", "duration")
    a.push(4).op("initobject")
    a.push(1).var("this").member("master", "gamer").push("dispatchEvent").op("callmethod").op("pop")
    a.label("out")
    return a


def fn_confirmed_heal_bar():
    """Local key presses must not replace a bar before server acceptance."""
    a = Asm()
    a.var("obj").member("confirmed").op("not").iftrue("out")
    a.var("obj").push(1).var("this").push("__confirmedHealOrig").op("callmethod").op("pop")
    a.var("obj").member("duration").op("not").iftrue("out")
    a.var("obj").member("duration").push(1).var("this").push("startTimeBar").op("callmethod").op("pop")
    a.label("out")
    return a


def fn_scene_cancel_aim():
    """Lower a cancelled aim without synthesizing a shot or changing motion."""
    a = Asm()
    a.push("walker").var("obj").member("id").push(1)
    a.var("this").push("getWalker").op("callmethod").op("definelocal")
    a.var("walker").op("not").iftrue("out")
    a.var("walker").member("behavior").push("fire_in").op("equals2").op("not").iftrue("out")
    a.var("walker").push("burstArr", 0).op("initarray").op("setmember")
    for field in ("fireCount", "__fireCount"):
        a.var("walker").push(field, 0).op("setmember")
    a.var("walker").push("behavior", "fire_out").op("setmember")
    a.label("out")
    return a


def fn_scene_action_listener(original, remove=False):
    a = Asm()
    if not remove:
        a.push(0).var("this").push(original).op("callmethod").op("pop")
    a.var("_global").member("__sceneCancelAim").var("this").push("cancelAim", 3)
    a.var("this").member("currentLocation")
    a.push("removeEventListener" if remove else "addEventListener").op("callmethod").op("pop")
    if remove:
        a.push(0).var("this").push(original).op("callmethod").op("pop")
    return a


def fn_action_use_ack():
    a = Asm()
    a.var("obj").push(1).var("this").push("__actionAckOrig").op("callmethod").op("pop")
    # Only one command remains in flight; after its ack the player may
    # replace the delayed effect instead of waiting for the old shot.
    a.var("this").push("coolDownBlock", False).op("setmember")
    # A refused swing cannot leave its target-specific AP exception armed.
    a.var("obj").member("param", "res").op("not").iftrue("out")
    a.var("this").push("__camelAPFree", False).op("setmember")
    a.var("this").push("__camelAPItem", UNDEF).op("setmember")
    a.label("out")
    return a


def fn_camel_mob_info():
    """Refresh the explicit server combat rule, independently of mob artwork."""
    a = Asm()
    a.var("obj").push(1).var("this").push("__camelMobInfoOrig").op("callmethod").op("pop")
    a.var("this").push("freeMeleeTarget").var("obj").member("param", "free_melee").push(1).op("equals2").op("setmember")
    return a


def fn_camel_strike():
    """Keep the free camel swing local to one accepted cold-weapon request."""
    a = Asm()
    a.push("blocked").var("this").member("coolDownBlock").op("definelocal")
    a.var("this").push("__camelStrikeFree", False).op("setmember")
    a.var("targetType").push(1).op("equals2").op("not").iftrue("original")
    a.push("item").var("this").member("gamer", "equipment", "primaryItem").op("definelocal")
    a.var("item").op("not").iftrue("original")
    # PersEquip's bare fist is also a MeleeWeapon, but has root FIST=-1.
    a.var("item").member("rootID").var("_global").member("lol", "core", "objects", "Item", "COLD_ARM").op("equals2").op("not").iftrue("original")
    a.var("item").member("__className").push("MeleeWeapon").op("equals2").op("not").iftrue("original")
    a.push("master").push(0).var("_global").member("lol", "core", "Master").push("getInstance").op("callmethod").op("definelocal")
    a.push("victim").var("target").push(1).var("master").push("getPlayer").op("callmethod").op("definelocal")
    a.var("victim").member("isMob").op("not").iftrue("original")
    a.var("victim").member("freeMeleeTarget").op("not").iftrue("original")
    a.var("this").push("__camelStrikeFree", True).op("setmember")
    a.label("original")
    a.var("target").var("targetType").push(2).var("this").push("__camelStrikeOrig").op("callmethod").op("pop")
    # Native useItem sets this latch only after XMC.Send accepts the request.
    # Do not replace the cost of a previous swing on a blocked/failed send.
    a.var("blocked").iftrue("out")
    a.var("this").member("coolDownBlock").op("not").iftrue("out")
    a.var("this").push("__camelAPFree").var("this").member("__camelStrikeFree").op("setmember")
    a.var("this").push("__camelAPItem").var("this").member("__usedItem").op("setmember")
    a.label("out")
    a.var("this").push("__camelStrikeFree", False).op("setmember")
    return a


def fn_camel_release_ap():
    """The hit/miss consumes one saved exception, never the next action's AP."""
    a = Asm()
    a.var("this").member("__camelAPFree").op("not").iftrue("original")
    a.var("this").member("useType").var("_global").member("lol", "core", "objects", "Item", "FIRE").op("equals2").op("not").iftrue("original")
    a.var("this").member("__usedItem").var("this").member("__camelAPItem").op("equals2").op("not").iftrue("original")
    a.var("this").push("__camelAPFree", False).op("setmember")
    a.var("this").push("__camelAPItem", UNDEF).op("setmember")
    a.var("this").push("penaltyAP", 1).op("setmember")
    a.push(True).iftrue("out")
    a.label("original")
    a.var("this").push("__camelAPFree", False).op("setmember")
    a.var("this").push("__camelAPItem", UNDEF).op("setmember")
    a.push(0).var("this").push("__camelReleaseAPOrig").op("callmethod").op("pop")
    a.label("out")
    return a


def fn_medicine_can_use():
    """Check the accepted action's AP without changing global item costs."""
    a = Asm()
    a.var("this").member("__camelStrikeFree").op("not").iftrue("medicine_check")
    a.var("this").member("useType").var("_global").member("lol", "core", "objects", "Item", "FIRE").op("equals2").op("not").iftrue("medicine_check")
    a.push(True).op("return")
    a.label("medicine_check")
    a.push("item").var("this").member("__usedItem").op("definelocal")
    a.var("item").op("not").iftrue("original")
    a.var("item").member("rootID").var("_global").member("lol", "core", "objects", "Item", "HEAL_ITEM").op("equals2").op("not").iftrue("original")
    for kind in ("USE_IDLE", "USE_TARGET"):
        a.var("this").member("useType").var("_global").member("lol", "core", "objects", "Item", kind).op("equals2").iftrue("medicine")
    a.push(True).iftrue("original")
    a.label("medicine")
    a.push(0).var("_global").member("lol", "core", "Master").push("getInstance").op("callmethod").member("currentLocation", "warStatus").op("not").iftrue("peace")
    a.var("this").member("gamer", "apManager", "ap")
    a.push(0).var("item").push("getAP").op("callmethod").op("less2").op("not").op("return")
    a.label("peace")
    a.push(True).op("return")
    a.label("original")
    a.push(0).var("this").push("__medicineCanUseOrig").op("callmethod").op("return")
    return a


def fn_action_listener(original, remove=False):
    a = Asm()
    if not remove:
        a.push(0).var("this").push(original).op("callmethod").op("pop")
    for event, handler in (("actionCancel", "__actionCancel"), ("actionStart", "__actionStart")):
        a.var("_global").member(handler).var("this").push(event, 3)
        a.var("this").member("XMC").push("removeEventListener" if remove else "addEventListener").op("callmethod").op("pop")
    if remove:
        a.push(0).var("this").push(original).op("callmethod").op("pop")
    return a


def training_enabled(training=None):
    """Build-time opt-in; disabled clients contain no range code or hooks."""
    return os.environ.get('LAVA_TRAINING_GROUND', '0') == '1' if training is None else training


def fn_clan_disconnect():
    """The wrapper's existing clan repair also belongs in standalone main.swf.

    Keep the same saved-method flag, so either loading path installs it once.
    Rebuild here because Master and ClanInspector can hear onClose in either
    order; changing onClose itself would strand its already bound listener.
    """
    a = Asm()
    a.push(0).var('this').push('rebornKill').op('callmethod').op('pop')
    a.var('lol').member('core', 'clans', 'ClanInspector').push('sInstance', UNDEF).op('setmember')
    a.push(0, 0).var('lol').member('core', 'Master').push('getInstance').op('callmethod')
    a.push('initClanInspector').op('callmethod').op('pop')
    return a


def injected(training=None):
    a = Asm()
    for name, fn, params in (
            ("__actionCancel", fn_action_cancel, ("obj",)),
            ("__actionStart", fn_action_start, ("obj",)),
            ("__sceneCancelAim", fn_scene_cancel_aim, ("obj",)),
            ("__quickMedPick", fn_quick_med_pick, ("equip", "entries", "resource")),
            ("__applyGameVolume", fn_apply_game_volume, ()),
            ("__wideDraw", fn_draw, ("bd", "host", "a", "d", "tx", "ty",
                                     "cx", "cy", "cw", "ch")),
            ("__wideFill", fn_fill, ("mc", "bd", "x0", "y0", "x1", "y1")),
            ("__wideStrip", fn_strip, ("host", "w", "h")),
            ("__wideCorner", fn_corner, ("host", "w", "h")),
            ("__wideSide", fn_side, ("host", "w", "h")),
            ("__wideChat", fn_chat, ("chat", "w")),
            ("__onlineRefresh", fn_online_refresh, ("ui",)),
            ("__onlinePanel", fn_online_panel, ("ui", "w")),
            ("__wideLocationBack", fn_location_back, ("ui", "w", "h")),
            ("__onlineArt", fn_online_art, ("host",)),
            ("__onlineToggle", fn_online_toggle, ("ui",)),
            ("__onlineUpdate", fn_online_update, ("ui",)),
            ("__onlineClose", fn_online_close, ("ui",)),
            ("__onlineForget", fn_online_forget, ("watch",)),
            ("__onlineWatch", fn_online_watch, ()),
            ("__onlineWatchMove", fn_online_watch_move, ()),
            ("__onlineCursor", fn_online_cursor, ("ui", "hidden")),
            ("__onlineNothing", Asm, ()),
            ("__onlinePick", fn_online_pick, ()),
            ("__onlineCross", fn_online_cross, ()),
            ("__onlineOver", lambda: fn_online_hover(True), ()),
            ("__onlineOut", lambda: fn_online_hover(False), ()),
            ("__onlineShow", fn_online_show, ("ui", "y")),
            ("__byeQuit", fn_bye_quit, ()),
            (MARK, fn_frame, ("ui", "w", "h"))):
        a.var("_global").push(name).function(params, fn()).op("setmember")
    wraps = (
        (("core", "clans", "ClanInspector"), "kill", "rebornKill",
         (), fn_clan_disconnect()),
        (("gpui", "UpgradeInterface"), "addDescription", "__upgradeDescriptionOrig",
         ("item",), fn_upgrade_description()),
        (("core", "quests", "QuestInspector"), "sendCall", "__questSendOrig",
         (), fn_quest_send_call()),
        (("core", "quests", "QuestInspector"), "requestAllNPC", "__questRefreshNPCOrig",
         (), fn_quest_refresh_npcs()),
        (("server", "filters", "FilterManager"), "changeState", "__questFilterOrig",
         (), fn_quest_filter_resume()),
        (("gpui", "Annotation"), "readArray", "__requirementsReadOrig",
         ("arr", "titleArr"), fn_annotation_requirements_read()),
        (("gpui", "ExtItemContainer"), "attachBtn", "__itemInfoAttachOrig",
         (), fn_item_info_refresh()),
        (("gpui", "ItemContainer"), "itemUpdate", "__itemFrameUpdateOrig",
         ("obj",), fn_item_frame_refresh()),
        (("gpui", "WeaponPan"), "healTimeBar", "__confirmedHealOrig",
         ("obj",), fn_confirmed_heal_bar()),
        (("core", "location", "DisplayLocScene"), "init", "__sceneActionInitOrig",
         (), fn_scene_action_listener("__sceneActionInitOrig")),
        (("core", "location", "DisplayLocScene"), "kill", "__sceneActionKillOrig",
         (), fn_scene_action_listener("__sceneActionKillOrig", remove=True)),
        (("core", "objects", "ItemActivator"), "useAck", "__actionAckOrig",
         ("obj",), fn_action_use_ack()),
        (("core", "objects", "ItemActivator"), "canUse", "__medicineCanUseOrig",
         (), fn_medicine_can_use()),
        (("core", "player", "Mob"), "userInfo", "__camelMobInfoOrig",
         ("obj",), fn_camel_mob_info()),
        (("core", "objects", "ItemActivator"), "strike", "__camelStrikeOrig",
         ("targetType", "target"), fn_camel_strike()),
        (("core", "objects", "ItemActivator"), "releaseAPCost", "__camelReleaseAPOrig",
         (), fn_camel_release_ap()),
        (("services", "HotKeyManager"), "onKeyDown", "__keysDownOrig",
         (), fn_hotkey_reconcile("__keysDownOrig")),
        (("services", "HotKeyManager"), "onKeyUp", "__keysUpOrig",
         (), fn_hotkey_reconcile("__keysUpOrig", releasing=True)),
        (("services", "HotKeyFilter"), "getFilter", "__panelFilterOrig",
         ("str",), fn_panel_hotkey_filter()),
        (("gpui", "LocationInterface"), "kill", "__panelTeardownOrig",
         (), fn_location_ui_teardown()),
        (("gpui", "GlobalMapInterface"), "killHotKey", "__globalKeysKillOrig",
         (), fn_global_hotkey_cleanup()),
        (("gpui", "CharInterface"), "kill", "__statsKillOrig",
         (), fn_panel_kill_pending("__statsKillOrig")),
        (("gpui", "TrainingInterface"), "kill", "__trainingKillOrig",
         (), fn_panel_kill_pending("__trainingKillOrig")),
        (("gpui", "EquipInterface"), "kill", "__equipKillOrig",
         (), fn_panel_kill_pending("__equipKillOrig")),
        (("sound", "SoundTLContainer"), "playSound", "__eventPlayOrig",
         (), fn_event_sound_play()),
        (("sound", "SoundManager"), "playSoundTrack", "__trackRequestOrig",
         ("name",), fn_track_request()),
        (("sound", "SoundManager"), "trackLoaded", "__trackLoadedOrig",
         ("obj",), fn_track_loaded()),
        (("sound", "SoundManager"), "musicVolume", "__musicVolumeOrig",
         ("vol",), fn_music_volume()),
        (("gpui", "SettingsInterface"), "dragSlider", "__gameSliderOrig",
         ("obj",), fn_game_volume_slider()),
        (("gpui", "SettingsInterface"), "setVolume", "__soundVolumeOrig",
         ("scroll", "value"), fn_sound_volume_setting()),
        (("core", "objects", "ItemFactory"), "initializeItem", "__weightStaticOrig",
         ("obj", "rootID"), fn_weight_item_info()),
        (("core", "objects", "ItemFactory"), "updateItemDI", "__weightDynamicOrig",
         ("obj",), fn_weight_item_info(dynamic=True)),
        (("core", "location", "Location"), "breakMv", "__walkRefuseOrig",
         ("obj",), fn_walk_refused()),
        (("core", "location", "Location"), "movePlayer", "__walkRequestOrig",
         ("cell", "spliceNum"), fn_walk_request()),
        (("core", "location", "Location"), "findPath", "__walkPathOrig",
         ("cell0", "cell1"), fn_walk_path()),
        (("core", "location", "Location"), "userMove", "__walkFrameOrig",
         ("obj",), fn_walk_frame()),
        (("core", "location", "DisplayLocScene"), "position", "__runPositionOrig",
         ("obj",), fn_run_position()),
        (("core", "location", "LocWalker"), "createMove", "__walkCreateOrig",
         ("_path",), fn_walk_create()),
        (("core", "location", "LocWalker"), "startMove", "__walkStartOrig",
         (), fn_walk_start()),
        (("core", "location", "LocWalker"), "moveDirectionInc", "__walkIncrementOrig",
         (), fn_walk_increment()),
        (("core", "location", "LocWalker"), "finishMove", "__walkFinishOrig",
         (), fn_walk_finish()),
        (("core", "location", "Location"), "faAim", "__aimPositionOrig",
         ("obj",), fn_aim_position()),
        (("core", "location", "Location"), "init", "__actionInitOrig",
         (), fn_action_listener("__actionInitOrig")),
        (("core", "location", "Location"), "kill", "__actionKillOrig",
         (), fn_action_listener("__actionKillOrig", remove=True)),
        (("core", "player", "PersEquip"), "useHealItem", "__quickHealOrig",
         (), fn_quick_med_use("healArr", "__quickHealOrig")),
        (("core", "player", "PersEquip"), "useEatItem", "__quickEatOrig",
         (), fn_quick_med_use("eatArr", "__quickEatOrig")),
        (("gpui", "view", "ExtViewFrame"), "boundOX", "__wideBoundXOrig",
         (), fn_location_bound("X")),
        (("gpui", "view", "ExtViewFrame"), "boundOY", "__wideBoundYOrig",
         (), fn_location_bound("Y")),
        (("core", "globmap", "DisplayLandscape"), "drawArea", "__mapScrollOrig",
         ("x", "y", "centerPers"), fn_map_scroll()),
        (("gpui", "RepairInterface"), "calcGoldCostFromAfroCost", "__repairGoldOrig",
         ("afro_cost",), fn_repair_gold()),
        (("core", "objects", "Item"), "getProp", "__repairGetPropOrig",
         ("prop",), fn_repair_cost()),
        (("core", "objects", "Item"), "initialize", "__repairInitializeOrig",
         ("obj",), fn_repair_initialize()),
        (("gpui", "EquipInterface"), "checkSkills", "__armorSkillsOrig",
         ("arr", "titleArr"), fn_armor_skills()),
        (("gpui", "LocationInterface"), "resizeStage", "__wideOrig",
         ("obj",), fn_wrapper(MARK)),
        (("gpui", "LocationInterface"), "goToForum", "__siteForumOrig",
         (), fn_open_forum()),
        (("gpui", "GlobalMapInterface"), "goToForum", "__siteForumOrig",
         (), fn_open_forum()),
        (("gpui", "HelpDropList"), "forum", "__siteForumOrig",
         (), fn_open_forum(close_menu=True)),
        (("gpui", "LocationInterface"), "showTooltip", "__siteTooltipOrig",
         (), fn_no_gold_tooltip()),
        (("gpui", "GlobalMapInterface"), "showTooltip", "__siteTooltipOrig",
         (), fn_no_gold_tooltip()),
        (("gpui", "EquipInterface"), "init", "__siteSkinInitOrig",
         (), fn_site_hide("__siteSkinInitOrig", (), ("changeSkin_btn",))),
        (("gpui", "EquipInterface"), "showSkinPage", "__siteSkinOrig",
         # TODO(next release): add in-game skin selection with server-side
         # validation and an agreed price. Keep the old web handler disabled.
         (), fn_site_nothing()),
        (("gpui", "LocationInterface"), "goToUserPage", "__siteLocalProfileOrig",
         (), fn_site_nothing()),
        (("gpui", "GlobalMapInterface"), "goToUserPage", "__siteGlobalProfileOrig",
         (), fn_site_nothing()),
        (("gpui", "HelpDropList"), "init", "__siteHelpInitOrig",
         (), fn_site_hide("__siteHelpInitOrig", (), ("support_btn", "faq_btn"))),
        (("gpui", "HelpDropList"), "support", "__siteHelpSupportOrig",
         (), fn_site_nothing()),
        (("gpui", "HelpDropList"), "faq", "__siteHelpFaqOrig",
         (), fn_site_nothing()),
        (("gpui", "EnterGameInterface"), "init", "__siteLoginInitOrig",
         # Account recovery/registration remain in the launcher's login panel:
         # Launcher.cs opens REGISTER_URL and SITE + "/?forgot=1". These
         # Flash buttons are legacy lava-online.ru handlers, not that flow.
         (), fn_site_hide("__siteLoginInitOrig", (), ("lostPassw_btn", "registration_btn", "support_btn", "i_have_problem_btn"))),
        (("gpui", "EnterGameInterface"), "lostPassw", "__siteLostPasswordOrig",
         (), fn_site_nothing()),
        (("gpui", "EnterGameInterface"), "registrtion", "__siteRegistrationOrig",
         (), fn_site_nothing()),
        (("gpui", "EnterGameInterface"), "haveProblem", "__siteConnectionHelpOrig",
         (), fn_site_nothing()),
        (("gpui", "EnterGameInterface"), "support", "__siteLoginSupportOrig",
         (), fn_site_nothing()),
        (("core", "quests", "Quest"), "parseString", "__siteQuestTextOrig",
         ("strIn",), fn_site_quest_text()),
        (("display", "SpriteFocusManager"), "clickContext", "__siteContextOrig",
         ("obj",), fn_site_context()),
        (("gpui", "BankInterface"), "init", "__siteBankInitOrig",
         (), fn_site_hide("__siteBankInitOrig", (), ("addGold_btn",))),
        (("gpui", "BankInterface"), "addGold", "__siteBankGoldOrig",
         (), fn_site_nothing()),
        (("gpui", "TradeInterface"), "init", "__siteTradeInitOrig",
         (), fn_site_hide("__siteTradeInitOrig", (), ("addGold_btn",))),
        (("gpui", "TradeInterface"), "goToUserPage", "__siteTradeGoldOrig",
         (), fn_site_nothing()),
        (("gpui", "GoldToAfroInterface"), "init", "__siteExchangeInitOrig",
         (), fn_site_hide("__siteExchangeInitOrig", (), ("addGold_btn",))),
        (("gpui", "GoldToAfroInterface"), "addGold", "__siteExchangeGoldOrig",
         (), fn_site_nothing()),
        (("gpui", "RegenerationInterface"), "init", "__siteRegenInitOrig",
         (), fn_site_hide("__siteRegenInitOrig", (), ("addMoney_btn", "addMoney_txt"))),
        (("gpui", "RegenerationInterface"), "uiUpd", "__siteRegenUpdOrig",
         (), fn_site_hide("__siteRegenUpdOrig", (), ("addMoney_btn", "addMoney_txt"))),
        (("gpui", "RegenerationInterface"), "addMoney", "__siteRegenMoneyOrig",
         (), fn_site_nothing()),
        (("gpui", "LocationInterface"), "showGoldMessage", "__siteGoldMessageOrig",
         ("str",), fn_site_nothing()),
        (("gpui", "GlobalMapInterface"), "resizeStage", "__wideOrig",
         ("obj",), fn_wrapper(MARK)),
        # wraps the wrapper above: frame first, then the map drawn for it
        (("gpui", "GlobalMapInterface"), "resizeStage", "__mapResizeOrig",
         ("obj",), fn_map_resize()),
        (("services", "ChatPan"), "resizeStage", "__wideOrig",
         ("obj",), fn_wrapper("__wideChat")),
        (("services", "SpecSkillMessages"), "init", "__wideOrig",
         (), fn_messages()),
        (("core", "player", "PersAttributes"), "rp_info", "__progressInfoOrig",
         ("obj",), fn_progress_snapshot()),
        (("core", "player", "PersAttributes"), "rp_info", "__weightInfoOrig",
         ("obj",), fn_weight_snapshot()),
        (("core", "player", "Attendance"), "init", "__residenceHomeOrig",
         ("id",), fn_residence_home_label()),
        (("core", "player", "Rent"), "getTransport", "__residenceRequestOrig",
         ("typeID","day"), fn_residence_rent_request()),
        (("core", "player", "Rent"), "getTransportAck", "__residenceRentAckOrig",
         ("obj",), fn_residence_rent_ack()),
        (("core", "player", "Gamer"), "userInfo", "__residencePlayerOrig",
         ("obj",), fn_residence_player_info()),
        (("core", "player", "PersAttributes"), "rp_info", "__residenceInfoOrig",
         ("obj",), fn_residence_snapshot()),
        (("core", "quests", "QuestInspector"), "takeQuest", "__residenceTakeOrig",
         ("questTask","objIdx"), fn_residence_take()),
        (("server", "XMLConnection"), "Send", "__residenceSendOrig",
         ("mess",), fn_residence_send()),
        (("gpui", "TransRentInterface"), "printTxt", "__residencePrintOrig",
         (), fn_residence_rent_print()),
        (("gpui", "TransRentInterface"), "getTransport", "__residenceRentOrig",
         (), fn_residence_rent_get()),
        (("gpui", "WeightPan"), "calcMaxWeight", "__weightLimitOrig",
         (), fn_weight_limit()),
        (("gpui", "WeightPan"), "getMaxWeight", "__weightGetOrig",
         (), fn_weight_get()),
        (("core", "player", "NPC"), "userInfo", "__wideOrig",
         ("obj",), fn_services()),
        (("core", "player", "Attendance"), "cmdAck", "__wideOrig",
         ("obj",), fn_home_ack()),
        (("server", "XMLConnection"), "Send", "__onlineSendOrig",
         ("mess",), fn_online_send()),
        (("server", "XMLConnection"), "sendNotification", "__onlineNotifyOrig",
         ("cmd",), fn_online_notification()),
        (("core", "Session"), "kickban", "__byeKickOrig",
         ("obj",), fn_bye_kick()),
        (("core", "Master"), "onClose", "__byeOrig",
         (), fn_bye_close()),
        (("core", "location", "CursorManager"), "removeFocus", "__corpseFocusOrig",
         ("targ",), fn_corpse_focus()),
        (("core", "location", "DisplayLocScene"), "dead", "__corpseDeadOrig",
         ("obj",), fn_corpse_dead()),
        (("core", "location", "Location"), "lch", "__corpseLocationOrig",
         ("obj",), fn_corpse_location()),
        (("core", "location", "Location"), "removePlayer", "__corpseRemoveOrig",
         ("id",), fn_corpse_remove()),
        (("gpui", "LocationInterface"), "init", "__subInitOrig",
         (), fn_sublocation_init()),
        (("gpui", "LocationInterface"), "toGlobal", "__subGlobalOrig",
         (), fn_sublocation_global()),
    )
    from chat_tabs import patches
    private_tabs = patches(Asm, UNDEF)
    for name, params, body in private_tabs["globals"]:
        a.var("_global").push(name).function(params, body).op("setmember")
    wraps += private_tabs["wraps"]
    if training_enabled(training):
        from training_ground_client import patches as training_patches
        feature = training_patches(Asm, UNDEF)
        for name, params, body in feature['bootstrap']:
            a.var('_global').push(name).function(params, body).op('setmember')
        # Private model/UI wrappers wait for an accepted types frame.
        wraps += feature['wraps']
    from reflash_client import patches as reflash_patches
    reflash = reflash_patches(Asm, UNDEF)
    for name, params, body in reflash['globals']:
        a.var('_global').push(name).function(params, body).op('setmember')
    wraps += reflash['wraps']
    from combat_client import patches as battle_patches
    battle = battle_patches(Asm, UNDEF, training=training_enabled(training))
    for name, params, body in battle['globals']:
        a.var('_global').push(name).function(params, body).op('setmember')
    wraps += battle['wraps']
    from spec_access_client import patches as spec_access_patches
    spec_access = spec_access_patches(Asm, UNDEF)
    for name, params, body in spec_access['globals']:
        a.var('_global').push(name).function(params, body).op('setmember')
    wraps += spec_access['wraps']
    from bank_client import patches as bank_patches
    bank = bank_patches(Asm, UNDEF)
    for name, params, body in bank['globals']:
        a.var('_global').push(name).function(params, body).op('setmember')
    wraps += bank['wraps']
    from loot_controls_client import patches as loot_patches
    loot = loot_patches(Asm, UNDEF)
    for name, params, body in loot['globals']:
        a.var('_global').push(name).function(params, body).op('setmember')
    wraps += loot['wraps']
    from client_lifecycle import patches as lifecycle_patches
    from bitmap_cache import patches as bitmap_cache_patches
    bitmap_cache = bitmap_cache_patches(Asm, UNDEF)
    for name, params, body in bitmap_cache['globals']:
        a.var('_global').push(name).function(params, body).op('setmember')
    wraps += bitmap_cache['wraps']
    lifecycle = lifecycle_patches(Asm, UNDEF)
    for name, params, body in lifecycle['globals']:
        a.var('_global').push(name).function(params, body).op('setmember')
    wraps += lifecycle['wraps']
    from effects_client import patches as effect_patches
    wraps += effect_patches(Asm, UNDEF)['wraps']
    from globalmap_client import patches as globalmap_patches
    motion = globalmap_patches(Asm, UNDEF)
    for name, params, body in motion['globals']:
        a.var('_global').push(name).function(params, body).op('setmember')
    wraps += motion['wraps']
    from trophy_client import patches as trophy_patches
    trophy = trophy_patches(Asm, UNDEF)
    for name, params, body in trophy['globals']:
        a.var('_global').push(name).function(params, body).op('setmember')
    wraps += trophy['wraps']
    from combat_report_client import patches as report_patches
    reports = report_patches(Asm, UNDEF)
    for name, params, body in reports['globals']:
        a.var('_global').push(name).function(params, body).op('setmember')
    wraps += reports['wraps']
    a.push(0).var('_global').push('__lcInstallTimeout').op('callmethod').op('pop')
    from chat_render import patches as chat_render_patches
    wraps += chat_render_patches(Asm, UNDEF)['wraps']
    from chat_history import patches as history_patches
    history = history_patches(Asm, UNDEF)
    for name, params, body in history["globals"]:
        a.var("_global").push(name).function(params, body).op("setmember")
    wraps += history["wraps"]
    from private_chat_tooltips import patches as tooltip_patches
    nickname_hints = tooltip_patches(Asm, UNDEF)
    for name, params, body in nickname_hints["globals"]:
        a.var("_global").push(name).function(params, body).op("setmember")
    wraps += nickname_hints["wraps"]
    from private_chat_close import patches as close_patches
    closable_chats = close_patches(Asm, UNDEF)
    for name, params, body in closable_chats["globals"]:
        a.var("_global").push(name).function(params, body).op("setmember")
    wraps += closable_chats["wraps"]
    from mortimer_trade_client import patches as mortimer_patches
    gold_buyback = mortimer_patches(Asm, UNDEF)
    for name, params, body in gold_buyback["globals"]:
        a.var("_global").push(name).function(params, body).op("setmember")
    wraps += gold_buyback["wraps"]
    from gold_commerce_client import patches as commerce_patches
    commerce = commerce_patches(Asm, UNDEF)
    for name, params, body in commerce["globals"]:
        a.var("_global").push(name).function(params, body).op("setmember")
    wraps += commerce["wraps"]
    from blacklist_client import patches as blacklist_patches
    blacklist = blacklist_patches(Asm, UNDEF)
    for name, params, body in blacklist['globals']:
        a.var('_global').push(name).function(params, body).op('setmember')
    for name, params, body in blacklist['methods']:
        a.var('lol').member('gpui', 'SettingsInterface', 'prototype').push(name)
        a.function(params, body).op('setmember')
    wraps += blacklist['wraps']
    from quest_xp_client import patches as quest_xp_patches
    wraps += quest_xp_patches(Asm, UNDEF)['wraps']
    from inventory_controls_client import patches as inventory_controls_patches
    inventory_controls = inventory_controls_patches(Asm, UNDEF)
    for name, params, body in inventory_controls['globals']:
        a.var('_global').push(name).function(params, body).op('setmember')
    wraps += inventory_controls['wraps']

    from string_preload_client import patches as string_preload_patches
    wraps += string_preload_patches(Asm, UNDEF)
    from inventory_layout_client import patches as inventory_layout_patches
    wraps += inventory_layout_patches(Asm, UNDEF)['wraps']
    from inventory_groups_client import patches as inventory_group_patches
    inventory_groups = inventory_group_patches(Asm, UNDEF)
    for name, params, body in inventory_groups['globals']:
        a.var('_global').push(name).function(params, body).op('setmember')
    wraps += inventory_groups['wraps']
    from quest_window_client import patches as quest_window_patches
    wraps += quest_window_patches(Asm, UNDEF)['wraps']
    from eden_inventory_client import patches as eden_inventory_patches
    wraps += eden_inventory_patches(Asm, UNDEF)['wraps']
    from dead_loading_client import patches as dead_loading_patches
    wraps += dead_loading_patches(Asm, UNDEF)['wraps']
    from restore_price_client import patches as restore_patches
    restoration = restore_patches(Asm, UNDEF)
    for name, params, body in restoration["globals"]:
        a.var("_global").push(name).function(params, body).op("setmember")
    wraps += restoration["wraps"]
    from stat_breakdown_client import patches as stat_breakdown_patches
    breakdown = stat_breakdown_patches(Asm, UNDEF)
    for name, params, body in breakdown['globals']:
        a.var('_global').push(name).function(params, body).op('setmember')
    wraps += breakdown['wraps']
    for method in ("increase_skill_func", "increase_level_func",
                   "increase_spec_func", "increase_spec_level_func"):
        keep = "__progress_" + method
        wraps += ((("core", "player", "PersAttributes"), method, keep,
                   ("obj",), fn_progress_event(keep)),)
    for path, method, keep, params, body in wraps:
        cls = path[-1]
        # keep too: a method wrapped twice needs two labels
        skip = "skip_%s_%s_%s" % (cls, method, keep)
        pvar = "__wideP" + cls
        # var P = lol.<path>.prototype; wrap P[method] once, keeping the
        # original under P[keep]
        a.push(pvar).var("lol").member(*path).member("prototype").op("definelocal")
        a.var(pvar).push(UNDEF).op("equals2").iftrue(skip)
        a.var(pvar).push(keep).op("getmember").push(UNDEF).op("equals2")
        a.op("not").iftrue(skip)
        a.var(pvar).push(keep).var(pvar).push(method).op("getmember").op("setmember")
        a.var(pvar).push(method).function(params, body).op("setmember")
        a.label(skip)
    # SourceLibrary.create is static, unlike the prototype methods above.
    a.push("__wideLibrary").var("lol").member("display", "SourceLibrary").op("definelocal")
    a.var("__wideLibrary").push(UNDEF).op("equals2").iftrue("library_done")
    a.var("__wideLibrary").member("__wideCreateOrig").push(UNDEF).op("equals2")
    a.op("not").iftrue("library_done")
    a.var("__wideLibrary").push("__wideCreateOrig").var("__wideLibrary").member("create").op("setmember")
    a.var("__wideLibrary").push("create").function((), fn_source_library()).op("setmember")
    a.label("library_done")
    # So is SceneShifter.locationScene.
    a.push("__wideShifter").var("lol").member("core", "SceneShifter").op("definelocal")
    a.var("__wideShifter").push(UNDEF).op("equals2").iftrue("scene_done")
    a.var("__wideShifter").member("__wideSceneOrig").push(UNDEF).op("equals2")
    a.op("not").iftrue("scene_done")
    a.var("__wideShifter").push("__wideSceneOrig").var("__wideShifter").member("locationScene").op("setmember")
    a.var("__wideShifter").push("locationScene").function((), fn_location_scene()).op("setmember")
    a.label("scene_done")
    # The right-click menu without the old site's item (patch 9): the first
    # frame set it up before this code runs.
    a.var("_level0").member("menu").push("customItems", 0).op("initarray").op("setmember")
    a.var('_root').push('onLava').function((), fn_site_nothing()).op('setmember')
    a.op("end")
    return a.assemble()


def without_online_art(tags):
    """Remove only our own exports and what they define, when repatching."""
    out = list(tags)
    for name in [ONLINE_BITMAP, *ONLINE_OLD_BITMAPS] + [n for n, _ in LIST_ART]:
        name = name.encode() + b"\0"
        exports = [t for t in out if t[0] == 56 and t[1][:2] == b"\1\0"
                   and t[1][4:] == name]
        if len(exports) > 1:
            raise ValueError("duplicate export %r" % name)
        if not exports:
            continue
        ident = exports[0][1][2:4]
        out = [t for t in out if t != exports[0]
               and not (t[0] in (21, 39) and t[1][:2] == ident)]
    return out


def png_pixels(png):
    """8-bit RGBA PNG -> (width, height, rows of RGBA bytes); no PIL here."""
    if png[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    at, data, head = 8, b"", None
    while at < len(png):
        size, kind = struct.unpack_from(">I4s", png, at)
        body = png[at + 8:at + 8 + size]
        if kind == b"IHDR":
            head = struct.unpack(">IIBBBBB", body)
        elif kind == b"IDAT":
            data += body
        at += 12 + size
    width, height, depth, colour, _, _, interlace = head
    if (depth, colour, interlace) != (8, 6, 0):
        raise ValueError("online panel must be 8-bit RGBA, not interlaced")
    raw, stride, rows, prev = zlib.decompress(data), width * 4, [], bytearray(width * 4)
    for y in range(height):
        kind, line = raw[y * (stride + 1)], bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
        for i in range(stride):
            left = line[i - 4] if i >= 4 else 0
            up, corner = prev[i], (prev[i - 4] if i >= 4 else 0)
            if kind == 1:
                line[i] = (line[i] + left) & 255
            elif kind == 2:
                line[i] = (line[i] + up) & 255
            elif kind == 3:
                line[i] = (line[i] + (left + up) // 2) & 255
            elif kind == 4:
                p = left + up - corner
                pa, pb, pc = abs(p - left), abs(p - up), abs(p - corner)
                line[i] = (line[i] + (left if pa <= pb and pa <= pc else up if pb <= pc else corner)) & 255
        rows.append(line)
        prev = line
    return width, height, rows


def online_icon():
    """The people icon out of the counter's PNG, its plate made transparent.

    The pixels are the PNG's own; only the alpha is new, from how far each
    one stands out of the dark plate, so the icon keeps its soft edges and
    does not carry a square of the old plate onto the new one."""
    width, height, rows = png_pixels(ONLINE_ASSET.read_bytes())
    if (width, height) != (ONLINE_WIDTH, 28):
        raise ValueError("online panel must be a 76x28 PNG")
    x0, y0, w, h = ONLINE_ICON
    raw = b""
    for y in range(y0, y0 + h):
        line = bytearray(b"\0")
        for x in range(x0, x0 + w):
            r, g, b, alpha = rows[y][x * 4:x * 4 + 4]
            light = (r + g + b) // 3
            alpha = alpha * max(0, min(95, light - 55)) // 95
            line += bytes((r, g, b, alpha))
        raw += line

    def chunk(kind, body):
        return (struct.pack(">I", len(body)) + kind + body
                + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def online_art(tags):
    """PNG in DefineBitsJPEG2 (Flash 8+), exported for BitmapData.loadBitmap."""
    definitions = {2, 6, 7, 10, 11, 14, 20, 21, 22, 32, 33, 34, 35, 36,
                   37, 39, 46, 48, 60, 75, 83, 84, 87, 90, 91}
    used = set()

    def collect(items):
        for code, payload, _ in items:
            if code in definitions:
                used.add(struct.unpack_from("<H", payload)[0])
            if code == 39:
                # A sprite's tag stream follows its ID and frame count.
                collect(split_tags(b"\x08\0\0\0\0\0" + payload[4:]))

    collect(tags)
    ident = next(i for i in range(1, 65536) if i not in used)
    used.add(ident)
    bitmap = (21, struct.pack("<H", ident) + online_icon(), True)
    export = (56, struct.pack("<HH", 1, ident) + ONLINE_BITMAP.encode() + b"\0", False)
    return [bitmap, export] + online_list_art(tags, used)


def modal_cleanup(tags):
    # modeBackground registers both callbacks directly in its first frame.
    # Its parent can disappear without ever calling closeWindow.
    ids = {payload[2:4] for code, payload, _ in tags if code == 56
           and payload[:2] == b"\x01\0" and payload[4:] == b"modeBackground\0"}
    for i, (code, payload, long_header) in enumerate(tags):
        if code != 39 or payload[:2] not in ids:
            continue
        frames = split_tags(b"\x08\0\0\0\0\0" + payload[4:])
        a = Asm()
        a.var("this").push("__lcRemoveOrig").var("this").member("removeMovieClip").op("setmember")
        for event, helper in (("removeMovieClip", "__lcModalRemove"), ("onUnload", "__lcModalUnload")):
            a.var("this").push(event).var("_global").member(helper).op("setmember")
        hook = a.assemble()
        frames = [t for t in frames if not (t[0] == 12 and b"__lcModalUnload" in t[1])]
        at = next(k for k, t in enumerate(frames) if t[0] == 1)
        frames.insert(at, (12, hook + b"\0", True))
        tags[i] = (code, join_tags(payload[:4], frames), long_header)


def inject(tags, training=None):
    """Put the DoAction before the first ShowFrame, replacing an earlier one."""
    tags = [t for t in tags if not (t[0] == 12 and MARK.encode() in t[1])]
    tags = without_online_art(tags)
    modal_cleanup(tags)
    from reflash_art import without_artwork as without_reflash_artwork
    tags = without_reflash_artwork(tags)
    from chat_tabs import artwork as private_tab_artwork
    tags = private_tab_artwork(tags)
    from reflash_art import artwork as reflash_artwork
    tags = reflash_artwork(tags)
    from blacklist_client import artwork as blacklist_artwork
    tags = blacklist_artwork(tags)
    from restore_price_client import artwork as restore_artwork
    tags = restore_artwork(tags)
    at = next(k for k, t in enumerate(tags) if t[0] == 1)
    tags[at:at] = online_art(tags) + [(12, injected(training), True)]
    return tags


# --- reading it back --------------------------------------------------------

def disassemble(code):
    """Opcode names in order, descending into function bodies."""
    names = {v: k for k, v in OPS.items()}
    names.update({0x96: "push", 0x9B: "function", 0x9D: "iftrue", 0x83: "geturl"})
    out, i = [], 0
    while i < len(code):
        op = code[i]
        if op < 0x80:
            out.append(names.get(op, "0x%02X" % op))
            i += 1
            continue
        (ln,) = struct.unpack_from("<H", code, i + 1)
        out.append(names.get(op, "0x%02X" % op))
        i += 3 + ln                  # a function body simply follows inline
    return out


def verify(path, max_w, max_h, training=None):
    _, body = read_swf(path)
    tags = split_tags(body)
    mine = [t[1] for t in tags if t[0] == 12 and MARK.encode() in t[1]]
    if len(mine) != 1:
        raise SystemExit("verify: expected one injected DoAction, found %d" % len(mine))
    if mine[0] != injected(training):
        raise SystemExit("verify: the DoAction in the file is not the one assembled")
    if inject(tags, training) != tags:
        raise SystemExit("verify: online artwork is missing, changed or duplicated")
    ops = disassemble(mine[0])
    unknown = [o for o in ops if o.startswith("0x")]
    if unknown:
        raise SystemExit("verify: opcodes nobody here meant: %s" % unknown)
    first_show = next(k for k, t in enumerate(tags) if t[0] == 1)
    pos = next(k for k, t in enumerate(tags) if t[0] == 12 and MARK.encode() in t[1])
    if pos != first_show - 1:
        raise SystemExit("verify: the DoAction is not the last tag of frame 1")
    ceiling = patch_ceiling(list(tags), max_w, max_h)
    for name, (old, new_value) in ceiling.items():
        if old != new_value:
            raise SystemExit("verify: %s is %d, wanted %d" % (name, old, new_value))
    return len(ops), len(mine[0])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("src")
    ap.add_argument("dst", nargs="?")
    ap.add_argument("--max", default="3840x2160",
                    help="layout ceiling, WxH (the client ships 1280x1024)")
    ap.add_argument("--check", action="store_true",
                    help="only report what the file already carries")
    ap.add_argument('--training', action=argparse.BooleanOptionalAction, default=None,
                    help='include the range client (default: LAVA_TRAINING_GROUND=1 only)')
    args = ap.parse_args(argv)
    max_w, max_h = (int(v) for v in args.max.lower().split("x"))

    version, body = read_swf(args.src)
    tags = split_tags(body)
    if args.check:
        before = patch_ceiling(list(tags), 0, 0)
        has = any(t[0] == 12 and MARK.encode() in t[1] for t in tags)
        print("ceiling %dx%d, frame tiling %s" % (
            before["maxW"][0], before["maxH"][0], "present" if has else "absent"))
        return 0
    if not args.dst:
        ap.error("an output path is needed")

    ceiling = patch_ceiling(tags, max_w, max_h)
    tags = inject(tags, args.training)
    write_swf(args.dst, version, join_tags(body[:header_len(body)], tags))
    count, size = verify(args.dst, max_w, max_h, args.training)
    for name, (old, new_value) in sorted(ceiling.items()):
        print("%s: %d -> %d" % (name, old, new_value))
    print("frame tiling: %d actions, %d bytes, read back and matched" % (count, size))
    return 0


if __name__ == "__main__":
    sys.exit(main())
