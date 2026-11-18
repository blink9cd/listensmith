# The listen store: import and export

Part of the listen store's companion, [store.md](store.md), which covers the commands,
install, and status. This page holds what `store import` takes and how a daily export
generation is written, checked, and pruned. The tables a restore fills are in
[store-data.md](store-data.md).

## Import

`store_import.import_path` takes what `python listensmith.py store import` is given: contract
records (a file or a folder of them), play-count baselines, and export generations.
It decides each item by its shape, never by its file name:

| Given | Taken as |
| --- | --- |
| a folder whose `manifest.json` has `format` `EXPORT_FORMAT` (in `src/store_layout.py`) | an export generation, restored whole |
| any other folder | each regular `*.json` file directly inside it, in name order, as one file item; a subfolder, a link, a FIFO or device, or any other file (`.DS_Store`, say) is reported as a skipped `unknown` item that counts as ok |
| a file holding an object with `listen_type` | a submission, taken by `store_ingest.ingest_decoded` exactly as the endpoint's `ingest` takes it |
| a file holding an object with `baseline_type` | a play-count baseline, kept by `keep_baseline` |
| anything else, or a file that cannot be read, is not a regular file, or is not UTF-8 JSON | an `unknown` item, not imported and not ok |

Every item is attempted, so one bad file never stops the rest, and each gets one
`ItemResult`: its path, its kind (`listens`, `baseline`, `generation`, or `unknown`),
whether it went in, and a detail such as `1 accepted, 0 repeats, 0 conflicts` or the
refusal. A refusal's detail names each contract finding's path and message, because it
goes back to the person running import; nothing here logs, so a finding never reaches a
log line. `summary_lines` prints one line per item and then `N items: A ok, B refused`;
the command's exit status is the CLI's to decide.

Every read takes a regular file only, opened without blocking and checked on the open
descriptor, and at most `MAX_READ_BYTES` of it (`read_regular`, in
`src/store_generation.py`), so a FIFO cannot hang an import and a device cannot fill
memory. The cap bounds an export generation too, by its
layout: every body in it is its own file, byte for byte, so none is larger than the read
that took it in.

Importing the same records twice stores nothing the second time: every listen reads as a
repeat. A `playing_now` record is refused here as at the endpoint, because it belongs to
the relay.

### The queue

The scrobbler's queue holds one `single` record per file, so a queue folder
imports unchanged and the scrobbler still drains its own queue through the endpoint. The
contract defines no queue schema of its own.

### Baselines stay apart from listens

A baseline is a player's lifetime play counts at one moment, written by a tool outside
listensmith. `keep_baseline` checks it with `contract.validate_baseline`, refusing it with
the findings and storing nothing, and otherwise keeps the file byte for byte in
`baselines`, keyed by its SHA-256, with the `captured_at` it states and the time it was
loaded. Loading the same file again is a no-op reported as `already held`. A baseline is
never turned into listens: no play is invented from a count.

### Restoring an export generation

A generation is checked whole before anything is stored, by
`store_generation.checked_generation`, and any failure refuses all of it with one
`generation` item naming the first problem:

- every file the manifest lists must exist and match its SHA-256, so one flipped byte in
  any file refuses the generation;
- every listed name must be `store.json`, `listens/<id>.json`, the id eight or more
  digits, or `baselines/<sha256>.json`, the digest lowercase hex, and each must be a
  regular file at exactly that place: a link, whether at the file or at `listens/`
  itself, and a FIFO or device are refused unread, so nothing is read from outside the
  generation;
- every entry in the folder other than the manifest and a folder must be listed, so
  nothing in it goes unchecked;
- the sidecar must be well formed, field by field, with each correction's amend passing
  the same check `store correct` runs (no duration or identity key), no `undone_at`
  before its `made_at`, and the manifest's counts must match the listens files,
  corrections and baselines it holds;
- the sidecar's baseline entries must name the `baselines/` files one for one, and each
  file's digest must be its name, so a baseline's body is the one its entry describes.
  A version 1 generation, which embedded the baseline bodies in the sidecar, is refused
  as another format.

The whole generation is held in memory while it is checked, each file at most
`MAX_READ_BYTES`, so what is restored is exactly what was hashed.

The restore then ingests the `listens/` files in submission id order, compared as
numbers, so the first submission to claim a key wins again exactly as it did. Each becomes a
submission received at the restore's own time, because the layout does not carry the
original arrival time. Corrections are inserted by ID with `INSERT OR IGNORE`, keeping
each one's `undone_at`. In the same transaction, any play then holding more than one
active correction (one the store already had, say, and a later one from the generation)
keeps only the newest active, a tie going to the greater ID, and each other is stamped
undone at the newest one's `made_at`; the detail counts them as superseded.
Baselines go through `keep_baseline` with the `loaded_at` the sidecar records, after each
file's body is checked against its entry's stated `captured_at`; each baseline is
reported by its own file's path. Every step skips what is already held, so restoring the same
generation twice changes nothing.

Only the whole-generation check is all or nothing. Once it passes, each listens file,
each baseline, and the corrections commit on their own, so a refused item, or a restore
stopped partway, leaves the parts already done restored; restoring the generation again
skips them as already held.

## Export

`store_export.run_export` writes one export generation of the whole store into a folder
the user chose. It takes the destination, the state folder,
the time, and `if_due` from its caller, `python listensmith.py store export`, which the daily
export agent runs as `export --if-due` (*Install* in [store.md](store.md)). The code
names no default destination: `install --export-destination` sets one, written to
the config file outside every checkout, so the user's answer is machine configuration,
never a committed value.

### What a generation holds

A generation is exactly the layout the import restores (`store_layout`), in a folder
named `listensmith-export-` plus the export time in UTC as `YYYYMMDDTHHMMSS`:

- `listens/<id>.json`: every stored submission body byte for byte, named by its
  submission id in eight or more digits, so the export is a full ListenBrainz-format
  dump;
- `baselines/<sha256>.json`: every baseline body byte for byte, named by its SHA-256;
- `store.json`: every correction, active and undone, and each baseline's `sha256`,
  `captured_at`, and `loaded_at`;
- `manifest.json`: the format, the export time, the three counts, and every other file's
  SHA-256, written last.

Corrections travel as made rather than applied to the listens, so a restore keeps each
one undoable. The name uses UTC, not local time, so names sort in time order and the hour
repeated when daylight saving ends cannot name two generations alike. Every file is
written with `FILE_MODE` and every folder with `FOLDER_MODE` (in `src/store_config.py`),
owner-only; `make_private_folder_exclusive` refuses a staging folder already there.

Restoring is `store import` given the generation's folder (*Restoring an export
generation*, above). Restoring into a populated store adds only what it lacks.

### The order, and why pruning comes last

A pruned generation cannot be brought back, so each step runs only once the one before
it has succeeded:

1. Take the run lock, `export.lock` in the state folder. A held lock returns `locked`
   and touches nothing. A scheduled run passes `if_due`, which returns `skipped` when the
   last success recorded in `last.json` fell on `now`'s local date. No record, one that
   cannot be read, or one dated after today counts as due, so a damaged record or
   a clock that was once ahead costs an extra export, never a missed one. Then, before
   anything is written, refuse a `last.json` that is not a regular file (a folder, say)
   and a state folder that cannot be written: a generation whose success could not be
   recorded would never be pruned, so each scheduled run would add another. A regular
   `last.json` that cannot be read passes, since step 3 replaces it atomically.
2. Refuse a destination that is absent or not a folder. Reserve the generation's name
   with an exclusive `mkdir`, so anything already holding it, empty or not, is refused
   and left as it was, and no other writer can take the name before the rename. Build
   the generation in a staging folder, `.incoming-` plus its name, with the manifest
   last. Read every file back against its digest, then check the whole with
   `store_generation.checked_generation`, the check a restore makes, so a generation the
   import would refuse is never published.
   Only then rename the staging folder onto the empty reservation. A failure gives the
   reservation back with `rmdir`, which removes only an empty folder.
3. Write `last.json` (`FILE_MODE`, atomically), the record a scheduled run reads.
4. Prune. `plan_prune` keeps the newest `KEEP_GENERATIONS` complete generations (in
   `src/store_export.py`), a complete one
   being a real folder with a valid stamped name holding a manifest of the export's
   format, and adds every staging folder a failed run left. It never returns the
   generation just written, a link, or anything not matching those two names, so a
   `holiday-photos` folder beside the generations is never touched. A folder that will
   not go is reported in the result's `prune_failed` and retried on the next run. A
   destination that cannot be read to plan the pruning (unmounted after the write, say)
   sets the result's `prune_unplanned` instead of raising, since the export itself
   succeeded; nothing is pruned, and the next run plans again.

A refusal in step 1, and a failure in step 2, raises `ExportError` naming the step, never a stored value. It
leaves at most a staging folder, writes no `last.json`, and prunes nothing, so the older
generations stay whole. A failure in step 3 raises its `OSError` with the new generation
already published and nothing pruned; the next run writes another. A naive `now` raises
`ValueError` before the lock is taken.
