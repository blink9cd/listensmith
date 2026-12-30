# scratch_layout

The scratch volume's paths, and whether this machine routes temporary files to it. An
import-only library: no CLI and no output.

## Why it exists

The scratch volume is mounted at `$HOME/workspace_files/scratch` and holds two zones: `tmp`,
which routed processes receive as their `TMPDIR`, and `work/<area>`, where a task keeps a
working folder until it marks it done. Several tools ask the same two questions about it:
where the zones are, and whether the volume is configured on this machine. Each answer is
written once, here, so no caller spells the mount point or the zone names itself.

## Public surface

| Name | What it is |
| --- | --- |
| `SCRATCH_REL` | `workspace_files/scratch`, the root relative to the home folder |
| `TMP_NAME`, `WORK_NAME` | the zone names, `tmp` and `work` |
| `DONE_MARKER` | `.scratch-done`, the marker at a `work/<area>` root saying the area may go |
| `CACHES_FILE` | `.scratch-caches`, the file at a `work/<area>` root listing its cache subfolders |
| `DEFAULT_FSTAB` | `/etc/fstab` |
| `TMPDIR_KEY` | `TMPDIR`, the one environment key a routed agent receives |
| `Layout` | the frozen `root`, `tmp` and `work` paths for one home folder |
| `layout_for(home)` | the `Layout` under `home`; reads and resolves nothing |
| `volume_id_for(layout, fstab_text)` | the volume id (`diskutil`'s form, a `UUID=` prefix dropped) of the line mounting the root, else `None` |
| `is_configured(layout, fstab_text)` | whether the fstab text mounts a volume at the root |
| `routed_tmpdir(home, fstab_text)` | the `tmp` path when configured, else `None` |
| `read_fstab(path)` | the fstab's text, or `""` when it is absent, unreadable (`OSError`) or not UTF-8 (`UnicodeDecodeError`), since a parse failure reads as not configured |
| `launchd_environment(home, fstab)` | `{"TMPDIR": <tmp>}` when configured, else `{}`; an `fstab` of `None` reads nothing and returns `{}` |
| `adopt_routed_tmpdir(environ, home, fstab, is_mount)` | sets `environ["TMPDIR"]` to the `tmp` zone when configured, mounted now and present, and returns it; else changes nothing and returns `None`, which means "nothing changed", not "TMPDIR is off the volume" |

## Why "configured" means "in the fstab", not "mounted now"

The fstab line is the machine's own declaration that a volume belongs at the scratch root.
Whether the volume happens to be mounted at the moment of asking is a different, transient
fact, and the callers must not depend on it. An installer run while the volume is briefly
unmounted still bakes the right `TMPDIR` into its plist. A process later handed a `tmp` that
is not mounted fails loudly at its first write, which is the intended guard: it never falls
back to the main data volume, where Time Machine's local snapshots would pin the churn.

## Routing a tool's own children: `adopt_routed_tmpdir`

A session's settings can point `TMPDIR` at the scratch `tmp` zone, but the assistant
harness's shell tool overrides `TMPDIR` for every command it runs (a limit proved on
2026-11-18). Tools started from that shell, and every child they start (a browser engine,
a Swift build, a gate's stages), would otherwise write into the system temp folder, where
`scratch_keeper`'s leak watch reports them. So a gate tool calls `adopt_routed_tmpdir()` at
startup and routes its own children.

It routes only when all three hold: the fstab configures the volume (`routed_tmpdir` is not
`None`), the scratch root is a mount point right now (`is_mount`, `os.path.ismount` by
default), and the `tmp` zone is a real directory (checked via `lstat`, owned by the current
user and not group- or world-writable on POSIX). Otherwise it changes nothing and
returns `None`. So `None` means "nothing changed", never "`TMPDIR` is not on the volume":
with the volume unmounted, a `TMPDIR` already pointing into it is left as it is. An
`OSError` from either filesystem check reads as not routed, and an absent or unreadable
fstab already reads as not configured, so it never raises for either.

When it routes it sets `environ["TMPDIR"]` to the `tmp` zone and returns that path. A
`TMPDIR` already at or under the scratch root (rejecting NUL bytes, resolving symlinks on
both paths via `os.path.realpath`, and comparing by path components, so neither a sibling
folder, a `..` climbing out of the root, nor a symlink pointing off the volume matches) is
left exactly as it is and returned as a normalized path. When `environ` is
`os.environ` itself, the default, it also clears `tempfile.tempdir`, so this process's own
`tempfile` calls follow; an injected mapping never touches process state.

**Why mounted-now is checked here and not in `launchd_environment`.** An installer bakes a
value that is used later, so a brief unmount at install time must not change what it bakes,
and the later process failing loudly is the guard (the section above). This function runs at
the moment the children start: if the volume is not mounted then, a child handed its `tmp`
fails on its first write, so the tool keeps the temp folder it was given instead.

## Self-contained fstab parsing

`scratch_layout` has no external dependencies — it parses `fstab(5)` text directly using
the Python standard library. It splits lines on LF, skips blank lines, `#` comments, and
malformed lines with fewer than two fields, splits fields on ASCII spaces and tabs, decodes
three-digit octal escapes (such as `\040` for a space), drops a case-insensitive `UUID=`
prefix from the `fs_spec` field, and compares mount points with symlinks and trailing slashes resolved
(first matching line wins). When `/etc/fstab` is absent, unreadable, not valid UTF-8, or
contains no entry for the scratch root, `volume_id_for` returns `None`,
`launchd_environment` returns `{}`, and `adopt_routed_tmpdir` is a no-op returning `None`.
Because it needs no sibling project or repository layout, the module works identically when
vendored into standalone exports or kits.

## Consumers

- `scratch_keeper`, the cleaner, for the zones, both marker names, and the volume id its
  status names in a mount fix.
- `machine_wire`, for whether to route a Claude session's temporary files to the volume.
- The workspace's launchd installers, which merge `launchd_environment()` into each plist's
  `EnvironmentVariables`, so a machine without the volume gets exactly the plist it had.
- `check_all` (and so `gate` and `gate_tree`, through their `check_all` children),
  `python_gate`, `js_test_gate`, `swift_gate`, and `tools/web/browser_pass`, which call
  `adopt_routed_tmpdir()` first in `main`, so their children's temporary files reach the
  `tmp` zone.

## Sample

`samples/` holds a stand-in fstab and the one line `launchd_environment` prints for it; its
`README.md` has the commands.

## Tests

`test_scratch_layout.py` uses sentinel home folders and temporary fstab files only, never the
real `/etc/fstab` or the real volume. Run it under `python_gate` from this folder, or bare
with `python -m unittest test_scratch_layout`.
