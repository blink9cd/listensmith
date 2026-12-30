# `scratch_layout` sample: a configured machine, from a stand-in fstab, by hand

The input is [`fstab_configured`](fstab_configured), a stand-in fstab with one line mounting
a placeholder all-zero UUID at `<home>/workspace_files/scratch`. The output is the one line
`launchd_environment` returns for it ([`expected_configured.txt`](expected_configured.txt)).
A fresh temp directory stands in for the home folder, so nothing reads the real
`/etc/fstab`, the real home folder, or the real volume. Run it from the repository root
with the gate interpreter.

```bash
lib="$PWD/scratch_layout"
samples="$lib/samples"
home="$(mktemp -d "${TMPDIR:-/tmp}/scratch-layout-sample.XXXXXX")"
sed "s|<home>|$home|g" "$samples/fstab_configured" > "$home/fstab"

python -c 'import sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]);
import scratch_layout as s
print(s.launchd_environment(Path(sys.argv[2]), Path(sys.argv[2]) / "fstab"))' \
  "$lib" "$home" > "$home/out.txt"
echo "exit=$?"
# The temp path differs each run, so it is replaced by a placeholder before comparing.
sed "s|$home|<home>|g" "$home/out.txt" > "$home/normalized.txt"
diff "$samples/expected_configured.txt" "$home/normalized.txt" && echo "matches"
```

Expected: `exit=0`, then `matches`. Delete the fstab (`rm "$home/fstab"`) and run the
`python -c` line again to see what a machine without the volume gets: `{}`.

## Cleanup

```bash
home="${home:?run the block above first}"
rm -rf "$home"
unset home lib samples
```
