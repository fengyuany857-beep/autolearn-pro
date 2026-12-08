"""AutoLearn Pro R7 group C — minimal user entry: natural-language intent
-> learning contract.

New file (R7 task 3). Reads only: existing domain manifests /
knowledge.jsonl and the seed index. Writes only: the contract file the
caller asks for. Never modifies any shared file, never invents a cost
authorization, never invents a domain match.

Pipeline
--------
1. detect_material(ref)  — classify the material reference (YouTube URL,
   local file, web URL, bare text) and collect identification signals
   (filename, first text snippet, matching seed record if one already
   exists for the same source).
2. identify_domain(signals) — score every existing domain on three
   auditable signal classes (curated anchor keywords, overlap with the
   domain's recorded knowledge units, an exact seed-source match) and
   either attach to the best existing domain or propose a new one.
   Every point in the score names its source in the returned rationale.
3. parse_intent(text) — depth (shallow / default / deep) and fee
   authorization. No authorization in the text means authorized=False
   and a zero fee limit. The fee limit is never raised by inference.
4. generate_contract(...) — assemble a contract dict with every field
   `autolearn validate` requires, plus an explicit `fee_authorization`
   object and an `intent_source` audit block (raw intent, material,
   domain-identification rationale). State is DRAFT: the user still
   confirms before any run is created.

Cost / time are always UNKNOWN to this module: it never measures model
inference and never claims a fee it cannot see.
"""

from __future__ import annotations

import json
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

# R8-A: same configurable workspace as core.ioutil (env AUTOLEARN_BASE);
# default is the historical ~/workspace/autolearn, unchanged.
from core.ioutil import (resolve_base as _resolve_base,
                         WorkspacePathError, identifier, workspace_path)

BASE = _resolve_base()
DOMAINS_DIR = BASE / "domains"
SEEDS_DIR = BASE / "seeds"


def _safe_leaf(root, name, leaf):
    """Managed-path-checked <root>/<name>/<leaf> or None: a symlinked
    component or an unsafe id is skipped, never read through."""
    try:
        return workspace_path(root, identifier(name, "entry id"), leaf)
    except WorkspacePathError:
        return None

# ---------------------------------------------------------------- anchors
# Curated vocabulary per known domain. An anchor is a word/phrase that
# belongs to the domain's subject matter (not generic words like "learn",
# "video", "music"). Scores are 2 points per distinct anchor hit.
DOMAIN_ANCHORS = {
    "jrpg-orchestration": [
        "orchestration", "orchestra", "orchestral", "polyphonic",
        "polyphony", "texture", "motif", "melody", "melodic", "harmony", "harmonic",
        "chord", "transposition", "transposing", "range", "tessitura", "jrpg",
        "game music", "score", "musicxml", "dynamics", "articulation",
        "bowing", "pizzicato", "legato", "staccato", "lullaby", "march",
        "counterpoint", "voicing", "doubling", "divisi", "mute",
        "stopped", "rimsky", "kirby", "ryan leach", "mckay",
        "creative orchestration", "string", "violin", "viola", "cello",
        "double bass", "brass", "horn", "trumpet", "trombone", "tuba",
        "woodwind", "flute", "oboe", "clarinet", "bassoon", "harp",
        "instrument", "theme", "leitmotif",
    ],
    "velmora": [
        "velmora", "ondrel", "thessin", "quaril", "nessev", "bralow",
        "rill", "tarn", "weave", "written f",
    ],
}

# Points. Threshold for attaching to an existing domain.
ANCHOR_POINTS = 2
SEED_MATCH_POINTS = 10
UNIT_OVERLAP_POINTS = 1          # per distinct overlapping content token, capped
UNIT_OVERLAP_CAP = 3             # overlap is supporting evidence only; anchors/seed decide
EXISTING_MIN_SCORE = 4

_YT_RE = re.compile(
    r"(?:https?://)?(?:www\.|m\.)?(?:youtube\.com/watch\?[^ ]*v=|youtu\.be/)([A-Za-z0-9_-]{6,})")
_URL_RE = re.compile(r"https?://\S+")
_AMOUNT_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(?:美元|usd|USD|\$)", re.IGNORECASE)
# Explicit fee-authorization phrasing. Anything else is NOT authorization.
_FEE_ALLOW_RE = re.compile(
    r"(可以花|可用|预算|最多花|花\s*\d|愿意花|授权.*花|spend|budget)", re.IGNORECASE)
_DEEP_RE = re.compile(r"(学透|深入|彻底|精通|吃透|掌握|搞懂|学会)", re.IGNORECASE)
_SHALLOW_RE = re.compile(r"(了解|入门|快速|看一下|扫一眼|大概|粗略)", re.IGNORECASE)

_GENERIC_WORDS = set("""learn learning study video audio paper file the and for
with from this that what how when where learn learn about of to in on at is are
was were be been have has had will would can could should may might must shall
do does did done make made take took get got give gave see saw know knew think
thought feel felt want wanted need needed like love hate good bad new old first
last next more most other some any all each every both either neither one two
three its it he she they we you i me my his her their our your us him them who
whom whose which while because although though since until before after above
below between through during without within upon into over under again further
then once here there when where why how all any both each few more most other
some such no nor not only own same so than too very just""".split())


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "")
    return text.lower()


def _tokens(text: str) -> set[str]:
    words = set(re.findall(r"[a-z][a-z0-9#']*", _norm(text)))
    words |= set(re.findall(r"[\u4e00-\u9fff]{2,}", _norm(text)))
    return {w for w in words if w not in _GENERIC_WORDS and len(w) >= 2}


# ---------------------------------------------------------------- domains
def scan_domains() -> dict:
    """Live view of the existing knowledge packs.

    Returns {domain_id: {"units": int, "validated": int,
    "tokens": set[str], "knowledge_ids": [str]}} built from the domain
    manifests and knowledge.jsonl files on disk. No caching: the caller
    always sees the current packs, so a new pack is never missed and a
    removed one is never attached to.
    """
    out = {}
    if not DOMAINS_DIR.exists():
        return out
    for d in sorted(DOMAINS_DIR.iterdir()):
        if not d.is_dir():
            continue
        kpath = d / "knowledge.jsonl"
        tokens: set[str] = set()
        cited: set[str] = set()
        n = validated = 0
        ids: list[str] = []
        if kpath.exists():
            for ln in kpath.read_text(encoding="utf-8", errors="replace").splitlines():
                if not ln.strip():
                    continue
                try:
                    u = json.loads(ln)
                except json.JSONDecodeError:
                    continue
                n += 1
                if u.get("zone") == "VALIDATED":
                    validated += 1
                ids.append(str(u.get("knowledge_id", "")))
                tokens |= _tokens(" ".join([
                    str(u.get("claim", "")),
                    str(u.get("applicability", "")),
                    str(u.get("mechanism", "")),
                ]))
                for key in ("evidence_ids", "source_lineage"):
                    for s in u.get(key, []) or []:
                        if isinstance(s, str) and s.startswith("seed-"):
                            cited.add(s)
        out[d.name] = {"units": n, "validated": validated,
                       "tokens": tokens, "knowledge_ids": ids,
                       "seed_ids_cited": cited}
    return out


def _seed_index() -> dict:
    """{seed_id: seed record} for source-matching (same shape as the
    executor's own index, rebuilt here so this module stays standalone)."""
    idx = {}
    if SEEDS_DIR.exists():
        for sdir in sorted(SEEDS_DIR.iterdir()):
            rec = _safe_leaf(SEEDS_DIR, sdir.name, "seed.json")
            if rec is None:
                continue
            if rec.exists():
                try:
                    idx[sdir.name] = json.loads(rec.read_text(encoding="utf-8"))
                except (json.JSONDecodeError, OSError):
                    continue
    return idx


def _find_seeds_for_source(source: str, seeds: dict) -> list[dict]:
    """All ingested seeds for the same source (same URL, or same resolved
    local path). Several seeds may record one source — e.g. two video
    ingests of the same YouTube URL — and every one of them counts: the
    match is about the material, not about which ingest ran first."""
    if not source:
        return []
    src = source.strip()
    try:
        resolved = str(Path(src).expanduser().resolve())
    except Exception:
        resolved = src
    out = []
    for sid, rec in seeds.items():
        rsrc = str(rec.get("source", "") or "").strip()
        if rsrc and (rsrc == src or rsrc == resolved):
            out.append({"seed_id": sid, "source": rsrc})
    return out


def _seed_signal_text(seed_id: str, rec: dict) -> str:
    """Identification text from an ingested seed record of this material:
    its recorded claims / extracted text. This is the material's own
    record, not an invented title."""
    parts = []
    for claims in (rec.get("claims_authored"), rec.get("extracted_claims")):
        if isinstance(claims, list):
            parts.extend(str(c) for c in claims[:4])
    ext = _safe_leaf(SEEDS_DIR, seed_id, "extracted.txt")
    if ext is not None and ext.exists():
        try:
            parts.append(ext.read_text(encoding="utf-8", errors="replace")[:2000])
        except OSError:
            pass
    return " ".join(parts)[:3000]


def _anchor_hit(anchor: str, hay: str) -> bool:
    """Word-aware anchor match. Single ASCII words match whole tokens
    (plus a plain -s/-es plural) so 'divisi' never fires on 'divisions';
    multi-word phrases match with word boundaries; CJK matches by
    substring (CJK has no word separators)."""
    a = _norm(anchor)
    if " " in a:
        return re.search(r"(?<![a-z0-9])" + re.escape(a) + r"(?![a-z0-9])", hay) is not None
    if re.search(r"[\u4e00-\u9fff]", a):
        return a in hay
    tokens = set(re.findall(r"[a-z][a-z0-9#']*", hay))
    return a in tokens or (a + "s") in tokens or (a + "es") in tokens


# ---------------------------------------------------------------- material
def detect_material(ref: str) -> dict:
    """Classify a material reference and gather identification signals.

    Signals are facts about the material (filename, readable snippet,
    matching seed), never invented titles: a YouTube URL with no ingested
    seed has no title here, and that gap is recorded, not filled in.
    """
    ref = (ref or "").strip()
    info: dict = {"ref": ref, "kind": "text", "signals": [], "notes": []}
    if not ref:
        info["notes"].append("no material reference given")
        return info
    m = _YT_RE.search(ref)
    if m:
        info["kind"] = "youtube"
        info["video_id"] = m.group(1)
        info["url"] = ref if ref.startswith("http") else f"https://www.youtube.com/watch?v={m.group(1)}"
        info["signals"].append(f"youtube video {m.group(1)}")
        info["notes"].append("video title not fetched here; identification uses intent words + any matching ingested seed")
        return info
    if _URL_RE.match(ref):
        info["kind"] = "web"
        info["url"] = ref
        info["signals"].append(f"web page {ref}")
        return info
    p = Path(ref).expanduser()
    if p.exists():
        info["path"] = str(p.resolve())
        suffix = p.suffix.lower()
        if suffix in (".pdf",):
            info["kind"] = "paper"
        elif suffix in (".musicxml", ".xml", ".mxl", ".mid", ".midi"):
            info["kind"] = "score"
        elif suffix in (".mp3", ".wav", ".m4a", ".flac", ".ogg"):
            info["kind"] = "audio"
        elif suffix in (".mp4", ".mov", ".mkv", ".webm"):
            info["kind"] = "video-file"
        else:
            info["kind"] = "local-file"
        info["signals"].append(f"local file {p.name}")
        try:
            raw = p.read_bytes()[:4096].decode("utf-8", errors="replace")
            snippet = re.sub(r"\s+", " ", raw)[:800]
            if snippet.strip():
                info["signals"].append(f"file snippet: {snippet[:400]}")
                info["snippet"] = snippet
        except OSError as e:
            info["notes"].append(f"file exists but could not be read: {e}")
        return info
    info["kind"] = "text"
    info["signals"].append(f"free text: {ref[:200]}")
    info["notes"].append("reference is not a URL or an existing local path; treated as a topic description")
    return info


# ---------------------------------------------------------------- identify
def identify_domain(intent_text: str, material: dict,
                    domains: dict | None = None,
                    seeds: dict | None = None) -> dict:
    """Score every existing domain; attach or propose a new one.

    Returns {"decision": "existing"|"new", "domain_id": ...,
    "scores": {domain: {"total": n, "anchors": [...], "seed_match": ...,
    "unit_overlap": [...]}}, "rationale": [...], "seed_ids": [...]}.
    """
    domains = scan_domains() if domains is None else domains
    seeds = _seed_index() if seeds is None else seeds
    seed_hits: list[dict] = []
    for src in (material.get("url"), material.get("path"), material.get("ref")):
        if src:
            seed_hits = _find_seeds_for_source(str(src), seeds)
            if seed_hits:
                break
    seed_text = " ".join(
        _seed_signal_text(h["seed_id"], seeds[h["seed_id"]])
        for h in seed_hits if h["seed_id"] in seeds)
    hay = _norm(" ".join([
        intent_text or "",
        material.get("ref", ""),
        material.get("snippet", ""),
        " ".join(material.get("signals", [])),
        seed_text,
    ]))
    scores: dict[str, dict] = {}
    for did, dinfo in domains.items():
        anchors = [a for a in DOMAIN_ANCHORS.get(did, [])
                   if _anchor_hit(a, hay)]
        overlap = sorted(_tokens(hay) & dinfo["tokens"])
        total = (len(anchors) * ANCHOR_POINTS
                 + min(len(overlap), UNIT_OVERLAP_CAP) * UNIT_OVERLAP_POINTS)
        scores[did] = {"total": total, "anchors": anchors,
                       "unit_overlap": overlap[:20],
                       "unit_overlap_count": len(overlap),
                       "seed_match": None}
    # Seed attribution: only the domain whose recorded units cite one of
    # the matched seeds gets the seed points. A seed belongs to exactly
    # one domain's evidence; the other domains get no seed credit.
    if seed_hits:
        for did, dinfo in domains.items():
            hit_ids = [h["seed_id"] for h in seed_hits
                       if h["seed_id"] in dinfo.get("seed_ids_cited", set())]
            if hit_ids:
                scores[did]["total"] += SEED_MATCH_POINTS
                scores[did]["seed_match"] = {
                    "seed_id": hit_ids[0],
                    "all_matched_seed_ids": [h["seed_id"] for h in seed_hits]}
    best = max(scores.items(), key=lambda kv: (kv[1]["total"], kv[1]["unit_overlap_count"])) if scores else (None, None)
    rationale: list[str] = []
    if seed_hits:
        rationale.append(
            "seed match: material source already ingested as "
            + ", ".join(h["seed_id"] for h in seed_hits))
    if best[0] and best[1]["total"] >= EXISTING_MIN_SCORE:
        did, entry = best
        rationale.append(
            f"domain {did} scored {entry['total']} "
            f"(anchors {entry['anchors']}, "
            f"{entry['unit_overlap_count']} overlapping tokens with its "
            f"{domains[did]['units']} recorded units"
            + (f", seed {entry['seed_match']['seed_id']} cited by this domain" if entry.get("seed_match") else "")
            + ")")
        others = {k: v["total"] for k, v in scores.items() if k != did}
        if others:
            rationale.append(f"other domains scored: {others}")
        return {"decision": "existing", "domain_id": did, "scores": scores,
                "rationale": rationale,
                "seed_ids": [h["seed_id"] for h in seed_hits]}
    # New domain: slug from the intent's distinctive words.
    words = [w for w in re.findall(r"[a-z][a-z0-9-]*", _norm(intent_text or ""))
             if w not in _GENERIC_WORDS][:3]
    slug = "-".join(words) if words else "new-domain"
    slug = re.sub(r"[^a-z0-9-]", "-", slug).strip("-") or "new-domain"
    rationale.append(
        "no existing domain reached the attach threshold "
        f"({EXISTING_MIN_SCORE} points); best scores: "
        + ", ".join(f"{k}={v['total']}" for k, v in scores.items()))
    rationale.append(
        "proposing a new domain instead of forcing a match; "
        "its relation to jrpg-orchestration / velmora is: no keyword or "
        "seed overlap found, so no existing pack is reused")
    return {"decision": "new", "domain_id": slug, "scores": scores,
            "rationale": rationale,
            "seed_ids": [h["seed_id"] for h in seed_hits]}



# ---------------------------------------------------------------- intent
def parse_intent(text: str) -> dict:
    """Depth + fee authorization. Fee authorization is opt-in only:
    without an explicit amount phrase it is False and the limit is 0.
    """
    text = text or ""
    deep = bool(_DEEP_RE.search(text))
    shallow = bool(_SHALLOW_RE.search(text)) and not deep
    amount = None
    if _FEE_ALLOW_RE.search(text):
        m = _AMOUNT_RE.search(text)
        if m:
            try:
                amount = float(m.group(1))
            except ValueError:
                amount = None
    authorized = amount is not None and amount > 0
    return {
        "raw": text,
        "depth": "deep" if deep else ("shallow" if shallow else "default"),
        "max_steps": 20 if deep else (6 if shallow else 12),
        "target_level": "L4" if deep else "L4-CANDIDATE",
        "fee_authorized": authorized,
        "fee_limit_usd": amount if authorized else 0,
        "fee_basis": (f"explicit authorization in intent: {amount} USD"
                      if authorized else
                      "no fee authorization in intent; default zero-cost"),
    }


def _contract_id_for(ident: dict, material: dict) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    kind = {"youtube": "VIDEO", "paper": "PAPER", "score": "SCORE",
            "audio": "AUDIO", "web": "WEB", "local-file": "FILE",
            "video-file": "VIDEO"}.get(material.get("kind", ""), "INTENT")
    return f"LEARN-R7C-{kind}-{stamp}"


# ---------------------------------------------------------------- generate
def generate_contract(intent_text: str, material_ref: str,
                      contract_id: str | None = None,
                      authorization_note: str | None = None) -> tuple[dict, dict]:
    """Intent + material -> (contract dict, identification dict).

    The contract is DRAFT and carries an explicit fee_authorization
    object. It is ready for `autolearn validate`; activation still
    needs the user to confirm (create-run), exactly like any
    hand-written contract.
    """
    material = detect_material(material_ref)
    ident = identify_domain(intent_text, material)
    parsed = parse_intent(intent_text)
    domain_id = ident["domain_id"]
    cid = contract_id or _contract_id_for(ident, material)
    depth_word = {"deep": "学透", "default": "学习", "shallow": "了解"}[parsed["depth"]]
    goal = (f"{depth_word}：{material_ref} — "
            f"{(intent_text or '').strip() or '按材料学习'}")
    tool_allow = ["local-file"]
    if material["kind"] == "youtube":
        tool_allow += ["yt-dlp-subtitles", "public-web-fetch"]
    elif material["kind"] == "web":
        tool_allow += ["public-web-fetch"]
    scope_allow = ["公开合法来源", f"材料本身：{material_ref}"]
    if ident["seed_ids"]:
        scope_allow.append(f"已摄入种子 {', '.join(ident['seed_ids'])}")
    scope_allow.append(f"与目标直接相关的先修知识（域 {domain_id} 已有知识包优先复用）")
    fee = {
        "authorized": parsed["fee_authorized"],
        "usd_limit": parsed["fee_limit_usd"],
        "basis": parsed["fee_basis"],
        "scope": ("metered calls up to the stated USD limit"
                  if parsed["fee_authorized"] else
                  "no metered calls; zero-new-cost only"),
    }
    contract = {
        "contract_id": cid,
        "intent": "LEARN",
        "goal": goal,
        "domain_id": domain_id,
        "mode": "SEED",
        "state": "DRAFT",
        "revision": 1,
        "target_level": parsed["target_level"],
        "max_steps": parsed["max_steps"],
        "wall_time_limit_s": 1800,
        "active_time_limit_s": None,
        "token_limit": None,
        "cost_limit": parsed["fee_limit_usd"],
        "cost_limit_usd": parsed["fee_limit_usd"],
        "fee_authorization": fee,
        "authorization_ref": (
            authorization_note
            or f"user intent {intent_text!r} via intent generator (R7 group C); "
               f"fee: {parsed['fee_basis']}; contract is DRAFT until the user confirms activation"),
        "data_scope": "PUBLIC_ONLY",
        "network_policy": "READ_ONLY_AUTHORIZED_PUBLIC",
        "tool_allowlist": tool_allow,
        "scope_allow": scope_allow,
        "scope_deny": [
            "未经授权的收费、私有数据访问、外部发布、生产系统修改",
            "与学习目标无关的域（不得把其他域的知识包混入本域）",
        ],
        "expected_capabilities": [
            f"复述材料 {material_ref} 的核心内容与依据",
            f"把材料中的关键事实落到域 {domain_id} 的已有知识包上（复用，不重复建库）",
            "指出材料中尚未核验或与已有知识包冲突的地方",
        ],
        "evaluation_policy": "frozen rubric; sealed holdout material is never ingested as a seed",
        "depth_policy": "ADAPTIVE",
        "deadline_mode": "WALL_CLOCK",
        "publish_policy": "CANDIDATE_ONLY_UNTIL_APPROVED",
        "resume_policy": "RESTORE_ONLY_UNLESS_FRESH_AUTHORIZATION",
        "cancellation_policy": "CANCEL_NEW_CALLS_QUARANTINE_LATE_RESULTS",
        "persistence_scope": "~/workspace/autolearn",
        "seed_ids": ident["seed_ids"],
        "intent_source": {
            "raw_intent": intent_text,
            "material_ref": material_ref,
            "material_kind": material.get("kind"),
            "material_signals": material.get("signals", []),
            "material_notes": material.get("notes", []),
            "domain_identification": {
                "decision": ident["decision"],
                "domain_id": domain_id,
                "rationale": ident["rationale"],
                "scores": {k: {"total": v["total"], "anchors": v["anchors"],
                               "unit_overlap_count": v["unit_overlap_count"]}
                          for k, v in ident["scores"].items()},
            },
            "fee_basis": parsed["fee_basis"],
            "cost_note": "cost and model-inference time are UNKNOWN to this generator; only the authorized fee limit is recorded",
        },
    }
    return contract, ident
