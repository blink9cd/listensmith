# make_albums.py

Writes linernotes' invented sample albums folder: three invented artists' tracks as empty
`.mp3` files carrying ID3 tags only, written at run time with mutagen, so no binary is
committed. The hand check that uses it is [`README.md`](README.md).

| Option | Required | Meaning |
| --- | --- | --- |
| `--out DIR` | yes | The folder to write `<artist>/<album>/NN.mp3` into; made when absent. |

Exit `0` once written, `2` on a usage error. Its test is `test_make_albums.py`.
