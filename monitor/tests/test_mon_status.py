"""mon_status: the Monitor's health as rows and reasons, its JSON, and its session lines.

Every check runs against `_mon_fixtures`' fakes on a temporary home: launchd is a
scripted set of labels and codesign a scripted exit, so nothing here asks the real
launchd or reads the real ~/Library.
"""

from __future__ import annotations

import dataclasses
import json
import plistlib
import subprocess
import sys
import unittest
from collections.abc import Sequence
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _mon_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import atomic_write  # noqa: E402 - on sys.path once _mon_fixtures is imported
import mk_status  # noqa: E402 - on sys.path once _mon_fixtures is imported
import mon_status  # noqa: E402 - on sys.path once _mon_fixtures is imported


class StatusCase(unittest.TestCase):
    """A fresh kit per test."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)

    def gather(self) -> mk_status.StatusReport:
        """The report for the kit."""
        return mon_status.gather_status(self.kit.host, self.kit.layout)

    def rows(self) -> dict[str, str]:
        """The report's rows, by label."""
        return dict(self.gather().rows)

    def reasons(self) -> list[str]:
        """The report's reasons, as `kind: text`."""
        return [f"{r.kind}: {r.text}" for r in self.gather().reasons]


class NotInstalledTest(StatusCase):
    """No agent plist is "not installed": exit 2 and nothing else asked."""

    def test_no_plist_is_not_installed(self) -> None:
        report = self.gather()
        self.assertEqual(report.exit_code, 2)
        self.assertEqual(report.rows, (("agent", "not installed"),))
        self.assertEqual(self.reasons(), ["cannot judge: not installed"])
        self.assertEqual(self.kit.tools.calls, [])


class SwitchedOffTest(StatusCase):
    """A disabled agent reports off ahead of every other check."""

    def test_a_disabled_agent_is_the_off_report(self) -> None:
        self.kit.disabled.add(self.kit.layout.launchd_label)
        report = self.gather()
        self.assertTrue(report.off)
        self.assertEqual(report.exit_code, 0)
        self.assertEqual(report.verdict, "off")
        self.assertEqual(report.rows, (("agent", "switched off"),))
        self.assertEqual(report.reasons, ())
        self.assertEqual(self.kit.tools.calls, [])

    def test_an_off_report_formats_text_and_json_and_no_session_lines(self) -> None:
        self.kit.install_app()
        self.kit.disabled.add(self.kit.layout.launchd_label)
        report = self.gather()
        lines = mon_status.format_lines(report)
        self.assertEqual(lines[0], "listensmith monitor: off (switched off) (exit 0)")
        self.assertIn("| agent | switched off |", lines)
        document = mon_status.report_json(report)
        self.assertEqual(document["exit_code"], 0)
        self.assertEqual(document["verdict"], "off")
        self.assertEqual(document["summary"], "off (switched off)")
        self.assertEqual(mon_status.session_lines(self.kit.host, self.kit.layout), [])

    def test_an_unreadable_switch_needs_attention_and_checks_continue(self) -> None:
        self.kit.install_app()
        self.kit.failing.add("print-disabled")
        report = self.gather()
        self.assertFalse(report.off)
        self.assertEqual(report.exit_code, 1)
        self.assertEqual(dict(report.rows)["switch"], "unreadable")
        self.assertEqual(dict(report.rows)["agent"], "loaded")
        self.assertIn(
            "needs attention: whether the agent is switched off cannot be read",
            self.reasons(),
        )


class HealthyTest(StatusCase):
    """An installed, loaded, signed app with good settings is healthy."""

    def test_a_full_install_is_healthy(self) -> None:
        self.kit.install_app()
        report = self.gather()
        self.assertEqual(report.exit_code, 0, report.reasons)
        rows = dict(report.rows)
        self.assertEqual(rows["agent"], "loaded")
        self.assertEqual(rows["process"], "running")
        self.assertEqual(rows["app"], "signed")
        self.assertEqual(rows["settings"], "ok")
        self.assertEqual(rows["relay"], "http://127.0.0.1:47832/")

    def test_a_legacy_copy_in_the_data_folder_needs_attention(self) -> None:
        self.kit.install_app()
        legacy = self.kit.paths.legacy_bundle
        (legacy / "Contents").mkdir(parents=True)
        (legacy / "Contents" / "Info.plist").write_bytes(
            plistlib.dumps({"CFBundleIdentifier": self.kit.layout.bundle_id})
        )
        report = self.gather()
        self.assertEqual(report.exit_code, 1)
        self.assertTrue(any(str(legacy) in r.text for r in report.reasons))

    def test_no_app_dir_skips_legacy_check(self) -> None:
        self.kit.layout = dataclasses.replace(self.kit.layout, app_dir=None)
        self.kit.paths = self.kit.layout.paths(self.kit.home)
        self.kit.install_app()
        report = self.gather()
        self.assertEqual(report.exit_code, 0, report.reasons)


class AgentTest(StatusCase):
    """The agent's state: absent needs attention, an odd answer cannot be judged."""

    def test_an_unloaded_agent_needs_attention(self) -> None:
        self.kit.install_app()
        self.kit.launchd.loaded.clear()
        self.assertEqual(self.rows()["agent"], "absent")
        self.assertIn(
            "needs attention: the agent is absent, not loaded", self.reasons()
        )

    def test_an_unexpected_answer_cannot_be_judged(self) -> None:
        self.kit.install_app()
        self.kit.launchd.unknown.add(self.kit.layout.launchd_label)
        report = self.gather()
        self.assertEqual(report.exit_code, 2)
        self.assertEqual(dict(report.rows)["agent"], "unknown")


class ProcessTest(StatusCase):
    """A loaded agent's process: running is healthy, a failed exit needs attention."""

    def judge(self, text: str) -> tuple[str, list[str]]:
        """The process row and the reasons, with launchctl printing `text`."""
        self.kit.install_app()
        self.kit.print_text = text
        report = self.gather()
        return dict(report.rows)["process"], [r.text for r in report.reasons]

    def test_a_running_app_is_healthy(self) -> None:
        self.assertEqual(self.judge(fx.PRINT_RUNNING), ("running", []))

    def test_a_failed_exit_needs_attention(self) -> None:
        row, reasons = self.judge(fx.PRINT_FAILED)
        self.assertEqual(row, "not running")
        self.assertEqual(reasons, ["the app last exited 1"])


class AppTest(StatusCase):
    """The installed app: missing or failing its signature needs attention."""

    def test_a_missing_app_needs_attention(self) -> None:
        self.kit.install_app()
        executable = self.kit.paths.app_bundle / "Contents" / "MacOS"
        (executable / "listensmith-monitor").unlink()
        self.assertEqual(self.rows()["app"], "missing")
        self.assertTrue(any("the app is missing" in r for r in self.reasons()))

    def test_a_failing_signature_needs_attention(self) -> None:
        self.kit.install_app()
        self.kit.tools.verify_rc = 1
        self.assertEqual(self.rows()["app"], "signature fails")
        self.assertTrue(any("codesign --verify" in r for r in self.reasons()))

    def test_codesign_that_cannot_run_cannot_be_judged(self) -> None:
        self.kit.install_app()
        self.kit.tools.missing.add("codesign")
        report = self.gather()
        self.assertEqual(report.exit_code, 2)
        self.assertEqual(dict(report.rows)["app"], "unchecked")

    def test_the_verify_is_strict_on_the_installed_app(self) -> None:
        self.kit.install_app()
        self.gather()
        verify = self.kit.tools.calls[-1]
        self.assertEqual(verify[:3], ["codesign", "--verify", "--strict"])
        self.assertEqual(Path(verify[-1]), self.kit.paths.app_bundle)


class SettingsTest(StatusCase):
    """The settings: missing, unreadable, refused, or naming a missing file."""

    def test_missing_settings_need_attention(self) -> None:
        self.kit.install_app()
        self.kit.paths.settings_file.unlink()
        self.assertEqual(self.rows()["settings"], "missing")
        self.assertTrue(any("monitor install" in r for r in self.reasons()))

    def test_refused_settings_need_attention(self) -> None:
        self.kit.install_app()
        self.kit.write_settings(format=2)
        self.assertEqual(self.rows()["settings"], "refused")
        self.assertTrue(any("format" in r for r in self.reasons()))

    def test_a_link_in_place_of_the_settings_is_refused(self) -> None:
        self.kit.install_app()
        target = self.kit.home / "elsewhere.json"
        self.kit.paths.settings_file.rename(target)
        self.kit.paths.settings_file.symlink_to(target)
        self.assertEqual(self.rows()["settings"], "unreadable")

    def test_settings_over_the_cap_are_unreadable(self) -> None:
        self.kit.install_app()
        self.kit.write_settings_bytes(b" " * (mon_status.SETTINGS_MAX_BYTES + 1))
        self.assertEqual(self.rows()["settings"], "unreadable")

    def test_a_named_file_that_is_gone_needs_attention(self) -> None:
        self.kit.install_app()
        for name, path in (
            ("python", self.kit.python),
            ("listensmith", self.kit.listensmith),
            ("scrobbler", self.kit.scrobbler),
        ):
            with self.subTest(name=name):
                path.unlink()
                self.assertEqual(self.rows()["settings"], "names a missing file")
                self.assertTrue(any(name in r for r in self.reasons()))
                atomic_write.replace_text(path, "")

    def test_settings_naming_no_scrobbler_are_ok(self) -> None:
        # No scrobbler is a choice install made, not a missing piece.
        self.kit.install_app()
        document = self.kit.settings_document()
        del document["scrobbler"]
        self.kit.write_settings_bytes(json.dumps(document).encode())
        report = self.gather()
        self.assertEqual(report.exit_code, 0, report.reasons)
        self.assertEqual(dict(report.rows)["settings"], "ok")


class BudgetTest(StatusCase):
    """A session check clamps each launchctl and codesign call to what remains."""

    def test_every_call_is_clamped_to_the_budget(self) -> None:
        self.kit.install_app()
        seen: list[float] = []
        tools_run = self.kit.tools.run

        def timed(
            argv: Sequence[str], *, cwd: Path, timeout: float
        ) -> subprocess.CompletedProcess[str]:
            seen.append(timeout)
            return tools_run(argv, cwd=cwd, timeout=timeout)

        host = dataclasses.replace(self.kit.host, run=timed)
        mon_status.gather_status(host, self.kit.layout, budget_s=3.0)
        self.assertEqual(seen, [3.0])

    def test_a_spent_budget_starts_no_call(self) -> None:
        self.kit.install_app()
        report = mon_status.gather_status(self.kit.host, self.kit.layout, budget_s=0.0)
        self.assertEqual(report.exit_code, 75)
        self.assertEqual(self.kit.tools.calls, [])


class FormsTest(StatusCase):
    """The text lines, the JSON object, and the session lines."""

    def test_the_text_form_leads_with_the_verdict(self) -> None:
        self.kit.install_app()
        lines = mon_status.format_lines(self.gather())
        self.assertEqual(lines[0], "listensmith monitor: HEALTHY (exit 0)")
        self.assertIn("| agent | loaded |", lines)

    def test_the_json_names_this_tool(self) -> None:
        self.kit.install_app()
        self.kit.launchd.loaded.clear()
        document = mon_status.report_json(self.gather())
        self.assertEqual(document["format"], 1)
        self.assertEqual(document["tool"], "monitor")
        self.assertEqual(document["exit_code"], 1)
        self.assertEqual(document["verdict"], "needs attention")
        self.assertEqual(document["summary"], "the agent is absent, not loaded")
        self.assertEqual(
            document["reasons"],
            [{"kind": "needs attention", "text": "the agent is absent, not loaded"}],
        )

    def test_no_session_line_when_not_installed(self) -> None:
        self.assertEqual(mon_status.session_lines(self.kit.host, self.kit.layout), [])

    def test_no_session_line_when_healthy(self) -> None:
        self.kit.install_app()
        self.assertEqual(mon_status.session_lines(self.kit.host, self.kit.layout), [])

    def test_a_session_line_per_reason_with_the_home_redacted(self) -> None:
        self.kit.install_app()
        (self.kit.paths.app_bundle / "Contents/MacOS/listensmith-monitor").unlink()
        lines = mon_status.session_lines(self.kit.host, self.kit.layout)
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith("listensmith monitor: needs attention -- "))
        self.assertIn("$HOME", lines[0])
        self.assertNotIn(str(self.kit.home), lines[0])
        self.assertIn("details: python listensmith.py monitor status", lines[0])

    def test_a_session_check_that_fails_is_one_line(self) -> None:
        self.kit.install_app()

        def broken(
            _argv: Sequence[str], _timeout: float
        ) -> subprocess.CompletedProcess[str]:
            raise RuntimeError("invented")

        launchctl = dataclasses.replace(self.kit.host.launchctl, run=broken)
        host = dataclasses.replace(self.kit.host, launchctl=launchctl)
        lines = mon_status.session_lines(host, self.kit.layout)
        self.assertEqual(
            lines,
            ["listensmith monitor: session check failed -- unexpected RuntimeError"],
        )

    def test_the_rows_name_the_launch_constraint_after_the_process(self) -> None:
        # The kit's agent check adds launchd's launch-constraint key; the fixture's
        # print carries no constraint block, so the row reads "none".
        self.kit.install_app()
        rows = self.gather().rows
        self.assertEqual(
            [label for label, _ in rows],
            ["agent", "process", "launch constraint", "app", "settings", "relay"],
        )
        self.assertEqual(dict(rows)["launch constraint"], "none")


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
