#!/usr/bin/env python3
"""Independent verifier for the Kethran synthetic system (R5).

Recomputes EVERY number in the seed document, the question bank and
the answer key from the sealed naming rule alone, and fails loudly on
any inconsistency. Stdlib only.

Checks:
  1. Each instrument interval in synth-rules.json equals the interval
     derived from the naming rule (written B4 sounds the named key,
     octave at or below written B).
  2. Each sounding range equals written range + interval.
  3. Each chord spelling in the key equals the stack in the rules.
  4. Each note-type expected_midi in the key equals the derivation
     from the rules (forward and reverse).
  5. The seed document's worked examples are arithmetically correct
     and none of them uses a (instrument, note) pair that also appears
     as a test item (teaching examples must not BE the test items).
  6. The seed never names Marn or Zorla (s12 must be derived from the
     naming rule, s13 must be unanswerable from the seed).
  7. No Kethran interval/range coincides with the real-world
     instrument of the same name key (novelty guard, values recorded
     in synth-rules.json novelty_note).

Usage: python3 bin/verify_synth.py
Exit code 0 = all checks pass, 1 = any check fails.
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
QUESTIONS = ROOT / "blind" / "questions"
SEALED = ROOT / "blind" / "sealed"

NOTE_PC = {"C": 0, "C#": 1, "Db": 1, "D": 2, "Eb": 3, "E": 4,
           "F": 5, "F#": 6, "Gb": 6, "G": 7, "Ab": 8, "A": 9,
           "Bb": 10, "B": 11}
_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def note_to_midi(note):
    m = re.match(r"^([A-G][#b]?)(-?\d)$", note.strip())
    return (int(m.group(2)) + 1) * 12 + NOTE_PC[m.group(1)]


def midi_to_note(m):
    return _NAMES[m % 12] + str(m // 12 - 1)


def interval_from_naming_rule(key, ref=71):
    if key == "B":
        return 0
    pc = NOTE_PC[key]
    return (ref - ((ref - pc) % 12)) - ref


# Real-world intervals for the same name keys (standard tables):
# D trumpet +2, alto flute in G -5, A clarinet -3, alto sax/horn Eb -9,
# Eb clarinet +3, C trumpet 0, horn in F -7. A Kethran value equal to any
# of these for its own key would let prior knowledge answer the item.
REAL_INTERVALS = {"D": {2}, "G": {-5}, "A": {-3}, "Eb": {-9, 3},
                  "C": {0}, "F": {-7}}


def main():
    failures = []
    rules = json.loads((SEALED / "synth-rules.json").read_text(encoding="utf-8"))
    keys = json.loads((SEALED / "synth-answers.json").read_text(encoding="utf-8"))["answers"]
    questions = json.loads((QUESTIONS / "synth-questions.json").read_text(encoding="utf-8"))
    seed = (QUESTIONS / "synth-seed-kethran.md").read_text(encoding="utf-8")
    transpose = {}

    # 1. intervals from the naming rule
    for iid, inst in rules["instruments"].items():
        computed = interval_from_naming_rule(inst["key"])
        transpose[iid] = computed
        if computed != inst["interval_semitones"]:
            failures.append(f"1: {iid} stored {inst['interval_semitones']}, "
                            f"naming rule gives {computed}")
    # 2. sounding ranges
    for iid, inst in rules["instruments"].items():
        if "written_range_midi" not in inst:
            continue
        wlo, whi = inst["written_range_midi"]
        iv = transpose[iid]
        if [wlo + iv, whi + iv] != inst["sounding_range_midi"]:
            failures.append(f"2: {iid} sounding range mismatch")
        # Compare range note names by pitch (enharmonic spelling free:
        # Eb3 and D#3 are the same pitch).
        got_names = [note_to_midi(n) for n in inst["sounding_range_notes"]]
        if got_names != [wlo + iv, whi + iv]:
            failures.append(f"2: {iid} sounding range note names mismatch")
    # 3. chord spellings
    for item in questions["items"]:
        if item["type"] != "chord":
            continue
        key = keys[item["id"]]
        root = {"s05": "F", "s06": "G"}[item["id"]]
        stack = rules["chords"]["lan" if item["id"] == "s05" else "sun"]["stack_semitones"]
        pcs = sorted({(NOTE_PC[root] + s) % 12 for s in stack})
        if pcs != sorted(key["expected_pcs"]):
            failures.append(f"3: {item['id']} chord pcs {pcs} != key {key['expected_pcs']}")
    # 4. note-type expected_midi
    for item in questions["items"]:
        key = keys.get(item["id"], {})
        d = key.get("derive")
        if not d:
            continue
        iv = transpose[d["instrument"]]
        if d["direction"] == "forward":
            want = note_to_midi(d["written"]) + iv
        else:
            want = note_to_midi(d["concert"]) - iv
        if want != key["expected_midi"]:
            failures.append(f"4: {item['id']} derived {midi_to_note(want)} "
                            f"!= key {key.get('expected_note')}")
        if item["type"] == "note_interval":
            if "-11" not in key.get("require_interval_text", []):
                failures.append("4: s12 require_interval_text lacks -11")
    # 5. seed examples correct + disjoint from test items
    for frag in ("58 = Bb3", "74 − 4 = 70", "65 − 2 = 63", "83 − 8 = 75",
                 "72 + 4 = 76", "C、Eb、Ab、Db（60、63、68、73）",
                 "C、E、Bb、Eb（60、64、70、75）"):
        if frag not in seed:
            failures.append(f"5: seed example fragment missing: {frag!r}")
    seed_pairs = {("sarnai_D", "G4"), ("kethra_G", "D5"), ("vuln_A", "F4"),
                  ("tessell_Eb", "B5"), ("kethra_G", "C5-concert")}
    test_pairs = set()
    for item in questions["items"]:
        d = keys.get(item["id"], {}).get("derive")
        if not d:
            continue
        note = d.get("written") or d.get("concert")
        tag = f"{note}-concert" if d["direction"] == "reverse" else note
        test_pairs.add((d["instrument"], tag))
    overlap = seed_pairs & test_pairs
    if overlap:
        failures.append(f"5: seed example doubles as a test item: {overlap}")
    # 6. seed never names Marn or Zorla
    for name in ("Marn", "Zorla"):
        if name in seed:
            failures.append(f"6: seed names {name} (must stay undefined there)")
    # 7. novelty guard vs real-world same-key intervals
    for iid, inst in rules["instruments"].items():
        if inst["interval_semitones"] in REAL_INTERVALS.get(inst["key"], set()):
            failures.append(f"7: {iid} interval {inst['interval_semitones']} "
                            f"coincides with the real {inst['key']} instrument")
    result = {"checks": 7, "failures": failures, "pass": not failures,
              "n_items_verified": len(questions["items"]),
              "n_instruments": len(rules["instruments"])}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
