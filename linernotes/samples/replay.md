# replay.py

Runs one linernotes command, `bulk`, `review`, `show` or `override`, through `linernotes.main`
against the invented responses in `responses/`, offline and on a fixed clock, so its
output can be compared with `expected/` by `diff`. A URL the index does not hold fails
loudly, naming it; launchctl and git are refused. The hand check that uses it is
[`README.md`](README.md).

| Option | Required | Meaning |
| --- | --- | --- |
| `--home DIR` | yes | The temporary home, the same folder `HOME` is set to. |
| `--command NAME` | yes | `bulk`, `review`, `show` or `override`. |
| `--albums DIR` | for `bulk` | The sample albums folder `make_albums.py` wrote. |
| `--artist NAME` | for `show` and `override` | The artist to show, or to rule on. |
| `--mbid ID` | for `override` | The MusicBrainz ID the ruling names. |

`responses/index.json` maps each request URL to a file in `responses/`, or to `IMAGE`,
which is answered with a JPEG signature and a word. The exit code is the linernotes
command's own, or `2` on a usage error. Its test is `test_replay.py`.
