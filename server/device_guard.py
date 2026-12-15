"""Single-account-per-device guard, trusted gateway identity and whitelist.

Tracks client identity across both direct Flash TCP connections and WebSocket
sessions forwarded by the Go gateway (lava-reborn/game#174, lava-reborn/server#41).
"""
import ipaddress
import os

DEVICE_ID_LEN = 32
DEFAULT_TRUSTED_GATEWAYS = "127.0.0.1/32,::1/128,172.16.0.0/12"
_FALSEY = {"", "0", "no", "off", "false"}


def _env_bool(env, key, default):
    raw = env.get(key)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() not in _FALSEY


def normalize_ip(raw):
    """Parse an IP address and unwrap IPv4-mapped IPv6 addresses, or None."""
    if not raw or not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    try:
        addr = ipaddress.ip_address(text)
    except ValueError:
        return None
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        return addr.ipv4_mapped
    return addr


def peer_ip(peer):
    """Extract normalized IP string from an asyncio peername tuple or string."""
    if isinstance(peer, (tuple, list)) and peer:
        addr = normalize_ip(str(peer[0]))
        return str(addr) if addr is not None else ""
    if isinstance(peer, str):
        addr = normalize_ip(peer)
        return str(addr) if addr is not None else ""
    return ""


def parse_networks(raw):
    """Parse comma-separated IP addresses or CIDR prefixes into ip_network objects."""
    nets = []
    for item in (raw or "").split(","):
        token = item.strip()
        if not token:
            continue
        if "/" in token:
            net = ipaddress.ip_network(token, strict=False)
        else:
            addr = normalize_ip(token)
            if addr is None:
                raise ValueError("invalid IP or CIDR: %r" % (token,))
            net = ipaddress.ip_network(addr, strict=False)
        if isinstance(net, ipaddress.IPv6Network) and net.network_address.ipv4_mapped is not None:
            addr = net.network_address.ipv4_mapped
            prefix = max(0, net.prefixlen - 96)
            net = ipaddress.ip_network("%s/%d" % (addr, prefix), strict=False)
        nets.append(net)
    return nets


def parse_logins(raw):
    """Parse comma-separated logins into a set of trimmed, lowercased strings."""
    out = set()
    for item in (raw or "").split(","):
        login = item.strip().lower()
        if login:
            out.add(login)
    return out


def normalize_whitelist_entry(kind, value):
    """Validate and canonicalize a (kind, value) whitelist pair."""
    k = (kind or "").strip().lower()
    if k not in ("login", "ip"):
        raise ValueError("whitelist kind must be 'login' or 'ip', got %r" % (kind,))
    text = (value or "").strip()
    if not text:
        raise ValueError("whitelist value must not be empty")
    if k == "login":
        return k, text.lower()
    nets = parse_networks(text)
    if len(nets) != 1:
        raise ValueError("expected a single IP or CIDR, got %r" % (value,))
    return k, str(nets[0])


def is_valid_device_id(value):
    """True for a 32-char lowercase hex device cookie value."""
    if not isinstance(value, str) or len(value) != DEVICE_ID_LEN:
        return False
    return all(ch in "0123456789abcdef" for ch in value)


def addr_bucket(ip_text):
    """Return the collision key for an IP: IPv4 /32 or IPv6 /64, or ''."""
    addr = normalize_ip(ip_text)
    if addr is None:
        return ""
    if isinstance(addr, ipaddress.IPv4Address):
        return str(addr)
    return str(ipaddress.ip_network("%s/64" % addr, strict=False))


def _is_loopback(ip_text):
    addr = normalize_ip(ip_text)
    return addr is not None and addr.is_loopback


def _ip_in_networks(ip_text, networks):
    addr = normalize_ip(ip_text)
    if addr is None:
        return False
    return any(addr.version == net.version and addr in net for net in networks)


class Policy:
    """Runtime policy for single-account-per-device checks and whitelists."""

    def __init__(self, *, enabled=True, enforce_loopback=False,
                 trusted_gateways=(), whitelist_ips=(), whitelist_logins=()):
        self.enabled = bool(enabled)
        self.enforce_loopback = bool(enforce_loopback)
        self.trusted_gateways = tuple(trusted_gateways)
        self.whitelist_ips = tuple(whitelist_ips)
        self.whitelist_logins = frozenset(login.strip().lower() for login in whitelist_logins if login.strip())

    @classmethod
    def from_env(cls, env=None):
        env = os.environ if env is None else env
        enabled = _env_bool(env, "LAVA_SINGLE_ACCOUNT_PER_DEVICE", True)
        enforce_loopback = _env_bool(env, "LAVA_SINGLE_ACCOUNT_ENFORCE_LOOPBACK", False)
        raw_gw = env.get("LAVA_TRUSTED_GATEWAYS")
        if raw_gw is None:
            raw_gw = DEFAULT_TRUSTED_GATEWAYS
        trusted = parse_networks(raw_gw)
        wl_ips = parse_networks(env.get("LAVA_MULTI_ACCOUNT_WHITELIST_IPS", ""))
        wl_logins = parse_logins(env.get("LAVA_MULTI_ACCOUNT_WHITELIST_LOGINS", ""))
        return cls(
            enabled=enabled,
            enforce_loopback=enforce_loopback,
            trusted_gateways=trusted,
            whitelist_ips=wl_ips,
            whitelist_logins=wl_logins,
        )

    def is_gateway_hello(self, raw_peer_ip, params):
        """True when hello carried trusted gateway identity (WebSocket client)."""
        if not raw_peer_ip or not _ip_in_networks(raw_peer_ip, self.trusted_gateways):
            return False
        if not isinstance(params, dict):
            return False
        return (normalize_ip(params.get("client_ip")) is not None
                or is_valid_device_id(params.get("device")))

    def resolve_hello(self, raw_peer_ip, params):
        """Return (effective_ip, device_id) from a hello frame.

        Only connections arriving from a trusted gateway may supply client_ip
        and device; direct Flash connections always use their TCP peer IP and
        cannot spoof either field.
        """
        eff_ip = raw_peer_ip or ""
        device_id = ""
        if not raw_peer_ip or not _ip_in_networks(raw_peer_ip, self.trusted_gateways):
            return eff_ip, device_id
        forwarded = normalize_ip(params.get("client_ip") if isinstance(params, dict) else None)
        if forwarded is not None:
            eff_ip = str(forwarded)
        candidate = params.get("device") if isinstance(params, dict) else None
        if is_valid_device_id(candidate):
            device_id = candidate
        return eff_ip, device_id

    def _db_whitelist(self, store):
        if store is None or not hasattr(store, "whitelist_entries"):
            return (), ()
        ips = []
        logins = set()
        for row in store.whitelist_entries():
            kind = row.get("kind")
            val = row.get("value") or ""
            if kind == "login" and val:
                logins.add(val.lower())
            elif kind == "ip" and val:
                try:
                    ips.extend(parse_networks(val))
                except ValueError:
                    continue
        return tuple(ips), logins

    def is_whitelisted(self, login, effective_ip, store=None, _db_cache=None):
        norm_login = (login or "").strip().lower()
        if norm_login and norm_login in self.whitelist_logins:
            return True
        if effective_ip and _ip_in_networks(effective_ip, self.whitelist_ips):
            return True
        db_ips, db_logins = self._db_whitelist(store) if _db_cache is None else _db_cache
        if norm_login and norm_login in db_logins:
            return True
        if effective_ip and _ip_in_networks(effective_ip, db_ips):
            return True
        return False

    def conflict(self, sess, online_sessions, store=None):
        """Block active shared-IP windows and retained bodies on the same device."""
        if not self.enabled or not getattr(sess, "account", None):
            return None
        my_acc = sess.account["id"]
        my_login = sess.account["login"]
        my_ip = getattr(sess, "effective_ip", "") or ""
        my_dev = getattr(sess, "device_id", "") or ""
        # Pure loopback without a device id is used by local multi-client test
        # suites unless LAVA_SINGLE_ACCOUNT_ENFORCE_LOOPBACK is explicitly set.
        if not my_dev and (not my_ip or (_is_loopback(my_ip) and not self.enforce_loopback)):
            return None

        db_cache = self._db_whitelist(store)
        # Family exceptions waive the network collision only. Direct Flash
        # clients can lack device IDs, so keep their existing IP-only policy.
        exempt_ip = self.is_whitelisted(my_login, my_ip, store, _db_cache=db_cache)
        my_bucket = "" if exempt_ip or (_is_loopback(my_ip) and not self.enforce_loopback) else addr_bucket(my_ip)
        for other in list(online_sessions):
            if other is sess:
                continue
            if getattr(other, "closed", False) and getattr(other, "linger", None) is None:
                continue
            other_acc_row = getattr(other, "account", None)
            if not other_acc_row or other_acc_row["id"] == my_acc:
                continue
            other_ip = getattr(other, "effective_ip", "") or ""
            other_dev = getattr(other, "device_id", "") or ""
            if my_dev and other_dev and my_dev == other_dev:
                return other
            if not my_bucket or self.is_whitelisted(other_acc_row["login"], other_ip, store, _db_cache=db_cache):
                continue
            other_bucket = "" if (_is_loopback(other_ip) and not self.enforce_loopback) else addr_bucket(other_ip)
            # An offline combat body still owns its device, but no longer an
            # active network window. Boss IP locks independently protect event
            # participation after disconnect, without blocking ordinary play.
            if (not getattr(other, "closed", False)
                    and my_bucket == other_bucket):
                return other
        return None
