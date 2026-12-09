"""RC1-GATE group C — scenario tests for the mandatory first-run gate.

Covers the 10 user-required scenarios against the gate contract in
rc1-gate-work/TASK-BOOK.md (status file <workspace>/.autolearn/first-run.json,
commands `first-run` / `first-run-status`, bootstrap `--first-run`, exit 2
for gate refusals / invalid answers). Every test runs the REAL executor
(bin/autolearn.py, bin/intent.py, bin/bootstrap.py) in a subprocess against
a FRESH isolated workspace (AUTOLEARN_BASE + --workspace point at a new
tmp dir) under a CLEAN HOME subset, so nothing touches the real tree.
No pytest on this host: run as `python3 tests/test_rc1gate.py`
(same __main__ runner convention as tests/test_rc1f.py).

Assumptions pinned to the contract (NOT to any A-group implementation
wording — prompt text is A's choice, so assertions key on exit codes,
the literal string "first-run" in refusal output, and state-file fields):
- gate refusal: exit 2, stderr/stdout names `first-run`.
- first-run-status: read-only query, exit 0, never writes state.
- yes/no answers: zh env accepts only 是/否; en env (LANG en_*) only
  Yes/No; case-insensitive, surrounding whitespace tolerated; anything
  else is invalid. Interactive (TTY stdin): re-ask up to 3 times, then
  exit 2 with state unchanged. Non-interactive: invalid answer exits 2
  immediately with state unchanged.
- "yes": installs nothing (manual-only); after required local checks,
  initialized=true, decision=yes.
- "no": installs nothing, initialized=true, decision=no; only
  already-satisfied functions work; a mode whose forced dep is missing
  is refused with exit 2 naming the dep.
- required check failure: initialized stays false, failure recorded,
  gate stays locked, retry allowed, no half-initialised state.
- state file carries `workspace` = absolute workspace path; a copied
  state file whose workspace does not match the current BASE is void.
- there is NO --adapter CLI flag in the shipped executor (verified by
  grep over bin/ core/ adapters/ at authoring time); adapter switching
  is exercised via the contract domain (unknown domain falls back to
  the generic_research adapter, core/domain.py). If A adds --adapter,
  test_s09 also exercises that flag when present in --help.

Environment notes (recorded 2026-12-08 at authoring):
- system python has requests 2.31.0 / PyYAML / numpy; pdftotext,
  ffmpeg/ffprobe present system-wide; yt-dlp exists ONLY at
  ~/workspace/tools/yt-venv/bin/yt-dlp (real HOME) — absent in a clean
  HOME, which is what makes the video-ingest probe in test_s04 exercisable.
- PyPI is reachable from this VM (egress proxy env must be preserved
  for the live requests probe).

Coordinator rulings applied (RC1-GATE-PROGRESS.md 2026-12-08 17:06):
- S5 (post-hardening): first-run is manual-only and ignores
  AUTOLEARN_DEPENDENCIES_JSON. An actual required persistence check
  failure exercises the failed state and retry.
- G2 (test_s01): the runtime entry `autolearn first-run` is
  authoritative; `bootstrap --first-run` must run the same
  core/firstrun.py flow (same questions, same state file, same exit
  codes). Any divergence is a product defect, reported as a failure.
- G3 (test_s04): only a missing REQUIRED dependency hard-refuses its
  mode. yt-dlp is optional: after decision=no, video ingest keeps the
  r9 UNREAD degradation (rc 0, coverage UNREAD, names yt-dlp), not
  exit 2. The required-dep refusal is probed with `requests` (live
  GET fails when the egress proxy is pointed at a dead address).

Regression (test_z_regression_no_leak): audit counts + a hash snapshot
of the real tree's DATA dirs (domains/, contracts/, seeds/, holdout/,
runs/, logs/) + release/ hash check are captured at import time and
compared after all scenario tests. Code/doc dirs are deliberately
excluded: groups A/B edit them concurrently, which is not a C leak.
"""
import hashlib
import json
import os
import pty
import select
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "bin"))

EXEC = ROOT / "bin" / "autolearn.py"
INTENT = ROOT / "bin" / "intent.py"
BOOTSTRAP = ROOT / "bin" / "bootstrap.py"
MANIFEST = next((p for p in (ROOT / "dependencies.json",
                             ROOT / "rc1-work" / "group-f" / "dependencies.json",
                             ROOT / "release" / "dependencies.json")
                 if p.exists()), ROOT / "rc1-work" / "group-f" / "dependencies.json")

# Temp root inside this group's own directory (NOT /tmp: other RC1 groups
# share /tmp and clean it; same convention as tests/test_rc1f.py).
TMPROOT = ROOT / "rc1-gate-work" / "group-c" / "tmp-test"
TMPROOT.mkdir(parents=True, exist_ok=True)

STATE_REL = Path(".autolearn") / "first-run.json"
CALL_TIMEOUT = 300  # single CLI invocation cap (installs may hit PyPI)

# Dead egress proxy: simulates requests being unreachable for the live
# probe. NO_PROXY/no_proxy are emptied so an ambient proxy bypass list
# can never route the probe around the dead address.
_DEAD_PROXY = dict.fromkeys(
    ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"),
    "http://127.0.0.1:9",
)
_DEAD_PROXY.update(NO_PROXY="", no_proxy="")


def _tmpdir(prefix):
    return Path(tempfile.mkdtemp(prefix=prefix, dir=str(TMPROOT)))


import contextlib as _ctxlib


@_ctxlib.contextmanager
def _fresh_env_pair(prefix):
    """Yield (ws, home): fresh isolated workspace + clean HOME subset.

    Both are removed on exit. The caller must not keep paths afterwards.
    """
    td = _tmpdir(prefix)
    ws = td / "ws"
    home = td / "home"
    ws.mkdir(parents=True)
    home.mkdir(parents=True)
    try:
        yield ws, home
    finally:
        shutil.rmtree(td, ignore_errors=True)


def _env(home, ws, lang="zh_CN.UTF-8", extra=None):
    """Child env: inherit os.environ (keeps egress proxy for pip),
    override HOME / LANG / workspace, never write bytecode."""
    env = dict(os.environ)
    env["HOME"] = str(home)
    env["LANG"] = lang
    env["LC_ALL"] = lang
    env["TERM"] = "dumb"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["AUTOLEARN_BASE"] = str(ws)
    env.pop("AUTOLEARN_WORKSPACE", None)
    if extra:
        env.update(extra)
    return env


def _run(argv, ws, home, input_text=None, lang="zh_CN.UTF-8",
         extra_env=None, timeout=CALL_TIMEOUT):
    """Run the executor CLI: python3 bin/autolearn.py --workspace WS argv."""
    return subprocess.run(
        [sys.executable, str(EXEC), "--workspace", str(ws)] + argv,
        input=input_text, capture_output=True, text=True, timeout=timeout,
        env=_env(home, ws, lang, extra_env))


def _run_plain(cmd, ws, home, input_text=None, lang="zh_CN.UTF-8",
               extra_env=None, timeout=CALL_TIMEOUT):
    """Run an arbitrary command list (intent.py / bootstrap.py) with the
    isolated env. No --workspace flag is added; callers pass it if the
    tool supports it."""
    return subprocess.run(
        cmd, input=input_text, capture_output=True, text=True,
        timeout=timeout, env=_env(home, ws, lang, extra_env))


def _run_tty(argv, ws, home, lines, lang="zh_CN.UTF-8", extra_env=None,
             timeout=180):
    """Run the executor CLI with stdin/stdout on a real pty (interactive).

    `lines` are fed one at a time, 0.8 s apart. Returns (rc, output).
    """
    master, slave = pty.openpty()
    p = subprocess.Popen(
        [sys.executable, str(EXEC), "--workspace", str(ws)] + argv,
        stdin=slave, stdout=slave, stderr=slave,
        env=_env(home, ws, lang, extra_env), close_fds=True)
    os.close(slave)
    os.set_blocking(master, False)
    out = bytearray()
    pending = [(0.8 + 0.8 * i, (ln + "\n").encode("utf-8"))
               for i, ln in enumerate(lines)]
    start = time.time()
    last_activity = start
    rc = None
    try:
        while time.time() - start < timeout:
            now = time.time() - start
            while pending and pending[0][0] <= now:
                try:
                    os.write(master, pending.pop(0)[1])
                except OSError:
                    pending.pop(0)
                last_activity = time.time()
            r, _, _ = select.select([master], [], [], 0.2)
            if r:
                try:
                    chunk = os.read(master, 65536)
                except OSError:
                    chunk = b""
                if chunk:
                    out.extend(chunk)
                    last_activity = time.time()
            if p.poll() is not None and not pending \
                    and time.time() - last_activity > 0.5:
                rc = p.returncode
                break
        if rc is None:
            p.kill()
            rc = p.wait()
    finally:
        os.close(master)
    return rc, out.decode("utf-8", errors="replace")


def _state(ws):
    p = Path(ws) / STATE_REL
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def _out(r):
    return (r.stdout or "") + (r.stderr or "")


def _gate_refused(r):
    """Contract shape of a gate refusal: exit 2 + names first-run."""
    return r.returncode == 2 and "first-run" in _out(r).lower()


def _local_seed_file(ws, name="seed.txt"):
    p = Path(ws) / name
    p.write_text("小提琴的音域从 G3 到 A7，泛音列决定了和声色彩。\n",
                 encoding="utf-8")
    return p


def _installable_ids():
    """Manifest ids whose install method is a pip install (the only
    auto-installable class in dependencies.json v1). Matches both
    'pip install ...' (requests / PyYAML / numpy) and 'pip-installs ...'
    (yt-dlp, pip-installed into its venv)."""
    data = json.loads(MANIFEST.read_text(encoding="utf-8"))
    return {d["id"] for d in data["dependencies"]
            if "pip install" in d.get("install", "")
            or "pip-install" in d.get("install", "")}


# ------------------------------------------------------------------ baseline
# Captured at import (before any scenario test runs): audit counts + hash
# snapshot of the real tree's DATA dirs + release/ hash verdict + the
# real-HOME yt-dlp binary state. test_z_regression_no_leak compares
# against these. Read-only operations only.
def _audit_report_files():
    out = set()
    for d in ("jrpg-orchestration", "velmora"):
        base = ROOT / "domains" / d
        if base.exists():
            out |= {str(p) for p in base.glob("audit-*.json")}
    return out


def _audit_counts():
    """Run both domain audits and return (total, validated, revoked,
    with_problems) per domain. NOTE: `audit` persists one timestamped
    audit-*.json report per invocation (pre-existing product behaviour —
    dozens accumulate in domains/ on any audit-heavy day). This helper
    deletes ONLY the report files its own two invocations just created,
    so the counts check leaves the tree exactly as found."""
    before = _audit_report_files()
    counts = {}
    for domain in ("jrpg-orchestration", "velmora"):
        r = subprocess.run(
            [sys.executable, str(EXEC), "audit", "--domain", domain],
            capture_output=True, text=True, timeout=300,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        assert r.returncode == 0, f"baseline audit {domain} failed: {r.stderr[:300]}"
        d = json.loads(r.stdout)
        s = d["summary"]
        counts[domain] = (s["total"], s["validated"], s["revoked"],
                          s["with_problems"])
    for p in _audit_report_files() - before:
        try:
            Path(p).unlink()
        except OSError:
            pass
    return counts


def _is_test_fixture(relpath):
    """True for scratch fixtures owned by OTHER test suites in the real
    tree (they create and clean up their own fixtures concurrently):
    contracts/TEST-*, domains/test-*, runs/TEST-*. These suites run
    against the real workspace by design (e.g. tests/test_r7a.py builds
    TEST-R7A-* contracts/runs/domains and rmtree's them in its cleanup
    section). A C-suite leak can never be one of these paths: C writes
    only inside its isolated tmp workspaces (plus its own audit-report
    files, handled in _audit_counts)."""
    parts = Path(relpath).parts
    if len(parts) < 2:
        return False
    return ((parts[0] == "contracts" and parts[1].startswith("TEST-"))
            or (parts[0] == "domains" and parts[1].startswith("test-"))
            or (parts[0] == "runs" and parts[1].startswith("TEST-")))


def _snapshot_data_dirs():
    snap = {}
    for sub in ("domains", "contracts", "seeds", "holdout", "runs", "logs"):
        base = ROOT / sub
        if not base.exists():
            continue
        for p in sorted(base.rglob("*")):
            if p.is_file() and "__pycache__" not in p.parts \
                    and not (p.name.startswith("audit-")
                             and p.suffix == ".json"):
                # audit-*.json excluded: `audit` persists one timestamped
                # report per invocation (see _audit_counts); concurrent
                # audit runs by other groups must not false-fail the leak
                # check. Knowledge content is covered by the hash snapshot
                # of every other file.
                snap[str(p.relative_to(ROOT))] = (
                    p.stat().st_size,
                    hashlib.sha256(p.read_bytes()).hexdigest())
    return snap


def _release_hash_ok():
    r = subprocess.run(["sha256sum", "-c", "HASHES.sha256"],
                       capture_output=True, text=True, timeout=120,
                       cwd=str(ROOT / "release"))
    return r.returncode == 0, r.stdout + r.stderr


def _real_home_ytdlp():
    p = Path.home() / "workspace" / "tools" / "yt-venv" / "bin" / "yt-dlp"
    if not p.exists():
        return None
    return hashlib.sha256(p.read_bytes()).hexdigest()


_BASELINE_AUDIT = _audit_counts()
_BASELINE_SNAP = _snapshot_data_dirs()
_BASELINE_RELEASE_OK, _BASELINE_RELEASE_OUT = _release_hash_ok()
_BASELINE_YTDLP = _real_home_ytdlp()


# ---------------------------------------------------------------- scenario 1
def test_s01_first_run_gate_and_entry():
    """S1 首次启动：全新工作区首次学习命令被拒 (exit 2 + first-run 指引)；
    first-run-status 只读不改状态；随后 first-run 流程可进入（回答 是
    后完成初始化）；bootstrap --first-run 同样进入同一流程。"""
    with _fresh_env_pair("s01-") as (ws, home):
        seed = _local_seed_file(ws)
        r = _run(["ingest", "--seed-id", "s01-seed", "--kind", "local",
                  "--source", str(seed)], ws, home)
        assert _gate_refused(r), (
            f"fresh-ws ingest must be gate-refused (rc 2 + first-run), got "
            f"rc={r.returncode} out={_out(r)[:600]!r}")
        assert _state(ws) is None, "gate refusal must not create state"

        st = _run(["first-run-status"], ws, home)
        assert st.returncode == 0, (
            f"first-run-status is a read-only query, expected rc 0, got "
            f"{st.returncode}: {_out(st)[:400]!r}")
        assert ("false" in _out(st).lower() or "未初始化" in _out(st)
                or "not initialized" in _out(st).lower()), (
            f"first-run-status on a fresh ws must report not-initialized: "
            f"{_out(st)[:400]!r}")
        assert _state(ws) is None, "first-run-status must not write state"

        # Runtime entry: answer 是 on a pipe (non-interactive).
        fr = _run(["first-run"], ws, home, input_text="是\n")
        assert fr.returncode == 0, (
            f"first-run with valid answer 是 must complete, got rc="
            f"{fr.returncode}: {_out(fr)[:800]!r}")
        s = _state(ws)
        assert s is not None and s.get("initialized") is True \
            and s.get("decision") == "yes", f"bad state after 是: {s!r}"
        assert s.get("workspace") == str(ws), (
            f"state workspace must be this ws: {s!r}")

        # Learning command now passes the gate.
        r2 = _run(["ingest", "--seed-id", "s01-seed", "--kind", "local",
                   "--source", str(seed)], ws, home)
        assert r2.returncode == 0, (
            f"ingest after init must succeed, got rc={r2.returncode}: "
            f"{_out(r2)[:400]!r}")

        # Bootstrap entry shares the same core flow (fresh ws).
        with _fresh_env_pair("s01b-") as (ws2, home2):
            b = _run_plain([sys.executable, str(BOOTSTRAP), "--first-run",
                            "--workspace", str(ws2)], ws2, home2,
                           input_text="是\n")
            assert b.returncode == 0, (
                f"bootstrap --first-run with 是 must complete, got rc="
                f"{b.returncode}: {_out(b)[:800]!r}")
            s2 = _state(ws2)
            assert s2 is not None and s2.get("initialized") is True \
                and s2.get("decision") == "yes", f"bad state: {s2!r}"


# ---------------------------------------------------------------- scenario 2
def test_s02_invalid_answers():
    """S2 无效回答：模糊回答 / maybe / 空输入在非交互式下直接 exit 2
    且状态不变；中文环境下 Yes 同样无效；交互式重问后接受有效回答；
    交互式连续 3 次无效后 exit 2 且状态不变。"""
    bad_inputs = ["可能吧\n", "maybe\n", "", "Yes\n"]
    for i, bad in enumerate(bad_inputs):
        with _fresh_env_pair(f"s02-{i}-") as (ws, home):
            r = _run(["first-run"], ws, home, input_text=bad)
            assert r.returncode == 2, (
                f"invalid answer {bad!r} (non-interactive) must exit 2, "
                f"got rc={r.returncode}: {_out(r)[:400]!r}")
            # Guard against a vacuous pass: the command must exist and have
            # judged the ANSWER (argparse "invalid choice" means the gate
            # itself is absent, not that the answer was invalid).
            assert "invalid choice" not in _out(r), (
                f"first-run command itself is missing (gate not implemented); "
                f"answer {bad!r} was never judged: {_out(r)[:300]!r}")
            assert _state(ws) is None or _state(ws).get("initialized") is False, (
                f"invalid answer must leave state unchanged: {_state(ws)!r}")

    # Interactive: invalid first, then valid -> re-asked and accepted.
    with _fresh_env_pair("s02-tty-") as (ws, home):
        rc, out = _run_tty(["first-run"], ws, home, ["可能吧", "是"])
        s = _state(ws)
        assert rc == 0, (
            f"interactive re-ask then 是 must complete, got rc={rc}: "
            f"{out[-800:]!r}")
        assert s is not None and s.get("initialized") is True \
            and s.get("decision") == "yes", f"bad state after re-ask: {s!r}"

    # Interactive: 3 invalid answers -> exit 2, state unchanged.
    with _fresh_env_pair("s02-tty3-") as (ws, home):
        rc, out = _run_tty(["first-run"], ws, home,
                           ["可能吧", "maybe", "嗯"])
        assert rc == 2, (
            f"3 invalid answers (interactive) must exit 2, got rc={rc}: "
            f"{out[-800:]!r}")
        assert _state(ws) is None or _state(ws).get("initialized") is False, (
            f"3 invalid answers must leave state unchanged: {_state(ws)!r}")


# ---------------------------------------------------------------- scenario 3
def test_s03_agree_install():
    """S3 同意安装：回答 是 后，仅展示并授权范围内的缺失依赖被安装，
    逐项真实功能探针验证通过后状态写 initialized=true, decision=yes，
    随后学习命令放行。安装范围以 dependencies.json 的 pip-installable
    项为准（数据驱动，不硬编码）；付费/系统级组件不在清单中。"""
    with _fresh_env_pair("s03-") as (ws, home):
        r = _run(["first-run"], ws, home, input_text="是\n")
        assert r.returncode == 0, (
            f"first-run with 是 must complete, got rc={r.returncode}: "
            f"{_out(r)[:800]!r}")
        s = _state(ws)
        assert s is not None and s.get("initialized") is True \
            and s.get("decision") == "yes", f"bad state: {s!r}"
        installed = s.get("installed") or []
        allowed = _installable_ids()
        assert set(installed) <= allowed, (
            f"installed {installed!r} outside authorised pip-installable "
            f"set {sorted(allowed)!r}; state={s!r}")
        assert s.get("failed_attempts") in (None, []), (
            f"yes-path must record no failures: {s!r}")
        # Installed items must really work (functional probe, not presence):
        # yt-dlp, if installed, must answer --version from the canonical path.
        if "yt-dlp" in installed:
            ytdlp = Path(home) / "workspace" / "tools" / "yt-venv" / "bin" / "yt-dlp"
            pr = subprocess.run([str(ytdlp), "--version"], capture_output=True,
                                text=True, timeout=60)
            assert pr.returncode == 0 and pr.stdout.strip(), (
                f"installed yt-dlp fails its functional probe: {pr.stderr[:300]!r}")
        # Learning command passes the gate now.
        seed = _local_seed_file(ws)
        r2 = _run(["ingest", "--seed-id", "s03-seed", "--kind", "local",
                   "--source", str(seed)], ws, home)
        assert r2.returncode == 0, (
            f"ingest after yes-init must succeed, got rc={r2.returncode}: "
            f"{_out(r2)[:400]!r}")
        st = _run(["first-run-status"], ws, home)
        assert st.returncode == 0 and "true" in _out(st).lower(), (
            f"first-run-status after init must report initialized true: "
            f"{_out(st)[:300]!r}")


# ---------------------------------------------------------------- scenario 4
def test_s04_refuse_install():
    """S4 拒绝安装（裁决 G3）：回答 否 后不安装任何组件，状态
    initialized=true, decision=no；已有环境满足的功能（local ingest）
    可用；yt-dlp 属 optional，视频摄入沿用 r9 的 UNREAD 降级行为
    （rc 0、coverage UNREAD、点名 yt-dlp），不 exit 2；仅 required
    依赖（requests）缺失才硬拒相应运行模式——用死代理模拟 requests
    live 探针全失败时，run-loop / step / video ingest 均 exit 2 并
    点名 requests，而 local ingest 仍可用。"""
    with _fresh_env_pair("s04-") as (ws, home):
        r = _run(["first-run"], ws, home, input_text="否\n")
        assert r.returncode == 0, (
            f"first-run with 否 must complete, got rc={r.returncode}: "
            f"{_out(r)[:800]!r}")
        s = _state(ws)
        assert s is not None and s.get("initialized") is True \
            and s.get("decision") == "no", f"bad state: {s!r}"
        assert (s.get("installed") or []) == [], (
            f"decision=no must install nothing: {s!r}")
        ytdlp = Path(home) / "workspace" / "tools" / "yt-venv" / "bin" / "yt-dlp"
        assert not ytdlp.exists(), "decision=no must not install yt-dlp"

        # Satisfied function works.
        seed = _local_seed_file(ws)
        ok = _run(["ingest", "--seed-id", "s04-seed", "--kind", "local",
                   "--source", str(seed)], ws, home)
        assert ok.returncode == 0, (
            f"local ingest (deps satisfied) must work after no, got rc="
            f"{ok.returncode}: {_out(ok)[:400]!r}")

        # G3: yt-dlp is optional — video ingest keeps the r9 UNREAD
        # degradation (rc 0, coverage UNREAD, names yt-dlp), no refusal.
        bad = _run(["ingest", "--seed-id", "s04-vid", "--kind", "video",
                    "--source", "https://www.youtube.com/watch?v=dQw4w9WgXcQ"],
                   ws, home)
        assert bad.returncode == 0, (
            f"video ingest after no must degrade (rc 0), not refuse, got "
            f"rc={bad.returncode}: {_out(bad)[:400]!r}")
        rec = json.loads((Path(ws) / "seeds" / "s04-vid" / "seed.json")
                         .read_text(encoding="utf-8"))
        assert rec.get("coverage") == "UNREAD" and any(
            "yt-dlp" in m for m in rec.get("missing_modalities", [])), (
            f"video ingest must record UNREAD naming yt-dlp: {rec!r}")

        # G3 core: a MISSING REQUIRED dependency hard-refuses its mode.
        # `requests` is required for the network loop; simulate its
        # absence by pointing the egress proxy at a dead address (a real
        # functional condition — the live GET then fails on every target).
        for cmd in (["run-loop", "--run", "GATE-PROBE-RUN"],
                    ["step", "--run", "GATE-PROBE-RUN"]):
            rr = _run(cmd, ws, home, extra_env=_DEAD_PROXY)
            assert rr.returncode == 2 and "requests" in _out(rr).lower(), (
                f"{cmd[0]} with missing required dep requests must exit 2 "
                f"naming requests, got rc={rr.returncode}: "
                f"{_out(rr)[:600]!r}")
        # Video ingest under the same condition IS refused — not for
        # yt-dlp (optional) but for requests (required).
        rv = _run(["ingest", "--seed-id", "s04-vid-dead", "--kind", "video",
                   "--source", "https://www.youtube.com/watch?v=dQw4w9WgXcQ"],
                  ws, home, extra_env=_DEAD_PROXY)
        assert rv.returncode == 2 and "requests" in _out(rv).lower(), (
            f"video ingest with missing required dep requests must exit 2 "
            f"naming requests, got rc={rv.returncode}: {_out(rv)[:600]!r}")
        # Local ingest needs no network dep and still works.
        ok2 = _run(["ingest", "--seed-id", "s04-seed-dead", "--kind",
                    "local", "--source", str(seed)], ws, home,
                   extra_env=_DEAD_PROXY)
        assert ok2.returncode == 0, (
            f"local ingest must work even with a dead proxy, got rc="
            f"{ok2.returncode}: {_out(ok2)[:400]!r}")


# ---------------------------------------------------------------- scenario 5
def test_s05_install_failure():
    """S5 加固后首次启动行为（df4845c 后纯手动策略）：
    AUTOLEARN_DEPENDENCIES_JSON 覆盖口子与全部自动安装已移除，
    find_manifest 只认工作区自带副本或随附 dependencies.json，
    所有依赖一律手动安装（_is_pip_installable 恒为 False）。
    验证：
    1) 传入 AUTOLEARN_DEPENDENCIES_JSON 不会生效，无效回答仍 exit 2 且状态不变；
    2) 回答 是 后什么都不装（installed 空、不生成 yt-dlp）、展示手动指引、
       状态 initialized=true / decision=yes / failed_attempts=[]；
    3) 回答 否 同样什么都不装（installed 空、initialized=true / decision=no）；
    4) 是 路径在必需检查失败时保持 initialized=false、记录 failed_attempts、
       门禁继续锁定，修复后可重试完成；
    5) 缺 REQUIRED 依赖（死代理模拟 requests 失败）仍硬拒绝 run-loop / step
       （exit 2、点名 requests）。"""
    # 1 & 2: AUTOLEARN_DEPENDENCIES_JSON ignored, invalid answer refused,
    # yes-path installs nothing and displays manual-only instructions.
    with _fresh_env_pair("s05-yes-") as (ws, home):
        ignored_manifest = Path(ws) / "ignored-override-dependencies.json"
        ignored_manifest.write_text('{"dependencies": []}', encoding="utf-8")
        override_env = {"AUTOLEARN_DEPENDENCIES_JSON": str(ignored_manifest)}

        bad = _run(["first-run"], ws, home, input_text="maybe\n",
                   extra_env=override_env)
        assert bad.returncode == 2, (
            f"invalid answer must exit 2, got rc={bad.returncode}: "
            f"{_out(bad)[:400]!r}")
        assert "无效回答（非交互式）" in _out(bad), _out(bad)
        assert not (ws / STATE_REL).exists(), "invalid answer created state"

        seed = _local_seed_file(ws)
        g0 = _run(["ingest", "--seed-id", "s05-pre", "--kind", "local",
                   "--source", str(seed)], ws, home)
        assert _gate_refused(g0), (
            f"ingest must stay gate-refused after invalid answer, got "
            f"rc={g0.returncode}: {_out(g0)[:400]!r}")

        r = _run(["first-run"], ws, home, input_text="是\n",
                 extra_env=override_env)
        assert r.returncode == 0, (
            f"hardened manual-only first-run with 是 must exit 0, got rc="
            f"{r.returncode}: {_out(r)[:800]!r}")
        out = _out(r)
        assert str(ignored_manifest) not in out, (
            f"AUTOLEARN_DEPENDENCIES_JSON must be ignored, output named "
            f"{ignored_manifest}: {out[:500]!r}")
        assert "install (manual only, never automatic):" in out, out[:800]
        s = _state(ws)
        assert s is not None and s.get("initialized") is True \
            and s.get("decision") == "yes", f"bad yes state: {s!r}"
        assert s.get("installed") == [], (
            f"hardened yes-path must install nothing: {s!r}")
        assert s.get("failed_attempts") == [], (
            f"clean yes-path must record no failures: {s!r}")
        rec = s.get("receipt") or {}
        assert rec.get("manifest_path") == str(MANIFEST), (
            f"receipt must bind to the real manifest, not the ignored env "
            f"override: {rec!r}")
        assert rec.get("install_plan") == [], (
            f"manual-only install_plan must be empty: {rec!r}")
        ytdlp = Path(home) / "workspace" / "tools" / "yt-venv" / "bin" / "yt-dlp"
        assert not ytdlp.exists(), "hardened yes-path must not install yt-dlp"

        for cmd in (["run-loop", "--run", "GATE-PROBE-RUN"],
                    ["step", "--run", "GATE-PROBE-RUN"]):
            rr = _run(cmd, ws, home, extra_env=_DEAD_PROXY)
            assert rr.returncode == 2 and "requests" in _out(rr).lower(), (
                f"{cmd[0]} with missing required dep requests must exit 2 "
                f"naming requests (yes-init), got rc={rr.returncode}: "
                f"{_out(rr)[:600]!r}")

    # 3: no-path also installs nothing; missing REQUIRED dep still refuses.
    with _fresh_env_pair("s05-no-") as (ws, home):
        rno = _run(["first-run"], ws, home, input_text="否\n")
        assert rno.returncode == 0, (
            f"first-run with 否 must exit 0, got rc={rno.returncode}: "
            f"{_out(rno)[:600]!r}")
        sno = _state(ws)
        assert sno is not None and sno.get("initialized") is True \
            and sno.get("decision") == "no", f"bad no state: {sno!r}"
        assert sno.get("installed") == [], (
            f"decision=no must install nothing: {sno!r}")
        assert sno.get("failed_attempts") == [], (
            f"clean no-path must record no failures: {sno!r}")
        ytdlp = Path(home) / "workspace" / "tools" / "yt-venv" / "bin" / "yt-dlp"
        assert not ytdlp.exists(), "decision=no must not install yt-dlp"

        for cmd in (["run-loop", "--run", "GATE-PROBE-RUN"],
                    ["step", "--run", "GATE-PROBE-RUN"]):
            rr = _run(cmd, ws, home, extra_env=_DEAD_PROXY)
            assert rr.returncode == 2 and "requests" in _out(rr).lower(), (
                f"{cmd[0]} with missing required dep requests must exit 2 "
                f"naming requests (no-init), got rc={rr.returncode}: "
                f"{_out(rr)[:600]!r}")

    # 4: yes-path required-check failure keeps initialized=false, records
    # failed_attempts, keeps gate locked, and allows clean retry after fix.
    with _fresh_env_pair("s05-fail-") as (ws, home):
        bad_runs = Path(ws) / "runs"
        bad_runs.symlink_to(home)
        rf = _run(["first-run"], ws, home, input_text="是\n")
        assert rf.returncode == 2, (
            f"yes-path with failing required check must exit 2, got rc="
            f"{rf.returncode}: {_out(rf)[:600]!r}")
        sf = _state(ws)
        assert sf is not None and sf.get("initialized") is False, (
            f"failed yes-path must keep initialized=false: {sf!r}")
        assert sf.get("decision") is None, (
            f"failed yes-path must not record decision=yes: {sf!r}")
        assert sf.get("installed") == [], (
            f"failed yes-path must record installed=[]: {sf!r}")
        # The runs/ symlink makes doctor's persistence probe fail at
        # detection (before its write), so workspace-writable is a
        # detect-stage failure, not a verify-stage one.
        failures = sf["failed_attempts"]
        assert any(f.get("component") == "workspace-writable"
                   and f.get("stage") == "detect" for f in failures), (
            f"expected a required persistence detection failure: {failures!r}")
        state_before = (ws / STATE_REL).read_bytes()
        bad = _run(["first-run"], ws, home, input_text="maybe\n")
        assert bad.returncode == 2 and "无效回答（非交互式）" in _out(bad), _out(bad)
        assert (ws / STATE_REL).read_bytes() == state_before, (
            "invalid answer changed the failed initialization record")

        seed = _local_seed_file(ws)
        gf = _run(["ingest", "--seed-id", "s05-locked", "--kind", "local",
                   "--source", str(seed)], ws, home)
        assert _gate_refused(gf), (
            f"ingest must stay gate-refused after failed yes-path, got "
            f"rc={gf.returncode}: {_out(gf)[:400]!r}")

        bad_runs.unlink()
        r2 = _run(["first-run"], ws, home, input_text="否\n")
        assert r2.returncode == 0, (
            f"retry with 否 after fixing cause must complete, got rc="
            f"{r2.returncode}: {_out(r2)[:600]!r}")
        s2 = _state(ws)
        assert s2 is not None and s2.get("initialized") is True \
            and s2.get("decision") == "no", f"bad state after retry: {s2!r}"
        assert s2.get("installed") == [], (
            f"retry with 否 must install nothing: {s2!r}")
        assert s2.get("failed_attempts") == failures, (
            f"retry must preserve prior failed_attempts: {s2!r}")


# ---------------------------------------------------------------- scenario 6
def test_s06_repeat_first_run():
    """S6 重复启动：已初始化工作区再次跑 first-run，报告已初始化，
    不重新提问、不重复安装（状态文件字节级不变）。"""
    with _fresh_env_pair("s06-") as (ws, home):
        r = _run(["first-run"], ws, home, input_text="是\n")
        assert r.returncode == 0, f"setup init failed: {_out(r)[:400]!r}"
        before = (Path(ws) / STATE_REL).read_bytes()
        s0 = _state(ws)

        again = _run(["first-run"], ws, home, input_text="否\n")
        assert again.returncode == 0, (
            f"repeat first-run must report already-initialized (rc 0), got "
            f"rc={again.returncode}: {_out(again)[:600]!r}")
        low = _out(again).lower()
        assert ("already" in low or "已初始化" in _out(again)
                or "initialized" in low), (
            f"repeat first-run must say already initialized: "
            f"{_out(again)[:400]!r}")
        after = (Path(ws) / STATE_REL).read_bytes()
        assert before == after, "repeat first-run must not rewrite state"
        assert _state(ws).get("decision") == s0.get("decision") == "yes", (
            "repeat first-run must not flip the recorded decision")


# ---------------------------------------------------------------- scenario 7
def test_s07_direct_cli_bypass():
    """S7 直接 CLI 绕过：未初始化工作区直接调 CLI 学习/研究/实践/写入
    命令（ingest、step、run-loop、promote、export-pack）全部被拒；
    intent.py generate 同样被拒；把一段真实可续跑的 run 复制进来后
    run-loop 续跑同样被拒，且 run 目录文件未被触碰。"""
    locked = []
    with _fresh_env_pair("s07-") as (ws, home):
        seed = _local_seed_file(ws)
        locked.append(("ingest", _run(
            ["ingest", "--seed-id", "s07-seed", "--kind", "local",
             "--source", str(seed)], ws, home)))
        locked.append(("step", _run(
            ["step", "--run", "GATE-PROBE-RUN"], ws, home)))
        locked.append(("run-loop", _run(
            ["run-loop", "--run", "GATE-PROBE-RUN"], ws, home)))
        locked.append(("promote", _run(
            ["promote", "--domain", "jrpg-orchestration",
             "--knowledge-id", "k-gate-probe"], ws, home)))
        locked.append(("export-pack", _run(
            ["export-pack", "--domain", "jrpg-orchestration",
             "--out", str(ws / "pack.zip")], ws, home)))
        for name, r in locked:
            assert _gate_refused(r), (
                f"{name} on a fresh ws must be gate-refused (rc 2 + "
                f"first-run), got rc={r.returncode}: {_out(r)[:400]!r}")
        assert _state(ws) is None, "gate refusals must not create state"

        # intent.py (learning entry) is gated too.
        ig = _run_plain([sys.executable, str(INTENT), "generate",
                         "--intent", "学一段弦乐配器",
                         "--material", "本地文本材料",
                         "--out", "contracts/GATE.json",
                         "--workspace", str(ws)], ws, home)
        assert ig.returncode == 2 and "first-run" in _out(ig).lower(), (
            f"intent generate on a fresh ws must be gate-refused, got rc="
            f"{ig.returncode}: {_out(ig)[:400]!r}")

        # Resume attempt: a genuinely resumable real run dir is copied in.
        donor = ROOT / "runs" / "LEARN-R7A-DEMO-SEG-001-r1"
        assert donor.exists(), f"donor run missing: {donor}"
        run_dir = Path(ws) / "runs" / donor.name
        shutil.copytree(donor, run_dir)
        before = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                  for p in run_dir.iterdir() if p.is_file()}
        rr = _run(["run-loop", "--run", donor.name], ws, home)
        assert _gate_refused(rr), (
            f"run-loop resume on a fresh ws must be gate-refused, got rc="
            f"{rr.returncode}: {_out(rr)[:400]!r}")
        after = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                 for p in run_dir.iterdir() if p.is_file()}
        assert before == after, "gate-refused resume must not touch the run dir"


# ---------------------------------------------------------------- scenario 8
def test_s08_cross_workspace_isolation():
    """S8 跨工作区授权隔离：A 已初始化，B 全新时仍触发门禁；把 A 的
    状态文件复制到 B 不得生效（workspace 绝对路径不匹配即失效）；
    A 本身仍可用。"""
    with _fresh_env_pair("s08-a-") as (ws_a, home_a):
        with _fresh_env_pair("s08-b-") as (ws_b, home_b):
            r = _run(["first-run"], ws_a, home_a, input_text="是\n")
            assert r.returncode == 0, f"init A failed: {_out(r)[:400]!r}"
            assert _state(ws_a).get("initialized") is True

            seed_b = _local_seed_file(ws_b)
            g = _run(["ingest", "--seed-id", "s08-seed", "--kind", "local",
                      "--source", str(seed_b)], ws_b, home_b)
            assert _gate_refused(g), (
                f"fresh ws B must be gate-refused even though A is "
                f"initialised, got rc={g.returncode}: {_out(g)[:400]!r}")

            # Copy A's state file into B verbatim: must NOT take effect.
            copied = Path(ws_b) / STATE_REL
            copied.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(Path(ws_a) / STATE_REL, copied)
            assert json.loads(copied.read_text())["workspace"] == str(ws_a)
            g2 = _run(["ingest", "--seed-id", "s08-seed", "--kind", "local",
                       "--source", str(seed_b)], ws_b, home_b)
            assert _gate_refused(g2), (
                f"copied state (workspace mismatch) must not unlock B, got "
                f"rc={g2.returncode}: {_out(g2)[:400]!r}")
            st = _run(["first-run-status"], ws_b, home_b)
            assert "false" in _out(st).lower() \
                or "未初始化" in _out(st) \
                or "not initialized" in _out(st).lower() \
                or "mismatch" in _out(st).lower() \
                or "不匹配" in _out(st), (
                f"first-run-status on B must report not-initialized/mismatch: "
                f"{_out(st)[:400]!r}")

            # A itself still works.
            seed_a = _local_seed_file(ws_a)
            ok = _run(["ingest", "--seed-id", "s08-seed-a", "--kind",
                       "local", "--source", str(seed_a)], ws_a, home_a)
            assert ok.returncode == 0, (
                f"ingest on initialised A must succeed, got rc="
                f"{ok.returncode}: {_out(ok)[:400]!r}")


# ---------------------------------------------------------------- scenario 9
def test_s09_adapter_switch_bypass():
    """S9 适配器切换绕过：未初始化工作区切换适配器后学习命令仍被拒。
     shipped CLI 没有 --adapter 标志（以 --help 为准；若 A 组新增该标志，
    则同时用该标志复核）；适配器经由 contract 的 domain 选择，未知
    domain 回落到 generic_research 适配器（core/domain.py），因此用
    generic-research contract 的 create-run 与手写 generic-research
    run 的 step 双路验证。"""
    with _fresh_env_pair("s09-") as (ws, home):
        help_r = _run(["--help"], ws, home)
        if "--adapter" in (help_r.stdout or ""):
            seed = _local_seed_file(ws)
            g = _run(["ingest", "--seed-id", "s09-seed", "--kind", "local",
                      "--source", str(seed), "--adapter", "generic_research"],
                     ws, home)
            assert _gate_refused(g), (
                f"ingest --adapter generic_research on a fresh ws must be "
                f"gate-refused, got rc={g.returncode}: {_out(g)[:400]!r}")

        # Route via contract domain: generic-research contract.
        src = ROOT / "contracts" / "LEARN-R7A-DEMO-SEG-001.json"
        contract = json.loads(src.read_text(encoding="utf-8"))
        contract["domain_id"] = "generic-research"
        contract["contract_id"] = "GATE-GENERIC-001"
        cdir = Path(ws) / "contracts"
        cdir.mkdir(parents=True, exist_ok=True)
        (cdir / "GATE-GENERIC-001.json").write_text(
            json.dumps(contract, ensure_ascii=False, indent=2),
            encoding="utf-8")
        cr = _run(["create-run", str(cdir / "GATE-GENERIC-001.json")],
                  ws, home)
        assert _gate_refused(cr), (
            f"create-run with a generic-research contract on a fresh ws "
            f"must be gate-refused, got rc={cr.returncode}: "
            f"{_out(cr)[:400]!r}")

        # Hand-crafted run whose contract names generic-research.
        donor = ROOT / "runs" / "LEARN-R7A-DEMO-SEG-001-r1"
        run_dir = Path(ws) / "runs" / "GATE-GENERIC-r1"
        shutil.copytree(donor, run_dir)
        cpath = run_dir / "contract.json"
        cdoc = json.loads(cpath.read_text(encoding="utf-8"))
        cdoc["domain_id"] = "generic-research"
        cpath.write_text(json.dumps(cdoc, ensure_ascii=False, indent=2),
                         encoding="utf-8")
        st = _run(["step", "--run", "GATE-GENERIC-r1"], ws, home)
        assert _gate_refused(st), (
            f"step on a generic-research run in a fresh ws must be "
            f"gate-refused, got rc={st.returncode}: {_out(st)[:400]!r}")
        assert _state(ws) is None, "gate refusals must not create state"


# --------------------------------------------------------------- scenario 10
def test_s10_english_locale():
    """S10 英文环境：LANG=en_US.UTF-8 下提问与 Yes/No 判定按英文规则
    工作；“是”在英文环境下判无效（契约：英文环境只接受 Yes/No），
    “Yes”与带大小写/空白容忍的 “ YES ” 有效。"""
    with _fresh_env_pair("s10-zh-in-en-") as (ws, home):
        r = _run(["first-run"], ws, home, input_text="是\n",
                 lang="en_US.UTF-8")
        assert r.returncode == 2, (
            f"'是' under LANG=en_US.UTF-8 must be invalid (rc 2), got rc="
            f"{r.returncode}: {_out(r)[:400]!r}")
        # Guard against a vacuous pass (see test_s02): the command must
        # exist and have judged the answer.
        assert "invalid choice" not in _out(r), (
            f"first-run command itself is missing (gate not implemented): "
            f"{_out(r)[:300]!r}")
        assert _state(ws) is None or _state(ws).get("initialized") is False, (
            f"'是' in en env must leave state unchanged: {_state(ws)!r}")

    with _fresh_env_pair("s10-yes-") as (ws, home):
        r = _run(["first-run"], ws, home, input_text="Yes\n",
                 lang="en_US.UTF-8")
        assert r.returncode == 0, (
            f"'Yes' under LANG=en_US.UTF-8 must complete, got rc="
            f"{r.returncode}: {_out(r)[:600]!r}")
        s = _state(ws)
        assert s is not None and s.get("initialized") is True \
            and s.get("decision") == "yes", f"bad state: {s!r}"

    with _fresh_env_pair("s10-case-") as (ws, home):
        r = _run(["first-run"], ws, home, input_text=" YES \n",
                 lang="en_US.UTF-8")
        assert r.returncode == 0, (
            f"' YES ' (case/whitespace tolerant) must complete, got rc="
            f"{r.returncode}: {_out(r)[:600]!r}")
        assert _state(ws).get("decision") == "yes"

    with _fresh_env_pair("s10-no-") as (ws, home):
        r = _run(["first-run"], ws, home, input_text="No\n",
                 lang="en_US.UTF-8")
        assert r.returncode == 0, (
            f"'No' under LANG=en_US.UTF-8 must complete, got rc="
            f"{r.returncode}: {_out(r)[:600]!r}")
        assert _state(ws).get("decision") == "no"


# ----------------------------------------------------------------- regression
def test_z_regression_no_leak():
    """回归：两域 audit 计数与基线一致（jrpg 151/56/6/0 问题，
    velmora 12/0/0 问题）；真实树数据目录零新增零改动；release/ 哈希
    仍全过；真实 HOME 的 yt-dlp 未动；真实工作区根目录未出现
    .autolearn 状态文件。"""
    counts = _audit_counts()
    assert counts == _BASELINE_AUDIT, (
        f"audit counts changed: baseline={_BASELINE_AUDIT} now={counts}")
    assert counts["jrpg-orchestration"] == (151, 56, 6, 0), (
        f"jrpg must stay 151/56/6/0 problems, got {counts['jrpg-orchestration']}")
    assert counts["velmora"] == (12, 0, 0, 0), (
        f"velmora must stay 12/0/0/0, got {counts['velmora']}")

    now_snap = _snapshot_data_dirs()
    added = sorted(set(now_snap) - set(_BASELINE_SNAP))
    removed = sorted(set(_BASELINE_SNAP) - set(now_snap))
    changed = [k for k in now_snap
               if k in _BASELINE_SNAP and now_snap[k] != _BASELINE_SNAP[k]]
    # No in-place changes, ever: that is a leak direction this suite
    # could cause. Additions/removals are allowed ONLY for other suites'
    # own test fixtures (see _is_test_fixture): e.g. tests/test_r7a.py
    # creates TEST-R7A-* fixtures in the real tree and rmtree's them in
    # its cleanup — if it runs concurrently with this suite, its create
    # / cleanup shows up as added / removed here, which is not a C leak
    # (gate-run-2, 2026-12-08: its cleanup removed TEST-R7A-* fixtures
    # mid-run). This suite never writes TEST-* fixtures to the real tree
    # (it writes only inside its isolated tmp workspaces), so the
    # allowance cannot mask a C leak.
    assert not changed, f"real-tree data files changed during the suite: {changed[:10]}"
    non_fixture_added = [k for k in added if not _is_test_fixture(k)]
    assert not non_fixture_added, (
        f"real-tree data dirs gained non-fixture files during the suite: "
        f"{non_fixture_added[:10]}")
    non_fixture_removed = [k for k in removed if not _is_test_fixture(k)]
    assert not non_fixture_removed, (
        f"real-tree data files disappeared during the suite (not other "
        f"suites' fixtures): {non_fixture_removed[:10]}; "
        f"fixture churn (concurrent suites' own create/cleanup): "
        f"added={[k for k in added if _is_test_fixture(k)][:5]} "
        f"removed={[k for k in removed if _is_test_fixture(k)][:5]}")

    ok, out = _release_hash_ok()
    assert _BASELINE_RELEASE_OK and ok, (
        f"release/ hash check must pass before and after; baseline="
        f"{_BASELINE_RELEASE_OK} now={ok}: {out[-500:]!r}")
    assert _real_home_ytdlp() == _BASELINE_YTDLP, (
        "real-HOME yt-dlp binary changed during the suite")
    assert not (ROOT / STATE_REL).exists(), (
        "a .autolearn state file leaked into the real workspace root")


if __name__ == "__main__":
    import traceback
    fns = [(n, f) for n, f in sorted(globals().items())
           if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in fns:
        t0 = time.time()
        try:
            fn()
            print(f"PASS {name} ({time.time() - t0:.1f}s)")
        except Exception:
            failed += 1
            print(f"FAIL {name} ({time.time() - t0:.1f}s)")
            traceback.print_exc()
    print(f"{len(fns) - failed}/{len(fns)} passed")
    raise SystemExit(1 if failed else 0)
