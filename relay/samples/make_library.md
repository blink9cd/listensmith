# make_library.py

Writes the relay sample's invented library: one album by The Paper Lanterns, three silent
`.mp3` files about a second long, ID3-tagged with mutagen at run time, so no binary is
committed. The first track has a word-stamped `.lrc` beside it, the second carries only a
SYLT frame, and the third has no lyrics; the album folder's `cover.png`, a generated
gradient, is every track's art. The hand check that uses it is [`README.md`](README.md).

| Option | Required | Meaning |
| --- | --- | --- |
| `--out DIR` | yes | The library folder to write `<artist>/<album>/` into; made when absent. |

Exit `0` once written, `2` on a usage error. Its test is `test_make_library.py`, which
reads each track back through the relay's own readers.

Its building blocks, `silent_mp3`, `sylt_frame`, `png_chunk` and `PNG_SIGNATURE`, are
public because the relay's test fixtures build their own MP3s and PNGs with them, so the
sample and the tests cannot drift apart: treat them as a shared contract.
