# relay_replay.py

Starts the relay on a temporary `HOME` and posts the invented records in `records/` to it,
so the live page can be watched going through each state. The hand check that uses it is
[`README.md`](README.md).

The temporary `HOME` holds a token and a relay config naming the library as the one music
root and an invented `.local` name. The config is written through the relay's own
`write_config`, so a value its `check_config` refuses, a bad `--port` among them, prints
that check's message and stops the run before the relay starts. The relay runs as
`relay.py serve --bind 127.0.0.1 --no-fetch`: loopback only, and no artist fetch. Each record's `ls_file_path` starts with
the `/sample-library` placeholder, which is replaced with the library folder before it is
posted. A proxy setting is ignored, since every request goes to loopback. SIGTERM stops
the run as Ctrl-C does, and the relay is always stopped, by SIGTERM and then, past `STOP_TIMEOUT_S`,
SIGKILL. The temporary `HOME` is removed at the end.

| Option | Required | Meaning |
| --- | --- | --- |
| `--library DIR` | yes | The folder `make_library.py` wrote. |
| `--port N` | yes | The relay's port, from 1024 to 49151 and not the store's. |
| `--pause-seconds S` | no | The pause before each record. |
| `--hold-seconds S` | no | How long to keep serving after the last record; `0` is until interrupted. |

Each record's answer prints as `posted <file>: <status>`, or `posted <file>: no answer`
when nothing answered (a refused or reset connection is never a traceback).

Exit `0` when every record was answered 200 and the relay stopped with exit 0; `1` when
a record was refused or unanswered, the run was interrupted before every record was
posted, or the relay stopped with any other exit (a SIGKILL included); `2` when the
library is missing, the config check refuses a value, the relay exits before its page
answers, the page does not answer within `READY_TIMEOUT_S`, or on a usage error. Its test is `test_relay_replay.py`, which
drives it through fake seams, checks the real probe and poster against a loopback
server and a closed port, and checks every record against the contract.
