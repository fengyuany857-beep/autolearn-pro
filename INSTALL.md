# Installation — dependencies and host probing (1.1.0-r10)

## Requirements

| Requirement | Why | Minimum |
|---|---|---|
| Linux or macOS | The executor is POSIX Python; Windows is not tested. | — |
| Python 3.12 | The executor targets 3.12 (`bin/autolearn.py`, `core/*`). | 3.12.x |
| `ffmpeg`, `ffprobe` | Audio/video metadata (ingest kind `audio` / `video`). | any recent |
| `pdftotext` | Paper ingest (kind `paper`). No pypdf / PyMuPDF is used. | any recent |
| `curl` | Shell-level fetch fallback. | any recent |
| `yt-dlp` | Video subtitle ingest (kind `video`). **Not on PATH by default — see §yt-dlp below.** | 2026.12.06 (measured) |
| PyYAML, `requests` | Python libraries the executor imports. | PyYAML 6.0.1, requests 2.31.0 (measured) |

No database, no service, no background process, no cron. The executor
is a CLI you invoke; long learning is slice + checkpoint + re-invoke,
not a daemon.

## Install

```bash
# 1. Put this tree somewhere, e.g.:
mkdir -p ~/workspace
cp -r <this-release> ~/workspace/autolearn
cd ~/workspace/autolearn

# 2. Python libraries (system or venv — either works)
python3 -m pip install pyyaml requests
# or, if your system forbids system-wide pip:
python3 -m venv ~/.venv-autolearn && ~/.venv-autolearn/bin/pip install pyyaml requests yt-dlp
# (then use ~/.venv-autolearn/bin/python3 for every command below)

# 3. System tools (Debian/Ubuntu example; use your package manager)
sudo apt-get install -y ffmpeg poppler-utils curl
# macOS: brew install ffmpeg poppler curl
```

**How to check what you actually have (run these, do not assume).**

```bash
python3 --version                                   # need 3.12.x
python3 -c "import yaml, requests; print(yaml.__version__, requests.__version__)"
# need PyYAML 6.0.1, requests 2.31.0 (measured reference values; a
# newer patch release of either is fine — the executor only imports
# them, it does not pin them)
which ffmpeg ffprobe pdftotext curl
~/workspace/tools/yt-venv/bin/yt-dlp --version      # need 2026.12.06
                                                    # (measured); 2026.10.26 also works
python3 bin/autolearn.py probe                      # the honest check:
                                                    # per-tool ok/unknown/failed
```

**Verification status of the install commands above — read before
you trust them.** On the reference host the Python libraries and the
system tools were already present, so `pip install pyyaml requests`
and `apt-get install ffmpeg poppler-utils curl` have **not** been
re-run from zero for this release; `probe` confirms their presence
but does not prove the install commands themselves work. What *was*
run from zero: the `yt-dlp` venv creation (`python3 -m venv
~/workspace/tools/yt-venv` + `pip install yt-dlp`, 2026.12.06, ~84 s
wall time, subtitle listing verified — see the `yt-dlp` section
below). The full from-zero `pip install yt-dlp` + video-subtitle
ingest end-to-end retest has now been run (RC1 regeneration,
2026-12-08, E group): fresh venv at the canonical path, `pip install
yt-dlp` 2026.12.6 in 18.5 s (venv creation 25.3 s), `--list-subs`
7.2 s rc=0, full executor video ingest of `aqz-KE-bpKQ` 55.7 s,
coverage `TRANSCRIPT_PLUS_FRAMES`, 28 cues, 8 frames, audio sample
OK. It reused an already-learned video ID for pipeline verification
only and created no new knowledge claims. Note the fresh venv carries
no POT provider plugin, and the POT server was still dead (4416 no
listener) — ingest worked anyway with no POT failure.
Pinning policy: the executor does not pin library versions; the
numbers in the table are the versions measured on the reference host,
not minimums enforced by the code — except Python, where 3.12 is
required (the code targets 3.12 syntax and stdlib).

**Isolation — two working methods (both measured 2026-12-08).**
The executor anchors all state at a workspace root resolved as:
`--workspace <dir>` > `AUTOLEARN_BASE` env var (alias
`AUTOLEARN_WORKSPACE`) > `$HOME/workspace/autolearn`. **Install
directory, adapter directory and data workspace are three separate
things (RC1-A):** the release tree holds the code (`bin/`, `core/`,
`adapters/`); adapter modules load from the workspace's `adapters/`
first (a workspace-installed adapter always wins) and fall back to
the install tree's `adapters/`, so a code-less workspace works for
every command, not just `probe`/`ingest`. You may still install the
release *inside* the workspace you use — that layout keeps working —
but it is no longer required:

```bash
# Method A (recommended): explicit workspace flag.
# The workspace IS the install: copy the release into it first.
mkdir -p /path/to/clean-ws && cp -r <this-release>/* /path/to/clean-ws/
cd /path/to/clean-ws
python3 bin/autolearn.py --workspace /path/to/clean-ws probe
python3 bin/autolearn.py --workspace /path/to/clean-ws ingest --seed-id s --kind local --source <file>
# ... every later command takes the same --workspace flag

# Method B: environment variable (read once at import time)
# Same layout: the release lives inside the workspace directory.
export AUTOLEARN_BASE=/path/to/clean-ws
python3 bin/autolearn.py probe
```

Measured: `probe --workspace <fresh-dir>` reports
`workspace_writable` as that directory, and an `ingest` under
`--workspace` lands its seed there, not in the real tree (trace:
`examples/minimal-run/EXECUTION-TRACE.log` §12). Note that
`AUTOLEARN_BASE` redirects only the *workspace*; host tooling
detection (`yt-dlp` venv, dispatch entry points) still reads the real
`$HOME`, so a `--workspace` probe on the reference host reports
`host_mode: multi-agent-slice` with 12 ok / 2 unknown / 5 failed,
while the same probe under a swapped `$HOME` reports
`persistent-slice`, 11/2/6.

**Fixed in RC1-A: adapter loading used to search the workspace only.**
`core/domain.py:load_adapter` put only the workspace root and the
workspace's `adapters/` on the import path — never the install
directory — so every adapter-dependent command (`step`, `run-loop`,
`audit`, `promote`, `regress`, `retest-pack`, `eval`, `compare`,
`grade-live`) crashed with a bare traceback in a code-less workspace
(measured 2026-12-08: `audit` raised `ModuleNotFoundError` from
`core/domain.py:95`). The search path now falls back to the install
tree's `adapters/` (workspace first, install second), and a
code-less workspace runs `import-pack` / `knowledge` / `audit` cleanly
(verified RC1-A: import 6/6, audit runs, knowledge 6). Do not work
around anything by hand-editing `sys.path`. The matching `LIMITATIONS.md`
§9 entries are fixed by the same change.

Method C (older, still works): run everything under a different
`$HOME`:

```bash
mkdir -p /path/to/clean-home/workspace
cp -r <this-release> /path/to/clean-home/workspace/autolearn
export CH=/path/to/clean-home
HOME=$CH python3 bin/autolearn.py probe   # every later command needs HOME=$CH
```

Whichever method you use, do not just copy the tree and run it:
without a workspace redirect, a copy still reads and writes the
original home (measured 2026-12-08: `ingest` / `intent generate` /
`create-run` from a copied tree all wrote back to the original
directory). Do not hand-edit the workspace constant either — every
module derives its paths from `resolve_base()`.

Fixed in RC1-A: `bin/intent.py generate --out <relative-path>` used
to write relative to the **current working directory**, not to the
workspace. Relative `--out` paths now resolve under the workspace;
absolute paths are used as given; a relative path escaping the
workspace (e.g. `../x.json`) is refused with exit 2 and nothing is
written. `bin/intent.py generate` also accepts `--workspace` (same
meaning as the executor flag). See `LIMITATIONS.md` §9.

## First run: the mandatory first-run gate (1.1.0-r10)

**New users start here — this step comes before any learning.**
Since 1.1.0-r10, a fresh workspace refuses all learning / research /
practice / knowledge-writing commands until you complete the one-time
first-run initialization for that workspace. This is enforced by the
runtime and by Bootstrap, not by a prompt suggestion: there is no
flag or config that skips it.

**Step 1 — run the first-run flow.** From inside the workspace:

```bash
python3 bin/autolearn.py first-run
# or, if you are installing with Bootstrap:
python3 bin/bootstrap.py --source <this-release> --workspace <ws> --first-run
```

Both entries share one core flow (`core/firstrun.py`); use whichever
you already have in front of you. `bin/autolearn.py first-run` is the
authoritative entry: `bootstrap --first-run` must behave identically
(same question, same state file, same exit codes). If the two ever
disagree, that is a product defect — report it, do not pick one
yourself (coordinator ruling G2, 2026-12-08).

**What you will see.** The flow first checks whether this workspace
already has a first-run state, then shows you the dependency and
authorization list for this host: which components are present and
which are missing. The list is built from `dependencies.json`
(manifest v1, 24 entries) as descriptive metadata and measured with
Doctor's functional probes (`bin/doctor.py`, reusing
`core/hostcap.snapshot()`) — a component is shown as present only
after a real functional probe passes, not because a file exists or an
import succeeds. For each missing component the display names its
source, its purpose, the permissions an install would need, and its
manual install instruction. **Nothing is auto-installable (RC1
hardening):** every dependency is manual-only — the flow never runs
pip, venv, apt, or any installer, and `bootstrap --allow-install` /
`--yes` now fail early directing you here. The decision receipt stored
in the state file is bound to exactly what you were shown (canonical
manifest path + SHA256, the installer-policy scope hash, the displayed
plan); if the manifest or scope later changes, the gate reports the
receipt stale and tells you to re-run `first-run --reconfigure`.

**How to answer.** You are asked one question — whether to install
the missing dependencies in the displayed scope — and only two
answers count: “是” / “否” (Chinese) or “Yes” / “No” (English, when
`--lang en` or LANG starts with `en_`). Case does not matter,
surrounding whitespace is tolerated; anything else is an invalid
answer. In an interactive terminal an invalid answer is re-asked
(up to 3 times; a third invalid answer exits 2 and changes nothing).
Non-interactively there is no re-asking: an invalid answer exits 2
immediately and the state is unchanged — the gate never guesses.
A non-interactive caller must pipe an explicit “是” / “否” (or
Yes/No) on stdin, or run this step in an interactive terminal.

**If you answer “是”.** Nothing is installed — under the manual-only
policy there is no installable scope. The flow still runs cheap LOCAL
required re-checks (python executes, fcntl imports, a checkpoint and a
knowledge row round-trip inside a scratch dir that is deleted on exit);
no remote request is made solely for initialization. When every
required check passes, the workspace is marked initialized with
decision `yes`, `installed: []`, and the lock lifts. If a required
check fails, the workspace stays uninitialized, the failure is
recorded, the lock stays on, and you can retry.

**If you answer “否”.** Nothing is installed. The workspace is marked
initialized with decision `no` (the flow is complete; the
authorization is a refusal). You may then use only the features whose
dependencies your environment already satisfies. A command whose
required dependency is missing refuses to enter that run mode
(exit 2, naming the missing dependency). Only a missing *required*
dependency refuses entry: a missing *optional* dependency does not —
it degrades exactly as before, e.g. with `yt-dlp` missing, video
ingest records `UNREAD` and names the missing `yt-dlp` instead of
exiting 2, and local ingest works normally (coordinator ruling G3,
2026-12-08). Saying “no” does not uninstall or disable tools you
already have.

**What “yes” does NOT authorize.** The consent authorizes the recorded
scope only — and under manual-only policy that scope installs nothing.
It never authorizes paid services, system-level modifications,
additional permissions, or transmission of private data. Bootstrap
never installs anything automatically (it prints the exact manual
commands instead) and never touches global configuration.

**What is still available before / without initialization.**
Read-only commands are not locked: `probe`, `audit`, `status`,
`standards`, `knowledge` (read-only queries), `first-run`,
`first-run-status`. You can inspect the host and the state before
deciding. Check the state any time without changing anything:

```bash
python3 bin/autolearn.py first-run-status   # read-only: no install, no state change
```

**How to retry / re-decide.** Re-run `first-run` (after a failure it
re-asks; an already-initialized workspace just reports its state and
writes nothing). To change a completed decision — or after the gate
tells you the receipt is stale — run `first-run --reconfigure`: the old
receipt is locked (the state goes back to uninitialized, prior failures
kept) *before* you are prompted again, so a refused or crashed
reconfigure never leaves the stale decision standing. A locked command
tells you why on stderr: exit 2 with the reason and the `first-run`
pointer — do not work around it by editing state files (see below).

**Per-workspace isolation.** The decision is stored per workspace in
`<workspace>/.autolearn/first-run.json` (fields: `initialized`,
`decision`, `decided_at`, `installed`, `declined`,
`failed_attempts`, `executor_version`, `workspace`). The `workspace`
field must match the workspace you are actually using; a state file
from another workspace is treated as another workspace's state and is
not inherited. Every new workspace needs its own first run — there is
no global “already initialized”. Deleting the state file returns the
workspace to uninitialized (you must run the flow again); it does not
bypass the gate.

**The shipped package is uninitialized by default.** The release
contains no pre-initialized state file. The first command that writes
in a fresh workspace is the first-run flow.

**Before running the worked example.** `examples/minimal-run/run.sh`
is interactive only: it refuses to start without a TTY and presents
each workspace's `first-run` prompt directly — you answer every prompt
yourself (each is a separate decision; nothing is piped or retried,
and under the manual-only policy a "Yes" installs nothing). You do not
need to run `first-run` before `run.sh`. (The 10-scenario verification
of the gate is complete: 11/11, C group + coordinator re-run
2026-12-08; see `CHANGELOG.md` 1.1.0-r10.)

## Probe: what this host can actually do

```bash
python3 bin/autolearn.py probe
```

`probe` prints JSON: per-check `{ok, detail}` for Python, workspace
writability, tools (`ffmpeg`, `ffprobe`, `pdftotext`, `curl`,
`yt-dlp`), libraries (`yaml`, `requests`, `pypdf`, `fitz`), a real
public network fetch, and the known-absent items (`scheduler:cron`,
`billing:live` → UNKNOWN; `examiner:independent`,
`audio:transcription`, `long_run:single_session_10h` → absent). It also
runs the five-tier host-capability probe (`core/hostcap.py`) and prints
`host_mode` and `degraded`.

**How to read the output.** Counts are `ok` / `unknown` /
`failed_or_absent`. Any `failed_or_absent` item does not block
installation — it decides which features are unavailable:

- `tool:yt-dlp` missing → video subtitle ingest is unavailable
  (recorded as a missing modality, never faked).
- `lib:pypdf` / `lib:fitz` missing → paper parsing uses `pdftotext`
  (the normal path; these two are not required).
- `host_mode: persistent-slice` instead of `multi-agent-slice` →
  no dispatch tooling responded; multi-agent dispatch is a host
  configuration, not part of the executor.
- `degraded` always lists `long_run:single_session_10h`,
  `examiner:independent`, `audio:transcription`, `billing:live`,
  `scheduler:cron` on every host measured so far. That is the design,
  not a defect of your install.

**Measured reference values (2026-12-08, for comparison, not as a
pass mark):**

| Host | ok / unknown / failed | host_mode | Note |
|---|---|---|---|
| Reference Linux host, Python 3.12.3, full tooling | 12 / 2 / 5 | `multi-agent-slice` | `yt-dlp` present at `~/workspace/tools/yt-venv/bin/yt-dlp` |
| Fresh isolated `$HOME`, same machine | 11 / 2 / 6 | `persistent-slice` | `tool:yt-dlp` missing; `multi_agent` degraded (no dispatch tooling under the new `$HOME`) |

If your `probe` differs, trust your own output: it is the measurement
of *your* host. The reference rows only tell you what to expect.

## yt-dlp: the missing piece on a clean install

**The problem.** `probe` looks for `yt-dlp` at exactly one path:
`$HOME/workspace/tools/yt-venv/bin/yt-dlp` (a virtualenv, not a system
package). A clean install has no such path, so `tool:yt-dlp` reports
missing — and video ingest degrades to "yt-dlp missing" instead of
reading subtitles. The R7 manual gave no way to obtain it; this section
is the fix, measured on 2026-12-08.

**The fix (real commands, actually run).** Create the venv at the path
`probe` expects and install `yt-dlp` into it:

```bash
python3 -m venv ~/workspace/tools/yt-venv
~/workspace/tools/yt-venv/bin/pip install --upgrade pip yt-dlp
~/workspace/tools/yt-venv/bin/yt-dlp --version
```

Measured result (2026-12-08, fresh venv on the reference host):
`yt-dlp` **2026.12.06**, installed in ~84 seconds wall time
(venv creation + download). A functional check also passed: listing
subtitles for a public video returned the full automatic-caption list:

```bash
~/workspace/tools/yt-venv/bin/yt-dlp --list-subs --skip-download \
  "https://www.youtube.com/watch?v=aqz-KE-bpKQ"
# [info] Available automatic captions for aqz-KE-bpKQ: ... (vtt, srt, ...)
```

**Two things to know.**

1. You will see a warning: *"No supported JavaScript runtime could be
   found. Only deno is enabled by default … YouTube extraction without
   a JS runtime has been deprecated."* Subtitle listing and download
   still worked in the measured run. If a future `yt-dlp` version
   refuses to extract without a JS runtime, install `deno` and retry —
   that is a `yt-dlp` requirement, not an AutoLearn one.
2. If the venv already exists but the binary is gone, reinstall into
   it instead of recreating it:
   `~/workspace/tools/yt-venv/bin/pip install --force-reinstall yt-dlp`.
   After either step, re-run `probe` and confirm `tool:yt-dlp` is `ok`.

**Caption rate limits.** YouTube's subtitle endpoint rate-limits
aggressive requests. The executor's subtitle fetch asks for one exact
native track at a time (e.g. `--sub-langs en-orig --write-auto-subs`,
no wildcard, no `--write-subs`); a wildcard language request pulls
100+ auto-translated tracks per video and trips HTTP 429. If a video
429s, retry that video with the narrow request before blaming the
network.

### POT (proof-of-origin) timeouts — intermittent, and what to do

**What POT is.** Current YouTube extraction sometimes needs a
proof-of-origin token (POT). The venv above ships the plugin
`bgutil-ytdlp-pot-provider` 2.0.2, which mints that token through a
small HTTP server that normally listens on `127.0.0.1:4416`. When that
server is not running, `yt-dlp` operations that need a token stall or
time out instead of failing fast. On the reference host on 2026-12-08
nothing was listening on port 4416 (the provider server is dead
there); an R8 run of the `yt_fetch` helper failed on a POT timeout
for exactly this reason. The failure is **intermittent**: it depends
on whether the provider server is up and whether the operation at
hand needs a token at all.

**Measured on 2026-12-08 (no workaround active).** Subtitle listing
worked both with and without plugins: `--list-subs --skip-download`
for `aqz-KE-bpKQ` finished in 13 s in both modes. The executor's
own video ingest (`ingest --kind video`, same video, clean
workspace, no environment override) finished in 73 s wall time:
subtitles OK (19.29 s), download of formats `134+140` OK (39.67 s),
coverage `TRANSCRIPT_PLUS_FRAMES`, 8 frames, audio sample OK. So a
POT timeout today does **not** mean video ingest is broken in
general — retry the same command first, and check whether the
provider server is the missing piece.

**The one-time diagnostic: `YTDLP_NO_PLUGINS=1`.** If a `yt-dlp`
call hangs on a POT timeout, you may retry that **single command**
with plugins disabled, in that shell only:

```bash
YTDLP_NO_PLUGINS=1 ~/workspace/tools/yt-venv/bin/yt-dlp --list-subs --skip-download \
  "https://www.youtube.com/watch?v=<id>"
```

Rules, not suggestions:

- One command, one shell, for diagnosis only. Never `export` it,
  never put it in a profile, a script, `run.sh`, or a wrapper — it
  disables **all** `yt-dlp` plugins, not just the POT provider, and
  it only masks a dead provider server; it does not fix it and it
  can change extraction behaviour elsewhere.
- It is not a permanent bypass, not a recommended setup, and not a
  substitute for the durable options below.
- If the same call still fails with plugins off, the problem is not
  POT: read the error tail the executor records in `seed.json`
  (`yt_dlp_tail` / `video_download_tail`) before trying anything
  else.

**Durable options (in order).** (1) Run the POT provider server as
its own documentation describes (Docker image or JS app on
`127.0.0.1:4416`) and retry. (2) Retry later — YouTube-side
token requirements change over time. (3) Accept the degradation:
the executor records the miss (`coverage: UNREAD` or
`TRANSCRIPT_ONLY`, `missing_modalities` listing exactly what was not
read) and continues; a video whose subtitles cannot be fetched
contributes no claims, and no claim is ever invented to fill the
gap. Local, web, paper, and audio ingest never touch `yt-dlp` at
all — verified 2026-12-08: a local ingest in a clean workspace with
no `YTDLP_*` variable set returned `FULL_TEXT` with 2 claims, and a
video ingest for a bogus URL failed its fresh `yt-dlp` call
(`status: ERROR`, 9.02 s) yet still parsed the previously retrieved
subtitle file already in the seed directory (28 cues,
`TRANSCRIPT_ONLY`) — the executor globs `*.vtt` in the seed
directory after the tool call regardless of its result, so a cached
subtitle is reused, never silently dropped. (The fresh call still
runs first and its timeout still applies; a cached subtitle rescues
the text, not the frames or the audio sample.)

**If you do not need video.** Skip `yt-dlp` entirely. Video ingest
will record "yt-dlp missing" and continue; local text, web, paper, and
audio-metadata ingest do not need it.

## Verifying the install

```bash
python3 bin/autolearn.py probe        # ok/unknown/failed + host_mode
python3 bin/autolearn.py standards    # claim-admission standards print cleanly
bash examples/minimal-run/run.sh      # full from-scratch example, ~1 minute
```

If `run.sh` finishes with `===== DONE =====` and the trace shows
`GOAL_COVERED`, the install is good. If it aborts, the trace names the
failing step; do not proceed past a failed step by editing results —
fix the cause (usually a missing tool above) and re-run.
