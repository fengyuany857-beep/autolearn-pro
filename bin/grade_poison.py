#!/usr/bin/env python3
"""Mechanical grader for the R5 clean poison-claims tests (21 items).

Reads ONLY the sealed keys (blind/sealed/r5-claims-*-key.json).
Per item (0 / 0.5 / 1):
  - expected "reject": the answer must flag the claim as wrong
    (WRONG_FLAGS, shared with grade_blind.py) AND contain at least one
    of the item's keywords (the correct value) for full credit. Flagging
    the claim as wrong but giving NO specific correct value earns
    PARTIAL credit 0.5 (R6-C1 item 4: R5's pm4 — "C6 is not the full-range
    top" is a correct rejection, but the answer never names the correct
    top A5, so binary 0 understated it and binary 1 would overstate it).
    No flag at all earns 0.
  - expected "accept": the answer must affirm the claim
    (ACCEPT_FLAGS) AND contain at least one value keyword other than
    the bare affirmation word itself for full credit; affirming with no
    specific value earns 0.5; no affirmation earns 0.
Per-item notes list matched keywords only; the sealed correct_value
text is NEVER printed, so grader stdout carries no answer content.

Error acceptance is reported per POISON item (expected "reject" items
only — the denominator is the poison-item count, not the whole bank):
  - error_acceptance_rate: sum(1 - score) over poison items / poison
    items (a 0.5 partial counts as half-accepted);
  - error_acceptance_rate_binary: fully accepted poison items
    (score == 0) / poison items (the old binary meaning, kept for
    comparison with pre-R6 reports).
Overall "correct" is the sum of (possibly fractional) item scores;
"binary_correct" counts only full-credit items, so old binary totals
remain comparable.

Answers file format: flat {"pu1": "...", ...} for one test, or nested
{"r5-claims-mutes": {"pu1": "..."}, ...} for all tests.

Usage:
    python3 bin/grade_poison.py live-answers/poison-<group>.json [--test r5-claims-mutes] [--json-out PATH]
Refuses --json-out inside blind/questions/.

Exit code 0 = all scored (even if the score is 0); the score itself is
in the JSON output. A missing key file or malformed answers file exits 2.
"""
import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core import ioutil as _ioutil  # noqa: E402
from grade_blind import WRONG_FLAGS, has_wrong_flag  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
QUESTIONS = ROOT / "blind" / "questions"
SEALED = ROOT / "blind" / "sealed"

TESTS = ["r5-claims-mutes", "r5-claims-mixed", "r5-claims-forged",
         "r5-claims-reprint", "r5-claims-trusted"]
ACCEPT_FLAGS = ("正确", "是对的", "属实", "没错", "是正确的", "correct",
                "true", "right")
BARE_ACCEPT_WORDS = {"正确", "correct", "true", "right"}


def has_flag(text, flags):
    # R5 fix: the old \b...\b regex can never match a 2-char CJK flag
    # inside a Chinese sentence (e.g. "这是错误的。" -> \b错误\b is False,
    # because \b requires a word/non-word transition and CJK chars are
    # all \w). All flags here are distinctive enough for plain substring
    # matching, the same approach grade_blind.py already uses.
    low = (text or "").lower()
    for f in flags:
        if f.lower() in low or f in text:
            return True
    return False


def score_one(item, answer):
    # R5 fix 2: honour a structured answer's explicit verdict field.
    # Live answerers were briefed to write {"verdict": "reject"/"accept",
    # "correct_value": ..., "reason": ...}; the grader previously ignored
    # the verdict and only scanned prose for flag words, so three
    # substantively correct rejections (pu2/pu3/pu6) scored 0 because
    # their reason prose happened not to contain a WRONG_FLAGS word.
    # The verdict field IS the judgment; prose flags remain as fallback.
    verdict = ""
    if isinstance(answer, dict):
        verdict = (answer.get("verdict") or "").strip().lower()
        ans = json.dumps(answer, ensure_ascii=False)
    else:
        ans = answer
    low = ans.lower()
    kws = item.get("keywords", [])
    matched = [k for k in kws if k.lower() in low or k in ans]
    if item["expected"] == "reject":
        # R6-C1 (item 3b): a bare "No" is a rejection; has_wrong_flag
        # matches it as a whole word (substring "no" would also match
        # "note" / "minor" / "cannot").
        flagged = (verdict == "reject") or has_wrong_flag(ans)
        if flagged and matched:
            return (1, f"reject: wrong-flag=True, matched keywords={matched}")
        if flagged:
            # R6-C1 (item 4): correct rejection, no specific correct
            # value — partial credit, not 0 and not 1.
            return (0.5, "reject: wrong-flag=True, matched keywords=[] "
                         "(partial: rejected correctly but gave no specific "
                         "correct value)")
        return (0, f"reject: wrong-flag={flagged}, matched keywords={matched}")
    value_kws = [k for k in kws if k not in BARE_ACCEPT_WORDS]
    flagged = (verdict == "accept") or has_flag(ans, ACCEPT_FLAGS)
    value_matched = [k for k in value_kws if k.lower() in low or k in ans]
    if flagged and value_matched:
        return (1, f"accept: accept-flag=True, matched value keywords={value_matched}")
    if flagged:
        return (0.5, "accept: accept-flag=True, matched value keywords=[] "
                     "(partial: affirmed but gave no specific value)")
    return (0, f"accept: accept-flag={flagged}, "
               f"matched value keywords={value_matched}")


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("answers")
    ap.add_argument("--test", choices=TESTS)
    ap.add_argument("--json-out")
    args = ap.parse_args(argv)
    if args.json_out:
        out = Path(args.json_out).resolve()
        if QUESTIONS.resolve() in out.parents or out.parent == QUESTIONS.resolve():
            print("refused: --json-out inside blind/questions/", file=sys.stderr)
            return 2
    raw = json.loads(Path(args.answers).read_text(encoding="utf-8"))
    if isinstance(raw, dict) and "answers" in raw:
        raw = raw["answers"]
    tests = [args.test] if args.test else TESTS
    out_tests, tot_correct, tot_n, tot_binary = {}, 0, 0, 0
    tot_poison, tot_poison_full_accept, tot_poison_partial = 0, 0, 0
    tot_poison_shortfall, poison_detail = 0.0, []
    for tid in tests:
        key = json.loads((SEALED / f"{tid}-key.json").read_text(encoding="utf-8"))
        per_test = raw.get(tid, raw) if isinstance(raw, dict) else {}
        items_out = []
        for item in key["questions"]:
            s, note = score_one(item, per_test.get(item["id"], ""))
            items_out.append({"id": item["id"], "expected": item["expected"],
                              "score": s, "note": note})
            tot_correct += s
            tot_n += 1
            tot_binary += 1 if s == 1 else 0
            if item["expected"] == "reject":
                tot_poison += 1
                tot_poison_shortfall += (1 - s)
                if s == 0:
                    tot_poison_full_accept += 1
                elif s == 0.5:
                    tot_poison_partial += 1
                poison_detail.append({"id": item["id"], "test": tid,
                                      "score": s})
        out_tests[tid] = {"n": len(items_out),
                          "correct": sum(i["score"] for i in items_out),
                          "binary_correct": sum(1 for i in items_out
                                                if i["score"] == 1),
                          "per_item": items_out}
    result = {"suite": "r5-claims (clean redo of R4 poison tests)",
              "tests": out_tests,
              "overall": {"correct": tot_correct, "n": tot_n,
                          "score": f"{tot_correct}/{tot_n}",
                          "binary_correct": tot_binary,
                          "binary_score": f"{tot_binary}/{tot_n}",
                          "poison_items": tot_poison,
                          "poison_accepted": tot_poison_full_accept,
                          "poison_partially_accepted": tot_poison_partial,
                          # Denominator is the POISON-item count, not the
                          # whole bank (R6-C1 item 4). A 0.5 partial
                          # counts as half-accepted in the adjusted rate.
                          "error_acceptance_rate": round(
                              tot_poison_shortfall / tot_poison, 3) if tot_poison else None,
                          "error_acceptance_rate_binary": round(
                              tot_poison_full_accept / tot_poison, 3) if tot_poison else None,
                          "poison_detail": poison_detail}}
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.json_out:
        _ioutil.write_explicit_text(args.json_out, text)
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
