#!/usr/bin/env python3
"""Objective MusicXML checker for the R4 blind practice tasks.

Stdlib only (xml.etree, struct-free: MusicXML only; no MIDI input).
Reads ONLY blind/standard_tables.json and blind/practice/tasks.json.

Mechanical checks: range (written + sounding, per blind standard tables),
transposition (sounding pitch vs the task's expected concert melody),
voice crossing / overlap, rhythm (beats per bar vs time signature),
task constraints (required / forbidden instruments, tempo range,
staggered entry, dynamics ceiling), and, in --compare mode, the
march-vs-lullaby contrast for task 1.

Aesthetic output is a STRUCTURAL PROXY checklist only (spacing,
doubling, balance). It is explicitly not a listening judgement:
no part of this checker listens to audio, and it never outputs
"listening verified" / "sounds like" conclusions.

Usage:
    python3 check_score.py --score FILE --task task1 --variant march
    python3 check_score.py --score FILE --task task3
    python3 check_score.py --compare MARCH LULLABY --task task1
    python3 check_score.py --score FILE --task task5 --variant dramatic
    python3 check_score.py --compare DRAMATIC TENDER --task task5 \
        --variants dramatic tender
    python3 check_score.py --score FILE --task task5M   # negative control:
        piccolo-melody file, expected to FAIL the range check
Exit code 0 = all hard checks pass, 1 = any hard check fails.
Task 5 variants support min_dynamic (a dynamics floor) in addition to
the R4 max_dynamic ceiling.
"""
import argparse
import json
import sys
from pathlib import Path
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from core import ioutil as _ioutil  # noqa: E402

HERE = Path(__file__).resolve().parent
BLIND = HERE.parent
NOTE_PC = {"C": 0, "C#": 1, "Db": 1, "D": 2, "D#": 3, "Eb": 3, "E": 4,
           "F": 5, "F#": 6, "Gb": 6, "G": 7, "G#": 8, "Ab": 8, "A": 9,
           "A#": 10, "Bb": 10, "B": 11}
_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
DYN_ORDER = ["ppp", "pp", "p", "mp", "mf", "f", "ff", "fff"]


def midi_to_note(m):
    return _NAMES[m % 12] + str(m // 12 - 1)


def part_key(name):
    n = (name or "").strip().lower()
    mapping = {
        "flute": "flute", "oboe": "oboe",
        "clarinet in bb": "clarinet_Bb", "clarinet": "clarinet_Bb",
        "clarinet in a": "clarinet_A",
        "bass clarinet in bb": "bass_clarinet_Bb",
        "bassoon": "bassoon", "contrabassoon": "contrabassoon",
        "horn in f": "horn_F", "horn in eb": "horn_Eb",
        "trumpet in bb": "trumpet_Bb", "trumpet in d": "trumpet_D",
        "trombone": "trombone", "tuba": "tuba",
        "violin 1": "violin_1", "violin 2": "violin_2", "violin": "violin",
        "viola": "viola", "cello": "cello", "violoncello": "cello",
        "double bass": "double_bass",
        "snare drum": "snare", "snare": "snare",
        "harp": "harp", "piccolo": "piccolo",
        "glockenspiel": "glockenspiel", "timpani": "timpani",
        "english horn in f": "english_horn_F",
        "alto sax in eb": "alto_sax_Eb", "tenor sax in bb": "tenor_sax_Bb",
    }
    return mapping.get(n)


def range_key(key):
    return {"violin_1": "violin", "violin_2": "violin"}.get(key, key)


def parse_score(path):
    tree = ET.parse(path)
    root = tree.getroot()
    names = {}
    for sp in root.findall("./part-list/score-part"):
        nm = sp.findtext("part-name")
        names[sp.get("id")] = nm.strip() if nm else sp.get("id")
    parts = []
    tempo = None
    for part in root.findall("./part"):
        pid = part.get("id")
        name = names.get(pid, pid)
        key = part_key(name)
        events = []  # dicts: measure, onset_q, dur_q, midi(written)|None, rest, unpitched
        dynamics = []
        divisions = 4
        beats, beat_type = 4, 4
        for meas in part.findall("./measure"):
            mno = int(meas.get("number", "1"))
            for at in meas.findall("./attributes"):
                d = at.findtext("divisions")
                if d:
                    divisions = int(d)
                t = at.find("./time")
                if t is not None:
                    beats = int(t.findtext("beats"))
                    beat_type = int(t.findtext("beat-type"))
            for direction in meas.findall("./direction"):
                for dyn in direction.findall("./direction-type/dynamics"):
                    for child in dyn:
                        dynamics.append((mno, child.tag))
                snd = direction.find("./sound")
                if snd is not None and snd.get("tempo") and tempo is None:
                    tempo = float(snd.get("tempo"))
                for metro in direction.findall("./direction-type/metronome"):
                    pm = metro.findtext("per-minute")
                    if pm and tempo is None:
                        tempo = float(pm)
            cursor = {}  # voice -> time in quarter units
            for el in meas:
                if el.tag == "note":
                    voice = el.findtext("voice") or "1"
                    dur = el.findtext("duration")
                    dur_q = (int(dur) / divisions) if dur else 0
                    onset = cursor.get(voice, 0.0)
                    pitch = el.find("./pitch")
                    rest = el.find("./rest") is not None
                    unpitched = el.find("./unpitched") is not None
                    midi = None
                    if pitch is not None:
                        step = pitch.findtext("step")
                        alt = pitch.findtext("alter")
                        octv = int(pitch.findtext("octave"))
                        midi = (octv + 1) * 12 + NOTE_PC[step] + (int(alt) if alt else 0)
                    events.append({"measure": mno, "onset_q": onset, "dur_q": dur_q,
                                   "midi": midi, "rest": rest, "unpitched": unpitched,
                                   "voice": voice, "part": name, "key": key})
                    cursor[voice] = onset + dur_q
                elif el.tag == "backup":
                    dur = el.findtext("duration")
                    voice = None
                    # backup applies to the current voice cursor: move the
                    # most recently used voice back. Our files are single
                    # voice; handle generally by moving every cursor back.
                    for v in cursor:
                        cursor[v] -= int(dur) / divisions
                elif el.tag == "forward":
                    dur = el.findtext("duration")
                    for v in cursor:
                        cursor[v] += int(dur) / divisions
            # per-measure rhythm: sum durations per voice
            per_voice = {}
            for e in events:
                if e["measure"] == mno:
                    per_voice[e["voice"]] = per_voice.get(e["voice"], 0.0) + e["dur_q"]
            expected_q = beats * 4.0 / beat_type
            for v, total in per_voice.items():
                if abs(total - expected_q) > 1e-6:
                    parts.append(("rhythm", {"part": name, "measure": mno,
                                             "voice": v, "got_q": total,
                                             "expected_q": expected_q}))
        parts.append(("part", {"id": pid, "name": name, "key": key,
                               "events": events, "dynamics": dynamics,
                               "beats": beats, "beat_type": beat_type}))
        for note in part.findall("./measure/note/sound"):
            if note.get("tempo") and tempo is None:
                tempo = float(note.get("tempo"))
    # tempo may also sit on a note-level <sound>
    if tempo is None:
        for part in root.findall("./part"):
            for snd in part.findall("./measure/note/sound"):
                if snd.get("tempo"):
                    tempo = float(snd.get("tempo"))
                    break
    rhythm_issues = [v for (k, v) in parts if k == "rhythm"]
    part_list = [v for (k, v) in parts if k == "part"]
    return {"parts": part_list, "tempo": tempo, "rhythm_issues": rhythm_issues}


def check_score(path, task, variant=None, tables=None):
    tables = tables or json.loads((BLIND / "standard_tables.json").read_text())
    spec = json.loads((HERE / "tasks.json").read_text())[task]
    ranges = tables["ranges"]
    transpose = tables["transposition_semitones_written_to_sounding"]
    parsed = parse_score(path)
    checks, warnings = [], []

    def add(name, ok, detail):
        checks.append({"check": name, "pass": bool(ok), "detail": detail})

    # --- structure: bars / time signature ----------------------------------
    n_measures = 0
    for p in parsed["parts"]:
        n_measures = max(n_measures, max((e["measure"] for e in p["events"]), default=0))
    add("bar_count", n_measures == spec["bars"],
        f"{n_measures} measures, expected {spec['bars']}")
    ts_ok = all(p["beats"] == spec["time"][0] and p["beat_type"] == spec["time"][1]
                for p in parsed["parts"])
    add("time_signature", ts_ok,
        f"expected {spec['time'][0]}/{spec['time'][1]}")

    # --- instruments ---------------------------------------------------------
    present = {p["key"] for p in parsed["parts"] if p["key"]}
    unknown = [p["name"] for p in parsed["parts"] if not p["key"]]

    def satisfies(required_key):
        if required_key in present:
            return True
        if required_key == "violin":
            return bool(present & {"violin", "violin_1", "violin_2"})
        return False

    if variant and "variants" in spec:
        vspec = spec["variants"][variant]
        req, forb = vspec["required"], vspec["forbidden"]
        exp_concert = vspec.get("expected_concert", {})
        tempo_range = vspec.get("tempo_range")
        max_dyn = vspec.get("max_dynamic")
        min_dyn = vspec.get("min_dynamic")
    else:
        req = spec.get("required", [])
        forb = spec.get("forbidden", [])
        exp_concert = spec.get("expected_concert", {})
        tempo_range = None
        max_dyn = spec.get("max_dynamic")
        min_dyn = spec.get("min_dynamic")
    missing = [r for r in req if not satisfies(r)]
    add("required_instruments", not missing,
        f"missing {missing}" if missing else f"all present: {sorted(req)}")
    bad_forb = [f for f in forb if satisfies(f)]
    add("forbidden_instruments", not bad_forb,
        f"forbidden present: {bad_forb}" if bad_forb else "none present")
    if unknown:
        warnings.append(f"unknown part name(s), range/transposition skipped: {unknown}")

    # --- tempo ----------------------------------------------------------------
    if tempo_range:
        t = parsed["tempo"]
        add("tempo", t is not None and tempo_range[0] <= t <= tempo_range[1],
            f"tempo {t} bpm, expected {tempo_range[0]}-{tempo_range[1]}"
            if t is not None else "no tempo marking found")

    # --- dynamics ceiling ------------------------------------------------------
    if max_dyn:
        over = [(p["name"], m, d) for p in parsed["parts"]
                for (m, d) in p["dynamics"]
                if d in DYN_ORDER and DYN_ORDER.index(d) > DYN_ORDER.index(max_dyn)]
        add("dynamics_ceiling", not over,
            f"dynamics above {max_dyn}: {over}" if over else f"all ≤ {max_dyn}")

    # --- dynamics floor (task 5 dramatic: at least one dynamic >= min) --------
    if min_dyn:
        all_dyn = [d for p in parsed["parts"] for (_m, d) in p["dynamics"]]
        hit = [d for d in all_dyn
               if d in DYN_ORDER and DYN_ORDER.index(d) >= DYN_ORDER.index(min_dyn)]
        add("dynamics_floor", bool(hit),
            f"dynamics >= {min_dyn} present: {hit}" if hit
            else f"no dynamic >= {min_dyn} found (all dynamics: {all_dyn})")

    # --- rhythm ------------------------------------------------------------------
    add("rhythm", not parsed["rhythm_issues"],
        ("; ".join(f"{i['part']} m{i['measure']}: {i['got_q']} beats, expected {i['expected_q']}"
                    for i in parsed["rhythm_issues"]) or "every bar complete"))

    # --- range ---------------------------------------------------------------------
    range_bad = []
    for p in parsed["parts"]:
        rk = range_key(p["key"]) if p["key"] else None
        if rk not in ranges:
            continue
        wlo, whi = ranges[rk]["written"]
        slo, shi = ranges[rk]["sounding"]
        interval = transpose.get(p["key"], transpose.get(rk, 0))
        for e in p["events"]:
            if e["midi"] is None or e["rest"] or e["unpitched"]:
                continue
            if not (wlo <= e["midi"] <= whi):
                range_bad.append(f"{p['name']} m{e['measure']}: written "
                                 f"{midi_to_note(e['midi'])} outside written range "
                                 f"{midi_to_note(wlo)}-{midi_to_note(whi)}")
            snd = e["midi"] + interval
            if not (slo <= snd <= shi):
                range_bad.append(f"{p['name']} m{e['measure']}: sounding "
                                 f"{midi_to_note(snd)} outside sounding range "
                                 f"{midi_to_note(slo)}-{midi_to_note(shi)}")
    add("range", not range_bad, "; ".join(range_bad) or "all notes in range (written + sounding)")

    # --- transposition vs expected concert melody ------------------------------------
    trans_bad = []
    for key, expected in exp_concert.items():
        part = next((p for p in parsed["parts"] if p["key"] == key), None)
        if part is None:
            trans_bad.append(f"{key}: part absent, cannot verify concert pitches")
            continue
        interval = transpose.get(key, 0)
        got = [e["midi"] + interval for e in part["events"]
               if e["midi"] is not None and not e["rest"] and not e["unpitched"]]
        if got != expected:
            mism = [(i, midi_to_note(g), midi_to_note(w))
                    for i, (g, w) in enumerate(zip(got, expected)) if g != w]
            extra = f"; length got {len(got)} vs expected {len(expected)}" \
                if len(got) != len(expected) else ""
            trans_bad.append(f"{key}: {len(mism)} mismatched concert notes "
                             f"(first: {mism[:5]}){extra}")
    add("transposition_concert", not trans_bad,
        "; ".join(trans_bad) or "sounding pitches match the expected concert melody")

    # --- voice crossing / overlap (strings) -------------------------------------------
    order = ["violin_1", "violin_2", "violin", "viola", "cello", "double_bass"]
    by_key = {}
    for p in parsed["parts"]:
        if p["key"] in order:
            by_key.setdefault(p["key"], p)
    cross_bad, overlap_bad = [], []
    seq = [k for k in order if k in by_key]

    def pitched(p):
        return [e for e in p["events"]
                if e["midi"] is not None and not e["rest"] and not e["unpitched"]]

    for a, b in zip(seq, seq[1:]):
        ea, eb = pitched(by_key[a]), pitched(by_key[b])
        starts_a = {(e["measure"], round(e["onset_q"], 3)): e for e in ea}
        for e in eb:
            k = (e["measure"], round(e["onset_q"], 3))
            if k in starts_a and starts_a[k]["midi"] <= e["midi"]:
                cross_bad.append(f"{by_key[a]['name']} m{e['measure']} beat {e['onset_q'] + 1}: "
                                 f"{midi_to_note(starts_a[k]['midi'])} not above "
                                 f"{by_key[b]['name']} {midi_to_note(e['midi'])}")
        for e in ea:
            for o in eb:
                if (o["measure"], o["onset_q"]) < (e["measure"], e["onset_q"]) and \
                        (o["measure"], o["onset_q"] + o["dur_q"]) > (e["measure"], e["onset_q"]) and \
                        o["midi"] > e["midi"]:
                    overlap_bad.append(f"overlap: {by_key[b]['name']} {midi_to_note(o['midi'])} "
                                       f"sounds over {by_key[a]['name']} {midi_to_note(e['midi'])} "
                                       f"at m{e['measure']}")
                    break
    add("voice_crossing", not cross_bad, "; ".join(cross_bad) or "no crossing at shared onsets")
    add("voice_overlap", not overlap_bad, "; ".join(overlap_bad) or "no overlap")

    # --- staggered entry (task 2) ------------------------------------------------------
    if "staggered_entry_order" in spec:
        firsts = []
        for name in spec["staggered_entry_order"]:
            p = next((pp for pp in parsed["parts"] if pp["name"] == name), None)
            if p is None:
                firsts.append(None)
                continue
            pe = pitched(p)
            firsts.append((pe[0]["measure"], pe[0]["onset_q"]) if pe else None)
        ok = (all(f is not None for f in firsts)
              and all(firsts[i] < firsts[i + 1] for i in range(len(firsts) - 1)))
        add("staggered_entry", ok,
            f"first-note onsets (measure, beat): {firsts}")

    # --- aesthetic proxies (warnings only, never pass/fail) ------------------------------
    proxy = []
    counts = {}
    for p in parsed["parts"]:
        counts[p["name"]] = len([e for e in p["events"]
                                 if not e["rest"]])  # pitched + unpitched (e.g. snare)
    proxy.append(f"note counts per part: {counts}")
    if counts:
        lo, hi = min(counts.values()), max(counts.values())
        if hi and lo / hi < 0.3:
            proxy.append(f"balance proxy: sparsest part has {lo} notes vs densest {hi} "
                         f"(ratio {lo / hi:.2f}); check whether the sparse part is intentionally resting")
    # Spacing proxy: only between UPPER string voices. A gap > octave down
    # to the cello / double bass (the bass role) is normal orchestration,
    # not a spacing fault, so pairs with cello/bass as the lower voice
    # are not flagged.
    spacing_pairs = [(a, b) for a, b in zip(seq, seq[1:])
                     if b not in ("cello", "double_bass")]
    for a, b in spacing_pairs:
        if a in by_key and b in by_key:
            seen = set()
            for e in pitched(by_key[a]):
                for o in pitched(by_key[b]):
                    if (e["measure"], e["onset_q"]) == (o["measure"], o["onset_q"]) \
                            and e["midi"] - o["midi"] > 12:
                        k = (a, b, e["measure"])
                        if k not in seen:
                            seen.add(k)
                            proxy.append(f"spacing proxy: {by_key[a]['name']} vs {by_key[b]['name']} "
                                         f"m{e['measure']}: gap {e['midi'] - o['midi']} semitones (> octave)")
                        break
    onsets = {}
    for p in parsed["parts"]:
        interval = transpose.get(p["key"], 0)
        for e in pitched(p):
            onsets.setdefault((e["measure"], round(e["onset_q"], 3)), []).append(e["midi"] + interval)
    doubling_hits = []
    for k, v in onsets.items():
        from collections import Counter
        for pitch, n in Counter(v).items():
            if n >= 3:
                doubling_hits.append(f"{n} parts in unison on "
                                     f"{midi_to_note(pitch)} at m{k[0]} beat {k[1] + 1}")
    if doubling_hits:
        shown = "; ".join(doubling_hits[:3])
        extra = f" (+{len(doubling_hits) - 3} more)" if len(doubling_hits) > 3 else ""
        proxy.append(f"doubling proxy: {shown}{extra}")
    return {"file": str(path), "task": task, "variant": variant,
            "checks": checks, "warnings": warnings,
            "aesthetic_proxies": proxy,
            "all_pass": all(c["pass"] for c in checks),
            "note": "未试听：本检查为结构/记谱检查（音域、移调、节奏、声部、任务约束），不构成听觉验证；"
                    "审美部分仅为结构代理，不是听觉结论。"}


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--score")
    ap.add_argument("--task", required=True)
    ap.add_argument("--variant")
    ap.add_argument("--compare", nargs=2, metavar=("FILE1", "FILE2"))
    ap.add_argument("--variants", nargs=2, metavar=("VAR1", "VAR2"),
                    help="variant names for --compare (default: march lullaby)")
    ap.add_argument("--json-out")
    args = ap.parse_args(argv)
    tables = json.loads((BLIND / "standard_tables.json").read_text())
    results = []
    if args.compare:
        v1, v2 = args.variants or ("march", "lullaby")
        r1 = check_score(args.compare[0], args.task, v1, tables)
        r2 = check_score(args.compare[1], args.task, v2, tables)
        results = [r1, r2]
        inst1 = {p["key"] for p in parse_score(args.compare[0])["parts"] if p["key"]}
        inst2 = {p["key"] for p in parse_score(args.compare[1])["parts"] if p["key"]}
        t1, t2 = parse_score(args.compare[0])["tempo"], parse_score(args.compare[1])["tempo"]
        contrast = (inst1 != inst2) or (t1 is not None and t2 is not None and abs(t1 - t2) >= 20)
        results.append({"file": f"contrast({v1} vs {v2})", "task": args.task,
                        "variant": "contrast",
                        "checks": [{"check": "mood_contrast", "pass": contrast,
                                    "detail": f"{v1} instruments {sorted(inst1)} tempo {t1}; "
                                              f"{v2} instruments {sorted(inst2)} tempo {t2}"}],
                        "warnings": [], "aesthetic_proxies": [],
                        "all_pass": contrast,
                        "note": "未试听：对比只检查编制/速度是否不同，不判断听感。"})
    else:
        results = [check_score(args.score, args.task, args.variant, tables)]
    out = {"results": results,
           "overall_pass": all(r["all_pass"] for r in results)}
    text = json.dumps(out, ensure_ascii=False, indent=2)
    if args.json_out:
        _ioutil.write_explicit_text(args.json_out, text)
    print(text)
    return 0 if out["overall_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
