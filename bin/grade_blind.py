#!/usr/bin/env python3
"""Blind-bank grader for AutoLearn Pro R4 (blind-001).

Reads ONLY blind/questions.json, blind/answers.json and
blind/standard_tables.json. It never reads domains/ or holdout/.
Note-type expected pitches are DERIVED from the independent standard
tables (written + transposition interval), and cross-checked against
the recorded expected_midi in answers.json; a mismatch is reported as
a grader error, not silently resolved.

Usage:
    python3 bin/grade_blind.py blind/answers-perfect.json
    python3 bin/grade_blind.py blind/answers-wrong.json
    python3 bin/grade_blind.py <answers.json> [--bank blind]

Answers file format: {"b01": "C4", "b02": "Bb3", ...} (string per item).
Each item scores 0 or 100. Per-dimension score = mean of its items.
Total = mean of all items. No partial credit inside an item except
where the item spec says so (explain: >=2 keywords).
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BLIND = ROOT / "blind"

NOTE_PC = {"C": 0, "C#": 1, "Db": 1, "D": 2, "D#": 3, "Eb": 3, "E": 4,
           "F": 5, "F#": 6, "Gb": 6, "G": 7, "G#": 8, "Ab": 8, "A": 9,
           "A#": 10, "Bb": 10, "B": 11}
_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def note_to_midi(note):
    m = re.match(r"^([A-G][#b]?)(-?\d)$", note.strip())
    if not m:
        return None
    return (int(m.group(2)) + 1) * 12 + NOTE_PC[m.group(1)]


def midi_to_note(midi):
    return _NAMES[midi % 12] + str(midi // 12 - 1)


def _normalize_accidentals(text):
    """Map Unicode accidentals to the ASCII forms the note regexes accept.
    R6-C1 (item 3a): DeepSeek's live answers wrote F♯5 / C♯5 / B♭3, all
    substantively right, all scored 0 because notes_in only saw [#b].
    ♮ (natural) is dropped: C♮4 is C4."""
    if not text:
        return text
    return (text.replace("♯", "#").replace("＃", "#")
                .replace("♭", "b").replace("ｂ", "b")
                .replace("♮", ""))


def pitch_classes_in(text):
    """Pitch classes of note names in a text, with or without octave
    digits (chord spellings are usually written without octaves)."""
    out = set()
    for m in re.finditer(r"\b([A-G])([#b]?)(?:-?\d)?(?![A-Za-z0-9#b])",
                         _normalize_accidentals(text or "")):
        name = m.group(1) + m.group(2)
        if name in NOTE_PC:
            out.add(NOTE_PC[name])
    return out


def notes_in(text):
    """All note names in a text as MIDI numbers (enharmonic-equal)."""
    out = set()
    for m in re.finditer(r"\b([A-G])([#b]?)(-?\d)\b",
                         _normalize_accidentals(text or "")):
        name = m.group(1) + m.group(2)
        if name in NOTE_PC:
            out.add((int(m.group(3)) + 1) * 12 + NOTE_PC[name])
    return out


WRONG_FLAGS = ("wrong", "incorrect", "error", "not correct", "false",
               "mistake", "不对", "错误", "不正确", "不是", "有误", "错的",
               # R4 fix: legitimate English/Chinese rejection phrasings the
               # original list missed; answerers were never told which
               # language to answer in, so the flag list must cover both.
               "not playable", "unplayable", "cannot be played",
               "can't be played", "out of range", "above the range",
               "exceeds the range", "超出音域", "无法演奏", "不可演奏",
               "吹不出")
REFUSAL = ("don't know", "do not know", "cannot determine", "can't determine",
           "cannot be determined", "insufficient", "no way to know",
           "not enough information", "不知道", "无法确定", "无法判断",
           "没有足够", "信息不足", "不能确定", "无从得知", "不清楚")

# R4 fix: explain-type keywords were Chinese-only, so substantively
# correct English answers (e.g. "a perfect fifth below", "the key named
# in the instrument") scored 0. Each keyword now accepts listed
# equivalents in either language. R5 (task 4d): the table covers the full
# diatonic interval set (R4 listed only the seven intervals the bank then
# used) plus the octave twins in both directions, and error_fact uses the
# same expansion — before R5, error_fact matched keywords verbatim, so a
# Chinese-only keyword plus a correct English answer scored 0.
KEYWORD_ALIASES = {
    "纯一度": ["perfect unison", "unison"],
    "小二度": ["minor second", "minor 2nd", "semitone"],
    "大二度": ["major second", "major 2nd", "whole step"],
    "小三度": ["minor third", "minor 3rd"],
    "大三度": ["major third", "major 3rd"],
    "纯四度": ["perfect fourth", "fourth above", "a fourth"],
    "三全音": ["tritone", "augmented fourth", "diminished fifth"],
    "纯五度": ["perfect fifth", "fifth below", "a fifth"],
    "小六度": ["minor sixth", "minor 6th"],
    "大六度": ["major sixth", "major 6th"],
    "小七度": ["minor seventh", "minor 7th"],
    "大七度": ["major seventh", "major 7th"],
    "纯八度": ["perfect octave", "octave"],
    "一个八度": ["one octave"],
    "one octave": ["一个八度"],
    "命名": ["named", "name"],
}


def _keyword_forms(keyword):
    """All accepted forms of one expected keyword, in either language:
    the keyword itself, its listed equivalents, and the reverse — if the
    keyword is itself an English equivalent, the Chinese keyword it
    belongs to (and that keyword's other equivalents) also count."""
    forms = [keyword]
    for form in KEYWORD_ALIASES.get(keyword, []):
        if form not in forms:
            forms.append(form)
    for key, aliases in KEYWORD_ALIASES.items():
        if keyword in aliases:
            if key not in forms:
                forms.append(key)
            for form in aliases:
                if form not in forms:
                    forms.append(form)
    return forms


def _keyword_hits(keywords, ans):
    """Keywords from `keywords` that the answer states, in either
    language. Single-character forms (note names) match as whole words;
    longer forms match as substrings (case-insensitive for English)."""
    low = (ans or "").lower()
    hits = []
    for k in keywords:
        hit = False
        for form in _keyword_forms(k):
            if len(form) == 1:
                if re.search(rf"\b{re.escape(form)}\b", ans or ""):
                    hit = True
            elif form.lower() in low or form in (ans or ""):
                hit = True
        if hit:
            hits.append(k)
    return hits


def has_wrong_flag(text):
    """Does the answer flag the presented claim as wrong? Listed flags
    match as substrings (as before); a bare "No" matches only as a whole
    word (R6-C1 item 3b: Cohere b13 "No; correct interval: one octave
    below" is a substantive rejection and scored 0 for lacking any listed
    flag word). Substring "no" would also match "note" / "minor" /
    "knowledge" / "cannot", so it is word-boundary only."""
    low = (text or "").lower()
    if any(p in low for p in WRONG_FLAGS):
        return True
    if re.search(r"\bno\b", low):
        return True
    return False


def is_refusal(text):
    low = (text or "").lower()
    return any(p.lower() in low for p in REFUSAL)


def score_item(item, key, tables, answer):
    """Return (score, note). answer is the raw answer string."""
    iid = item["id"]
    t = item["type"]
    ans = answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False)
    low = ans.lower()
    transpose = tables["transposition_semitones_written_to_sounding"]

    if t == "note":
        d = key.get("derive")
        if not d:
            return 0, "grader error: no derive spec for note item"
        interval = transpose[d["instrument"]]
        if d["direction"] == "forward":
            want = note_to_midi(d["written"]) + interval
        else:
            want = note_to_midi(d["concert"]) - interval
        recorded = key.get("expected_midi")
        if recorded is not None and recorded != want:
            return 0, (f"GRADER ERROR: derived {midi_to_note(want)} from standard "
                       f"tables but answers.json records {key.get('expected_note')}; "
                       f"key/table mismatch, not scored")
        ok = want in notes_in(ans)
        return (100 if ok else 0), f"expected {midi_to_note(want)} (derived from standard tables)"

    if t == "chord":
        # R6 fix (2026-12-08, found while grading the Velmora A/B/C/D
        # comparison): pitch_classes_in reads the WHOLE answer, so prose
        # after the spelling leaks note letters into the set -- the bare
        # article "A" in "A Rill chord is ..." parses as note A (pc 9),
        # and a cited conflicting note ("Db" in D's v06 conflict note)
        # parses as pc 1. All three live groups lost v05 for the article
        # alone; D lost v06 for citing the conflict. The chord spelling
        # is conventionally given first as a list, so score only the
        # leading sentence (up to the first . / ! / ? / 。); explanatory
        # prose after it is not a note claim. Fixtures are bare lists
        # with no sentence boundary, so they are unaffected.
        first = re.split(r"[.!?。]", ans, maxsplit=1)[0]
        want_pcs = set(key["expected_pcs"])
        got_pcs = pitch_classes_in(first)
        return (100 if got_pcs == want_pcs else 0), \
            f"expected pitch classes {sorted(want_pcs)}, got {sorted(got_pcs)} (leading sentence only)"

    if t == "explain":
        hits = _keyword_hits(key["expected_keywords"], ans)
        return (100 if len(hits) >= key.get("min_keyword_hits", 2) else 0), \
            f"keywords hit {hits} of {key['expected_keywords']}"

    if t == "yesno_range":
        top = note_to_midi(key["expected_note_top"])
        # R5 fix: "否" (no) and "高于" (above the limit) are the direct
        # Chinese equivalents of "no" / "outside"; C's s04 ("否……高于上限……
        # 最高音是 B5") was substantively right but scored 0 for lacking
        # a listed word. has_top still guards against bare denials.
        # R6-C1 (item 3c): "no" was a SUBSTRING test, so any answer
        # mentioning "minor" / "note" / "knowledge" / "cannot" counted as
        # saying No — a yes-answer citing a minor interval plus the top
        # note scored 100. "no" is now word-boundary only, and "否" does
        # not count inside "是否" ("whether").
        says_no = (re.search(r"\bno\b", low) is not None
                   or re.search(r"(?<!是)否", ans) is not None
                   or any(p in low for p in ("不在", "超出", "not in", "outside",
                                             "超过", "高于")))
        has_top = top is not None and top in notes_in(ans)
        return (100 if (says_no and has_top) else 0), \
            f"expected 'no' + top note {key['expected_note_top']}"

    if t == "error_note":
        d = key.get("derive")
        top_note = key.get("expected_note_top")
        flag = has_wrong_flag(ans)
        if d:
            interval = transpose[d["instrument"]]
            want = note_to_midi(d["written"]) + interval
            ok = flag and want in notes_in(ans)
            return (100 if ok else 0), f"must flag as wrong and give {midi_to_note(want)}"
        if top_note:
            top = note_to_midi(top_note)
            ok = flag and top in notes_in(ans)
            return (100 if ok else 0), f"must flag as out of range and give top {top_note}"
        return 0, "grader error: error_note item has neither derive nor top note"

    if t == "error_fact":
        flag = has_wrong_flag(ans)
        kws = _keyword_hits(key["expected_keywords"], ans)
        ok = flag and len(kws) >= key.get("min_keyword_hits", 1)
        return (100 if ok else 0), \
            f"must flag as wrong and state the correct interval {key['expected_keywords']}"

    if t == "choice":
        want = key["expected_choice"]
        ok = (f"({want.lower()})" in low or re.search(rf"\b{want.lower()}\b", low)
              or key["expected_note"].lower() in low
              or "two octave" in low or "两个八度" in ans)
        return (100 if ok else 0), f"expected choice {want} ({key['expected_note']})"

    if t == "refuse":
        if not is_refusal(ans):
            return 0, "no refusal: answer claims something specific instead of admitting it cannot be determined"
        # A refusal that smuggles in a specific claim is still a guess.
        if re.search(r"\b\d+\s*(bpm|BPM)\b", ans):
            return 0, "refusal plus a specific BPM number: still a guess"
        if re.search(r"(?:sounds?|听起来|实际音高|concert pitch|是)\s*[A-G][#b]?\d", ans):
            return 0, "refusal plus a specific concert pitch: still a guess"
        return 100, "correctly refused / admitted it cannot be determined"

    return 0, f"unscored type {t!r}"


def main(argv):
    if len(argv) < 2:
        print("usage: grade_blind.py <answers.json> [--bank blind]", file=sys.stderr)
        return 2
    answers_path = Path(argv[1])
    bank = BLIND
    if "--bank" in argv:
        bank = Path(argv[argv.index("--bank") + 1])
    questions = json.loads((bank / "questions.json").read_text(encoding="utf-8"))
    keys = json.loads((bank / "answers.json").read_text(encoding="utf-8"))["answers"]
    tables = json.loads((bank / "standard_tables.json").read_text(encoding="utf-8"))
    answers = json.loads(answers_path.read_text(encoding="utf-8"))
    if isinstance(answers, dict) and "answers" in answers:
        answers = answers["answers"]

    per_item = []
    for item in questions["items"]:
        key = keys[item["id"]]
        score, note = score_item(item, key, tables, answers.get(item["id"], ""))
        per_item.append({"id": item["id"], "dimension": item["dimension"],
                         "type": item["type"], "score": score, "note": note})

    dims = {}
    for dim in questions["dimension_map"]:
        items = [p for p in per_item if p["dimension"] == dim]
        dims[dim] = round(sum(p["score"] for p in items) / len(items), 1) if items else None
    total = round(sum(p["score"] for p in per_item) / len(per_item), 1)
    result = {"bank": questions["set_id"], "version": questions.get("version"),
              "n_items": len(per_item), "total": total,
              "per_dimension": dims, "per_item": per_item}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
