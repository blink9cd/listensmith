# The listen store

The store is listensmith's local log of every listen: a SQLite database that keeps each
submission exactly as it arrived and an index built from it. `store.py` is its command
line, `python listensmith.py store <command>` through the project's dispatcher or
`store.py <command>` run directly, as launchd runs it. Its modules live in
`src/`, and their suites in `tests/`, run by `test_store.py`.

This page covers the commands, the install, the status check, the endpoint, and the token.
Two siblings hold the deeper sections:

- [store-data.md](store-data.md): the data model (truth and derived tables, listen keys,
  the version step), corrections, and counting.
- [store-files.md](store-files.md): import (records, baselines, and restoring an export
  generation) and the daily export.

## Commands

Each command is a subcommand with its own `--help`, which shows each option's default,
the prerequisites, and the command's exit codes, as the table below gives them. Every
refusal is one `ERROR:` line on stderr and the command's refusal exit; its text states
the rule, never a listen's content. An error the system raises (an `OSError`, an
`sqlite3.Error` from the database, or a `ValueError`) is one `ERROR:` line too, naming its
type and reason,
and exits `2` from every command but `status --session-check`, which catches every error
itself and prints one failure line, exit `0`; `serve` and `export` say what could not
start or run.

**Where a contract finding may go.** A finding can quote a listen's values, so it goes
only to a caller allowed to see them. A command a person runs prints to that person, who
is such a caller: `correct` prints its findings, and `import` each item's detail. What
launchd runs, `serve` and `export --if-due`, writes into log files instead, so neither
ever prints a finding, on stdout or stderr; the server answers a finding only to the
client that sent the listen.

| Command | Does | Exit |
| --- | --- | --- |
| `serve` | makes the token when absent, opens the store, binds `127.0.0.1`, and serves until SIGTERM or SIGINT (*Endpoint*) | `0` on a signal; `2` when it cannot start |
| `import` | imports a record file, a folder of them, a baseline, or an export generation, one line per item (*Import* in [store-files.md](store-files.md)) | `0` every item ok; `1` any refused, an existing path that cannot be read included (one refused item); `2` a path that does not exist, or it could not run |
| `export` | writes one export generation into the configured destination (*Export* in [store-files.md](store-files.md)) | `0` written or skipped; `1` another export holds the lock; `2` no destination, or it could not run |
| `correct` | ignores or amends a play, undoes a correction, or lists them (*Corrections* in [store-data.md](store-data.md)) | `0`; `1` refused; `2` it could not run |
| `status` | prints the store's health (*Status*) | `0` healthy, `1` needs attention, `2` cannot judge, `75` only ran out of time; always `0` with `--session-check` |
| `install` | writes the config, makes the token when absent, and loads both agents (*Install*) | `0`; `1` Windows task registered and started but loopback readiness timed out; `2` refused |
| `uninstall` | unloads both launchd agents and removes their plists on macOS, or removes the Task Scheduler task on Windows, keeping the data, the config, and the token | `0`; `2` launchd or Task Scheduler did not confirm |

Both agents name Listensmith Monitor.app in their plists (`AssociatedBundleIdentifiers`), so
System Settings' Login Items lists them under that app.

Any command's misuse (an unknown option, a missing required one) exits `2` with
argparse's usage line.

### serve arguments

| Option | Default | Meaning |
| --- | --- | --- |
| `--port N` | the config's `port` | The port to bind on `127.0.0.1`, checked by the contract's port rule against the relay's configured port (*The config*). |

### import arguments

| Option | Default | Meaning |
| --- | --- | --- |
| `--path PATH` | required | A record or baseline file, a folder of them, or an export generation. |

### export arguments

| Option | Default | Meaning |
| --- | --- | --- |
| `--if-due` | off | Skip, exit `0`, when an export already succeeded on today's local date: the daily agent's form. Cannot be combined with `--output` or `--since`. |
| `--output DIR` | none | Write one `listensmith-export/2` handoff generation directly into `DIR` without reading `export_destination`, updating `last.json`, or pruning. `DIR` must not exist or must be an empty directory (exit `2` otherwise). |
| `--since VALUE` | none | Requires `--output` (exit `2` without it). Include only submissions with a listen at `listened_at >= VALUE`, baselines with `captured_at >= VALUE`, and corrections with `made_at >= VALUE` or `undone_at >= VALUE`. Accepts bare `YYYY-MM-DD` (`00:00:00Z` UTC), RFC 3339 timestamps, or Unix integer seconds. |

`export` makes the state folder owner-only first, then prints `export written:`
and the generation, one `pruned:` line per older generation removed, one `could not
prune` line per folder that would not go, and one `pruning did not run` line when the
destination could not be read after the write. Neither pruning problem changes the
exit: the generation was written, and the next export retries.

### correct arguments

Exactly one of `--ignore`, `--amend-json`, `--undo`, `--list`, and `--recent`; `--client` and
`--play-id` come together, with `--ignore` or `--amend-json` and never with the other three.

| Option | Default | Meaning |
| --- | --- | --- |
| `--client NAME` | none | The play's `submission_client`. |
| `--play-id UUID` | none | The play's `ls_play_id`. |
| `--ignore` | off | Leave the play out of every view. |
| `--amend-json JSON` | none | Read the play through this one JSON object of track fields (*What an amend may set*, under *Corrections* in [store-data.md](store-data.md)). Text that is not JSON is refused naming the character where it broke, never echoed. |
| `--undo ID` | none | Undo the correction with this ID. |
| `--list` | off | List every correction, active and undone, oldest first. |
| `--recent` | off | List recent plays with their effective metadata and active corrections, newest first. |
| `--limit N` | `50` | Maximum number of recent plays to list with `--recent` (must be at least `1`). |
| `--json` | off | Print `--list` or `--recent` as one JSON object, for a program. |

A made correction gets a fresh lowercase uuid4, printed as `correction <id>: ...`. An
amend the contract refuses prints the rule on the `ERROR:` line and each finding on its
own `finding:` line below it, on stderr. That is the person who ran the command, a
caller allowed to see the play's values (*Where a contract finding may go*); `correct`
never runs under launchd.

### status arguments

| Option | Default | Meaning |
| --- | --- | --- |
| `--session-check` | off | Print one line per reason and nothing when healthy or not installed; always exit `0`. |
| `--json` | off | Print the health as one JSON object (*The JSON form*, under *Status*); the same exit codes. Not with `--session-check`. |

### install arguments

| Option | Default | Meaning |
| --- | --- | --- |
| `--export-destination DIR` | as configured | The folder the daily export writes to. Required when none is configured yet. Made when missing, but only that last folder: its parent must already exist. |
| `--data-dir DIR` | as configured, else `~/.local/share/listensmith` | The folder for the database and the state folder. |
| `--port N` | as configured, else the contract's `store_port` | The endpoint's port. |
| `--export-time HH:MM` | as configured, else `DEFAULT_EXPORT_TIME` | The daily export's local time. |

`uninstall` takes no options.

## Install

`install` is run once, from a checkout that will stay where it is, and again whenever
a setting changes. It refuses a `store.py` in a linked git worktree (its `--git-dir`
differs from its `--git-common-dir`), because such a checkout is deleted once its task
lands and both agents would then run nothing. In order, it:

1. merges the options given into the current config, refusing when no destination is
   configured or given, and checks every value (*The config*);
2. refuses a linked worktree, asking git once, before anything is written: the check is
   `refuse_linked_worktree` in `src/store_config.py`, which linernotes' and the relay's
   installs run too. Then, still before anything is written, it chooses how both agents
   start, with one `locate` (`src/store_launcher.py`, which linernotes' install uses too):
   through Listensmith Launcher (`--profile listensmith`) when it is in this checkout and
   healthy, directly when it
   is absent, and a refusal at exit 2 when it is present but not healthy. The refusal is
   one `ERROR:` line giving the launcher's reason and the fix: reinstall the launcher, or,
   when its allowlist did not hold `store.py`, re-run from the checkout the launcher was
   installed from. That re-run ending also appears when `store.py` joined the launcher's
   allowlist after the launcher was last installed; then the fix is to reinstall the
   launcher first;
3. makes the export folder owner-only when it is missing, and leaves one already there
   as it is. It makes only that last folder, never a parent: it exits 2, with nothing
   written, naming the missing parent, when the parent folder does not exist (an
   unmounted cloud or external drive, or a typo), and also when the name is held by
   anything that is not a folder, a link planted while `install` runs included, or the
   folder cannot be made;
4. writes the config and reads it back;
5. makes the token when absent (*Token*);
6. makes the state folder and `<state>/logs` owner-only, since launchd does not create a
   log's folder;
7. loads the server agent, then the export agent, each confirmed by
   `launchd_agent`'s read-back.

`install` makes a missing export folder instead of refusing it because the export's run
at load fails on a missing one, and a refusal would only leave a `mkdir` to type. It
stops at the last folder because a whole tree built under an unmounted drive's path would
take every export locally while `status` read healthy.

| Agent | Label | Runs | When |
| --- | --- | --- | --- |
| server | `local.listensmith.store` | `store.py serve` | at load, and again whenever it exits |
| export | `local.listensmith.export.daily` | `store.py export --if-due` | daily at `export_time`, and at load |

Both run this checkout's `store.py` under the interpreter `install` ran under (its
virtual environment's `<venv>/bin/python` when started through the launcher, whatever
spelling ran install), from the
script's folder, with `PATH` `/usr/bin:/bin`, and log to `<state>/logs/server.*.log` and
`<state>/logs/export.*.log`. The export's run at load catches up a day the Mac slept
through; `--if-due` makes it a no-op once the day's export exists. `uninstall` unloads
the export first, then the server.

A first run: `python listensmith.py store install`, with `--export-destination`
naming a folder outside every git work tree (made when missing, inside a parent that
already exists), then `python listensmith.py store status`,
which should read healthy once the first export has run.

### The config

`~/.config/listensmith/store.toml`, outside every checkout, holds four optional keys;
a missing file is the defaults.

| Key | Default |
| --- | --- |
| `data_dir` | `~/.local/share/listensmith`: the database `listens.sqlite3` and the `state/` folder |
| `export_destination` | none: the export refuses until one is set |
| `port` | the contract's `store_port` |
| `export_time` | `DEFAULT_EXPORT_TIME` (in `src/store_config.py`) |

Loading refuses an unknown key, a wrong type, a relative path, a port the contract's
port rule refuses, a time that is not 24-hour `HH:MM`, and a `data_dir` or destination
inside a git work tree, so a listen never lands where it could be staged. git is
asked about each path's nearest existing folder. Only its whole "not a git repository (or any of the parent directories)" answer, or its
mount-point variant, reads as outside (a pruned linked worktree's shorter "not a git
repository:" followed by a path does not): any other failure, or a git that cannot answer, refuses the
config, and so does a path that is not UTF-8 text, which the file could not hold. git
runs with `LC_ALL=C` (`untranslated` in `src/store_config.py`, which every role's host
uses), so that answer is never translated. The install's
linked-worktree check reads git the same way, and also refuses an answer short of its
two lines. The file is written by hand as one `key = value` line per key set, each string
as JSON's form of it (with DEL escaped, which TOML forbids raw), atomically, with
`FILE_MODE`, in a folder with `FOLDER_MODE` (both in `src/store_config.py`), owner-only.
A reader that only needs a value, and never writes under it, reads the file through
`read_config_file`, which applies the same keys and types but never asks git. Every config
file and the token sit in `config_dir`, and help text names each from `HELP_HOME`, so it
prints the `~` form and never an expanded home path.

**The relay's port.** Only where the store picks or binds its port, in `install` and in
`serve` (the config's port, or `--port`'s when given), does the port rule take the
relay's `port` from `~/.config/listensmith/relay.toml` in place of the contract's
`relay_port`, read without git and for that key alone, so the two never collide; a
missing or unreadable file, or one naming no port the rule accepts, leaves the
contract's. Every other command (`import`, `export`, `correct`, `status`) checks the
port against the contract's default alone, so one bad edit to the relay's config cannot
stop the daily export.

### Windows runtime parity

On Windows, `serve`, `install`, `uninstall`, and `status` run without `os.getuid()` or
`launchctl`. `install` (with optional `--port`) writes `store.toml` when absent or updates
`port`, ensures the write token exists, registers only the `local.listensmith.store` server
task in Windows Task Scheduler under `\LocalAgents\` running
`pythonw.exe <listensmith.py> store serve` (no daily export task), starts the task, and
polls `GET /1/validate-token` on `127.0.0.1:<port>` until it answers (`exit 0`, or
`exit 1` on readiness timeout). It refuses `--export-destination`, `--data-dir`, and
`--export-time` with exit `2`; edit `store.toml` directly to customize those fields and
run `store export` when needed. `uninstall` removes the Task Scheduler task while keeping
the database, `store.toml`, and token. `status` reports the Task Scheduler task state
alongside the loopback probe (`exit 0` healthy, `exit 1` needs attention, `exit 2` cannot
judge, or `exit 75` timed out).

## Status

Each check adds a row and, when something is wrong, a reason;
`--session-check` prints only the reasons.

| Check | Wrong means |
| --- | --- |
| Server plist present | absent: cannot judge, "not installed" (exit `2`), and nothing else is checked; present: a row naming it, the home folder as `$HOME` |
| Config | refused (invalid TOML, port, schedule, or relative/non-UTF-8 path): cannot judge, naming the rule, and nothing else is checked; read-only status does not run git (install and export enforce the work-tree check) |
| Server agent state | not loaded: needs attention; launchctl ran out of time: not checked, cannot judge, late |
| Token file passes `read_token` | refused: needs attention, naming the rule; the server is then not asked |
| Server answers `GET /1/validate-token` on `127.0.0.1:<port>` within one of the waits `PROBE_TIMEOUTS_S` names (2, 4, then 8 s, the next tried only after a late answer, and a refused connection never retried), sent `PROBE_TOKEN`, never the real token | refused, or failed any other way: needs attention at once; late at every wait: cannot judge, late; a 503: needs attention, read as the store being busy (every one of its `MAX_HANDLERS` slots taken), though the check cannot tell that from another program answering 503; any other answer that is not the store's refusal (a JSON object with `valid` false): needs attention, as something else holds the port |
| Export destination set | unset: needs attention, saying how to set one |
| Export agent state | as the server agent's |
| Last successful export | none, unreadable (a time no calendar holds included), or `EXPORT_STALE_HOURS` old or more: needs attention |
| `conflicts` rows | any: needs attention, with the count |
| Newest listen, clients seen, listen and play counts, baselines held | rows only: an empty store is healthy, since no client may have written yet; a newest listen no calendar holds reads "out of range"; `clients` lists distinct `submission_client` values by most recent listen time ("none" when empty) |

The probe sends a throwaway token because whatever holds the port receives what it is
sent, so status never judges which token the server holds; the token file is still
checked, by `read_token`.

Cannot judge outranks needs attention. A check that only ran out of time says nothing about
the store, so its reason is marked late: any other reason decides the exit code without it,
and when timeouts are the only thing wrong, status exits `75`, in the text and JSON forms
alike, with the verdict `cannot judge`. The database is opened read-only through a
`mode=ro` URI (`open_readonly` in `src/store_db.py`), so status never creates, migrates,
or writes it; a database that cannot be read needs attention,
and one another process kept locked past the wait is late.

**The session line.** `store.py status --session-check` is the quiet form, for a hook
run as each session starts. It prints nothing when the server plist is absent or the store is
healthy, and otherwise one line per reason,
`listensmith store: needs attention -- <text>; details: python listensmith.py store status`,
with the home folder shown as `$HOME`. A failure of the check itself is one line,
`listensmith store: session check failed -- unexpected <Type>`, never a traceback. Every launchctl call, the server probe, and the database's wait for a lock are clamped
to what remains of `SESSION_BUDGET_S` (in `src/store_report.py`), so a hook that runs it
should give it a `timeout` above that budget.
A launchctl call also gets launchd_agent's shorter `SESSION_CALL_TIMEOUT_S`, so one that hangs
leaves time to ask the next, and an agent it gave no answer about reads `was not checked`.
The server is always really asked, for at least `FIRST_TRY_FLOOR_S` even on a spent budget, so
a dead one is never taken for a slow one.
The database read itself, once the database is open, is not bounded: its queries over a
large store could outlast the budget, and the hook's own timeout is then what stops it.

**The JSON form.** `status --json` prints the same report as exactly one JSON object on
one line, for a program (the Listensmith Monitor) rather than a person, and exits with
the text form's code. `report_json` in `src/store_report.py` builds it for every
listensmith role, so the relay and linernotes print the same shape. Its launchctl
calls, server probe, and database wait share one budget, `JSON_BUDGET_S` in
`src/store_report.py`, under the Monitor's 60-second limit on a status command. No call may
starve a later one: each launchctl call takes at most `BUDGETED_CALL_TIMEOUT_S`, and with every
call at its limit (two launchctl calls of 10 s, the probe's 2, 4, and
8 s, and 2 s for the database) the sum is 36 s of the 48:

```json
{"format": 1, "tool": "store", "exit_code": 1, "verdict": "needs attention",
 "summary": "<the deciding reason's text>", "rows": [["listens", "<count>"]],
 "reasons": [{"kind": "needs attention", "text": "<the first reason's text>"}]}
```

`verdict` is the text form's verdict line in lower case (`healthy`, `needs attention`,
or `cannot judge`); `summary` is the text of the first reason that decided the
exit code, or `healthy` when there is none; `rows` and `reasons` are the text form's, in order. A late reason
also carries `"timed_out": true`; no other reason has that key. A reason whose text moves by
itself (a count of conflicts, a failed lookup or watch pass) also carries a `cause` that changes
only with a new failure, which the Monitor's Acknowledge compares; conflicts are named by the
newest of them, and a stale export by when the last good one was made. A reason that speaks for
several things at once carries a list, `causes`, in its place, and is new while any of them is.
A top-level `standing` list, only there when it holds something, names what is still wrong but
needs nothing now, so that it is not taken to have recovered; only `linernotes` has either list. A reason that kept other checks from being made (a refused token, a database
or cache that cannot be read) carries `"partial": true`, so nothing is taken to have recovered.
Where the text form names a command to run, the JSON's `text` and `summary` say what is wrong
and that Claude can put it right on request, since the Monitor never sends its reader to a
terminal. `--json` with
`--session-check` is refused (exit `2`), since one is for a program and one for a
person.

## Endpoint

The store answers a ListenBrainz-style API on the Mac itself, for the local scrobbler and
baseline snapshots. It serves three paths and nothing else: local readers use the store's
Python API, and there is no read endpoint for the home network. The server is
`store_server.py`; `make_server` opens the store once, so a schema step runs at start and
not per request, and every request opens its own connection.

| Request | Answer |
| --- | --- |
| `POST /1/submit-listens`, accepted | 200 `{"status": "ok", "accepted": n, "repeats": r, "conflicts": c}` |
| `POST /1/submit-listens`, refused by the contract or the ingest rules | 400 `{"code": 400, "error": "invalid listen record", "findings": [{"path": ..., "message": ...}]}` |
| `POST /1/submit-baseline`, accepted | 200 `{"status": "ok", "result": "loaded"}` or `{"status": "ok", "result": "already held"}` |
| `POST /1/submit-baseline`, refused by the contract | 400 `{"code": 400, "error": "invalid baseline", "findings": [{"path": ..., "message": ...}]}` |
| a missing or wrong token | 401 `{"code": 401, "error": "missing or invalid token"}`; on a submit whose `Authorization` is not `Token`, one space, and 64 lowercase hex, before any byte of the body is read, and the connection closes |
| a new connection while `MAX_HANDLERS` requests are being handled | 503 `{"code": 503, "error": "server busy"}` before any byte of the request is read, and the connection closes |
| no `Host` header, two, or one other than `127.0.0.1:<port>` or `localhost:<port>` | 403 `{"code": 403, "error": "host is not this server's loopback origin"}` |
| a request target that is not one leading `/` and a path (`//host/...`, `http://...`) | 400 |
| an HTTP/0.9 request (a request line with no version) | 400, answered as HTTP/1.0 with the headers below, and the connection closes |
| a missing, repeated, or non-numeric `Content-Length` | 400, and the connection closes |
| any `Transfer-Encoding` header, even beside a valid `Content-Length` | 400, and the connection closes |
| a body shorter than its `Content-Length` | 400, and the connection closes |
| a `Content-Length` over `MAX_BODY_BYTES` | 413 before any byte of the body is read, and the connection closes |
| the store cannot be opened or written | 503 `{"code": 503, "error": "store unavailable"}` |
| `GET /1/validate-token` | 200 with `"valid": true` and `Token valid.`, or `"valid": false` and `Token invalid.` |
| another path | 404 |
| another method on either path | 405 |

`MAX_BODY_BYTES` is ListenBrainz's limit of listens per request
(`MAX_LISTENS_PER_REQUEST`) times the contract's `MAX_LISTEN_SIZE`, plus 64 KiB for the
record around them, both limits pinned by the server's suite. Under an
`Authorization` header with the token's shape, the body is read before the token is
compared, so a client with a wrong token, such as a scrobbler holding a replaced one,
receives its 401 rather than a connection reset over bytes the server never read. Under
any other header, or none, no client of the store is speaking, so the 401 comes before
the body is read: a stranger cannot make the server read up to `MAX_BODY_BYTES`.

**Why a failing store answers 503.** The scrobbler writes each play to its queue
before sending and removes it only once the store confirms. A 503 is not a refusal: it
leaves the listen queued, and the scrobbler sends it again once the store is back. A 400
is a refusal a resend cannot fix, which is why a contract finding never becomes a 503.

**Loopback only.** The server binds 127.0.0.1, and nothing in its interface can change
that, because the endpoint writes and its only client is the Mac itself. It also
answers 403 unless a request carries exactly one `Host` header, `127.0.0.1:<port>` or
`localhost:<port>`, so a web page that rebinds a name to 127.0.0.1 cannot reach it through
the browser. None, or two, is refused, as the relay refuses them, whatever the first one
names. Every socket read times out after `REQUEST_TIMEOUT_S`, so a stalled client holds
one thread for that long at most, and at most `MAX_HANDLERS` requests are handled at once,
so a flood of stalled connections holds a bounded number of threads; past it a new
connection is answered 503 and closed, which leaves a listen queued, as above; the
listen backlog sits above the cap, so such a burst is answered rather than reset. The
request line and its headers must all arrive within `HEADER_DEADLINE_S` (in
`src/store_deadline.py`), so a client sending its headers one byte per read timeout
cannot hold a slot for good; past it the connection closes unanswered. The relay's handler
subclasses the same one. The deadline lifts once the header parse ends, whether it
returned or raised, so a body read keeps the full per-read timeout: a local process
holding a token-shaped header can still drip a body slowly, which the loopback-only
endpoint and the one-account assumption above accept. The server speaks
HTTP/1.0 and answers one request per connection, which is what keeps a body it never
read from parsing as a next request; a switch to HTTP/1.1 must also close after any
declared body it did not read.

**The soak.** The suites prove each limit once; `tests/test_store_soak.py` proves they hold
for minutes. With `LISTENSMITH_SOAK=1` it holds the server one slot under `MAX_HANDLERS`
with clients dripping their headers, each closed at the deadline and connecting again,
pushes past the cap in bursts that must each be answered 503 at once, and submits a listen
and checks the token throughout, every one answered 200. Once the clients have gone, the
threads and open descriptors must return to where they started. The soak runs in a child
interpreter under `bounded_run`'s `memory_limit=`, so a resident size that climbs past
`STORE_MEMORY_LIMIT` fails it; CPython keeps memory it has freed, so the bound, not a
return to the starting size, is what is checked. `LISTENSMITH_SOAK_SECONDS` sets its
length, `DEFAULT_SOAK_S` when unset. The relay has the same soak
(`relay/tests/test_rl_soak.py`), whose shared clients and readings live in
`tests/_store_soak.py`. Neither runs in the gate: run one by hand, niced, from its
`tests/` folder, as `nice python -m unittest test_store_soak.StoreSoakTest`.

**No hostile second account.** The loopback endpoints, the store's and the relay's,
assume no hostile second account on the Mac: a program another account starts on the
store's or the relay's port before them would receive the token clients send.
Binding 127.0.0.1 keeps other machines out, not other accounts on the same Mac.

**What the log stream holds.** One line per answer: the method, the route, and the status, plus the type name of a
store failure or an unexpected exception. The route is `/1/submit-listens`,
`/1/submit-baseline`, or `/1/validate-token`
(without any query string or fragment) and otherwise the fixed text `<other>`, so a
client's path never reaches the log. The method is likewise `GET` or `POST` and otherwise
`<other>`, so no client text reaches the log at all: a client can neither move a
terminal's cursor nor flood the log with one request. An unexpected exception is logged as
`client gone <type>` when the client went away mid-answer (a reset, a broken pipe, an
abort: any `ConnectionError`), so an expected drop never reads as a fault, and as
`error <type>` otherwise, the same split the relay's log makes.
A connection refused past `MAX_HANDLERS` is logged as `busy 503`, since none of its
request was read. Never a header, a token, a body, a listen's content, or a finding's message: findings go
back to the submitting client, in the 400 body, and nowhere else. Every answer carries
`Content-Type: application/json`, `X-Content-Type-Options: nosniff`, and
`Cache-Control: no-store`, protocol errors included, and a `Server` header that names the
store but no Python version.

`serve_until_stopped` prints `listensmith store: listening on 127.0.0.1:<port>` once
bound, serves until SIGTERM or SIGINT, closes the socket, and returns 0.

## Baseline reconciliation

`store_baselines.reconcile` computes Finder-synced iPhone plays on demand without writing
to `submissions` or `listens` (H4, H5). It reads `baselines` ordered by `(captured_at ASC,
id ASC)`, returning none when fewer than two baselines exist and treating the first
baseline as the historical floor. Across each advancing pair `(t_i, t_{i+1}]`:

- **Track identity:** matches tracks by `ls_persistent_id`, then normalized
  `ls_file_path`, then case-folded `(artist_name, track_name, release_name)`.
- **Delta & coupled-client subtraction:** takes positive `play_count` differences (a newly added track
  counts only when `last_played_at` lies in `(t_i, t_{i+1}]`) and subtracts non-ignored
  plays in `(t_i, t_{i+1}]` from Music.app-coupled clients (`DEFAULT_COUPLED_CLIENTS`,
  defaulting to `{"scrobbler"}`) that incremented Music.app's count (`>= 90%` of
  `length_ms`, A2-counted when `length_ms` is absent, or an F4 `ls_music_played_count`
  increment on a later play). Plays from other clients are never subtracted.
- **Timed vs. untimed output:** emits `ReconciledPlay` rows (`source="iphone_sync"`),
  assigning `last_played_at` (`timed=True`) to at most one play when it falls in
  `(t_i, t_{i+1}]` outside `±15` s (`CLOBBER_WINDOW_S`) of any coupled Mac play's end time,
  and leaving remaining plays untimed (`listened_at=None`, `window_start=t_i`,
  `window_end=t_{i+1}`).

## Token

The endpoint's write token lives in one file, `~/.config/listensmith/token`:
64 lowercase hex characters, 32 random bytes from `secrets`, and one trailing newline.
The store makes it on first run and the scrobbler reads the same file, so no secret sits
in a plist, an environment variable, or the Keychain. `store_token.py` holds both halves.

- `ensure_token` creates the folder with `FOLDER_MODE` when absent, creates the file
  with `FILE_MODE` through `atomic_write.create_bytes` when absent (both owner-only, both
  in `src/store_config.py`),
  and reads it back through `read_token` before returning it. It never rewrites anything
  already at the path, and a dangling symlink is refused, not replaced. Of two first runs at
  once, exactly one makes the file; the other reads that one's token, so both return the
  token the file holds.
- `read_token` opens the file without following a symlink or blocking on a FIFO, checks
  the open descriptor with `fstat` (so the file checked is the file read), and refuses
  anything but a regular file owned by the current user with no group or other permission
  bits, at most `MAX_TOKEN_FILE_BYTES` long, holding exactly the token form.

Every refusal names the path and the rule it broke, never the file's content. The server
compares a presented token with `hmac.compare_digest`, in constant time.

## Personal data

Every listen is the user's personal data, so the store keeps it out of every checkout.
The config refuses a `data_dir` or an export destination inside a git work
tree, as *The config* above describes, so neither the database nor an export generation
can land where it could be staged and committed. No log line or refusal carries a listen's
content, and a contract finding, which can, goes only to a caller allowed to see it
(*Where a contract finding may go*, above). Every listen, baseline, and correction in the samples and the
test fixtures is invented: no listen in any fixture is real.
