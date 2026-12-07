"""`store_token`: the write token's file, made once and read only when it is safe.

Every token here is generated into a temporary folder by the code under test or invented
as an obvious fake; nothing reads the real `~/.config`.
"""

from __future__ import annotations

import os
import stat
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _store_fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
import _store_fixtures as fixtures  # noqa: E402, F401 - the suite's bootstrap
import store_token  # noqa: E402 - on sys.path once fixtures is imported
from hypothesis import given  # noqa: E402 - after the bootstrap
from hypothesis import strategies as st  # noqa: E402 - after the bootstrap

#: An invented token of the right shape, written by the tests that plant a file.
FAKE_TOKEN = "0123456789abcdef" * 4
if sys.platform == "win32":
    UID = 1000
else:
    UID = os.getuid()
#: Rounds of the two-caller race: one round can pass by luck, a run of them cannot.
RACE_ROUNDS = 20
#: How long a racing caller waits for its partner: bounds a hang, never a healthy round.
RACE_TIMEOUT_SECONDS = 10.0


def temp_home(test: unittest.TestCase) -> Path:
    """A fresh folder standing in for the home folder, removed when `test` ends."""
    folder = tempfile.TemporaryDirectory()
    test.addCleanup(folder.cleanup)
    return Path(folder.name)


def plant(path: Path, data: bytes, mode: int = 0o600) -> Path:
    """Write `data` to `path` with `mode`, creating its folder; returns `path`."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.write_bytes(data)
    path.chmod(mode)
    return path


def race_ensure_token(path: Path) -> list[tuple[str, bool]]:
    """Two `ensure_token` calls on `path`, released together; each one's result."""
    barrier = threading.Barrier(2)

    def first_run() -> tuple[str, bool]:
        barrier.wait(timeout=RACE_TIMEOUT_SECONDS)
        return store_token.ensure_token(path, uid=UID)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(first_run) for _ in range(2)]
    return [future.result(timeout=0) for future in futures]


class TokenPathTest(unittest.TestCase):
    """The token file sits under the home folder."""

    def test_the_path_is_under_dot_config(self) -> None:
        home = Path("/home-for-test")
        self.assertEqual(
            store_token.token_path(home), home / ".config" / "listensmith" / "token"
        )


class EnsureTokenTest(unittest.TestCase):
    """`ensure_token` makes the file once, owner-only, and never rewrites it."""

    def test_create_then_read(self) -> None:
        path = store_token.token_path(temp_home(self))
        token, created = store_token.ensure_token(path, uid=UID)
        self.assertTrue(created)
        self.assertRegex(token, r"\A[0-9a-f]{64}\Z")
        self.assertEqual(path.read_text(encoding="ascii"), token + "\n")
        self.assertEqual(store_token.read_token(path, uid=UID), token)

    def test_the_file_and_folder_are_owner_only(self) -> None:
        path = store_token.token_path(temp_home(self))
        store_token.ensure_token(path, uid=UID)
        if sys.platform != "win32":
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)

    def test_a_second_call_returns_the_same_token(self) -> None:
        path = store_token.token_path(temp_home(self))
        first, _ = store_token.ensure_token(path, uid=UID)
        second, created = store_token.ensure_token(path, uid=UID)
        self.assertEqual(second, first)
        self.assertFalse(created)

    def test_an_existing_file_is_never_rewritten(self) -> None:
        path = plant(temp_home(self) / "token", FAKE_TOKEN.encode() + b"\n")
        token, created = store_token.ensure_token(path, uid=UID)
        self.assertEqual((token, created), (FAKE_TOKEN, False))

    def test_an_existing_folder_keeps_its_mode(self) -> None:
        home = temp_home(self)
        (home / "own").mkdir(mode=0o700)
        store_token.ensure_token(home / "own" / "token", uid=UID)
        if sys.platform != "win32":
            self.assertEqual(stat.S_IMODE((home / "own").stat().st_mode), 0o700)

    def test_a_file_made_while_writing_wins(self) -> None:
        # Another process creating the file between the check and the link: its token
        # is kept, and this call reports it did not create one.
        path = temp_home(self) / "token"
        original = store_token.create_bytes

        def racing(target: Path, data: bytes, **kwargs: int) -> None:
            plant(target, FAKE_TOKEN.encode() + b"\n")
            original(target, data, **kwargs)

        with mock.patch.object(store_token, "create_bytes", racing):
            self.assertEqual(
                store_token.ensure_token(path, uid=UID), (FAKE_TOKEN, False)
            )
        self.assertEqual(path.read_bytes(), FAKE_TOKEN.encode() + b"\n")

    def test_two_first_runs_at_once_keep_one_token(self) -> None:
        # Both callers start with no file; the one whose link lands second reads the
        # winner's token, so neither keeps a token the file no longer holds.
        for round_number in range(RACE_ROUNDS):
            with self.subTest(round=round_number):
                path = store_token.token_path(temp_home(self))
                results = race_ensure_token(path)
                self.assertEqual(len({token for token, _ in results}), 1)
                self.assertEqual(sorted(made for _, made in results), [False, True])
                self.assertEqual(store_token.read_token(path, uid=UID), results[0][0])

    def test_a_dangling_symlink_is_refused_not_replaced(self) -> None:
        home = temp_home(self)
        path = home / "token"
        path.symlink_to(home / "elsewhere")
        with self.assertRaises(store_token.TokenError):
            store_token.ensure_token(path, uid=UID)
        self.assertTrue(path.is_symlink())


class ReadTokenRefusalTest(unittest.TestCase):
    """Each refusal names the path and the rule, never the file's content."""

    def assert_refused(self, path: Path, rule: str, *, uid: int = UID) -> None:
        with self.assertRaises(store_token.TokenError) as caught:
            store_token.read_token(path, uid=uid)
        message = str(caught.exception)
        self.assertIn(str(path), message)
        self.assertIn(rule, message)
        self.assertNotIn(FAKE_TOKEN, message)
        self.assertNotIn("not-a-token", message)

    @unittest.skipIf(sys.platform == "win32", "POSIX file modes")
    def test_a_group_readable_file(self) -> None:
        path = plant(temp_home(self) / "token", FAKE_TOKEN.encode(), mode=0o640)
        self.assert_refused(path, "mode")

    @unittest.skipUnless(hasattr(os, "O_NOFOLLOW"), "needs O_NOFOLLOW")
    def test_a_symlink(self) -> None:
        home = temp_home(self)
        target = plant(home / "real", FAKE_TOKEN.encode())
        (home / "token").symlink_to(target)
        self.assert_refused(home / "token", "symlink")

    def test_a_directory(self) -> None:
        path = temp_home(self) / "token"
        path.mkdir(mode=0o700)
        self.assert_refused(path, "regular file")

    def test_a_directory_open_error_reports_regular_file(self) -> None:
        # Windows refuses os.open on a folder with PermissionError.
        path = temp_home(self) / "token"
        path.mkdir(mode=0o700)
        error = PermissionError(13, "denied", str(path))
        self.assertEqual(store_token.open_refusal(error), "must be a regular file")

    def test_a_fifo_is_refused_without_blocking(self) -> None:
        path = temp_home(self) / "token"
        if sys.platform == "win32":
            plant(path, FAKE_TOKEN.encode())
            fake_stat = mock.Mock(st_mode=stat.S_IFIFO | 0o600)
            with mock.patch.object(store_token.os, "fstat", return_value=fake_stat):
                self.assert_refused(path, "regular file")
            return
        os.mkfifo(path, 0o600)
        self.assert_refused(path, "regular file")

    def test_a_file_over_the_cap(self) -> None:
        path = plant(temp_home(self) / "token", b"a" * 5000)
        self.assert_refused(path, str(store_token.MAX_TOKEN_FILE_BYTES))

    def test_non_hex_content(self) -> None:
        path = plant(temp_home(self) / "token", b"not-a-token\n")
        self.assert_refused(path, "64 lowercase hex")

    @unittest.skipIf(sys.platform == "win32", "POSIX file ownership")
    def test_another_owner(self) -> None:
        path = plant(temp_home(self) / "token", FAKE_TOKEN.encode())
        self.assert_refused(path, "owned", uid=UID + 1)

    def test_a_missing_file(self) -> None:
        self.assert_refused(temp_home(self) / "token", "cannot be opened")

    def test_two_trailing_newlines(self) -> None:
        path = plant(temp_home(self) / "token", FAKE_TOKEN.encode() + b"\n\n")
        self.assert_refused(path, "64 lowercase hex")

    def test_one_trailing_newline_is_allowed(self) -> None:
        path = plant(temp_home(self) / "token", FAKE_TOKEN.encode() + b"\n")
        self.assertEqual(store_token.read_token(path, uid=UID), FAKE_TOKEN)


class ModeRefusalTest(unittest.TestCase):
    """`mode_refusal` checks type, ownership, and mode bits directly on every platform."""

    def test_mode_refusal_rules(self) -> None:
        self.assertIsNone(store_token.mode_refusal(stat.S_IFREG | 0o600, 1000, 1000))
        self.assertEqual(
            store_token.mode_refusal(stat.S_IFDIR | 0o700, 1000, 1000),
            "must be a regular file",
        )
        self.assertEqual(
            store_token.mode_refusal(stat.S_IFREG | 0o600, 1001, 1000),
            "must be owned by the current user",
        )
        self.assertIn(
            "mode is 640",
            store_token.mode_refusal(stat.S_IFREG | 0o640, 1000, 1000) or "",
        )


class TokenTextTest(unittest.TestCase):
    """`token_text`, the content rule alone, holds for any bytes at all."""

    def test_uppercase_hex_is_refused(self) -> None:
        with self.assertRaises(store_token.TokenError):
            store_token.token_text(FAKE_TOKEN.upper().encode(), Path("token"))

    def test_non_ascii_is_refused(self) -> None:
        with self.assertRaises(store_token.TokenError):
            store_token.token_text("é".encode() * 32, Path("token"))

    @given(st.binary(max_size=80))
    def test_fuzz_token_text(self, data: bytes) -> None:
        try:
            token = store_token.token_text(data, Path("token"))
        except store_token.TokenError as error:
            self.assertNotIn(repr(data), str(error))
            return
        self.assertRegex(token, r"\A[0-9a-f]{64}\Z")
        self.assertIn(data, (token.encode(), token.encode() + b"\n"))


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
