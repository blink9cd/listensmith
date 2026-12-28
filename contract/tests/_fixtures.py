"""The fixtures contract's grouped suites are built on.

Shared across the grouped suites, by import or by inheritance alike. They live here
rather than inside one suite because a fixture reached ACROSS suites is what makes
the decomposition honest: the alternative is near-copies that drift, and a drifted
copy fails in whichever suite touches it first, pointing at the wrong subject.

Every helper is PUBLIC. A leading underscore would claim these are private to one
module, which is not true: more than one suite imports them.
"""

from __future__ import annotations

import io
import sys
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import contract  # noqa: E402 - import follows the sys.path bootstrap above


VALID = contract.SAMPLES_DIR / "valid"


INVALID = contract.SAMPLES_DIR / "invalid"
INFO = "payload/0/track_metadata/additional_info"


# Each invalid sample fails for one named reason: the finding path it must produce.
EXPECTED_INVALID = {
    "missing-artist.json": (
        "payload/0/track_metadata",
        "'artist_name' is a required property",
    ),
    "single-with-two-listens.json": ("payload", "is too long"),
    "unknown-ls-key.json": (INFO, "'ls_palyid' was unexpected"),
    "piece-without-play-id.json": (INFO, "'ls_play_id' is a dependency of 'ls_piece'"),
    "both-durations.json": (INFO, "is not allowed"),
    "both-played-durations.json": (INFO, "is not allowed"),
    "local-file-without-path.json": (INFO, "'ls_file_path' is a required property"),
    "catalog-without-id.json": (INFO, "'ls_catalog_id' is a required property"),
    "listened-at-too-early.json": ("payload/0/listened_at", "less than the minimum"),
    "mbid-mapping-sent.json": (INFO + "/mbid_mapping", "is not allowed"),
    "missing-seconds-heard.json": (
        INFO,
        "needs one of: duration_played, duration_played_ms",
    ),
    "missing-client-version.json": (
        INFO,
        "'submission_client_version' is a required property",
    ),
    "unknown-listen-type.json": ("listen_type", "listen_type must be one of"),
    "playing-now-with-listened-at.json": (
        "payload/0",
        "'listened_at' was unexpected",
    ),
    "playing-now-bad-state.json": (
        INFO + "/ls_state",
        "'seeking' is not one of",
    ),
    "playing-now-without-position.json": (
        INFO,
        "'ls_position_seconds' is a required property",
    ),
    "playing-now-with-piece.json": (INFO, "'ls_piece' was unexpected"),
    "play-id-uppercase.json": (INFO + "/ls_play_id", "does not match"),
    "playing-now-zero-rate.json": (
        INFO + "/ls_rate",
        "less than or equal to the minimum",
    ),
    "music-rating-string.json": (
        INFO + "/ls_music_rating",
        "is not of type 'integer'",
    ),
    "bpm-zero.json": (INFO + "/ls_bpm", "less than the minimum of 1"),
    "compilation-not-boolean.json": (
        INFO + "/ls_compilation",
        "is not of type 'boolean'",
    ),
    "unknown-catalog-provider.json": (
        INFO + "/ls_catalog_provider",
        "'tidal' is not one of",
    ),
    "catalog-provider-without-catalog-source.json": (
        INFO + "/ls_source",
        "'catalog' was expected",
    ),
    "non-https-artwork-url.json": (
        INFO + "/ls_artwork_url",
        "does not match",
    ),
    "bad-device-type.json": (
        INFO + "/ls_device_type",
        "'fridge' is not one of",
    ),
    "bad-device-whitespace.json": (
        INFO + "/ls_device",
        "does not match",
    ),
}


# The baseline samples go through validate_baseline, never validate_record,
# and each fails for one named reason in the same (path, text) form.
EXPECTED_INVALID_BASELINE = {
    "baseline-negative-count.json": (
        "tracks/0/play_count",
        "less than the minimum of 0",
    ),
    "baseline-no-identifier.json": (
        "tracks/0",
        "needs one of: ls_file_path, ls_persistent_id, ls_catalog_id, recording_mbid",
    ),
    "baseline-unknown-ls-key.json": ("tracks/1", "'ls_mood' was unexpected"),
}


REGISTRY = contract.load_registry()


def is_baseline(name: str) -> bool:
    """Whether a sample file is a play-count baseline rather than a listen record."""
    return name.startswith("baseline-")


def validate_sample(path: Path) -> list[contract.Finding]:
    """Validate one sample file with the validator its name says governs it."""
    document = contract.read_json(path)
    if is_baseline(path.name):
        return contract.validate_baseline(document, REGISTRY)
    return contract.validate_record(document, REGISTRY)


def sample(folder: Path, name: str) -> dict[str, object]:
    """Load one sample record as a dict."""
    record = contract.read_json(folder / name)
    assert isinstance(record, dict)
    return record


BASELINE = VALID / "baseline-two-tracks.json"


def run_cli(*argv: str) -> tuple[int, str, str]:
    """Run main() and capture its exit code, stdout and stderr."""
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = contract.main(list(argv))
    return code, out.getvalue(), err.getvalue()
