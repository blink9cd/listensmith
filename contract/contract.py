"""The listensmith contract: load its record schemas and validate a record against them.

Both sides of the contract use these files: listensmith's own tools import this module,
and the scrobbler keeps a checked copy of the schemas, defaults and samples.
Everything is read from beside this file; nothing is fetched from the network, because
the registry is built with no retriever and every $id sits under the never-resolving
.invalid domain.
"""

from __future__ import annotations

import argparse
import functools
import json
import sys
import tomllib
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final

# The shared libraries, the UTF-8 stdio policy and the help formatter, each at one fixed
# place: the folder of that name at the repository root, this file's grandparent. A search
# up the ancestors would also take a same-named folder planted above the checkout. See
# stdio_utf8/stdio_utf8.md, "Importing it from a sibling tool".
sys.path += [
    str(Path(__file__).resolve().parents[1] / library)
    for library in ("stdio_utf8", "help_formatter")
]

import help_formatter  # noqa: E402 - import follows the sys.path bootstrap above
import stdio_utf8  # noqa: E402 - import follows the sys.path bootstrap above
from jsonschema import Draft202012Validator  # noqa: E402 - after the bootstrap
from jsonschema.exceptions import (  # noqa: E402 - after the bootstrap
    SchemaError,
    ValidationError,
)
from referencing import Registry, Resource  # noqa: E402 - after the bootstrap
from referencing.exceptions import (  # noqa: E402 - after the bootstrap
    NoSuchResource,
    Unresolvable,
)
from referencing.jsonschema import DRAFT202012, Schema  # noqa: E402 - after the bootstrap

CONTRACT_DIR = Path(__file__).resolve().parent
SCHEMA_DIR = CONTRACT_DIR / "schemas"
SAMPLES_DIR = CONTRACT_DIR / "samples"
DEFAULTS_FILE = CONTRACT_DIR / "defaults.json"
#: The project manifest, whose `[project].version` `project_version` reads. It sits one
#: level above this folder.
PYPROJECT: Final = CONTRACT_DIR.parent / "pyproject.toml"
#: What `project_version` answers when the manifest cannot be read.
UNKNOWN_VERSION: Final = "unknown"
#: The command a reader types, from the project's root, to run a role: the dispatcher run
#: by the Python it names, since installing the project installs no command. Every
#: command a role prints for its reader to run starts with it, and the dispatcher's suite
#: pins it to the dispatcher's own file name, so the two cannot drift apart.
DISPATCHER_COMMAND: Final = "python listensmith.py"
# Every schema's $id is this base plus its file name, so relative $refs between the
# files resolve inside the registry. RFC 2606 reserves .invalid: it never resolves.
BASE_URI = "https://listensmith.invalid/contract/1/"
# The defaults.json key holding ListenBrainz's MAX_LISTEN_SIZE, at the pinned value. The value
# itself lives only in that file, so the scrobbler's copy carries it too; MAX_LISTEN_SIZE
# below is read from it.
LISTEN_LIMIT_KEY: Final = "max_listen_size"
# The defaults.json key holding the relay's end allowance; the value lives only there.
END_TOLERANCE_KEY: Final = "end_tolerance_seconds"
# Which schema file governs each listen_type.
SCHEMA_BY_LISTEN_TYPE = {
    "single": "listen.schema.json",
    "import": "listen.schema.json",
    "playing_now": "now_playing.schema.json",
}
# The schema file governing a play-count baseline, which is not a listen.
BASELINE_SCHEMA: Final = "baseline.schema.json"
# The key that marks a document as a baseline rather than a submission.
BASELINE_KEY: Final = "baseline_type"
# Rules whose jsonschema message embeds the whole failing instance; short_message replaces it.
_BRANCHING = frozenset({"anyOf", "oneOf"})
# How a message names a whole object or array instead of printing it.
_CONTAINER_NAMES: Final[dict[type, str]] = {dict: "the object", list: "the array"}
UNEVALUATED: Final = "unevaluatedProperties"
EXIT_VALID, EXIT_INVALID, EXIT_UNREADABLE = 0, 1, 2
# IANA's user ports. 49152 and up is the ephemeral range macOS hands out to outgoing
# connections, so a default there could collide with any running program.
USER_PORTS = range(1024, 49152)
DEFAULT_KEYS = ("store_port", "relay_port", "heartbeat_seconds", "stale_after_seconds")
EPILOG = (
    "Prerequisites: the jsonschema pins in this project's pyproject.toml. "
    "Exit codes: 0 valid, 1 invalid (each finding printed), "
    "2 unreadable record or contract (a defaults file, when a listen needs its limit)."
)


class ContractError(Exception):
    """A contract file is missing, unreadable or malformed."""


def read_json(path: Path) -> object:
    """Parse one UTF-8 JSON file, raising ContractError on any read or parse failure."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ContractError(f"{path.name}: {exc}") from exc


def project_version(path: Path = PYPROJECT) -> str:
    """The manifest's `[project].version`, or `UNKNOWN_VERSION` when it cannot be read.

    Tolerant on purpose: a version is shown or sent, never relied on, so a missing or
    malformed manifest must not stop the command that wanted to print it.
    """
    try:
        document = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return UNKNOWN_VERSION
    project = document.get("project")
    version = project.get("version") if isinstance(project, dict) else None
    return version if isinstance(version, str) else UNKNOWN_VERSION


def load_schema(path: Path) -> dict[str, object]:
    """Read one schema file and check it against the draft 2020-12 metaschema."""
    schema = read_json(path)
    if not isinstance(schema, dict) or not isinstance(schema.get("$id"), str):
        raise ContractError(
            f"{path.name}: a schema must be an object with a string $id"
        )
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as exc:
        raise ContractError(f"{path.name}: {exc.message}") from exc
    return schema


def load_registry(schema_dir: Path = SCHEMA_DIR) -> Registry[Schema]:
    """Build a registry of every *.schema.json in schema_dir, keyed by its $id.

    The registry has no retriever, so a $ref outside it raises Unresolvable rather than
    reaching the network.
    """
    resources: list[tuple[str, Resource[Schema]]] = []
    for path in sorted(schema_dir.glob("*.schema.json")):
        schema = load_schema(path)
        schema_id = str(schema["$id"])
        if schema_id in {seen for seen, _ in resources}:
            raise ContractError(f"{path.name}: duplicate $id {schema_id}")
        resources.append(
            (
                schema_id,
                Resource.from_contents(schema, default_specification=DRAFT202012),
            )
        )
    return Registry().with_resources(resources)


@dataclass(frozen=True)
class Finding:
    """One reason a record fails the contract: where, as a slash path, and why."""

    path: str
    message: str


def pointer(parts: Iterable[str | int]) -> str:
    """Join a validation error's path into "payload/0/listened_at"; the record itself is ""."""
    return "/".join(str(part) for part in parts)


def kind_of(record: object) -> str | None:
    """The schema file governing a record, or None when listen_type is missing or unknown."""
    if not isinstance(record, dict):
        return None
    listen_type = record.get("listen_type")
    # The isinstance guard keeps an unhashable value (a list, a dict) out of dict.get.
    return (
        SCHEMA_BY_LISTEN_TYPE.get(listen_type) if isinstance(listen_type, str) else None
    )


def without_instance(message: str, instance: object) -> str:
    """The message with a whole object or array named by its kind instead of printed."""
    kind = _CONTAINER_NAMES.get(type(instance))
    # jsonschema formats the instance with !r, so its repr is the exact text to replace.
    return message.replace(repr(instance), kind) if kind else message


def short_message(error: ValidationError) -> str:
    """The jsonschema message, or a short form where that message embeds the instance."""
    if error.validator == "not":
        return "is not allowed"
    if error.validator in _BRANCHING:
        branches = error.validator_value
        names = [
            b["required"]
            for b in branches
            if isinstance(b, dict) and set(b) == {"required"}
        ]
        if len(names) == len(branches):
            return "needs one of: " + ", ".join(k for keys in names for k in keys)
        return "matches none of the allowed forms"
    return without_instance(str(error.message), error.instance)


def is_at_or_below(path: str, root: str) -> bool:
    """Whether a slash path is root itself or inside it; every path is inside ""."""
    return root == "" or path == root or path.startswith(root + "/")


def without_shadowed(findings: list[tuple[Finding, str]]) -> list[Finding]:
    """Drop an unevaluatedProperties finding another finding at or below its path explains.

    A failed allOf or anyOf branch leaves its keys unevaluated, so jsonschema adds an
    unevaluatedProperties error beside the real one; that one alone is the reason.
    """

    def explained(path: str) -> bool:
        return any(
            rule != UNEVALUATED and is_at_or_below(f.path, path) for f, rule in findings
        )

    return [f for f, rule in findings if rule != UNEVALUATED or not explained(f.path)]


def schema_findings(
    record: object, schema_name: str, registry: Registry[Schema]
) -> list[Finding]:
    """Run the schema; the one place jsonschema's untyped errors become Finding values."""
    try:
        schema = registry.contents(BASE_URI + schema_name)
        errors = list(
            Draft202012Validator(schema, registry=registry).iter_errors(record)
        )
    except (NoSuchResource, Unresolvable) as exc:
        # A missing schema file is a broken contract, not an invalid record.
        raise ContractError(
            f"{schema_name}: schema not found in the registry: {exc}"
        ) from exc
    pairs = [
        (Finding(pointer(e.absolute_path), short_message(e)), str(e.validator))
        for e in errors
    ]
    return without_shadowed(pairs)


def size_finding(index: int, listen: object) -> Finding | None:
    """A finding when one listen is over MAX_LISTEN_SIZE bytes or cannot be UTF-8 at all."""
    text = json.dumps(listen, separators=(",", ":"), ensure_ascii=False)
    try:
        size = len(text.encode("utf-8"))
    except UnicodeEncodeError:
        # A lone surrogate parses from "\ud800" but is not valid UTF-8: it can never be sent.
        return Finding(
            f"payload/{index}",
            "listen holds a lone surrogate, which is not valid UTF-8",
        )
    limit = listen_limit()
    if size > limit:
        return Finding(
            f"payload/{index}",
            f"listen is {size} bytes; the limit is {limit}",
        )
    return None


def oversize_findings(record: dict[str, object]) -> list[Finding]:
    """One finding per payload listen over MAX_LISTEN_SIZE bytes or not encodable as UTF-8."""
    payload = record.get("payload")
    if not isinstance(payload, list):
        return []
    found = (size_finding(index, listen) for index, listen in enumerate(payload))
    return [finding for finding in found if finding is not None]


def validate_record(
    record: object, registry: Registry[Schema] | None = None
) -> list[Finding]:
    """Every way a submission fails the contract, sorted by path; empty means valid."""
    schema_name = kind_of(record)
    if schema_name is None:
        known = ", ".join(sorted(SCHEMA_BY_LISTEN_TYPE))
        return [Finding("listen_type", f"listen_type must be one of: {known}")]
    assert isinstance(record, dict)  # kind_of returns a name only for a dict
    findings = schema_findings(record, schema_name, registry or load_registry())
    findings += oversize_findings(record)
    return sorted(findings, key=finding_order)


def finding_order(finding: Finding) -> tuple[str, str]:
    """The sort key for findings: by path, then by message."""
    return (finding.path, finding.message)


def validate_baseline(
    document: object, registry: Registry[Schema] | None = None
) -> list[Finding]:
    """Every way a play-count baseline fails the contract, sorted; empty means valid."""
    if not isinstance(document, dict):
        return [Finding("", "a baseline must be a JSON object")]
    findings = schema_findings(document, BASELINE_SCHEMA, registry or load_registry())
    return sorted(findings, key=finding_order)


def validate_document(
    document: object, registry: Registry[Schema] | None = None
) -> list[Finding]:
    """Validate a baseline when the document carries baseline_type, else a submission."""
    if isinstance(document, dict) and BASELINE_KEY in document:
        return validate_baseline(document, registry)
    return validate_record(document, registry)


@dataclass(frozen=True)
class Defaults:
    """The shared defaults: two ports and the now-playing feed's two timings."""

    store_port: int
    relay_port: int
    heartbeat_seconds: int
    stale_after_seconds: int


def require_int(
    data: dict[str, object], key: str, source: str = "defaults.json"
) -> int:
    """data[key] as an int, refusing a missing key, a bool or a non-integer."""
    value = data.get(key)
    if not isinstance(value, int) or isinstance(value, bool):
        raise ContractError(f"{source}: {key} {value!r} must be an integer")
    return value


def check_defaults(defaults: Defaults, source: str = "defaults.json") -> Defaults:
    """Refuse ports outside the user range or equal, and a stale window under two beats.

    source names the file the values came from (a tool's own config overrides them), and
    every message starts with it and names the offending value.
    """
    for name in ("store_port", "relay_port"):
        port = getattr(defaults, name)
        if port not in USER_PORTS:
            raise ContractError(
                f"{source}: {name} {port} must be a port from "
                f"{USER_PORTS.start} to {USER_PORTS.stop - 1}"
            )
    if defaults.store_port == defaults.relay_port:
        raise ContractError(
            f"{source}: store_port and relay_port must differ "
            f"(both are {defaults.store_port})"
        )
    if defaults.heartbeat_seconds < 1:
        raise ContractError(
            f"{source}: heartbeat_seconds {defaults.heartbeat_seconds} must be at least 1"
        )
    # One lost heartbeat must not mark the feed stale, so the window spans more than two.
    if defaults.stale_after_seconds <= 2 * defaults.heartbeat_seconds:
        raise ContractError(
            f"{source}: stale_after_seconds {defaults.stale_after_seconds} must exceed "
            f"two heartbeats ({2 * defaults.heartbeat_seconds})"
        )
    return defaults


def read_defaults_object(path: Path) -> dict[str, object]:
    """A defaults file's object, refusing any other JSON value and naming the file."""
    data = read_json(path)
    if not isinstance(data, dict):
        raise ContractError(f"{path.name}: must be an object")
    return data


def load_defaults(path: Path = DEFAULTS_FILE) -> Defaults:
    """Read and check a defaults file, naming it in every error."""
    data = read_defaults_object(path)
    values = (require_int(data, key, path.name) for key in DEFAULT_KEYS)
    return check_defaults(Defaults(*values), source=path.name)


def load_listen_limit(path: Path = DEFAULTS_FILE) -> int:
    """The per-listen size limit in bytes from a defaults file, naming it in every error.

    Kept apart from Defaults because no tool's config may override it: it is the
    contract's own bound, not a setting.
    """
    limit = require_int(read_defaults_object(path), LISTEN_LIMIT_KEY, path.name)
    if limit < 1:
        raise ContractError(
            f"{path.name}: {LISTEN_LIMIT_KEY} {limit} must be at least 1"
        )
    return limit


def load_end_tolerance(path: Path = DEFAULTS_FILE) -> float:
    """The relay's end allowance in seconds; not a setting, so it stays apart from Defaults."""
    data, where = read_defaults_object(path), f"{path.name}: {END_TOLERANCE_KEY}"
    if END_TOLERANCE_KEY not in data:
        raise ContractError(f"{where} is missing")
    value = data[END_TOLERANCE_KEY]
    # A bool is an int to isinstance; the chained bound refuses NaN and both infinities.
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if 0 <= value <= sys.float_info.max:
            return float(value)
    raise ContractError(f"{where} {value!r} must be finite, at least 0")


@functools.cache
def listen_limit() -> int:
    """The shipped defaults file's per-listen limit, read on first use and then kept.

    Read on first use rather than at import, so a malformed defaults.json is a
    ContractError that main reports as exit 2, not a traceback before main runs. A failed
    read is not kept, so the next call reads again.
    """
    return load_listen_limit(DEFAULTS_FILE)


# Bytes per listen, which a schema cannot measure, so validate_record checks it beside the
# schema. The store's and relay's body caps are built from it. Declared here for the type
# checker; the module's __getattr__ below answers it from listen_limit().
MAX_LISTEN_SIZE: int

# Hidden from the type checker, which would otherwise type every misspelled attribute of
# this module as an int instead of reporting it.
if not TYPE_CHECKING:  # pragma: no branch - TYPE_CHECKING is false whenever this runs

    def __getattr__(name: str) -> int:
        """MAX_LISTEN_SIZE, read from defaults.json on first use (PEP 562)."""
        if name == "MAX_LISTEN_SIZE":
            return listen_limit()
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def contract_files() -> tuple[str, ...]:
    """Every file the scrobbler's checked copy must hold, relative to CONTRACT_DIR."""
    found = [
        *SCHEMA_DIR.glob("*.schema.json"),
        DEFAULTS_FILE,
        *SAMPLES_DIR.rglob("*.json"),
    ]
    return tuple(sorted(path.relative_to(CONTRACT_DIR).as_posix() for path in found))


def build_parser() -> argparse.ArgumentParser:
    """The command line; the program name is argparse's default, argv[0]'s file name."""
    parser = stdio_utf8.EscapingArgumentParser(
        description=(
            "Check one ListenBrainz submission, or one play-count baseline, "
            "against the listensmith contract."
        ),
        epilog=EPILOG,
        formatter_class=help_formatter.ReqAwareDefaultsFormatter,
    )
    parser.add_argument(
        "--record",
        required=True,
        type=Path,
        help=(
            "JSON file holding one submission (single, import or playing_now), "
            "or one baseline, which carries baseline_type"
        ),
    )
    parser.add_argument(
        "--json", action="store_true", help="print the findings as a JSON array"
    )
    return parser


def emit(findings: list[Finding], as_json: bool) -> None:
    """Print the findings, one "path: message" line each, or "valid" when there are none."""
    if as_json:
        rows = [{"path": f.path, "message": f.message} for f in findings]
        print(json.dumps(rows, indent=2))
        return
    for finding in findings:
        print(f"{finding.path}: {finding.message}")
    if not findings:
        print("valid")


def main(argv: Sequence[str] | None = None) -> int:
    """Validate the record or baseline named by --record and report the findings."""
    # First, before anything is printed (stdio_utf8.md).
    stdio_utf8.force_utf8_streams(sys.stdout, sys.stderr)
    args = build_parser().parse_args(argv)
    try:
        findings = validate_document(read_json(args.record))
    except ContractError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_UNREADABLE
    emit(findings, as_json=args.json)
    return EXIT_INVALID if findings else EXIT_VALID


if __name__ == "__main__":  # pragma: no cover - the CLI entry point; main() is tested
    sys.exit(main())
