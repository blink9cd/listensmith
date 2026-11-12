"""Tests for rl_net: which peers may read, and which `Host` headers each path accepts.

Every address here names a range's member or a documentation address, never a machine:
the private ones are members of the ranges `HOME_NETWORKS` names.
"""

from __future__ import annotations

import email.message
import ipaddress
import unittest

import _rl_fixtures  # noqa: F401 - the tripwire, first
import rl_net

PORT = 47832
LOCAL = "harbor-mac.local"

#: Peers a read must allow: one in each home network.
ALLOWED_PEERS = (
    "10.20.30.40",
    "172.16.5.6",
    "172.31.250.1",
    "192.168.1.20",
    "169.254.10.11",
    "127.0.0.1",
    "127.8.9.10",
    "::1",
    "fe80::1",
    "fe80::1%en0",
    "fd00::1234",
    "fc00::1",
    "::ffff:192.168.1.20",
)
#: Peers a read must refuse: documentation (RFC 5737, RFC 3849), benchmarking (RFC 2544),
#: the first address past 172.16.0.0/12, the first of global unicast, and junk.
REFUSED_PEERS = (
    "192.0.2.10",
    "198.51.100.7",
    "203.0.113.9",
    "198.18.0.1",
    "172.32.0.1",
    "2001:db8::1",
    "2000::1",
    "::ffff:203.0.113.9",
    "",
    "not-an-address",
    "harbor-mac.local",
)


class HomeNetworksTest(unittest.TestCase):
    def test_the_networks_are_the_eight_named(self) -> None:
        self.assertEqual(
            [str(network) for network in rl_net.HOME_NETWORKS],
            [
                "10.0.0.0/8",
                "172.16.0.0/12",
                "192.168.0.0/16",
                "169.254.0.0/16",
                "127.0.0.0/8",
                "::1/128",
                "fe80::/10",
                "fc00::/7",
            ],
        )

    def test_documentation_addresses_are_private_to_ipaddress_but_not_here(
        self,
    ) -> None:
        # The reason for the explicit list: ipaddress counts these as private.
        for address in ("192.0.2.10", "198.51.100.7", "203.0.113.9", "198.18.0.1"):
            with self.subTest(address=address):
                self.assertTrue(ipaddress.ip_address(address).is_private)
                self.assertFalse(rl_net.peer_is_private(address))


class PeerTest(unittest.TestCase):
    def test_a_home_peer_is_allowed(self) -> None:
        for address in ALLOWED_PEERS:
            with self.subTest(address=address):
                self.assertTrue(rl_net.peer_is_private(address))

    def test_any_other_peer_is_refused(self) -> None:
        for address in REFUSED_PEERS:
            with self.subTest(address=address):
                self.assertFalse(rl_net.peer_is_private(address))


class LoopbackPeerTest(unittest.TestCase):
    def test_only_loopback_writes(self) -> None:
        for address in ("127.0.0.1", "127.8.9.10", "::1", "::ffff:127.0.0.1"):
            with self.subTest(address=address):
                self.assertTrue(rl_net.peer_is_loopback(address))
        for address in ("192.168.1.20", "fe80::1", "203.0.113.9", "", "localhost"):
            with self.subTest(address=address):
                self.assertFalse(rl_net.peer_is_loopback(address))


class ReadHostTest(unittest.TestCase):
    def allowed(self, header: str) -> bool:
        return rl_net.host_is_allowed(header, port=PORT, local_name=LOCAL)

    def test_ip_literals_with_the_port_are_allowed(self) -> None:
        for header in (
            f"192.168.1.20:{PORT}",
            f"127.0.0.1:{PORT}",
            f"[::1]:{PORT}",
            f"[fe80::1]:{PORT}",
            f"[fd00::1234]:{PORT}",
        ):
            with self.subTest(header=header):
                self.assertTrue(self.allowed(header))

    def test_the_local_name_in_any_case_is_allowed(self) -> None:
        for header in (f"{LOCAL}:{PORT}", f"Harbor-Mac.LOCAL:{PORT}"):
            with self.subTest(header=header):
                self.assertTrue(self.allowed(header))

    def test_other_names_and_shapes_are_refused(self) -> None:
        for header in (
            f"rebind.invalid:{PORT}",
            f"{LOCAL}.:{PORT}",
            f"other-{LOCAL}:{PORT}",
            LOCAL,
            "192.168.1.20",
            "[::1]",
            f"{LOCAL}:{PORT + 1}",
            f"192.168.1.20:{PORT + 1}",
            f"{LOCAL}:0{PORT}",
            f":{PORT}",
            f"[fe80::1%en0]:{PORT}",
            f"[not-v6]:{PORT}",
            f"::1:{PORT}",
            f"192.168.001.020:{PORT}",
            "",
        ):
            with self.subTest(header=header):
                self.assertFalse(self.allowed(header))

    def test_a_literal_outside_the_home_networks_is_refused(self) -> None:
        # An IP-literal Host must lie in HOME_NETWORKS, as a reading peer must.
        for header in (
            f"198.51.100.7:{PORT}",
            f"203.0.113.9:{PORT}",
            f"[2001:db8::1]:{PORT}",
            f"[::]:{PORT}",
            f"0.0.0.0:{PORT}",
            f"[::ffff:203.0.113.9]:{PORT}",
        ):
            with self.subTest(header=header):
                self.assertFalse(self.allowed(header))

    def test_a_mapped_home_literal_is_judged_as_its_ipv4(self) -> None:
        self.assertTrue(self.allowed(f"[::ffff:192.168.1.20]:{PORT}"))

    def test_an_empty_local_name_matches_no_name(self) -> None:
        self.assertFalse(rl_net.host_is_allowed(f":{PORT}", port=PORT, local_name=""))
        self.assertFalse(
            rl_net.host_is_allowed(f"anything:{PORT}", port=PORT, local_name="")
        )


class LocalhostReadTest(unittest.TestCase):
    """`localhost` names the relay only for a reader on the Mac itself."""

    def allowed(self, header: str, *, loopback: bool) -> bool:
        return rl_net.host_is_allowed(
            header, port=PORT, local_name=LOCAL, loopback_peer=loopback
        )

    def test_localhost_is_allowed_from_loopback(self) -> None:
        for header in (f"localhost:{PORT}", f"LocalHost:{PORT}"):
            with self.subTest(header=header):
                self.assertTrue(self.allowed(header, loopback=True))

    def test_localhost_is_refused_from_any_other_peer(self) -> None:
        self.assertFalse(self.allowed(f"localhost:{PORT}", loopback=False))
        self.assertFalse(
            rl_net.host_is_allowed(f"localhost:{PORT}", port=PORT, local_name=LOCAL)
        )

    def test_localhost_still_needs_the_port(self) -> None:
        for header in ("localhost", f"localhost:{PORT + 1}", f"localhost.:{PORT}"):
            with self.subTest(header=header):
                self.assertFalse(self.allowed(header, loopback=True))


class PeerKeyTest(unittest.TestCase):
    def test_a_mapped_address_counts_as_the_ipv4_it_wraps(self) -> None:
        self.assertEqual(rl_net.peer_key("::ffff:203.0.113.9"), "203.0.113.9")
        self.assertEqual(rl_net.peer_key("203.0.113.9"), "203.0.113.9")

    def test_an_unparsable_address_keeps_its_text(self) -> None:
        for address in ("not-an-address", ""):
            with self.subTest(address=address):
                self.assertEqual(rl_net.peer_key(address), address)

    def test_an_ipv6_peer_counts_by_its_full_address(self) -> None:
        # Regression: peers were keyed by their /64, but a home network's /64 holds every
        # device on it, so the phones and the tablet shared one peer's quota.
        self.assertEqual(rl_net.peer_key("2001:db8::1"), "2001:db8::1")
        self.assertNotEqual(
            rl_net.peer_key("2001:db8::ffff:1"), rl_net.peer_key("2001:db8::2")
        )
        self.assertEqual(
            rl_net.peer_key("2001:0db8:0000::0001"), rl_net.peer_key("2001:db8::1")
        )

    def test_a_zone_never_splits_a_peer(self) -> None:
        self.assertEqual(rl_net.peer_key("fe80::1%en0"), "fe80::1")
        self.assertEqual(rl_net.peer_key("fe80::1%en1"), rl_net.peer_key("fe80::1%en0"))
        self.assertNotEqual(rl_net.peer_key("fe80::1"), rl_net.peer_key("fe80::2"))

    def test_every_loopback_address_is_one_peer(self) -> None:
        for address in ("127.0.0.1", "127.8.9.10", "::1", "::ffff:127.0.0.1"):
            with self.subTest(address=address):
                self.assertEqual(rl_net.peer_key(address), rl_net.LOOPBACK_KEY)


def headers(**fields: str) -> email.message.Message:
    """A request's headers: `Host` naming the relay, plus `fields` (`_` for `-`)."""
    message = email.message.Message()
    message["Host"] = f"{LOCAL}:{PORT}"
    for name, value in fields.items():
        message[name.replace("_", "-")] = value
    return message


class ReadRefusalTest(unittest.TestCase):
    def refusal(
        self, message: email.message.Message, peer: str = "10.20.30.40"
    ) -> str | None:
        return rl_net.read_refusal(peer, message, port=PORT, local_name=LOCAL)

    def test_a_cross_site_fetch_is_refused(self) -> None:
        for value in ("cross-site", "Cross-Site", " cross-site "):
            with self.subTest(value=value):
                refusal = self.refusal(headers(Sec_Fetch_Site=value))
                self.assertEqual(refusal, rl_net.CROSS_SITE_READ)

    def test_an_origin_not_the_relay_is_refused(self) -> None:
        for origin in (
            "http://rebind.invalid",
            f"http://{LOCAL}:{PORT + 1}",
            f"https://{LOCAL}:{PORT}",
            f"http://192.168.1.20:{PORT}",
            "null",
            "",
        ):
            with self.subTest(origin=origin):
                refusal = self.refusal(headers(Origin=origin))
                self.assertEqual(refusal, rl_net.CROSS_SITE_READ)

    def test_a_second_origin_not_the_relay_is_refused(self) -> None:
        message = headers(Origin=f"http://{LOCAL}:{PORT}")
        message["Origin"] = "http://rebind.invalid"
        self.assertEqual(self.refusal(message), rl_net.CROSS_SITE_READ)

    def test_the_relay_s_own_page_and_a_direct_load_are_allowed(self) -> None:
        for message in (
            headers(),
            headers(Sec_Fetch_Site="same-origin"),
            headers(Sec_Fetch_Site="none"),
            headers(Origin=f"http://{LOCAL}:{PORT}"),
            headers(Origin=f"HTTP://Harbor-Mac.LOCAL:{PORT}"),
            headers(Sec_Fetch_Site="same-origin", Origin=f"http://{LOCAL}:{PORT}"),
        ):
            with self.subTest(headers=message.items()):
                self.assertIsNone(self.refusal(message))

    def test_same_site_and_unknown_fetch_sites_are_refused(self) -> None:
        for value in ("same-site", "Same-Site", "bogus", ""):
            with self.subTest(value=value):
                refusal = self.refusal(headers(Sec_Fetch_Site=value))
                self.assertEqual(refusal, rl_net.CROSS_SITE_READ)

    def test_a_second_fetch_site_not_same_origin_is_refused(self) -> None:
        message = headers(Sec_Fetch_Site="same-origin")
        message["Sec-Fetch-Site"] = "same-site"
        self.assertEqual(self.refusal(message), rl_net.CROSS_SITE_READ)

    def test_off_the_network_is_refused_first(self) -> None:
        self.assertEqual(
            self.refusal(headers(), peer="203.0.113.9"), rl_net.OFF_NETWORK
        )
        message = email.message.Message()
        message["Host"] = f"rebind.invalid:{PORT}"
        self.assertEqual(self.refusal(message, peer="203.0.113.9"), rl_net.OFF_NETWORK)

    def test_a_host_the_relay_does_not_know_has_its_own_reason(self) -> None:
        self.assertNotEqual(rl_net.UNKNOWN_HOST, rl_net.OFF_NETWORK)
        message = email.message.Message()
        message["Host"] = f"rebind.invalid:{PORT}"
        message["Sec-Fetch-Site"] = "cross-site"
        self.assertEqual(self.refusal(message), rl_net.UNKNOWN_HOST)
        self.assertEqual(self.refusal(email.message.Message()), rl_net.UNKNOWN_HOST)

    def test_localhost_from_the_mac_is_allowed_and_from_elsewhere_not(self) -> None:
        message = email.message.Message()
        message["Host"] = f"localhost:{PORT}"
        self.assertIsNone(self.refusal(message, peer="127.0.0.1"))
        self.assertIsNone(self.refusal(message, peer="::ffff:127.0.0.1"))
        self.assertEqual(self.refusal(message), rl_net.UNKNOWN_HOST)

    def test_a_host_other_than_exactly_once_is_refused(self) -> None:
        twice = headers()
        twice["Host"] = f"{LOCAL}:{PORT}"
        self.assertEqual(self.refusal(twice), rl_net.UNKNOWN_HOST)
        mixed = headers()
        mixed["Host"] = f"rebind.invalid:{PORT}"
        self.assertEqual(self.refusal(mixed), rl_net.UNKNOWN_HOST)


class LoopbackOriginTest(unittest.TestCase):
    def test_the_three_loopback_origins_are_allowed(self) -> None:
        for header in (f"127.0.0.1:{PORT}", f"[::1]:{PORT}", f"localhost:{PORT}"):
            with self.subTest(header=header):
                self.assertTrue(rl_net.host_is_loopback_origin(header, port=PORT))

    def test_anything_else_is_refused(self) -> None:
        for header in (
            f"{LOCAL}:{PORT}",
            f"192.168.1.20:{PORT}",
            f"127.0.0.2:{PORT}",
            f"LOCALHOST:{PORT}",
            f"localhost:{PORT + 1}",
            "localhost",
            "127.0.0.1",
            f"rebind.invalid:{PORT}",
            "",
        ):
            with self.subTest(header=header):
                self.assertFalse(rl_net.host_is_loopback_origin(header, port=PORT))


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
