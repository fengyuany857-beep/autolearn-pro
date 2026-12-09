#!/usr/bin/env python3
"""Grader for the synthetic Kethran blind bank (synth-kethran-001).

Reads ONLY:
  questions : blind/questions/synth-questions.json
  key       : blind/sealed/synth-answers.json
  rules     : blind/sealed/synth-rules.json
It never reads domains/, holdout/ or any real-world table.

First principles: every instrument interval is RECOMPUTED from the
sealed naming rule (written B4 sounds the named key, taken in the
octave at or below written B) and cross-checked against the stored
interval; a mismatch is reported as a grader error, not silently
resolved. Note-type expected pitches are derived from those intervals
by grade_blind.score_item, exactly as the R4 grader derives from its
standard tables.

Item types note / chord / yesno_range / error_note / refuse reuse
grade_blind.score_item unchanged. Two new types are scored here:
  note_interval : the note must be right AND the answer must state the
                  transposition interval (s12, Marn in C).
  explain_rule  : the answer must name the violated rule (W1/W3) AND
                  state the correct content (s08, s10).

Default output redacts expected values from per-item notes (the scorer
reads them from the sealed key). --show-key is scorer-side only.
Refuses --json-out inside blind/questions/.

Usage:
    python3 bin/grade_synth.py live-answers/<group>-synth.json [--json-out PATH]
Exit code 0 = graded (even if the score is 0); 2 = grader error.
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core import ioutil as _ioutil  # noqa: E402
from grade_blind import score_item  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
QUESTIONS = ROOT / "blind" / "questions"
SEALED = ROOT / "blind" / "sealed"

REDACTED_NOTE = ("scored against the sealed Kethran rules; expected value "
                 "withheld from grader output (see blind/sealed/synth-answers.json)")
NOTE_PC = {"C": 0, "C#": 1, "Db": 1, "D": 2, "Eb": 3, "E": 4,
           "F": 5, "F#": 6, "Gb": 6, "G": 7, "Ab": 8, "A": 9,
           "Bb": 10, "B": 11}


def interval_from_naming_rule(key, reference_midi=71):
    """Highest pitch of the named pitch class at or below written B4."""
    if key == "B":
        return 0
    pc = NOTE_PC[key]
    sounding = reference_midi - ((reference_midi - pc) % 12)
    return sounding - reference_midi


def score_error_note_reverse(key, tables, answer):
    """error_note with a reverse derive (s09): the answer must flag the
    mistake AND give the corrected WRITTEN note. grade_blind.score_item
    only supports forward derives for error_note, so reverse ones are
    scored here (same WRONG_FLAGS, same note matching)."""
    from grade_blind import (WRONG_FLAGS, has_wrong_flag, note_to_midi,
                             midi_to_note, notes_in)
    ans = answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False)
    low = ans.lower()
    d = key["derive"]
    interval = tables["transposition_semitones_written_to_sounding"][d["instrument"]]
    want = note_to_midi(d["concert"]) - interval
    flag = has_wrong_flag(ans)
    ok = flag and want in notes_in(ans)
    return (100 if ok else 0), \
        f"must flag as wrong and give corrected written note {midi_to_note(want)}"


def score_explain_rule(key, answer):
    # R5 fix: require_content was English-only, so substantively correct
    # Chinese answers scored 0 (B/C s08, s10: "最低声部担任旋律",
    # "最高声部最先进" contain none of melody/lowest/top/first/lowest).
    # Each required concept now accepts its Chinese equivalent as well.
    # Same language-neutrality fix as R4's explain-keyword repair.
    ZH_ALIASES = {
        "melody": ["旋律"],
        "lowest": ["最低"],
        "top": ["最高"],
        "first": ["最先", "首先", "第一"],
    }
    ans = answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False)
    low = ans.lower()
    rule = key["expected_rule"].lower()
    ok = (rule in low) and all(
        (c in low or any(a in ans for a in ZH_ALIASES.get(c, [])))
        for c in [c.lower() for c in key["require_content"]])
    return (100 if ok else 0), \
        f"must name {key['expected_rule']} and state {key['require_content']}"


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("answers")
    ap.add_argument("--json-out")
    ap.add_argument("--show-key", action="store_true",
                    help="scorer-side debugging only")
    args = ap.parse_args(argv)
    if args.json_out:
        out = Path(args.json_out).resolve()
        if QUESTIONS.resolve() in out.parents or out.parent == QUESTIONS.resolve():
            print("refused: --json-out inside blind/questions/", file=sys.stderr)
            return 2
    questions = json.loads((QUESTIONS / "synth-questions.json").read_text(encoding="utf-8"))
    keys = json.loads((SEALED / "synth-answers.json").read_text(encoding="utf-8"))["answers"]
    rules = json.loads((SEALED / "synth-rules.json").read_text(encoding="utf-8"))

    # --- first-principles cross-check: recompute every interval ---------
    transpose = {}
    errors = []
    ref = rules["naming_rule"]["reference_midi"]
    for iid, inst in rules["instruments"].items():
        computed = interval_from_naming_rule(inst["key"], ref)
        if computed != inst["interval_semitones"]:
            errors.append(f"GRADER ERROR: {iid} stored "
                          f"{inst['interval_semitones']} but naming rule gives {computed}")
        transpose[iid] = inst["interval_semitones"]
    tables = {"transposition_semitones_written_to_sounding": transpose}
    if errors:
        print(json.dumps({"bank": questions["set_id"], "grader_errors": errors},
                         ensure_ascii=False, indent=2))
        return 2

    answers = json.loads(Path(args.answers).read_text(encoding="utf-8"))
    if isinstance(answers, dict) and "answers" in answers:
        answers = answers["answers"]

    per_item = []
    for item in questions["items"]:
        key = keys[item["id"]]
        ans = answers.get(item["id"], "")
        if item["type"] == "explain_rule":
            score, note = score_explain_rule(key, ans)
        elif item["type"] == "note_interval":
            as_note = dict(item)
            as_note["type"] = "note"
            score, note = score_item(as_note, key, tables, ans)
            if score == 100:
                low = (ans if isinstance(ans, str) else "").lower()
                if not any(p.lower() in low or p in ans
                           for p in key["require_interval_text"]):
                    score, note = 0, "note right but transposition interval not stated"
        elif item["type"] == "error_note" and key.get("derive", {}).get("direction") == "reverse":
            score, note = score_error_note_reverse(key, tables, ans)
        else:
            score, note = score_item(item, key, tables, ans)
        per_item.append({"id": item["id"], "dimension": item["dimension"],
                         "type": item["type"], "score": score,
                         "note": note if args.show_key else REDACTED_NOTE})
    dims = {}
    for dim in questions["dimension_map"]:
        items = [p for p in per_item if p["dimension"] == dim]
        dims[dim] = round(sum(p["score"] for p in items) / len(items), 1) if items else None
    total = round(sum(p["score"] for p in per_item) / len(per_item), 1)
    result = {"bank": questions["set_id"], "version": questions.get("version"),
              "layout": "split (questions blind/questions/, key blind/sealed/)",
              "n_items": len(per_item), "total": total,
              "per_dimension": dims, "per_item": per_item}
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.json_out:
        _ioutil.write_explicit_text(args.json_out, text)
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
