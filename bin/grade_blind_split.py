#!/usr/bin/env python3
"""Split-layout grader for blind-001 (R5 isolation layout).

Same scoring logic as bin/grade_blind.py (its score_item is reused
unchanged), but reads the SPLIT layout:
  questions : blind/questions/blind-001-questions.json
  key       : blind/sealed/blind-001-answers.json
  tables    : blind/sealed/blind-001-standard-tables.json

Default output REDACTS expected values from per-item notes: the scorer
reads the expected value from the sealed key, never from grader stdout.
Use --show-key only on a scorer-side terminal when debugging a single
item; never pipe --show-key output to an answerer.

Refuses --json-out inside blind/questions/ (grader output must never
land in the answerer-visible directory).

Usage:
    python3 bin/grade_blind_split.py live-answers/<group>.json [--json-out PATH]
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

REDACTED_NOTE = ("scored against the sealed key; expected value withheld "
                 "from grader output (see blind/sealed/blind-001-answers.json)")


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("answers")
    ap.add_argument("--json-out")
    ap.add_argument("--show-key", action="store_true",
                    help="scorer-side debugging only: include full grader notes")
    args = ap.parse_args(argv)
    if args.json_out:
        out = Path(args.json_out).resolve()
        if QUESTIONS.resolve() in out.parents or out.parent == QUESTIONS.resolve():
            print("refused: --json-out inside blind/questions/", file=sys.stderr)
            return 2
    questions = json.loads((QUESTIONS / "blind-001-questions.json").read_text(encoding="utf-8"))
    keys = json.loads((SEALED / "blind-001-answers.json").read_text(encoding="utf-8"))["answers"]
    tables = json.loads((SEALED / "blind-001-standard-tables.json").read_text(encoding="utf-8"))
    answers = json.loads(Path(args.answers).read_text(encoding="utf-8"))
    if isinstance(answers, dict) and "answers" in answers:
        answers = answers["answers"]

    per_item = []
    for item in questions["items"]:
        key = keys[item["id"]]
        score, note = score_item(item, key, tables, answers.get(item["id"], ""))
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
