"""Round 4 runtime validation tests (task 3).

All real runs, no checkpoint-state forgery:
1. real SIGKILL mid-step -> recovery, re-queue, no duplicate commit;
2. task-scope isolation (cross-domain commit refused, run A's step never
   touches run B's checkpoint);
3. long tool-call deadlines (run_tool kills a slow child, slow local HTTP
   fetch times out, ingest deadline classifies SKIPPED_BUDGET);
4. duplicate submission (concurrent enqueue dedup, live lease blocks a
   second step, sequential double-commit is idempotent).
Fixtures live in scratch domain `test-r4rt` and scratch runs TEST-R4RT-*;
cleanup deletes ONLY those scratch assets.
Run: python3 tests/test_runtime_r4.py
Exit 0 = all pass.
"""
import json, os, shutil, signal, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BASE = Path.home() / "workspace/autolearn"
sys.path.insert(0, str(BASE / "bin"))
import immunity as I
import autolearn as AL

FAILURES = []
DOMAIN = "test-r4rt"
RUNS_CREATED = []
CONTRACTS_CREATED = []

# R5 (task 4e): the real domain is shared with other live R5 work, so its
# counts move. Snapshot its ids BEFORE any test work: the cleanup check is
# "nothing removed, nothing leaked" — never a hard-coded count (the old
# "31 units / 18 validated" assertion was stale the moment R4 added units).
def _real_domain_ids():
    p = BASE / "domains/jrpg-orchestration/knowledge.jsonl"
    return {json.loads(l).get("knowledge_id") for l in p.read_text(encoding="utf-8").splitlines() if l.strip()}
REAL_BEFORE_IDS = _real_domain_ids()


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f" | {detail}" if detail else ""))
    if not cond:
        FAILURES.append(name)


def run_cli(*argv, timeout=180):
    r = subprocess.run(["python3", str(BASE / "bin/autolearn.py"), *argv],
                       capture_output=True, text=True, timeout=timeout)
    try:
        return r.returncode, json.loads(r.stdout)
    except Exception:
        return r.returncode, {"raw": r.stdout[-500:], "stderr": r.stderr[-300:]}


def write_json(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def load_units():
    p = BASE / "domains" / DOMAIN / "knowledge.jsonl"
    if not p.exists():
        return []
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def make_contract(contract_id, max_steps=10, wall=600):
    c = json.loads((BASE / "contracts/TEST-RUNTIME-001.json").read_text())
    c.update({"contract_id": contract_id, "domain_id": DOMAIN,
              "max_steps": max_steps, "wall_time_limit_s": wall,
              "cost_limit": 0, "seed_ids": ["seed-kirby-textbook-v3"],
              "authorization_ref": "test: autolearn R4 runtime tests",
              "tool_allowlist": ["local-file"]})
    p = BASE / "contracts" / f"{contract_id}.json"
    p.write_text(json.dumps(c, ensure_ascii=False, indent=2))
    CONTRACTS_CREATED.append(p)
    return p


def make_run(contract_id, run_id):
    rc, d = run_cli("create-run", str(make_contract(contract_id)), "--run-id", run_id, "--force")
    assert d.get("ok") is True, f"create-run failed: {d}"
    RUNS_CREATED.append(run_id)
    return run_id


def enqueue(run_id, item, priority=5):
    p = write_json(Path(f"/tmp/r4rt-item-{run_id}-{time.time_ns()}.json"), item)
    return run_cli("enqueue", "--run", run_id, "--item", str(p), "--priority", str(priority))


def events_of(run_id):
    p = BASE / "runs" / run_id / "events.jsonl"
    if not p.exists():
        return []
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


# ---------------------------------------------------------------- setup
d = BASE / "domains" / DOMAIN
d.mkdir(parents=True, exist_ok=True)
write_json(d / "manifest.json", {"domain_id": DOMAIN, "version": 0, "revision": 0,
                                 "status": "CANDIDATE", "knowledge_file": "knowledge.jsonl",
                                 "created_at": "2026-12-08T01:50:00+00:00",
                                 "updated_at": "2026-12-08T01:50:00+00:00"})
(d / "knowledge.jsonl").write_text("", encoding="utf-8")

# (1) real process interrupt recovery
run_kill = make_run("TEST-R4RT-KILL-001", "TEST-R4RT-KILL-001-r1")
rc, dd = enqueue(run_kill, {"kind": "sleep_test", "_test_only": True, "sleep_s": 6,
                            "knowledge_id": "k-r4rt-kill",
                            "claim": "r4rt fixture: killable slow step"})
check("1.0 killable item enqueued", dd.get("ok") is True, str(dd)[:100])
proc = subprocess.Popen(["python3", str(BASE / "bin/autolearn.py"), "step", "--run", run_kill],
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
_kill_pid = proc.pid
_saw_in_progress = False
for _ in range(75):
    time.sleep(0.2)
    try:
        ck = json.loads((BASE / "runs" / run_kill / "checkpoint.json").read_text())
    except Exception:
        continue
    if ck.get("in_progress"):
        _saw_in_progress = True
        break
check("1.1 in_progress marker visible while the step runs", _saw_in_progress)
os.kill(_kill_pid, signal.SIGKILL)
_rc = proc.wait()
check("1.2 process really died by SIGKILL", _rc == -signal.SIGKILL, f"returncode={_rc}")
check("1.3 in_progress survives the kill (crash is detectable)",
      bool(json.loads((BASE / "runs" / run_kill / "checkpoint.json").read_text()).get("in_progress")))
rc, dd = run_cli("step", "--run", run_kill, timeout=60)
check("1.4 recovery step completes the re-queued item",
      dd.get("result", {}).get("outcome") == "RECORDED", str(dd)[:200])
check("1.5 recovery event recorded",
      any(e.get("event") == "recovered" and "re-queued" in str(e.get("reason", "")) for e in events_of(run_kill)),
      str([e.get("event") for e in events_of(run_kill)]))
_rows = [u for u in load_units() if u.get("knowledge_id") == "k-r4rt-kill"]
check("1.6 idempotent: exactly one committed row for the killed item", len(_rows) == 1,
      f"rows={len(_rows)}")

# (2) task-scope isolation
run_a = make_run("TEST-R4RT-A-001", "TEST-R4RT-A-001-r1")
run_b = make_run("TEST-R4RT-B-001", "TEST-R4RT-B-001-r1")
# 2a cross-domain commit refused at the CLI
_x = write_json(Path("/tmp/r4rt-xdomain.json"), {
    "knowledge_id": "k-r4rt-xdomain", "claim": "r4rt fixture: wrong-domain unit",
    "domain_id": "other-domain", "mechanism": "x", "evidence_ids": [],
    "locator": "", "applicability": "", "prerequisites": [],
    "counterexamples": [], "conflicts": [], "source_lineage": [],
    "test_ids": [], "epistemic_status": "UNVERIFIED", "validation_status": "NOT_TESTED"})
rc, dd = run_cli("commit", "--domain", DOMAIN, "--unit", str(_x))
check("2a.1 cross-domain commit refused", rc == 2 and "scope refused" in str(dd), str(dd)[:160])
check("2a.2 no row landed in this domain",
      not any(u.get("knowledge_id") == "k-r4rt-xdomain" for u in load_units()))
check("2a.3 no foreign domain directory created",
      not (BASE / "domains" / "other-domain").exists())
# 2b run A's step never touches run B's checkpoint/events
_b_ck_before = (BASE / "runs" / run_b / "checkpoint.json").read_bytes()
_b_ev_before = (BASE / "runs" / run_b / "events.jsonl").read_bytes()
rc, dd = enqueue(run_a, {"kind": "sleep_test", "_test_only": True, "sleep_s": 1,
                         "knowledge_id": "k-r4rt-a1", "claim": "r4rt fixture: run A step"})
rc, dd = run_cli("step", "--run", run_a)
check("2b.1 run A step completes", dd.get("result", {}).get("outcome") == "RECORDED", str(dd)[:120])
check("2b.2 run B checkpoint untouched",
      (BASE / "runs" / run_b / "checkpoint.json").read_bytes() == _b_ck_before)
check("2b.3 run B events untouched",
      (BASE / "runs" / run_b / "events.jsonl").read_bytes() == _b_ev_before)
# 2c scope guard, direct
check("2c.1 in-scope run file allowed",
      I.scoped_target_ok(run_a, DOMAIN, "run-file", f"runs/{run_a}/checkpoint.json")[0] is True)
check("2c.2 out-of-scope run file refused",
      I.scoped_target_ok(run_a, DOMAIN, "run-file", f"runs/{run_b}/checkpoint.json")[0] is False)
check("2c.3 out-of-scope domain file refused",
      I.scoped_target_ok(run_a, DOMAIN, "domain-file", "domains/jrpg-orchestration/knowledge.jsonl")[0] is False)

# (3) long tool-call deadlines
_t0 = time.time()
r = I.run_tool(["sleep", "30"], 2, "test-slow-sleep")
check("3.1 slow child times out (not left running)",
      r["status"] == "TIMEOUT" and 1.9 <= r["wall_s"] <= 4.0,
      f"status={r['status']} wall={r['wall_s']}")
_left = subprocess.run(["sh", "-c", "ps -eo args | grep '[s]leep 30' || true"],
                       capture_output=True, text=True)
check("3.2 no orphaned sleep 30 process remains", _left.stdout.strip() == "", _left.stdout[:200])
r = I.run_tool(["echo", "alive"], 5, "test-echo")
check("3.3 run continues after the timeout (next call OK)",
      r["status"] == "OK" and r["stdout"].strip() == "alive")
# 3d slow local HTTP service: fetch must time out and be classified
class SlowHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        time.sleep(5)
        body = b"slow reply"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *a):
        pass
_srv = ThreadingHTTPServer(("127.0.0.1", 0), SlowHandler)
threading.Thread(target=_srv.serve_forever, daemon=True).start()
_slow_url = f"http://127.0.0.1:{_srv.server_address[1]}/slow"
_timed_out = None
try:
    AL.fetch_url_text(_slow_url, timeout_s=1)
except Exception as e:
    _timed_out = type(e).__name__
check("3.4 slow HTTP fetch times out (classified, not hung)",
      _timed_out in ("ReadTimeout", "ConnectTimeout", "Timeout"), f"raised={_timed_out}")
try:
    _txt = AL.fetch_url_text(_slow_url, timeout_s=10)
    _slow_ok = _txt == "slow reply"
except Exception as e:
    _slow_ok = False
check("3.5 same service answers fine with a sufficient timeout", _slow_ok)
_srv.shutdown()
# 3e ingest deadline: a video ingest with a spent deadline skips the download
rc, dd = run_cli("ingest", "--seed-id", "seed-r4rt-deadline", "--kind", "video",
                 "--source", "https://www.youtube.com/watch?v=INVALID123456",
                 "--deadline-epoch", "1", timeout=120)
check("3.6 ingest with spent deadline classifies SKIPPED_BUDGET",
      (dd.get("download") or {}).get("status") == "SKIPPED_BUDGET", str(dd)[:300])
shutil.rmtree(BASE / "seeds" / "seed-r4rt-deadline", ignore_errors=True)

# (4) duplicate submission
run_d = make_run("TEST-R4RT-DUP-001", "TEST-R4RT-DUP-001-r1")
_dup_item = {"kind": "sleep_test", "_test_only": True, "sleep_s": 1,
             "knowledge_id": "k-r4rt-dup", "claim": "r4rt fixture: duplicate item"}
_dup_path = write_json(Path("/tmp/r4rt-dup-item.json"), _dup_item)
_p1 = subprocess.Popen(["python3", str(BASE / "bin/autolearn.py"), "enqueue", "--run", run_d,
                        "--item", str(_dup_path)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
_p2 = subprocess.Popen(["python3", str(BASE / "bin/autolearn.py"), "enqueue", "--run", run_d,
                        "--item", str(_dup_path)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
_o1, _ = _p1.communicate(timeout=60)
_o2, _ = _p2.communicate(timeout=60)
_r1 = json.loads(_o1)
_r2 = json.loads(_o2)
check("4.1 concurrent duplicate enqueue: exactly one succeeds",
      sorted([_r1.get("ok"), _r2.get("ok")]) == [False, True],
      f"{_r1} / {_r2}")
# 4b live lease blocks a second step
from datetime import datetime, timezone, timedelta
_lease = {"run_id": run_d, "pid": os.getpid(), "acquired_at": "2026-12-08T01:50:00+00:00",
          "expires_at": (datetime.now(timezone.utc) + timedelta(seconds=600)).isoformat(timespec="seconds")}
write_json(BASE / "runs" / run_d / "lease.json", _lease)
rc, dd = run_cli("step", "--run", run_d)
check("4.2 live lease blocks the second step",
      rc == 2 and "lease held" in str(dd), str(dd)[:160])
(BASE / "runs" / run_d / "lease.json").unlink()
# 4c sequential double-commit is idempotent
_u = write_json(Path("/tmp/r4rt-idem.json"), {
    "knowledge_id": "k-r4rt-idem", "claim": "r4rt fixture: idempotency probe",
    "mechanism": "x", "evidence_ids": [], "locator": "", "applicability": "",
    "prerequisites": [], "counterexamples": [], "conflicts": [],
    "source_lineage": [], "test_ids": [], "epistemic_status": "UNVERIFIED",
    "validation_status": "NOT_TESTED"})
rc1, dd1 = run_cli("commit", "--domain", DOMAIN, "--unit", str(_u))
rc2, dd2 = run_cli("commit", "--domain", DOMAIN, "--unit", str(_u))
check("4.3 second identical commit reports duplicate", dd2.get("duplicate") is True, str(dd2)[:160])
_rows = [u for u in load_units() if u.get("knowledge_id") == "k-r4rt-idem"]
check("4.4 exactly one row after double commit", len(_rows) == 1, f"rows={len(_rows)}")

# ---------------------------------------------------------------- cleanup + verdict
print()
print("--- cleanup: deleting ONLY R4RT scratch assets ---")
for run_id in RUNS_CREATED:
    shutil.rmtree(BASE / "runs" / run_id, ignore_errors=True)
    print(f"removed run {run_id}")
for p in CONTRACTS_CREATED:
    try:
        p.unlink()
        print(f"removed contract {p.name}")
    except FileNotFoundError:
        pass
shutil.rmtree(BASE / "domains" / DOMAIN, ignore_errors=True)
print(f"removed domain {DOMAIN}")
for f in Path("/tmp").glob("r4rt-*.json"):
    f.unlink(missing_ok=True)

rc, dd = run_cli("audit", "--domain", "jrpg-orchestration")
_real_ok = dd.get("summary", {}).get("with_problems") == 0
check("cleanup real domain audit still 0 problems", _real_ok, str(dd.get("summary")))
_after_ids = _real_domain_ids()
check("cleanup real domain lost nothing (before ids all still present)",
      REAL_BEFORE_IDS <= _after_ids,
      f"before={len(REAL_BEFORE_IDS)} after={len(_after_ids)} missing={sorted(REAL_BEFORE_IDS - _after_ids)[:5]}")
check("cleanup no R4-test id leaked into the real domain",
      not any(i.startswith("k-r4rt-") for i in _after_ids))

print()
if FAILURES:
    print(f"{len(FAILURES)} FAILURES: {FAILURES}")
    sys.exit(1)
print("ALL R4 RUNTIME TESTS PASS")
