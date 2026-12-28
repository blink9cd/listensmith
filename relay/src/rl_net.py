"""Who may reach the relay: the peer-address and `Host` checks.

The relay binds every interface, so these checks are what keep it on the home
network. A read (the page, the stream, a track's lyrics or art) comes from a peer inside
`HOME_NETWORKS` and names the relay by an IP literal or its configured `.local` name, with
its port; a reader on the Mac itself may also say `localhost`. A read and a write each
carry exactly one `Host`, so a second copy cannot disagree with the first. A write comes from
loopback with the token and names the relay's own loopback origin, so a web page that
rebinds some name to 127.0.0.1 can neither read through a name nor write.

`HOME_NETWORKS` is an explicit list rather than `ipaddress`'s `is_private`, which also
counts the documentation and benchmarking ranges (RFC 5737, RFC 2544) and would let those
in. An IPv4-mapped IPv6 peer is unwrapped to its IPv4 address first, so one dual-stack
socket cannot slip a public address past the IPv4 list; an IP-literal `Host` must lie in
the same networks. `peer_key` is what a per-peer cap counts by: an IPv4 address unwrapped,
an IPv6 address in full, zone dropped (not its /64, which holds every device on a home
network), and every loopback address as one key.

`read_refusal` adds the cross-site rule: a read whose `Sec-Fetch-Site` is anything
but `same-origin` or `none`, or whose `Origin` is not the relay's own, is refused, so
another site's page, in a browser that sends `Sec-Fetch-Site`, cannot hold the stream's
places. A request carrying neither header (an older browser, curl) is still allowed.
An off-network peer and a `Host` the relay does not know get different reasons.

Entry point assumptions: imported only; pure functions with no side effects.
"""

from __future__ import annotations

import ipaddress
from email.message import Message
from typing import Final

#: The networks a reading peer may sit in: the three RFC 1918 blocks, IPv4 link-local
#: (RFC 3927), IPv4 loopback, IPv6 loopback, IPv6 link-local and the IPv6 unique-local
#: block (RFC 4193). Each names a range of addresses, never one machine.
HOME_NETWORKS: Final[tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]] = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fe80::/10"),
    ipaddress.ip_network("fc00::/7"),
)
#: The host names the write path's loopback origin may carry, before ":<port>".
LOOPBACK_ORIGINS: Final = ("127.0.0.1", "[::1]", "localhost")
#: The name a reader on the Mac itself may give the relay, before ":<port>".
_LOCALHOST: Final = "localhost"
#: A read's refusals: off the home network, naming a host the relay does not know (or
#: carrying other than one `Host`), and another site's page.
OFF_NETWORK: Final = "reads come from the home network only"
UNKNOWN_HOST: Final = "reads name this relay by its address or local name"
CROSS_SITE_READ: Final = "reads come from the relay's own page only"
#: The key every loopback address shares in a per-peer count, all of 127/8 and ::1.
LOOPBACK_KEY: Final = "loopback"
#: The `Sec-Fetch-Site` values a read may carry: the relay's own page, or a direct load.
_OWN_FETCH_SITES: Final = frozenset({"same-origin", "none"})


def _ip_of(address: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """`address` parsed, an IPv4-mapped IPv6 address unwrapped; None when unparsable."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def peer_is_private(address: str) -> bool:
    """Whether the peer `address` sits in `HOME_NETWORKS`; False for anything unparsable.

    An IPv6 zone (`fe80::1%en0`) is accepted, and an IPv4-mapped address is judged as the
    IPv4 address it wraps.
    """
    ip = _ip_of(address)
    return ip is not None and any(ip in network for network in HOME_NETWORKS)


def peer_is_loopback(address: str) -> bool:
    """Whether the peer `address` is loopback (127.0.0.0/8 or ::1), mapped IPv4 unwrapped."""
    ip = _ip_of(address)
    return ip is not None and ip.is_loopback


def peer_key(address: str) -> str:
    """What a per-peer count keys `address` on, so one device counts as one peer.

    `LOOPBACK_KEY` for any loopback address, an IPv6 address as its full address (zone
    dropped), an IPv4 address (mapped unwrapped) as itself, and an unparsable one as its
    text. IPv6 is not keyed by its /64: a home network's /64 holds every device on it.
    """
    ip = _ip_of(address)
    if ip is None:
        return address
    if ip.is_loopback:
        return LOOPBACK_KEY
    if isinstance(ip, ipaddress.IPv6Address):
        # Rebuilt from the integer, so a zone (`%en0`) never splits one peer in two.
        return str(ipaddress.IPv6Address(int(ip)))
    return str(ip)


def _split_port(host_header: str, port: int) -> str | None:
    """The host part of `host_header` when it ends in exactly `:<port>`, else None."""
    host, separator, given = host_header.rpartition(":")
    if not separator or given != str(port):
        return None
    return host


def _ip_literal(host: str) -> str | None:
    """The address in `host` when it is an IPv4 or bracketed IPv6 literal (no zone)."""
    if host.startswith("[") and host.endswith("]"):
        inner = host[1:-1]
        if "%" in inner:
            return None  # a zone has no meaning in a Host header
        try:
            ipaddress.IPv6Address(inner)
        except ValueError:
            return None
        return inner
    try:
        ipaddress.IPv4Address(host)
    except ValueError:
        return None
    return host


def host_is_allowed(
    host_header: str,
    *,
    port: int,
    local_name: str | None,
    loopback_peer: bool = False,
) -> bool:
    """Whether a read's `Host` names the relay: an IP literal or `local_name`, with `:port`.

    An IP literal must lie in `HOME_NETWORKS`, judged as a peer is. `local_name`
    matches case-insensitively when set, as DNS names do, and so does `localhost`,
    accepted only when `loopback_peer` says the reader is on the host itself. Any other
    name is refused, which is what stops a rebinding page: its `Host` carries the
    attacker's name.
    """
    host = _split_port(host_header, port)
    if host is None or not host:
        return False
    literal = _ip_literal(host)
    if literal is not None:
        return peer_is_private(literal)
    name = host.casefold()
    if loopback_peer and name == _LOCALHOST:
        return True
    return bool(local_name and name == local_name.casefold())


def host_is_loopback_origin(host_header: str, *, port: int) -> bool:
    """Whether a write's `Host` is exactly `127.0.0.1`, `[::1]` or `localhost`, with `:port`."""
    return host_header in {f"{name}:{port}" for name in LOOPBACK_ORIGINS}


def read_is_same_origin(headers: Message, host_header: str) -> bool:
    """Whether no other site's page made the read: each `Sec-Fetch-Site` and `Origin` ours.

    A `Sec-Fetch-Site` must be `same-origin` or `none` (a direct load): `cross-site`,
    `same-site` and any value a browser might add later are refused. Every copy of either
    header is checked, so a second copy cannot hide behind the first. The relay serves
    plain HTTP, so its own origin is `http://` and the `Host` the read named.
    """
    sites = headers.get_all("Sec-Fetch-Site") or []
    if any(str(site).strip().casefold() not in _OWN_FETCH_SITES for site in sites):
        return False
    own = f"http://{host_header}".casefold()
    origins = headers.get_all("Origin") or []
    return all(str(origin).strip().casefold() == own for origin in origins)


def control_is_same_origin(headers: Message, host_header: str) -> bool:
    """Whether a browser `POST` carries explicit same-origin proof (`Origin` or `Sec-Fetch-Site`)."""
    if not read_is_same_origin(headers, host_header):
        return False
    sites = [
        str(site).strip().casefold()
        for site in (headers.get_all("Sec-Fetch-Site") or [])
    ]
    origins = headers.get_all("Origin") or []
    return bool(origins) or "same-origin" in sites


def read_refusal(
    peer: str, headers: Message, *, port: int, local_name: str | None
) -> str | None:
    """Why a read from `peer` with `headers` is refused, or None when it is allowed."""
    if not peer_is_private(peer):
        return OFF_NETWORK
    hosts = headers.get_all("Host") or []
    if len(hosts) != 1:
        return UNKNOWN_HOST
    host = str(hosts[0])
    if not host_is_allowed(
        host, port=port, local_name=local_name, loopback_peer=peer_is_loopback(peer)
    ):
        return UNKNOWN_HOST
    if not read_is_same_origin(headers, host):
        return CROSS_SITE_READ
    return None
