"""Tests for rl_status: the relay's health, its exit codes and the session-start lines."""

from __future__ import annotations

import dataclasses
import json
import plistlib
import subprocess
import sys
import unittest
from collections.abc import Sequence
from datetime import datetime
from unittest import mock

import _rl_fixtures  # noqa: F401 - the tripwire, and src/ on sys.path
import _rl_host_fixtures
import atomic_write
import contract
import launchd_agent
import rl_agents
import rl_app
import rl_config
import rl_status
import store_report
import store_token


@unittest.skipIf(sys.platform == "win32", "relay status fixture installs macOS app")
class StatusTestCase(unittest.TestCase):
    """A fake host holding a config, a token and a loaded agent: healthy until changed."""

    def setUp(self) -> None:
        self.kit = _rl_host_fixtures.make_kit(self)
        self.home = self.kit.home
        self.music = self.home / "Music" / "Albums"
        self.music.mkdir(parents=True)
        self.port = contract.load_defaults().relay_port
        self.config = rl_config.RelayConfig(
            port=self.port,
            roots=(self.music,),
            local_name="invented-mac.local",
            idle_after_s=rl_config.DEFAULT_IDLE_AFTER_S,
        )
        rl_config.write_config(self.home, self.config, self.kit.git.run)
        store_token.ensure_token(
            store_token.token_path(self.home), uid=self.kit.host.uid
        )
        plist = rl_agents.plist_path(self.home)
        plist.parent.mkdir(parents=True)
        plist.write_bytes(rl_agents.plist_bytes(self.kit.host))
        self.kit.launchd.loaded.add(rl_agents.LABEL)
        rl_app.install_app(self.kit.host)
        fetch_patch = mock.patch.object(
            rl_status, "fetch_now", return_value=(rl_status.Answer.SILENT, None)
        )
        fetch_patch.start()
        self.addCleanup(fetch_patch.stop)

    def gather(self) -> rl_status.StatusReport:
        return rl_status.gather(self.kit.host)

    def kinds(self, report: rl_status.StatusReport) -> list[str]:
        return [reason.kind for reason in report.reasons]


class ExitCodeTest(StatusTestCase):
    def test_healthy_is_0_with_no_reason(self) -> None:
        report = self.gather()
        self.assertEqual(report.exit_code, 0)
        self.assertEqual(report.reasons, ())

    def test_no_plist_is_2_not_installed(self) -> None:
        rl_agents.plist_path(self.home).unlink()
        report = self.gather()
        self.assertEqual(report.exit_code, 2)
        self.assertIn("not installed", report.reasons[0].text)
        self.assertEqual(self.kit.launchd.calls, [])

    def test_no_config_is_2_not_installed(self) -> None:
        rl_config.config_path(self.home).unlink()
        report = self.gather()
        self.assertEqual(report.exit_code, 2)
        self.assertIn("relay.toml", report.reasons[0].text)

    def test_an_unreadable_config_is_2_cannot_judge(self) -> None:
        rl_config.config_path(self.home).write_text(
            "port = [\n", encoding="utf-8", newline="\n"
        )
        report = self.gather()
        self.assertEqual(report.exit_code, 2)
        self.assertEqual(self.kinds(report), [store_report.CANNOT_JUDGE])
        self.assertIn("not valid TOML", report.reasons[0].text)

    def test_an_agent_not_loaded_is_1(self) -> None:
        self.kit.launchd.loaded.clear()
        report = self.gather()
        self.assertEqual(report.exit_code, 1)
        self.assertIn("absent, not loaded", report.reasons[0].text)

    def test_a_missing_root_is_1(self) -> None:
        self.music.rmdir()
        report = self.gather()
        self.assertEqual(report.exit_code, 1)
        self.assertIn("1 of 1 music roots is missing", report.reasons[0].text)
        self.assertIn(("music root", "$HOME/Music/Albums (missing)"), report.rows)

    def test_a_root_row_writes_the_home_as_home(self) -> None:
        rows = self.gather().rows
        self.assertIn(("music root", "$HOME/Music/Albums (present)"), rows)
        self.assertNotIn(str(self.home), "".join(value for _label, value in rows))

    def test_an_unreadable_token_is_1_with_the_home_redacted(self) -> None:
        store_token.token_path(self.home).chmod(0o644)
        report = self.gather()
        self.assertEqual(report.exit_code, 1)
        text = report.reasons[0].text
        self.assertIn("the token cannot be read", text)
        self.assertIn("$HOME", text)
        self.assertNotIn(str(self.home), text)

    def test_cannot_judge_outranks_needs_attention(self) -> None:
        report = rl_status.StatusReport(
            (),
            (
                store_report.Reason(store_report.NEEDS_ATTENTION, "a"),
                store_report.Reason(store_report.CANNOT_JUDGE, "b"),
            ),
            (),
        )
        self.assertEqual(report.exit_code, store_report.EXIT_CANNOT_JUDGE)


class AppCheckTest(StatusTestCase):
    """The agent must run the installed Listensmith Relay.app."""

    def write_plist(self, document: dict[str, object] | list[str]) -> None:
        rl_agents.plist_path(self.home).write_bytes(plistlib.dumps(document))

    def app_row(self, report: rl_status.StatusReport) -> tuple[str, str]:
        return next(row for row in report.rows if row[0] == "app")

    def test_a_healthy_install_has_the_app_present(self) -> None:
        self.assertEqual(self.app_row(self.gather()), ("app", "present"))

    def test_a_missing_app_is_1(self) -> None:
        rl_app.remove_app(self.home)
        report = self.gather()
        self.assertEqual(report.exit_code, 1)
        self.assertEqual(self.app_row(report), ("app", "missing"))
        self.assertIn("Listensmith Relay.app is missing", report.reasons[0].text)
        self.assertIn("relay install", report.reasons[0].text)

    def test_a_plist_that_runs_another_program_is_1(self) -> None:
        plist = plistlib.loads(rl_agents.plist_path(self.home).read_bytes())
        plist["ProgramArguments"][0] = "/usr/local/invented/bin/python3"
        self.write_plist(plist)
        report = self.gather()
        self.assertEqual(report.exit_code, 1)
        self.assertEqual(self.app_row(report), ("app", "not run by the agent"))
        self.assertIn("does not run Listensmith Relay.app", report.reasons[0].text)

    def test_a_plist_with_no_program_is_not_the_apps(self) -> None:
        for arguments in ([], "not a list", [7]):
            with self.subTest(arguments=arguments):
                self.write_plist(
                    {"Label": rl_agents.LABEL, "ProgramArguments": arguments}
                )
                report = self.gather()
                self.assertEqual(self.app_row(report), ("app", "not run by the agent"))

    def test_a_plist_that_is_not_a_dictionary_is_not_the_apps(self) -> None:
        self.write_plist(["invented"])
        self.assertEqual(self.app_row(self.gather()), ("app", "not run by the agent"))

    def test_an_unreadable_plist_is_1(self) -> None:
        self.assertEqual(rl_status.MAX_PROBE_BYTES, 64 * 1024)
        oversized = b" " * (rl_status.MAX_PLIST_BYTES + 1)
        for text in (
            b"not a plist",
            b'<?xml version="1.0"?><plist><dict><key>a</key>',
            oversized,
        ):
            with self.subTest(size=len(text)):
                rl_agents.plist_path(self.home).write_bytes(text)
                report = self.gather()
                self.assertEqual(report.exit_code, 1)
                self.assertEqual(self.app_row(report), ("app", "unknown"))
                self.assertIn(
                    "the agent's plist cannot be read", report.reasons[0].text
                )

    def test_a_legacy_copy_needs_attention(self) -> None:
        legacy = rl_app.legacy_path(self.home)
        info = legacy / "Contents" / "Info.plist"
        info.parent.mkdir(parents=True, exist_ok=True)
        info.write_bytes(plistlib.dumps({"CFBundleIdentifier": rl_app.APP.bundle_id}))
        report = self.gather()
        self.assertEqual(report.exit_code, 1)
        self.assertEqual(len(report.reasons), 1)
        text = report.reasons[0].text
        self.assertIn("an earlier copy remains at $HOME/", text)
        self.assertNotIn(str(self.home), text)
        self.assert_told_plainly(report)

    def assert_told_plainly(self, report: rl_status.StatusReport) -> None:
        """The JSON the Monitor reads asks for Claude, never for a terminal."""
        made = json.dumps(rl_status.report_json(report))
        self.assertIn("Claude can", made)
        for command in ("`", "run install", "relay install"):
            self.assertNotIn(command, made)
        self.assertIn("install", report.reasons[0].text)

    def test_the_json_never_sends_the_reader_to_a_terminal(self) -> None:
        self.write_plist({"Label": rl_agents.LABEL, "ProgramArguments": []})
        self.assert_told_plainly(self.gather())
        rl_agents.plist_path(self.home).write_bytes(b"not a plist")
        unread = self.gather()
        self.assert_told_plainly(unread)
        # The checks an unreadable plist stops are not made, so nothing has recovered.
        self.assertIn('"partial": true', json.dumps(rl_status.report_json(unread)))


class FormatTest(StatusTestCase):
    def test_the_lines_carry_the_verdict_both_addresses_and_the_rows(self) -> None:
        lines = rl_status.format_lines(self.gather())
        self.assertEqual(lines[0], "listensmith relay: HEALTHY (exit 0)")
        self.assertIn(f"page: http://invented-mac.local:{self.port}/", lines)
        self.assertIn(f"page: http://127.0.0.1:{self.port}/", lines)
        self.assertIn("| agent | loaded |", lines)
        self.assertIn("| token | readable |", lines)

    def test_the_bind_row_says_every_interface_when_unset(self) -> None:
        lines = rl_status.format_lines(self.gather())
        self.assertIn("| bind | every interface |", lines)

    def rebind(self, bind: str) -> list[str]:
        """The status lines after the config is rewritten to bind `bind`."""
        config = dataclasses.replace(self.config, bind=bind)
        rl_config.write_config(self.home, config, self.kit.git.run)
        return rl_status.format_lines(self.gather())

    def test_a_loopback_bind_lists_only_its_own_address(self) -> None:
        lines = self.rebind("127.0.0.1")
        self.assertIn("| bind | 127.0.0.1 |", lines)
        pages = [line for line in lines if line.startswith("page:")]
        self.assertEqual(pages, [f"page: http://127.0.0.1:{self.port}/"])

    def test_an_edited_bind_other_than_127_0_0_1_cannot_be_judged(self) -> None:
        path = rl_config.config_path(self.home)
        text = path.read_text()
        for bind in ("192.0.2.4", "::1"):
            with self.subTest(bind=bind):
                atomic_write.replace_text(path, text + f'bind = "{bind}"\n')
                lines = rl_status.format_lines(self.gather())
                self.assertEqual(lines[0], "listensmith relay: CANNOT JUDGE (exit 2)")
                self.assertIn("127.0.0.1", lines[1])

    def test_a_reason_is_listed_under_the_verdict(self) -> None:
        self.kit.launchd.loaded.clear()
        lines = rl_status.format_lines(self.gather())
        self.assertEqual(lines[0], "listensmith relay: NEEDS ATTENTION (exit 1)")
        self.assertTrue(lines[1].startswith("- needs attention: the agent is absent"))

    def test_not_installed_cannot_judge_and_prints_no_address(self) -> None:
        rl_config.config_path(self.home).unlink()
        lines = rl_status.format_lines(self.gather())
        self.assertEqual(lines[0], "listensmith relay: CANNOT JUDGE (exit 2)")
        self.assertFalse(any(line.startswith("page:") for line in lines))


class JsonTest(StatusTestCase):
    def test_the_addresses_follow_the_rows_as_page_rows(self) -> None:
        report = self.gather()
        made = rl_status.report_json(report)
        self.assertEqual((made["tool"], made["verdict"]), ("relay", "healthy"))
        self.assertEqual(
            made["rows"],
            [
                *([label, value] for label, value in report.rows),
                ["page", f"http://invented-mac.local:{self.port}/"],
                ["page", f"http://127.0.0.1:{self.port}/"],
            ],
        )
        self.assertIn(("bind", "every interface"), report.rows)  # so a JSON row too

    def test_a_reason_is_carried(self) -> None:
        self.kit.launchd.loaded.clear()
        made = rl_status.report_json(self.gather())
        self.assertEqual(made["exit_code"], 1)
        self.assertTrue(str(made["summary"]).startswith("the agent is absent"))


class SessionLinesTest(StatusTestCase):
    def test_healthy_is_silent(self) -> None:
        self.assertEqual(rl_status.session_lines(self.kit.host), [])

    def test_no_plist_is_silent(self) -> None:
        rl_agents.plist_path(self.home).unlink()
        self.kit.launchd.loaded.clear()
        self.assertEqual(rl_status.session_lines(self.kit.host), [])

    def test_one_line_per_reason_naming_the_details_command(self) -> None:
        self.kit.launchd.loaded.clear()
        self.music.rmdir()
        lines = rl_status.session_lines(self.kit.host)
        self.assertEqual(len(lines), 2)
        for line in lines:
            self.assertTrue(line.startswith("listensmith relay: needs attention -- "))
            self.assertTrue(
                line.endswith("; details: python listensmith.py relay status")
            )
            self.assertNotIn(str(self.home), line)

    def test_a_failing_check_is_one_line_naming_the_type(self) -> None:
        def broken(
            argv: Sequence[str], timeout: float
        ) -> subprocess.CompletedProcess[str]:
            raise RuntimeError("an invented failure with /private/detail")

        launchctl = dataclasses.replace(self.kit.host.launchctl, run=broken)
        host = dataclasses.replace(self.kit.host, launchctl=launchctl)
        self.assertEqual(
            rl_status.session_lines(host),
            ["listensmith relay: session check failed -- unexpected RuntimeError"],
        )

    def test_a_spent_budget_starts_no_call(self) -> None:
        def slow(
            argv: Sequence[str], timeout: float
        ) -> subprocess.CompletedProcess[str]:
            self.kit.launchd.time += store_report.SESSION_BUDGET_S + 1
            return self.kit.git.run(argv, timeout)

        host = dataclasses.replace(self.kit.host, run=slow)
        lines = rl_status.session_lines(host)
        # The config's git check spends the budget, so launchctl is never asked.
        self.assertEqual(self.kit.launchd.calls, [])
        self.assertEqual(len(lines), 1)
        self.assertIn("cannot judge -- the agent was not checked", lines[0])

    def test_a_launchctl_call_gets_the_short_limit(self) -> None:
        limits: list[float] = []

        def timed(
            argv: Sequence[str], timeout: float
        ) -> subprocess.CompletedProcess[str]:
            limits.append(timeout)
            return self.kit.launchd.run(argv, timeout)

        launchctl = dataclasses.replace(self.kit.host.launchctl, run=timed)
        rl_status.session_lines(dataclasses.replace(self.kit.host, launchctl=launchctl))
        self.assertEqual(limits, [launchd_agent.SESSION_CALL_TIMEOUT_S])


class FrameTest(StatusTestCase):
    """The report's frame is `store_report`'s: a piece patched there shows here."""

    def test_the_lines_are_the_shared_frame_s_with_the_addresses(self) -> None:
        report = self.gather()
        with mock.patch.object(
            store_report, "format_lines", return_value=["invented"]
        ) as shared:
            self.assertEqual(rl_status.format_lines(report), ["invented"])
        stem, _report, notes = shared.call_args.args
        self.assertEqual(stem, "listensmith relay")
        self.assertIn(f"page: http://127.0.0.1:{self.port}/", notes)

    def test_the_session_lines_are_the_shared_frame_s(self) -> None:
        with mock.patch.object(
            store_report, "session_lines", return_value=["invented"]
        ):
            self.assertEqual(rl_status.session_lines(self.kit.host), ["invented"])

    def test_the_home_is_written_as_the_shared_token(self) -> None:
        with mock.patch.object(store_report, "HOME_TOKEN", "~"):
            rows = self.gather().rows
        self.assertIn(("music root", "~/Music/Albums (present)"), rows)

    def test_the_budget_is_the_shared_one(self) -> None:
        real = store_report.budgeted
        with mock.patch.object(store_report, "budgeted", side_effect=real) as shared:
            self.gather()
        shared.assert_called_once()

    def test_the_report_is_the_shared_kind(self) -> None:
        self.assertIsInstance(self.gather(), store_report.StatusReport)


class ClientsRowTest(StatusTestCase):
    """The optional `clients` row from probing the live loopback relay."""

    def test_reachable_relay_with_empty_clients_shows_none_yet(self) -> None:
        with mock.patch.object(
            rl_status,
            "fetch_now",
            return_value=(
                rl_status.Answer.RELAY,
                {"state": "idle", "clients_seen": {}},
            ),
        ):
            rows = dict(self.gather().rows)
        self.assertEqual(rows["clients"], "none yet")

    def test_reachable_relay_with_clients_formats_them_newest_first(self) -> None:
        with mock.patch.object(
            rl_status,
            "fetch_now",
            return_value=(
                rl_status.Answer.RELAY,
                {
                    "state": "playing",
                    "clients_seen": {
                        "listensmith-ytm-chrome": 1793000200,
                        "scrobbler": 1793000100,
                    },
                },
            ),
        ):
            rows = dict(self.gather().rows)
        self.assertTrue(rows["clients"].startswith("listensmith-ytm-chrome (20"))
        self.assertIn(", scrobbler (20", rows["clients"])

    def test_reachable_relay_without_clients_seen_omits_clients_row(self) -> None:
        with mock.patch.object(
            rl_status,
            "fetch_now",
            return_value=(rl_status.Answer.RELAY, {"state": "idle"}),
        ):
            rows = dict(self.gather().rows)
        self.assertNotIn("clients", rows)

    def test_spent_budget_omits_clients_row_without_probing(self) -> None:
        spent = store_report.Budget(lambda: 100.0, 0.0)
        with mock.patch.object(rl_status, "fetch_now") as fetch_now:
            result = rl_status.clients_row(
                self.port, spent, datetime.now().astimezone()
            )
        self.assertIsNone(result)
        fetch_now.assert_not_called()


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
