"""Shared test fixtures for the Spotify adapter Python CLI suite.

Provides ``FakeEnv``, which replaces all external seams (``signed_app``,
``launchd_agent``, and ``swift_build``) with in-memory recording fakes rooted in a
temporary directory so tests never touch the real host.

Entry point assumptions: imported by ``tests/test_sp_cli.py``.
"""

from __future__ import annotations

import io
import shutil
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType

import app_bundle
import app_host
import app_icon
import launchd_agent
import sp_ops
import swgate_model


@dataclass
class FakeEnv:
    """In-memory fake host and recording operations inside a temp directory."""

    root: Path
    home: Path
    script: Path
    out: io.StringIO = field(default_factory=io.StringIO)
    err: io.StringIO = field(default_factory=io.StringIO)
    calls: list[tuple[str, object]] = field(default_factory=list)
    installed_plists: dict[str, bytes] = field(default_factory=dict)
    identity: str = "Test Developer Identity"
    refuse_worktree: bool = False
    fail_build: bool = False
    fail_icon: bool = False
    fail_launchd: bool = False

    def make_host(self) -> app_host.Host:
        """Return a fake ``app_host.Host`` bound to this temp directory."""

        def fake_run(
            argv: object, *, cwd: Path, timeout: float
        ) -> subprocess.CompletedProcess[str]:
            self.calls.append(("run", (argv, cwd, timeout)))
            return subprocess.CompletedProcess(
                args=[], returncode=0, stdout="", stderr=""
            )

        def fake_launchctl_run(
            argv: Sequence[str], timeout: float
        ) -> subprocess.CompletedProcess[str]:
            self.calls.append(("launchctl", (list(argv), timeout)))
            return subprocess.CompletedProcess(
                args=list(argv), returncode=0, stdout="", stderr=""
            )

        ctl = launchd_agent.Launchctl(
            run=fake_launchctl_run,
            uid=501,
            clock=lambda: 0.0,
            sleep=lambda _s: None,
        )
        return app_host.Host(
            home=self.home,
            uid=501,
            pid=4242,
            script=self.script,
            now=lambda: 1_700_000_000.0,
            clock=lambda: 0.0,
            sleep=lambda _s: None,
            launchctl=ctl,
            run=fake_run,
            out=self.out,
            err=self.err,
            fstab=None,
        )

    def make_ops(self) -> sp_ops.AdapterOps:
        """Return an ``AdapterOps`` instance wired to recording fakes."""

        def fake_make_private(folder: Path) -> None:
            self.calls.append(("make_private", folder))
            folder.mkdir(parents=True, exist_ok=True)

        def fake_refuse_worktree(_host: app_host.Host) -> None:
            self.calls.append(("refuse_linked_worktree", None))
            if self.refuse_worktree:
                raise app_bundle.Refused("in a linked git worktree")

        def fake_sweep(data_dir: Path, own_pid: int, _err: object) -> list[Path]:
            self.calls.append(("sweep_stale_work", (data_dir, own_pid)))
            return []

        def fake_require_app_folder(folder: Path, data_dir: Path, uid: int) -> Path:
            self.calls.append(("require_app_folder", (folder, data_dir, uid)))
            folder.mkdir(parents=True, exist_ok=True)
            return folder

        def fake_swift_build(
            _host: app_host.Host,
            package: Path,
            scratch: Path,
            executable: str,
        ) -> Path:
            self.calls.append(("swift_build", (package, scratch, executable)))
            if self.fail_build:
                raise app_bundle.BuildFailed("swift build failed (exit 1)")
            bin_dir = scratch / "release"
            bin_dir.mkdir(parents=True, exist_ok=True)
            built = bin_dir / executable
            built.write_bytes(b"#!/bin/sh\n")
            return built

        def fake_build_icns(
            svg: Path,
            out_dir: Path,
            *,
            run: swgate_model.RunFn,
            small_svg: Path | None = None,
        ) -> Path:
            self.calls.append(("build_icns", (svg, out_dir, small_svg, run)))
            if self.fail_icon:
                raise app_bundle.BuildFailed("inkscape failed: exit 1: mock")
            out_dir.mkdir(parents=True, exist_ok=True)
            icns = out_dir / app_icon.ICNS_NAME
            icns.write_bytes(b"icns\x00\x00\x00\x08")
            return icns

        def fake_assemble(
            bundle_info: app_bundle.BundleSpec,
            out_dir: Path,
            built: Path,
            plist: bytes,
            *,
            resources: Mapping[str, Path] = MappingProxyType({}),
        ) -> Path:
            self.calls.append(
                ("assemble", (bundle_info.app_name, out_dir, built, dict(resources)))
            )
            out_dir.mkdir(parents=True, exist_ok=True)
            bundle = out_dir / bundle_info.app_name
            if bundle.exists():
                raise app_bundle.Refused(f"{bundle} already exists")
            exe = bundle / "Contents" / "MacOS" / bundle_info.executable
            exe.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(built, exe)
            (bundle / "Contents" / "Info.plist").write_bytes(plist)
            if resources:
                res_dir = bundle / "Contents" / "Resources"
                res_dir.mkdir(parents=True, exist_ok=True)
                for name, source in resources.items():
                    shutil.copy2(source, res_dir / name)
            return bundle

        def fake_read_identity(_host: app_host.Host, signing_config: Path) -> str:
            self.calls.append(("read_identity", signing_config))
            return self.identity

        def fake_sign_bundle(
            _host: app_host.Host,
            bundle: Path,
            identity: str,
            *,
            hardened_runtime: bool = False,
            entitlements: Path | None = None,
        ) -> None:
            self.calls.append(
                ("sign_bundle", (bundle, identity, hardened_runtime, entitlements))
            )

        def fake_swap_in(staged: Path, final: Path) -> None:
            self.calls.append(("swap_in", (staged, final)))
            if final.exists():
                shutil.rmtree(final)
            shutil.move(str(staged), str(final))

        def fake_register(_host: app_host.Host, bundle: Path) -> None:
            self.calls.append(("register_app", bundle))

        def fake_unregister(_host: app_host.Host, bundle: Path) -> None:
            self.calls.append(("unregister_app", bundle))

        def fake_install_agent(
            _ctl: launchd_agent.Launchctl,
            *,
            label: str,
            plist_path: Path,
            plist: bytes,
        ) -> None:
            self.calls.append(("install_agent", (label, plist_path)))
            if self.fail_launchd:
                raise launchd_agent.LaunchdError("launchctl bootstrap failed")
            plist_path.parent.mkdir(parents=True, exist_ok=True)
            plist_path.write_bytes(plist)
            self.installed_plists[label] = plist

        def fake_uninstall_agent(
            _ctl: launchd_agent.Launchctl,
            *,
            label: str,
            plist_path: Path,
        ) -> None:
            self.calls.append(("uninstall_agent", (label, plist_path)))
            if self.fail_launchd:
                raise launchd_agent.LaunchdError("launchctl bootout failed")
            plist_path.unlink(missing_ok=True)
            self.installed_plists.pop(label, None)

        return sp_ops.AdapterOps(
            swift_build=fake_swift_build,
            build_icns=fake_build_icns,
            assemble=fake_assemble,
            read_identity=fake_read_identity,
            sign_bundle=fake_sign_bundle,
            make_private=fake_make_private,
            refuse_linked_worktree=fake_refuse_worktree,
            sweep_stale_work=fake_sweep,
            swap_in=fake_swap_in,
            require_app_folder=fake_require_app_folder,
            register_app=fake_register,
            unregister_app=fake_unregister,
            install_agent=fake_install_agent,
            uninstall_agent=fake_uninstall_agent,
        )
