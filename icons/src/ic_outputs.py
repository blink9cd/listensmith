"""Where each icon output is committed, writing them, and telling a stale one.

SVG outputs are compared as text with what `ic_art` writes now. The home-screen PNG is
rendered by Inkscape, whose bytes vary by version, so it is judged by the SHA-256 of the
SVG it was rendered from, recorded in the manifest `MANIFEST` names. Inkscape renders into
a private temporary folder; the PNG is read back, stripped of every metadata chunk and
then replaced atomically, so the tree never holds a half-written or unstripped image. A
target whose project is absent from the tree (an export of one project) is skipped and
named, never counted stale. In an export of listensmith the project's folders sit at
the root itself, and `own_path` and `locate` find each output there (`find_root`).

Entry point assumptions: imported, with this folder on ``sys.path``; it imports `ic_libs`
first, which puts `atomic_write`, `inkscape_locate` and swift_gate's run seam on the path.
"""

from __future__ import annotations

import hashlib
import json
import struct
import subprocess
import tempfile
from pathlib import Path, PurePosixPath
from typing import Final

import ic_libs  # noqa: F401 - first: puts the shared libraries below on sys.path
import atomic_write  # noqa: E402 - on sys.path once ic_libs is imported
import ic_art  # noqa: E402 - beside this module
import ic_menu  # noqa: E402 - beside this module
import inkscape_locate  # noqa: E402 - on sys.path once ic_libs is imported
from swgate_model import RunFn  # noqa: E402 - on sys.path once ic_libs is imported

PNG_TARGET: Final = "projects/listensmith/live/apple-touch-icon.png"
#: The home-screen icon's side: iOS's own size for a phone's home screen.
PNG_PX: Final = 180
#: The bound on the one render.
RENDER_TIMEOUT_S: Final = 120
#: The most a rendered PNG may weigh before it is refused unread: a 180 pixel square
#: of RGBA is about 130 KB uncompressed, so this is far past any honest render.
MAX_PNG_BYTES: Final = 4 * 1024 * 1024
#: The manifest recording the PNG's source hash, repository-relative.
MANIFEST: Final = "projects/listensmith/icons/png-sources.json"
#: The folder that marks a repository root: the nearest ancestor holding it.
PROJECT: Final = PurePosixPath("projects/listensmith")
#: The project's front module, which an export of listensmith holds at its root (the
#: export ships the project's folders there, with no `projects/` above them).
EXPORT_MARKER: Final = "listensmith.py"
#: How many leading parts of a target name its project (`projects/<name>`).
_PROJECT_PARTS: Final = 2
_APP_OUTPUTS: Final[dict[ic_art.App, tuple[str, str]]] = {
    "apple-music": ("projects/listensmith/apple_music_adapter/icon", "app-icon"),
    "monitor": ("projects/listensmith/monitor/icon", "app-icon"),
    "relay": ("projects/listensmith/relay/icon", "app-icon"),
    "launcher": ("projects/listensmith/monitor/icon", "launcher-icon"),
    "podcasts": ("projects/listensmith/podcasts_adapter/icon", "app-icon"),
    "tray": ("projects/listensmith/tray/icon", "app-icon"),
    "lyricsmith": ("projects/lyricsmith/dock/icon", "app-icon"),
    "tagsmith": ("projects/tagsmith/dock/icon", "app-icon"),
    "albumsmith": ("projects/albumsmith/dock/icon", "app-icon"),
}
#: The unbadged apps' menu icons, the SVG outputs with no small twin.
MENU_TARGETS: Final[dict[ic_art.Unbadged, str]] = {
    "lyricsmith": "projects/lyricsmith/dock/icon/menu-icon.svg",
    "tagsmith": "projects/tagsmith/dock/icon/menu-icon.svg",
    "albumsmith": "projects/albumsmith/dock/icon/menu-icon.svg",
}

#: The eight bytes every PNG opens with.
PNG_SIGNATURE: Final = b"\x89PNG\r\n\x1a\n"
#: A chunk's length and type, and its trailing CRC, in bytes.
_CHUNK_HEAD: Final = 8
_CHUNK_CRC: Final = 4
#: The chunks a stripped PNG keeps: the image itself and what changes how it looks.
#: Everything else (text, time, physical size, EXIF) is metadata and is dropped.
KEPT_CHUNKS: Final = frozenset(
    {
        b"IHDR",
        b"PLTE",
        b"IDAT",
        b"IEND",
        b"tRNS",
        b"gAMA",
        b"cHRM",
        b"sRGB",
        b"iCCP",
        b"sBIT",
    }
)
_END: Final = b"IEND"


class RenderError(RuntimeError):
    """Inkscape could not run, failed, or wrote no usable PNG."""


class ManifestError(ValueError):
    """The manifest exists but cannot be read as a map of path to hash."""


class RootNotFound(LookupError):
    """No ancestor of the starting point holds the listensmith project."""


def svg_targets() -> dict[str, str]:
    """Each committed SVG's repository-relative path and the text it must hold."""
    targets = {"projects/listensmith/live/icon.svg": ic_art.favicon_svg()}
    for app, (folder, stem) in _APP_OUTPUTS.items():
        targets[f"{folder}/{stem}.svg"] = ic_art.app_icon_svg(app, small=False)
        targets[f"{folder}/{stem}-small.svg"] = ic_art.app_icon_svg(app, small=True)
    for app, path in MENU_TARGETS.items():
        targets[path] = ic_menu.menu_icon_svg(app)
    return targets


def source_hash(text: str) -> str:
    """The SHA-256 of an SVG's text, as the manifest records it."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def project_of(path: str) -> str:
    """The project a target belongs to: its first two parts, `projects/<name>`."""
    return PurePosixPath(*PurePosixPath(path).parts[:_PROJECT_PARTS]).as_posix()


def is_tree_root(path: Path) -> bool:
    """Whether `path` is a root this tool works in: the repository's, or an export's."""
    return _is_repository(path) or (path / EXPORT_MARKER).is_file()


def _is_repository(root: Path) -> bool:
    """Whether `root` is the repository's shape, with every project under `projects/`."""
    return root.joinpath(*PROJECT.parts).is_dir()


def own_path(root: Path, name: str) -> Path:
    """Where listensmith's own file `name` (repository-relative) is, in either shape.

    An export of listensmith holds the project's folders directly under its root.
    """
    if _is_repository(root):
        return root / name
    return root / PurePosixPath(name).relative_to(PROJECT)


def locate(root: Path, name: str) -> Path | None:
    """Where target `name` is in this tree, or None when its project is absent."""
    if PurePosixPath(name).is_relative_to(PROJECT):
        return own_path(root, name)
    if _is_repository(root) and (root / project_of(name)).is_dir():
        return root / name
    return None


def skipped(root: Path) -> list[str]:
    """The targets whose project is absent from this tree."""
    paths = [*svg_targets(), PNG_TARGET]
    return [path for path in paths if locate(root, path) is None]


def _svg_is_current(target: Path, text: str) -> bool:
    """Whether the committed SVG at `target` exists and holds exactly `text`."""
    return target.is_file() and target.read_text(encoding="utf-8") == text


def stale(root: Path, manifest: dict[str, str]) -> list[str]:
    """The present targets that are missing or differ from what ic_art writes now."""
    found = []
    for path, text in svg_targets().items():
        target = locate(root, path)
        if target is not None and not _svg_is_current(target, text):
            found.append(path)
    current = source_hash(ic_art.home_icon_svg())
    png = own_path(root, PNG_TARGET)
    if not png.is_file() or manifest.get(PNG_TARGET) != current:
        found.append(PNG_TARGET)
    return found


def _is_critical(kind: bytes) -> bool:
    """Whether a chunk type, already known to be four ASCII letters, is critical.

    Its first letter is uppercase (PNG's bit 5 clear).
    """
    return kind[:1].isupper()


# fuzz-target
def strip_png_metadata(data: bytes) -> bytes:
    """`data` with every chunk outside `KEPT_CHUNKS` dropped; ValueError when not a PNG.

    Kept chunks are copied verbatim, CRC included. The input must be one whole PNG: the
    signature, whole chunks, and nothing after `IEND`. An unknown critical chunk is
    refused rather than dropped, since dropping one would change the image itself.
    """
    if not data.startswith(PNG_SIGNATURE):
        raise ValueError("not a PNG: wrong signature")
    kept = [PNG_SIGNATURE]
    offset = len(PNG_SIGNATURE)
    while offset < len(data):
        if offset + _CHUNK_HEAD > len(data):
            raise ValueError("not a PNG: truncated chunk header")
        (length,) = struct.unpack_from(">I", data, offset)
        kind = data[offset + 4 : offset + _CHUNK_HEAD]
        # PNG types are four ASCII letters (bytes.isalpha is ASCII-only); any other type
        # cannot be read as critical or ancillary, so it is refused, never guessed.
        if not kind.isalpha():
            raise ValueError(f"not a PNG: invalid chunk type {kind!r}")
        end = offset + _CHUNK_HEAD + length + _CHUNK_CRC
        if end > len(data):
            raise ValueError("not a PNG: truncated chunk")
        if kind in KEPT_CHUNKS:
            kept.append(data[offset:end])
        elif _is_critical(kind):
            raise ValueError(f"not a PNG: unknown critical chunk {kind!r}")
        offset = end
        if kind == _END:
            if offset != len(data):
                raise ValueError("not a PNG: bytes after IEND")
            return b"".join(kept)
    raise ValueError("not a PNG: no IEND chunk")


def _inkscape_argv(source: Path, output: Path) -> list[str]:
    """The Inkscape command rendering `source` to a `PNG_PX` square PNG at `output`."""
    return [
        inkscape_locate.discover_inkscape(None),
        str(source),
        "--export-type=png",
        f"--export-width={PNG_PX}",
        f"--export-height={PNG_PX}",
        f"--export-filename={output}",
    ]


def _run_inkscape(work: Path, run: RunFn) -> bytes:
    """Render the home-screen icon inside `work` and return the PNG's bytes, unstripped."""
    source = work / "home-icon.svg"
    output = work / "home-icon.png"
    source.write_text(ic_art.home_icon_svg(), encoding="utf-8", newline="\n")
    try:
        done = run(_inkscape_argv(source, output), cwd=work, timeout=RENDER_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError) as error:
        raise RenderError(f"inkscape could not run: {error}") from error
    if done.returncode != 0:
        raise RenderError(f"inkscape failed: exit {done.returncode}")
    if not output.is_file():
        raise RenderError("inkscape wrote no PNG")
    if output.stat().st_size > MAX_PNG_BYTES:
        raise RenderError(f"inkscape wrote a PNG larger than {MAX_PNG_BYTES} bytes")
    return output.read_bytes()


def _render_png(root: Path, run: RunFn) -> None:
    """Render, strip and replace the home-screen PNG; RenderError when that fails."""
    # A private temporary folder, so a failed render leaves nothing beside the
    # committed files and the committed PNG is only ever replaced whole.
    with tempfile.TemporaryDirectory() as work:
        rendered = _run_inkscape(Path(work), run)
    try:
        stripped = strip_png_metadata(rendered)
    except ValueError as error:
        raise RenderError(f"inkscape wrote {error}") from error
    png = own_path(root, PNG_TARGET)
    png.parent.mkdir(parents=True, exist_ok=True)
    atomic_write.replace_bytes(png, stripped)


def write_all(root: Path, *, run: RunFn) -> dict[str, str]:
    """Write every present target; returns the manifest recording the PNG's source."""
    for path, text in svg_targets().items():
        target = locate(root, path)
        if target is not None:
            target.parent.mkdir(parents=True, exist_ok=True)
            atomic_write.replace_text(target, text)
    _render_png(root, run)
    return {PNG_TARGET: source_hash(ic_art.home_icon_svg())}


def read_manifest(root: Path) -> dict[str, str]:
    """The manifest under `root`; empty when absent, ManifestError when unreadable."""
    path = own_path(root, MANIFEST)
    if not path.exists():
        return {}
    try:
        loaded: object = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ManifestError(f"{MANIFEST}: {error}") from error
    if not isinstance(loaded, dict) or not all(
        isinstance(key, str) and isinstance(value, str) for key, value in loaded.items()
    ):
        raise ManifestError(f"{MANIFEST}: not a map of path to hash")
    return dict(loaded)


def write_manifest(root: Path, manifest: dict[str, str]) -> None:
    """Replace the manifest under `root` with `manifest`, sorted and newline-ended."""
    text = json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    atomic_write.replace_text(own_path(root, MANIFEST), text)


def find_root(start: Path) -> Path:
    """The nearest root above `start`: a repository's, or an export's.

    Ancestors are walked nearest-first, so an export written inside a checkout is its
    own root rather than the enclosing repository. The repository's own project folder
    also holds the front module that marks an export, so it is passed over, and the walk
    goes on to the repository two levels up. RootNotFound when neither is found.
    """
    for ancestor in start.resolve().parents:
        if _is_repository(ancestor):
            return ancestor
        if (ancestor / EXPORT_MARKER).is_file() and not _is_repository_project(
            ancestor
        ):
            return ancestor
    raise RootNotFound(f"no {PROJECT} or export of it above {start}")


def _is_repository_project(folder: Path) -> bool:
    """Whether `folder` is a repository's `projects/listensmith`, not an export's root."""
    above = folder.parent.parent
    return _is_repository(above) and folder == above.joinpath(*PROJECT.parts)
