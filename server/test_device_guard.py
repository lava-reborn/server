"""Single-account-per-device guard, single active char per account, eviction and whitelist."""
import os
import subprocess
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
os.environ["LAVA_DB"] = os.path.join(tempfile.mkdtemp(prefix="lava_guard_"), "guard.sqlite")
os.environ["LAVA_DB_URL"] = ""
os.environ["LAVA_POLICY_PORT"] = "0"

sys.path.insert(0, HERE)
import accounts  # noqa: E402
import clans  # noqa: E402
import device_guard  # noqa: E402
import party  # noqa: E402
import rooms  # noqa: E402
import server  # noqa: E402
import storage  # noqa: E402
from protocol import decode  # noqa: E402
from testkit import run_cases  # noqa: E402

DEV_A = "0123456789abcdef0123456789abcdef"
DEV_B = "fedcba9876543210fedcba9876543210"


class Writer:
    def __init__(self):
        self.frames = []
        self.closed = False

    def write(self, data):
        self.frames.append(decode(data[:-1].decode("utf-8")))

    def close(self):
        self.closed = True


class DeviceGuardCases(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.store = accounts.Store(":memory:")
        self.online = rooms.Directory()
        self.gmap = rooms.GlobalMapRoom(server.VIEW_RADIUS)
        self.policy = device_guard.Policy.from_env({
            "LAVA_SINGLE_ACCOUNT_PER_DEVICE": "1",
            "LAVA_TRUSTED_GATEWAYS": "127.0.0.1/32,172.16.0.0/12",
        })
        self.patches = [patch.object(server, name, value) for name, value in (
            ("STORE", self.store),
            ("ONLINE", self.online),
            ("GMAP", self.gmap),
            ("ROOMS", rooms.Rooms(server.MOB_TYPES)),
            ("PARTIES", party.Parties(self.online)),
            ("CLANS", clans.Clans(self.store, self.online, self.gmap)),
            ("DEVICE_GUARD", self.policy),
            # Authentication/eviction fixture; presence has its own regressions.
            ("COMBAT_LINGER", 0),
        )]
        for item in self.patches:
            item.start()
        self.sessions = []

    async def asyncTearDown(self):
        for sess in self.sessions:
            sess.close(force=True)
        for item in reversed(self.patches):
            item.stop()
        self.store.close()

    def _register_with_char(self, login, char_name):
        self.store.register(login, "secret")
        sess = self._connect(("127.0.0.1", 40000 + len(self.sessions)))
        sess.handle("hello", {"minor": 2, "major": 0})
        sess.handle("login", {"hash": accounts.credential(login, "secret")})
        sess.handle("newPers", {"res": 1, "sex": 0, "name": char_name})
        sess.close(force=True)

    def _connect(self, peer):
        sess = server.Session(Writer(), peer)
        self.sessions.append(sess)
        return sess

    def _enter(self, login, peer, *, hello_extra=None, slot=0):
        sess = self._connect(peer)
        hello = {"minor": 2, "major": 0}
        if hello_extra:
            hello.update(hello_extra)
        sess.handle("hello", hello)
        sess.handle("login", {"hash": accounts.credential(login, "secret")})
        sess.writer.frames.clear()
        sess.handle("selPers", {"num": slot})
        return sess

    async def test_account_allows_multiple_characters_but_only_one_active_at_a_time(self):
        self.store.register("solo", "secret")
        s1 = self._connect(("203.0.113.10", 50001))
        s1.handle("hello", {"minor": 2, "major": 0})
        s1.handle("login", {"hash": accounts.credential("solo", "secret")})
        s1.writer.frames.clear()
        s1.handle("newPers", {"res": 1, "sex": 0, "name": "SoloOne"})
        self.assertEqual(s1.writer.frames, [("cmdAck", {"res": 0})])
        s1.handle("actPlayer", {})
        self.assertFalse(s1.closed)

        # Creating a second character on the same account is allowed; activating it evicts the first.
        s2 = self._connect(("198.51.100.20", 50002))
        s2.handle("hello", {"minor": 2, "major": 0})
        s2.handle("login", {"hash": accounts.credential("solo", "secret")})
        s2.writer.frames.clear()
        s2.handle("newPers", {"res": 1, "sex": 0, "name": "SoloTwo"})
        self.assertEqual(s2.writer.frames, [("cmdAck", {"res": 0})])
        self.assertEqual(len(self.store.characters(s2.account["id"])), 2)
        self.assertFalse(s1.closed)

        s1.writer.frames.clear()
        s2.handle("actPlayer", {})
        self.assertTrue(s1.closed)
        self.assertIn(("sessionReplaced", {"reason": "other_device"}), s1.writer.frames)
        self.assertFalse(s2.closed)
        self.assertNotIn(s1.char_id, self.online.by_char)
        self.assertIs(self.online.by_char.get(s2.char_id), s2)

        # Selecting the first character again via selPers evicts the second character.
        s2.writer.frames.clear()
        s3 = self._enter("solo", ("203.0.113.10", 50003), slot=0)
        self.assertTrue(s2.closed)
        self.assertIn(("sessionReplaced", {"reason": "other_device"}), s2.writer.frames)
        self.assertFalse(s3.closed)
        self.assertNotIn(s2.char_id, self.online.by_char)
        self.assertIs(self.online.by_char.get(s3.char_id), s3)

    async def test_trusted_gateway_hello_and_anti_spoofing(self):
        # From a trusted gateway IP, client_ip and device are accepted.
        web = self._connect(("172.17.0.2", 50010))
        web.handle("hello", {"minor": 2, "major": 0, "client_ip": "203.0.113.55", "device": DEV_A})
        self.assertEqual(web.effective_ip, "203.0.113.55")
        self.assertEqual(web.device_id, DEV_A)

        # From a direct public client IP, spoofed hello fields are ignored.
        direct = self._connect(("198.51.100.7", 50011))
        direct.handle("hello", {"minor": 2, "major": 0, "client_ip": "1.2.3.4", "device": DEV_A})
        self.assertEqual(direct.effective_ip, "198.51.100.7")
        self.assertEqual(direct.device_id, "")

    async def test_same_character_takeover_sends_sessionReplaced_and_does_not_kick_on_probe(self):
        self._register_with_char("alice", "Alice")
        old = self._enter("alice", ("172.17.0.2", 50020),
                          hello_extra={"client_ip": "203.0.113.10", "device": DEV_A})
        self.assertFalse(old.closed)

        # Trial login probe (no selPers) must not evict the active game session.
        probe = self._connect(("172.17.0.2", 50021))
        probe.handle("hello", {"minor": 2, "major": 0})
        probe.handle("login", {"hash": accounts.credential("alice", "secret")})
        probe.close(force=True)
        self.assertFalse(old.closed)

        # Taking over from a Flash client on another IP evicts old with sessionReplaced.
        old.writer.frames.clear()
        fresh = self._enter("alice", ("198.51.100.88", 50022))
        self.assertTrue(old.closed)
        self.assertTrue(old.writer.closed)
        self.assertIn(("sessionReplaced", {"reason": "other_device"}), old.writer.frames)
        self.assertFalse(fresh.closed)
        self.assertIs(self.online.by_char.get(fresh.char_id), fresh)

    async def test_second_account_blocked_across_flash_and_web_until_first_logs_out(self):
        self._register_with_char("alice", "Alice")
        self._register_with_char("bob", "Bob")

        # Alice plays via direct Flash on 203.0.113.10.
        alice_flash = self._enter("alice", ("203.0.113.10", 50030))
        self.assertFalse(alice_flash.closed)

        # Bob tries to enter via Web gateway with the same public IP -> blocked.
        bob_web = self._enter("bob", ("172.17.0.2", 50031),
                              hello_extra={"client_ip": "203.0.113.10", "device": DEV_B})
        self.assertTrue(bob_web.closed)
        self.assertTrue(bob_web.writer.closed)
        self.assertIn(("sessionBlocked", {"reason": "device_in_use"}), bob_web.writer.frames)
        self.assertNotIn(bob_web.char_id, self.online.by_char)
        self.assertFalse(alice_flash.closed)

        # Alice logs out -> Bob enters cleanly via Web.
        alice_flash.handle("logout", {})
        bob_web_2 = self._enter("bob", ("172.17.0.2", 50032),
                                hello_extra={"client_ip": "203.0.113.10", "device": DEV_B})
        self.assertFalse(bob_web_2.closed)
        self.assertIs(self.online.by_char.get(bob_web_2.char_id), bob_web_2)

        # Now Alice tries to enter via Flash from the same IP -> blocked.
        alice_flash_2 = self._enter("alice", ("203.0.113.10", 50033))
        self.assertTrue(alice_flash_2.closed)
        self.assertIn(("sessionBlocked", {"reason": "device_in_use"}), alice_flash_2.writer.frames)

    async def test_ip_counts_active_windows_but_retained_body_still_owns_device(self):
        for ip, other_ip in (("203.0.113.10", "::ffff:203.0.113.10"),
                             ("2001:db8:1:2::10", "2001:db8:1:2::99")):
            for device, other_device in (("", ""), (DEV_A, DEV_B), (DEV_A, DEV_A)):
                for closed, retained in ((False, False), (True, False), (True, True)):
                    with self.subTest(ip=ip, device=device, other_device=other_device,
                                      closed=closed, retained=retained):
                        current = NS(account=dict(id=1, login="alice"),
                                     effective_ip=ip, device_id=device)
                        other = NS(account=dict(id=2, login="bob"),
                                   effective_ip=other_ip, device_id=other_device,
                                   closed=closed, linger=object() if retained else None)
                        conflict = self.policy.conflict(current, [other], self.store)
                        blocked = not closed or retained and device and device == other_device
                        self.assertIs(conflict, other if blocked else None)

    async def test_offline_body_does_not_hide_another_active_window_or_shared_device(self):
        current = NS(account=dict(id=1, login="alice"),
                     effective_ip="203.0.113.10", device_id=DEV_A)
        offline = NS(account=dict(id=2, login="bob"),
                     effective_ip=current.effective_ip, device_id=DEV_B,
                     closed=True, linger=object())
        active = NS(account=dict(id=3, login="carol"),
                    effective_ip=current.effective_ip, device_id="", closed=False)
        device_body = NS(account=dict(id=4, login="dave"),
                         effective_ip="198.51.100.1", device_id=DEV_A,
                         closed=True, linger=object())
        for guarded in (active, device_body):
            for sessions in ([offline, guarded], [guarded, offline]):
                self.assertIs(self.policy.conflict(current, sessions, self.store), guarded)

    async def test_real_logout_retains_body_but_releases_ip_window_without_taking_body_over(self):
        self._register_with_char("alice", "Alice")
        self._register_with_char("bob", "Bob")
        alice = self._enter("alice", ("203.0.113.10", 50033))
        alice.handle("lenter", dict(accept=1))
        original_char, original_room = alice.char_id, alice.room
        with patch.object(server, "COMBAT_LINGER", 180):
            alice.handle("logout", {})
        self.assertTrue(alice.closed)
        self.assertIsNotNone(alice.linger)
        self.assertIs(self.online.by_char.get(original_char), alice)
        self.assertIn(alice, original_room.players)
        bob = self._enter("bob", ("172.17.0.2", 50034),
                          hello_extra={"client_ip": "203.0.113.10", "device": DEV_B})
        self.assertFalse(bob.closed)
        self.assertNotEqual(bob.char_id, original_char)
        self.assertIs(self.online.by_char.get(original_char), alice)
        self.assertTrue(alice.closed)
        # A retained body cannot mask Bob's genuinely active window.
        returning = self._enter("alice", ("203.0.113.10", 50035))
        self.assertTrue(returning.closed)
        self.assertFalse(bob.closed)
        self.assertIs(self.online.by_char.get(original_char), alice)

    async def test_same_device_cookie_blocks_creation_even_different_ip(self):
        self._register_with_char("alice", "Alice")
        self.store.register("carol", "secret")

        alice = self._enter("alice", ("172.17.0.2", 50040),
                            hello_extra={"client_ip": "203.0.113.10", "device": DEV_A})
        self.assertFalse(alice.closed)

        carol = self._connect(("172.17.0.2", 50041))
        carol.handle("hello", {"minor": 2, "major": 0, "client_ip": "198.51.100.77", "device": DEV_A})
        carol.handle("login", {"hash": accounts.credential("carol", "secret")})
        carol.writer.frames.clear()
        carol.handle("newPers", {"res": 1, "sex": 0, "name": "Carol"})
        self.assertFalse(self.store.name_taken("Carol"))
        self.assertTrue(carol.closed)
        self.assertIn(("cmdAck", {"res": 4}), carol.writer.frames)
        self.assertIn(("sessionBlocked", {"reason": "device_in_use"}), carol.writer.frames)

    async def test_conflict_after_creation_still_blocks_activation(self):
        self._register_with_char("alice", "Alice")
        self.store.register("carol", "secret")
        carol = self._connect(("203.0.113.10", 50041))
        carol.handle("hello", {"minor": 2, "major": 0})
        carol.handle("login", {"hash": accounts.credential("carol", "secret")})
        carol.handle("newPers", {"res": 1, "sex": 0, "name": "Carol"})
        self.assertIsNotNone(carol.char_id)
        alice = self._enter("alice", ("203.0.113.10", 50040))
        carol.writer.frames.clear()
        carol.handle("actPlayer", {})
        self.assertTrue(carol.closed)
        self.assertFalse(alice.closed)
        self.assertIn(("sessionBlocked", {"reason": "device_in_use"}), carol.writer.frames)

    async def test_ipv6_site_bucket_blocks_two_accounts_in_same_64(self):
        self._register_with_char("alice", "Alice")
        self._register_with_char("bob", "Bob")

        a = self._enter("alice", ("2001:db8:1:2::10", 50050))
        self.assertFalse(a.closed)
        b = self._enter("bob", ("2001:db8:1:2::99", 50051))
        self.assertTrue(b.closed)
        self.assertIn(("sessionBlocked", {"reason": "device_in_use"}), b.writer.frames)

    async def test_family_exemption_never_waives_a_known_device_collision(self):
        for kind, value in (("ip", "203.0.113.10"), ("login", "Alice")):
            for origin in ("db", "env"):
                policy = self.policy
                if origin == "db":
                    self.store.whitelist_add(kind, value)
                else:
                    key = "LAVA_MULTI_ACCOUNT_WHITELIST_" + ("IPS" if kind == "ip" else "LOGINS")
                    policy = device_guard.Policy.from_env({key: value})
                try:
                    for peer_ip in ("203.0.113.10", "198.51.100.77"):
                        for device in (DEV_A, DEV_B, ""):
                            for closed, retained in ((False, False), (True, True), (True, False)):
                                for reverse in (False, True):
                                    with self.subTest(kind=kind, origin=origin, peer=peer_ip,
                                                      device=device, closed=closed,
                                                      retained=retained, reverse=reverse):
                                        a = NS(account=dict(id=1, login="alice"),
                                               effective_ip="203.0.113.10", device_id=DEV_A)
                                        b = NS(account=dict(id=2, login="bob"),
                                               effective_ip=peer_ip, device_id=device)
                                        current, other = (b, a) if reverse else (a, b)
                                        other.closed = closed
                                        other.linger = object() if retained else None
                                        blocked = device == DEV_A and (not closed or retained)
                                        self.assertIs(policy.conflict(current, [other], self.store),
                                                      other if blocked else None)
                finally:
                    if origin == "db":
                        self.store.whitelist_remove(kind, value)

    async def test_whitelisted_login_still_refuses_same_device_and_preserves_owner(self):
        self._register_with_char("alice", "Alice")
        self._register_with_char("bob", "Bob")
        self.store.whitelist_add("login", "bob")
        identity = dict(client_ip="203.0.113.10", device=DEV_A)
        alice = self._enter("alice", ("172.17.0.2", 50100), hello_extra=identity)
        bob = self._enter("bob", ("172.17.0.2", 50101), hello_extra=identity)
        self.assertTrue(bob.closed)
        self.assertIn(("sessionBlocked", {"reason": "device_in_use"}), bob.writer.frames)
        self.assertFalse(alice.closed)
        self.assertIs(self.online.by_char[alice.char_id], alice)
        separate = self._enter("bob", ("172.17.0.2", 50102),
                               hello_extra=dict(identity, device=DEV_B))
        self.assertFalse(separate.closed)
        self.assertEqual(len(self.online.by_char), 2)

    async def test_db_whitelist_by_ip_and_login_and_removal(self):
        self._register_with_char("alice", "Alice")
        self._register_with_char("bob", "Bob")

        # Whitelist CIDR in DB -> both enter from same IP.
        self.store.whitelist_add("ip", "203.0.113.0/24", note="family router")
        a = self._enter("alice", ("203.0.113.10", 50060))
        b = self._enter("bob", ("203.0.113.10", 50061))
        self.assertFalse(a.closed)
        self.assertFalse(b.closed)

        # Remove IP whitelist and log Bob out -> Bob is now blocked.
        b.handle("logout", {})
        self.assertTrue(self.store.whitelist_remove("ip", "203.0.113.0/24"))
        b2 = self._enter("bob", ("203.0.113.10", 50062))
        self.assertTrue(b2.closed)
        self.assertIn(("sessionBlocked", {"reason": "device_in_use"}), b2.writer.frames)

        # Whitelist Bob by login (case-insensitive) -> Bob enters again.
        self.store.whitelist_add("login", "BOB", note="qa tester")
        b3 = self._enter("bob", ("203.0.113.10", 50063))
        self.assertFalse(b3.closed)

    async def test_env_whitelist_and_postgres_schema_and_admin_cli(self):
        self._register_with_char("alice", "Alice")
        self._register_with_char("bob", "Bob")

        env_policy = device_guard.Policy.from_env({
            "LAVA_SINGLE_ACCOUNT_PER_DEVICE": "1",
            "LAVA_MULTI_ACCOUNT_WHITELIST_LOGINS": "Alice",
        })
        with patch.object(server, "DEVICE_GUARD", env_policy):
            a = self._enter("alice", ("203.0.113.10", 50070))
            b = self._enter("bob", ("203.0.113.10", 50071))
            self.assertFalse(a.closed)
            self.assertFalse(b.closed)

        # PostgreSQL DDL translator must accept multi_account_whitelist cleanly.
        pg_ddl = storage.pg_schema(accounts.SCHEMA)
        self.assertTrue(any("multi_account_whitelist" in stmt for stmt in pg_ddl))

        # admin_account.py CLI manages whitelist entries end-to-end.
        db_file = os.path.join(tempfile.mkdtemp(prefix="lava_wl_cli_"), "cli.db")
        st = accounts.Store(db_file)
        st.close()
        cli = [sys.executable, os.path.join(ROOT, "tools", "admin_account.py")]
        env = dict(os.environ, LAVA_DB_URL="")
        add_ip = subprocess.run(
            cli + ["whitelist-add", "203.0.113.10", "--note", "home", "--db", db_file],
            capture_output=True, text=True, env=env, check=False)
        self.assertEqual(add_ip.returncode, 0, add_ip.stderr)
        add_login = subprocess.run(
            cli + ["whitelist-add", "TesterOne", "--kind", "login", "--note", "qa", "--db", db_file],
            capture_output=True, text=True, env=env, check=False)
        self.assertEqual(add_login.returncode, 0, add_login.stderr)
        listed = subprocess.run(
            cli + ["whitelist", "--db", db_file],
            capture_output=True, text=True, env=env, check=False)
        self.assertEqual(listed.returncode, 0, listed.stderr)
        self.assertIn("203.0.113.10/32", listed.stdout)
        self.assertIn("testerone", listed.stdout)
        removed = subprocess.run(
            cli + ["whitelist-remove", "203.0.113.10", "--db", db_file],
            capture_output=True, text=True, env=env, check=False)
        self.assertEqual(removed.returncode, 0, removed.stderr)

    async def test_direct_flash_refusal_sends_kickban_while_gateway_omits_it(self):
        self._register_with_char("alice", "Alice")
        self._register_with_char("bob", "Bob")
        self.store.register("carol", "secret")

        # Alice enters through the web gateway on 203.0.113.10.
        alice_web = self._enter("alice", ("172.17.0.2", 50080),
                                hello_extra={"client_ip": "203.0.113.10", "device": DEV_A})
        self.assertFalse(alice_web.closed)
        self.assertTrue(alice_web.via_gateway)

        # Direct Flash client for Bob on the same IP gets both sessionBlocked and kickban.
        bob_flash = self._enter("bob", ("203.0.113.10", 50081))
        self.assertTrue(bob_flash.closed)
        self.assertFalse(bob_flash.via_gateway)
        self.assertIn(("sessionBlocked", {"reason": "device_in_use"}), bob_flash.writer.frames)
        kick_frames = [p for cmd, p in bob_flash.writer.frames if cmd == "kickban"]
        self.assertEqual(len(kick_frames), 1)
        self.assertEqual(kick_frames[0]["seconds"], 0)
        self.assertIn("другой аккаунт", kick_frames[0]["reason"])

        # Direct Flash creation refusal also includes kickban.
        carol_flash = self._connect(("203.0.113.10", 50082))
        carol_flash.handle("hello", {"minor": 2, "major": 0})
        carol_flash.handle("login", {"hash": accounts.credential("carol", "secret")})
        carol_flash.writer.frames.clear()
        carol_flash.handle("newPers", {"res": 1, "sex": 0, "name": "Carol"})
        self.assertFalse(self.store.name_taken("Carol"))
        self.assertTrue(carol_flash.closed)
        self.assertIn(("cmdAck", {"res": 4}), carol_flash.writer.frames)
        self.assertIn(("sessionBlocked", {"reason": "device_in_use"}), carol_flash.writer.frames)
        self.assertTrue(any(cmd == "kickban" for cmd, _ in carol_flash.writer.frames))

        # WebSocket gateway client gets sessionBlocked only (no kickban to shadow WS 4002).
        bob_web = self._enter("bob", ("172.17.0.2", 50083),
                              hello_extra={"client_ip": "203.0.113.10", "device": DEV_B})
        self.assertTrue(bob_web.closed)
        self.assertTrue(bob_web.via_gateway)
        self.assertIn(("sessionBlocked", {"reason": "device_in_use"}), bob_web.writer.frames)
        self.assertFalse(any(cmd == "kickban" for cmd, _ in bob_web.writer.frames))


if __name__ == "__main__":
    run_cases(DeviceGuardCases)
