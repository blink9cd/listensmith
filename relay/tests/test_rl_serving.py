"""Tests for rl_serving's bind: the dual-stack choice, its IPv4 fallback, and no name lookup.

No test binds anything but loopback: the dual-stack bind is driven through a fake socket
and an injected server builder, so no test depends on the host's interfaces.
"""

from __future__ import annotations

import errno
import io
import socket
import unittest
from http.server import BaseHTTPRequestHandler
from typing import Any
from unittest import mock

import _rl_fixtures  # noqa: F401 - the tripwire, and src/ on sys.path
import rl_serving


class FakeSocket:
    """A socket that records its options and its bind, and is bound where it is told."""

    def __init__(self) -> None:
        self.options: list[tuple[int, int, int]] = []
        self.bound: Any = None

    def setsockopt(self, level: int, name: int, value: int) -> None:
        self.options.append((level, name, value))

    def bind(self, address: Any) -> None:
        self.bound = address

    def getsockname(self) -> Any:
        return self.bound


def fake_bound(address: tuple[str, int]) -> tuple[rl_serving.BoundedServer, FakeSocket]:
    """A server for `address` whose bind runs on a fake socket, never the host's."""
    server = rl_serving.BoundedServer.__new__(rl_serving.BoundedServer)
    server.address_family = rl_serving.family_of(address[0])
    server.server_address = address
    fake = FakeSocket()
    server.socket = fake  # type: ignore[assignment]  # the fake stands in for the socket
    server.server_bind()
    return server, fake


def lookup_refused(_name: str = "") -> str:
    raise AssertionError("server_bind looked the host name up")


class FamilyTest(unittest.TestCase):
    def test_an_ipv6_literal_is_ipv6_and_anything_else_ipv4(self) -> None:
        self.assertEqual(rl_serving.family_of("::"), socket.AF_INET6)
        self.assertEqual(rl_serving.family_of("::1"), socket.AF_INET6)
        self.assertEqual(rl_serving.family_of("127.0.0.1"), socket.AF_INET)
        self.assertEqual(rl_serving.family_of(""), socket.AF_INET)


class ServerBindTest(unittest.TestCase):
    def test_an_ipv6_bind_takes_ipv4_peers_too(self) -> None:
        with mock.patch.object(socket, "getfqdn", lookup_refused):
            server, fake = fake_bound(("::", 47901))
        self.assertIn((socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0), fake.options)
        self.assertEqual(fake.bound, ("::", 47901))
        self.assertEqual((server.server_name, server.server_port), ("::", 47901))

    def test_an_ipv4_bind_sets_no_ipv6_option(self) -> None:
        with mock.patch.object(socket, "getfqdn", lookup_refused):
            server, fake = fake_bound(("127.0.0.1", 47902))
        self.assertNotIn(socket.IPPROTO_IPV6, [level for level, _, _ in fake.options])
        self.assertEqual(server.server_port, 47902)

    def test_a_real_loopback_bind_never_looks_the_name_up(self) -> None:
        with mock.patch.object(socket, "getfqdn", lookup_refused):
            server = rl_serving.BoundedServer(
                ("127.0.0.1", 0),
                BaseHTTPRequestHandler,
                max_connections=rl_serving.LOOPBACK_SLOTS + 1,
            )
        self.addCleanup(server.server_close)
        self.assertEqual(server.server_name, "127.0.0.1")
        self.assertEqual(server.server_port, server.server_address[1])
        self.assertEqual(server.address_family, socket.AF_INET)


class OpenServerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.log = io.StringIO()
        self.binds: list[str] = []

    def builder(self, refuse: OSError | None = None) -> Any:
        def build(bind: str) -> str:
            self.binds.append(bind)
            if refuse is not None and bind == rl_serving.DUAL_STACK_BIND:
                raise refuse
            return f"server on {bind!r}"

        return build

    def test_every_interface_binds_dual_stack(self) -> None:
        got = rl_serving.open_server(self.builder(), "", self.log, has_ipv6=True)
        self.assertEqual(got, "server on '::'")
        self.assertEqual(self.log.getvalue(), "")

    def test_a_named_bind_is_bound_as_given(self) -> None:
        got = rl_serving.open_server(
            self.builder(), "127.0.0.1", self.log, has_ipv6=True
        )
        self.assertEqual(self.binds, ["127.0.0.1"])
        self.assertEqual(got, "server on '127.0.0.1'")

    def test_no_ipv6_on_the_host_binds_ipv4_and_logs_it(self) -> None:
        got = rl_serving.open_server(self.builder(), "", self.log, has_ipv6=False)
        self.assertEqual(self.binds, [""])
        self.assertEqual(got, "server on ''")
        self.assertEqual(self.log.getvalue(), "bind ipv4 only: no IPv6\n")

    def test_an_ipv6_bind_the_host_refuses_falls_back_by_class(self) -> None:
        for number in (errno.EAFNOSUPPORT, errno.EADDRNOTAVAIL):
            with self.subTest(errno=number):
                self.binds.clear()
                self.log = io.StringIO()
                refuse = OSError(number, "invented refusal")
                got = rl_serving.open_server(
                    self.builder(refuse), "", self.log, has_ipv6=True
                )
                self.assertEqual(self.binds, ["::", ""])
                self.assertEqual(got, "server on ''")
                self.assertEqual(self.log.getvalue(), "bind ipv4 only: OSError\n")

    def test_any_other_bind_failure_propagates(self) -> None:
        refuse = OSError(errno.EADDRINUSE, "invented refusal")
        with self.assertRaises(OSError):
            rl_serving.open_server(self.builder(refuse), "", self.log, has_ipv6=True)
        self.assertEqual(self.binds, ["::"])


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
