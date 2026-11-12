# Samples

Example records for the contract. Every artist, title, path, and ID in them is invented;
no real listen is ever committed.

- `valid/` records must validate.
- `invalid/` records must fail, each for the one reason `EXPECTED_INVALID` in
  `../tests/_fixtures.py` names beside its file name.
- Files named `baseline-*` are play-count baselines, not submissions, and are
  checked by `validate_baseline` instead: `valid/baseline-two-tracks.json` must validate,
  and the three `invalid/baseline-*` files (a negative play count, a track with only its
  names, and an undefined `ls_` key on a track) must each fail for the reason
  `EXPECTED_INVALID_BASELINE` names.

## Check them by hand

From the repository root, with the venv's Python (3.12 or newer, set up as the root
README's *Install* says) in `PY`:

```bash
PY=python
for f in contract/samples/*/*.json; do printf '%s: ' "$f"; "$PY" contract/contract.py --record "$f" | head -1; done
```

Every `valid/` file prints `valid`; every `invalid/` file prints a finding. The command
line tells a baseline from a submission by its `baseline_type` key, so the loop covers both.
