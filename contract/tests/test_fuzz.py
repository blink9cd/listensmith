"""Grouped suite: validate_record and validate_baseline never raise, whatever JSON they get."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import _contract_fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
import contract  # noqa: E402 - import follows the sys.path bootstrap above
from hypothesis import given, settings  # noqa: E402 - position only; keep below the subject import
from hypothesis import strategies as st  # noqa: E402 - position only; keep below the subject import
from _fixtures import REGISTRY  # noqa: E402 - beside this module, via the loader's top_level_dir


JSON_VALUES = st.recursive(
    st.none()
    | st.booleans()
    | st.integers()
    | st.floats(allow_nan=False)
    | st.text(alphabet=st.characters(codec=None)),
    lambda children: (
        st.lists(children, max_size=4)
        | st.dictionaries(st.text(max_size=12), children, max_size=4)
    ),
    max_leaves=20,
)


class FuzzTests(unittest.TestCase):
    """validate_record and validate_baseline never raise, whatever JSON they are handed."""

    @settings(max_examples=200, deadline=None)
    @given(
        listen_type=st.sampled_from(["single", "import", "playing_now", "other"])
        | JSON_VALUES,
        payload=JSON_VALUES,
    )
    def test_fuzz_validate_record(self, listen_type: object, payload: object) -> None:
        findings = contract.validate_record(
            {"listen_type": listen_type, "payload": payload}, REGISTRY
        )
        self.assertTrue(all(isinstance(f, contract.Finding) for f in findings))

    @settings(max_examples=200, deadline=None)
    @given(baseline_type=JSON_VALUES, tracks=JSON_VALUES)
    def test_fuzz_validate_baseline(
        self, baseline_type: object, tracks: object
    ) -> None:
        # Each value as a whole document, and as a baseline's own fields, never raises.
        for document in (tracks, {"baseline_type": baseline_type, "tracks": tracks}):
            found = contract.validate_baseline(document, REGISTRY)
            self.assertTrue(all(isinstance(f, contract.Finding) for f in found))
