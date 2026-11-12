# listensmith

A local listen log, a now-playing relay, and a synced-lyrics page, built around one record
format: ListenBrainz JSON with optional `ls_` fields. Everything runs on your own Mac. There
is no account, and nothing is sent to the hosted ListenBrainz service.

The project is a family of parts that share that format, the contract. Three of them,
`store`, `relay`, and `linernotes`, are roles with their own commands; the contract and
the live page are the pieces the roles share and serve:

| Part | Folder | What it does | Its reference |
| --- | --- | --- | --- |
| `contract` | `contract/` | The schemas, the shared defaults, and a checker for one record file | [contract/contract.md](contract/contract.md) |
| `store` | `store/` | The listen log: a SQLite store with a ListenBrainz-style endpoint on `127.0.0.1`, imports, corrections, and a daily export | [store/store.md](store/store.md) |
| `relay` | `relay/` | Takes now-playing records, reads the playing file's lyrics and art, and pushes what to show to every live page over server-sent events | [relay/relay.md](relay/relay.md) |
| `live` | `live/` | The page the relay serves to a tablet or a browser: the album art beside the lyrics, the current line lit | [live/live.md](live/live.md) |
| `linernotes` | `linernotes/` | Finds and keeps an artist's summary and photo, and a streamed song's cover, from open sources | [linernotes/linernotes.md](linernotes/linernotes.md) |

The store keeps two sibling pages for its deeper sections:
[store/store-data.md](store/store-data.md) (the data model, corrections, and counting) and
[store/store-files.md](store/store-files.md) (imports and the daily export).

## Where the listens come from

listensmith records nothing by itself: a player-side client writes the contract's records.
On a Mac, that client is the `scrobbler` from the apple-music-toolbox project, a separate
signed app with its own install. It watches what Music.app plays, posts each finished
listen to the store and each now-playing record to the relay, both on `127.0.0.1`, and
reads the store's token file to do it. No copy of it ships here.

Any other client that writes the contract's records works the same way: a `single` or
`import` submission to the store, a `playing_now` submission to the relay, each with the
token. [contract/contract.md](contract/contract.md) says what each record must carry, and
the schemas under `contract/schemas/` are the authority.

The store listens only on `127.0.0.1`, and the relay takes records only from it. That
keeps other machines from writing, but not other accounts on the same Mac: listensmith
assumes there is no hostile second account ([store/store.md](store/store.md), *No hostile
second account*).

## Requirements

- Python 3.12 or newer.
- macOS for the `install`, `uninstall`, and `status` commands, which load and read
  LaunchAgents through `launchctl`. The relay's `install` also asks `scutil` for the Mac's
  `.local` name.
- git. The store refuses a data folder or an export destination, and the relay its config
  file, unless git says the folder is outside every git work tree, and each role's
  `install` asks git whether its own folder is a linked git worktree. A copy that is not a
  git checkout at all, an unpacked archive for example, may run `install`: git's own "not a
  git repository" answer counts as outside. Without git, every one of those checks
  refuses.
- Node.js and npm for the live page's lint and tests only. The page itself has no runtime
  npm dependency and no build step. The locked dev packages need Node.js 22.22.2 or a later
  22, 24.15.0 or a later 24, or 26 or later, which is what jsdom 30.0.1's `engines` field
  allows.

## Install

Install into a virtual environment, because Homebrew and Debian Python refuse a system-wide
`pip install`:

```bash
python3 -m venv .venv
# shellcheck source=/dev/null # the activate script exists only once the line above has run
source .venv/bin/activate
pip install .
```

The commands below assume the venv is active, so `python` is the venv's interpreter.

`pip install .` installs the pinned packages the roles import, listed under
`[project].dependencies` in `pyproject.toml`: `jsonschema` and the packages it needs, which
check every record against the contract, and `mutagen`, which reads the tags of your audio
files. Installing puts no code anywhere and installs no `listensmith` command: run
`python listensmith.py ROLE` from the clone's root folder.

The roles import a few small libraries, each vendored whole at the top of this repository
with its own tests and doc: `stdio_utf8`, `help_formatter`, `atomic_write`, `run_lock`,
`bounded_run`, `os_schedule_gen`, `launchd_agent`, `bounded_fetch`, `library_walk`, and
`cover_art`. Of three of them the roles use only a part: of `os_schedule_gen`, its launchd
helpers (the plist builder, the plist path, and the daily-time parser); of `bounded_fetch`,
`fetch_url`; and of `cover_art`, its lookup in Apple's public iTunes Search
service and the matching that judges its answers, which linernotes alone calls, to find a
streamed song's cover and to match an artist to your albums. The relay shows the covers
linernotes keeps and never calls `cover_art` itself. `live_pid_guard` ships only
for `bounded_run`'s tests and samples. Each library has its reference beside it, for example
[bounded_run/bounded_run.md](bounded_run/bounded_run.md) and
[launchd_agent/launchd_agent.md](launchd_agent/launchd_agent.md).

## Running the roles

`listensmith.py` is a thin dispatcher for the three roles, `store`, `relay`, and
`linernotes`: `python listensmith.py ROLE ...` hands everything after the role, untouched,
to that role's own command line. `python listensmith.py --help` lists the roles, and
`python listensmith.py ROLE --help` prints the role's own help, with each option's default,
its prerequisites, and its exit codes. Each role also runs alone as `<role>/<role>.py`,
which is how its LaunchAgents run it. The contract's checker runs directly, and the live
page is served by the relay.

### contract

```bash
python contract/contract.py --record contract/samples/invalid/missing-artist.json
```

It checks one submission or one baseline file. It exits `0` when the record is valid, `1`
with one `path: message` line per finding, and `2` when the record or the contract cannot
be read (a defaults file, when a listen needs its limit).

### store

```bash
python listensmith.py store install --export-destination "<a folder outside every git work tree>"
python listensmith.py store status
```

`install` writes `~/.config/listensmith/store.toml`, makes the write token
`~/.config/listensmith/token` when it is absent, and loads two LaunchAgents: the server,
which keeps `store.py serve` running on `127.0.0.1`, and a daily export. Run it from a
clone you keep, since both agents run this checkout's `store.py`; it refuses a linked git
worktree. The database and every export are refused inside a git work tree, so a listen
can never be staged by accident. The other commands are `serve`, `import`, `export`,
`correct`, and `uninstall`, which keeps the data, the config, and the token.
[store/store.md](store/store.md) covers each one, the endpoint, and the token.

### relay

```bash
python listensmith.py relay install --music-root "<your music folder>"
python listensmith.py relay status
```

Install the store first: the relay refuses to install until the store's token reads. Its
agent keeps `relay.py serve` running on one port, bound to every interface: the write path
answers only `127.0.0.1`, and the page and its reads answer the home network. `status`
prints the page's two addresses, `http://<name>.local:<port>/` for a tablet and
`http://127.0.0.1:<port>/` on the Mac. With the macOS firewall on, macOS may ask once
whether the relay's Python may accept incoming connections; the tablet reaches the page
only if you allow it. The port is 47832 by default, the contract's `relay_port` in
`contract/defaults.json`. `install` writes it as `port` in
`~/.config/listensmith/relay.toml` and keeps a port already there on a reinstall, so to
change it, edit that line and run `install` again with the same options.
[relay/relay.md](relay/relay.md) covers the config, every endpoint, and the known limits.

### live

The page needs no command of its own: the relay serves it. [live/live.md](live/live.md)
covers what it shows, how it stays awake, and how to set up a tablet to show it.

### linernotes

Install the store first: linernotes reads the store's listens and keeps its own data in
the store's data folder.

```bash
python listensmith.py linernotes install --albums "<your albums folder>"
python listensmith.py linernotes bulk
python listensmith.py linernotes status
```

`install` loads a watch agent that reads the store's new listens, read-only, and fetches
each new artist's info; `--daily` adds a daily `bulk` run over the albums folder. Without
`--daily`, the watch agent fetches only the artists of new listens, so the artists already
in your albums folder are not fetched until a `bulk` runs: run it once after `install`, as
above, then `status`. Only artist names, album names, IDs, page titles, file names, and
catalog IDs leave the Mac, sent to four services, MusicBrainz, Wikidata, Wikipedia, and
Apple's lookup; never a listen, a path, or a play count. The installed relay also hands
each newly played artist and album to linernotes' fetch; only a relay run by hand with
`serve --no-fetch` sends nothing. `review` lists the unsure matches with the commands that
answer them, and `override` records your answer.
[linernotes/linernotes.md](linernotes/linernotes.md) covers every command and what leaves
the Mac.

Each of the three roles' `uninstall` unloads its agents and keeps its data and config.

## Samples

Each role, and the contract, ships a hand check under its `samples/` folder, with every
value in it invented. None installs anything, and each role's runs with `HOME` set to a
fresh temporary folder, so it never touches your real config, token, or data. Run them
from the clone's root folder; [samples/README.md](samples/README.md) lists the four and
what each one checks.

## Running the tests

Install the `test` extra into the same venv, which adds the test-only libraries,
hypothesis for the property tests and mypy for the type check:

```bash
pip install '.[test]'
```

Each folder has one test file at its top that runs its whole suite, and two sample folders
carry their own. Where a folder keeps its suites in a `tests/` folder, its
`test_<folder>.py` runs them, and every one of those but `cover_art`'s also holds a
per-file floor of tests, so a suite that stops being found fails the run. This loop runs
them all and lists any suite that failed. As written it
also runs `cover_art`'s live class, which asks Apple's real lookup; on a host with no
network, or to keep every request on the machine, run `export COVER_ART_OFFLINE=1` first
(see the switches below):

```bash
failed=""
for suite in test_*.py */test_*.py */samples/test_*.py; do
  python "$suite" || failed="$failed $suite"
done
echo "failed:${failed:- none}"
```

The roles' suites run against fakes and temporary folders, and never touch your real home
folder, launchd, or a host beyond loopback. Three switches govern the tests that do reach
something real:

- `cover_art`'s live class asks Apple's real lookup. Set `COVER_ART_OFFLINE=1` to skip it
  on a host with no network.
- linernotes' live smoke test fetches one artist from the real services. It runs only with
  `LISTENSMITH_LIVE=1` and an artist and one of its albums in `LISTENSMITH_LIVE_ARTIST` and
  `LISTENSMITH_LIVE_ALBUM` (and, optionally, a catalog ID in `LISTENSMITH_LIVE_CATALOG_ID`).
  [linernotes/linernotes.md](linernotes/linernotes.md), *Tests and the live check*, says
  more.
- `launchd_agent`'s live test installs a throwaway agent in the real launchd, reads it
  back, and removes it. It runs only with `LAUNCHD_AGENT_LIVE=1`, on macOS.

The live page's tests run under Node.js, from its own folder:

```bash
(cd live && npm ci --ignore-scripts && npm test)
```

`npm test` runs every `live/page/test_*.mjs` under `node --test`, in jsdom, with 100%
branch, line, and function coverage over the page's modules, apart from the two that only
wire the page to the browser and the relay's stream, `live/page/main.js` and
`live/page/stream.js`. The page's linters, prettier, html-validate, stylelint, and ESLint,
run the same way:

```bash
(cd live && npm run check)
```

To type-check, run mypy, which the `test` extra above installs, over one top-level folder
at a time from the repository root, for example:

```bash
python -m mypy store
```

The dispatcher and its suite, which sit at the root beside the folders, take their own
run:

```bash
python -m mypy listensmith.py test_listensmith.py
```

Never run it over the repository root itself: several folders ship test files of the same
name, such as `_fixtures.py` and `test_cli.py`, so a run over the root refuses them as
duplicate modules.

## Personal data

Every listen is personal data, so none is ever stored inside a git work tree: the store
refuses a data folder or an export destination there, and linernotes keeps its cache
inside the store's data folder. The relay refuses its config file there too. Every record,
artist, album, and path in the samples and the tests is invented.

## The export record

`export-record.json`, at the root, is written by the export that made this repository and
never by hand. It records the source commit, the name, the version, and each shipped file's
content hash, so a re-export of the same commit changes no file here.

## License

GNU Affero General Public License v3.0 or later; see `LICENSE`. This is version 0.1.0.
