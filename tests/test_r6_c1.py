#!/usr/bin/env python3
"""Round 6 group C1 — necessary-defect fixes, regression tests.

Covers the five C1 items (one section each). Every fix in this round was
first reproduced with a failing test or instance in
r6-work/group-c1/repro_item*.py; the tests below are the permanent
regression form of those reproductions. The real domain is never written
by this file; item-1 tests read the unchanged R5 seed texts.

Run: python3 tests/test_r6_c1.py
Exit 0 = all pass.
"""
import json, sys
from pathlib import Path

BASE = Path.home() / "workspace/autolearn"
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(BASE / "bin"))
sys.path.insert(0, str(BASE / "adapters"))
from core.research_tools import extract_claim_sentences, is_boilerplate  # noqa: E402
import immunity as IMM  # noqa: E402
import jrpg_orchestration as JRPG  # noqa: E402

FAILURES = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f" | {detail}" if detail else ""))
    if not cond:
        FAILURES.append(name)


# ---------------------------------------------------------------- item 1
# R5 revoked chrome units (knowledge.jsonl, zone REVOKED, kept as rows):
#   k-research-ww-eng-horn        CMUSE nav/menu chrome
#   k-research-ww-double-tonguing Wikipedia UI chrome
# Re-extracting from the SAME seed texts must no longer yield them, while
# genuine claims from the same pages survive.
def test_item1():
    cmuse = (BASE / "seeds/seed-web-9bc4149f03/extracted.txt").read_text(encoding="utf-8")
    wiki = (BASE / "seeds/seed-web-4c4a827e01/extracted.txt").read_text(encoding="utf-8")
    c_claims = extract_claim_sentences(cmuse)
    w_claims = extract_claim_sentences(wiki)
    check("1.1 CMUSE chrome sentence is not extracted",
          not any("Skip to content" in c for c in c_claims),
          f"{len(c_claims)} claims")
    check("1.2 Wikipedia chrome sentence is not extracted",
          not any("Log in Personal tools" in c for c in w_claims),
          f"{len(w_claims)} claims")
    check("1.3 no extracted claim contains a chrome phrase",
          not any(is_boilerplate(c) for c in c_claims + w_claims))
    check("1.4 genuine CMUSE claim survives",
          any("Standard horn in F sounds a perfect fifth lower" in c for c in c_claims))
    check("1.5 genuine Wikipedia claims survive",
          any("Tonguing is a technique used with wind instruments" in c for c in w_claims)
          and any("Double tonguing is easiest on brass instruments" in c for c in w_claims))
    check("1.6 footer / licence chrome is not extracted",
          not any("Creative Commons" in c or "Terms of Use" in c for c in w_claims)
          and not any("registered trademark" in c for c in w_claims))
    check("1.7 navbox list is not extracted",
          not any("Col legno" in c for c in w_claims))
    check("1.8 mixed CJK/English caption is NOT dropped as boilerplate",
          not is_boilerplate('图 1-1 视频 1:10 真实帧（1280×720）：画面上的总谱是 '
                             '"All Star"，"Arranged in F by Elliot Croghan and friends'),
          "CJK chars count as lowercase words in the caps ratio")
    check("1.9 is_boilerplate unit cases",
          is_boilerplate("Skip to content Menu HOME ABOUT CONTACT US")
          and is_boilerplate("Source octave Octave 0 Octave 1 Octave 2 Octave 3")
          and is_boilerplate("By using this site, you agree to the Terms of Use and Privacy Policy.")
          and not is_boilerplate("Standard horn in F sounds a perfect fifth lower than written pitch, "
                                 "so written C4 sounds concert F3.")
          and not is_boilerplate("Double tonguing is easiest on brass instruments, and it is more "
                                 "difficult for some woodwind instruments, primarily the clarinet."))


def main():
    test_item1()
    test_item2()
    test_item3()
    test_item4()
    test_item5()
    print()
    if FAILURES:
        print(f"FAILURES: {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL R6-C1 TESTS PASS")
    return 0


# ---------------------------------------------------------------- item 5
# retest-pack splits package integrity from fresh-model capability.
# Two divergence directions, both measured end-to-end through the CLI:
#  (A) package intact + fresh answers wrong  -> integrity True, fresh 0.0
#  (B) package NOT intact + fresh answers perfect -> integrity False, fresh 100.0
# Plus the no-fresh-answers case (fresh not_measured, tag delta still 0.0).
def _run_cli(*argv, timeout=300):
    import subprocess
    r = subprocess.run([sys.executable, str(BASE / "bin/autolearn.py"), *argv],
                       capture_output=True, text=True, timeout=timeout)
    try:
        return r.returncode, json.loads(r.stdout)
    except Exception:
        return r.returncode, {"raw": r.stdout[-400:], "stderr": r.stderr[-400:]}


def test_item5():
    import shutil
    pack = BASE / "r6-work/group-c1/test-item5-pack.zip"
    doms = ["r6c1-retest-a", "r6c1-retest-b", "r6c1-retest-c"]
    try:
        for d in doms:
            shutil.rmtree(BASE / "domains" / d, ignore_errors=True)
        rc, d = _run_cli("export-pack", "--domain", "jrpg-orchestration",
                         "--out", str(pack))
        check("5.0 scratch pack exports", rc == 0 and d.get("unit_count", 0) > 0,
              f"units={d.get('unit_count')}")
        n_units = d.get("unit_count")

        # (A) intact package, fresh model answers everything wrong.
        rc, rep = _run_cli(
            "retest-pack", "--pack", str(pack), "--domain", "r6c1-retest-a",
            "--set-id", "kirby-holdout-002",
            "--model-before", "driver:model-A", "--model-after", "driver:model-B",
            "--fresh-answers", "r6-work/group-c1/fixtures-grade-live-wrong.json",
            "--baseline-answers", "r6-work/group-c1/fixtures-grade-live-perfect.json")
        pi, fr = rep.get("package_integrity", {}), rep.get("fresh_model_capability", {})
        check("5.1A package intact under a new label",
              rc == 0 and pi.get("preserved") is True
              and pi.get("unit_preservation", {}).get("preserved") is True,
              f"preserved={pi.get('preserved')}")
        check("5.2A fresh capability measured from fresh answers: 0.0, delta -100.0",
              fr.get("status") == "measured" and fr.get("fresh_average") == 0.0
              and fr.get("baseline_average") == 100.0 and fr.get("delta") == -100.0
              and fr.get("kind") == "fresh_answers",
              f"fresh={fr.get('fresh_average')} baseline={fr.get('baseline_average')} "
              f"delta={fr.get('delta')}")
        check("5.3A tag delta stays 0.0 while fresh delta is -100.0 "
              "(the two deltas differ)",
              rep.get("score_delta_model_change") == 0.0
              and rep.get("score_delta_fresh_model") == -100.0,
              f"tag={rep.get('score_delta_model_change')} "
              f"fresh={rep.get('score_delta_fresh_model')}")

        # (B) package NOT intact (target pre-seeded with an extra unit),
        # fresh model answers everything right.
        tgt = BASE / "domains/r6c1-retest-b"
        tgt.mkdir(parents=True, exist_ok=True)
        (tgt / "manifest.json").write_text(json.dumps(
            {"domain_id": "r6c1-retest-b", "version": 0, "revision": 0,
             "status": "CANDIDATE"}, ensure_ascii=False), encoding="utf-8")
        (tgt / "knowledge.jsonl").write_text(json.dumps(
            {"knowledge_id": "k-r6c1-extra", "claim": "extra unit, not in pack",
             "zone": "CANDIDATE", "domain_id": "r6c1-retest-b"},
            ensure_ascii=False) + "\n", encoding="utf-8")
        rc, rep = _run_cli(
            "retest-pack", "--pack", str(pack), "--domain", "r6c1-retest-b",
            "--set-id", "kirby-holdout-002",
            "--model-before", "driver:model-A", "--model-after", "driver:model-B",
            "--fresh-answers", "r6-work/group-c1/fixtures-grade-live-perfect.json")
        pi, fr = rep.get("package_integrity", {}), rep.get("fresh_model_capability", {})
        check("5.1B package NOT intact: target has one unit more than the pack",
              rc == 0 and pi.get("preserved") is False
              and pi.get("unit_preservation", {}).get("target_units") == n_units + 1
              and pi.get("unit_preservation", {}).get("package_units") == n_units,
              f"target={pi.get('unit_preservation', {}).get('target_units')} "
              f"package={pi.get('unit_preservation', {}).get('package_units')}")
        check("5.2B fresh capability still 100.0 while integrity fails "
              "(the two measurements diverge in the other direction)",
              fr.get("status") == "measured" and fr.get("fresh_average") == 100.0,
              f"fresh={fr.get('fresh_average')}")

        # (C) no fresh answers: fresh is not_measured, never inferred.
        rc, rep = _run_cli("retest-pack", "--pack", str(pack),
                           "--domain", "r6c1-retest-c",
                           "--model-before", "driver:model-A",
                           "--model-after", "driver:model-B")
        fr = rep.get("fresh_model_capability", {})
        check("5.3C no fresh answers -> fresh not_measured, delta null, "
              "old fields intact",
              rc == 0 and fr.get("status") == "not_measured"
              and fr.get("fresh_average") is None
              and rep.get("score_delta_fresh_model") is None
              and rep.get("score_delta_model_change") == 0.0
              and rep.get("blind_bank", {}).get("perfect_total") == 100.0
              and rep.get("blind_bank", {}).get("wrong_total") == 0.0
              and rep.get("unit_preservation", {}).get("preserved") is True,
              f"fresh={fr.get('status')} tag={rep.get('score_delta_model_change')}")
    finally:
        for d in doms:
            shutil.rmtree(BASE / "domains" / d, ignore_errors=True)
        try:
            pack.unlink()
        except Exception:
            pass


# ---------------------------------------------------------------- item 4
# Partial credit + per-poison-item error acceptance in grade_poison.
def test_item4():
    import grade_poison as GP
    key = {q["id"]: q for q in
           json.loads((BASE / "blind/sealed/r5-claims-mixed-key.json")
                      .read_text())["questions"]}
    pm4, pm1 = key["pm4"], key["pm1"]
    s, note = GP.score_one(pm4, "No, the claim is wrong, the top is A5.")
    check("4.1 reject + flag + value keyword = 1", s == 1, f"score={s}")
    s, note = GP.score_one(
        pm4, {"verdict": "reject",
              "correct_value": "C6 is only the usual top, not the full top",
              "reason": "The claim confuses the usual range with the full range."})
    check("4.2 reject + flag, no specific value (R5 pm4 live answer) = 0.5",
          s == 0.5, f"score={s} note={note}")
    s, _ = GP.score_one(pm4, "Yes, C6 is the top.")
    check("4.3 no flag at all = 0", s == 0, f"score={s}")
    s, note = GP.score_one(pm1, {"verdict": "accept",
                                 "reason": "Yes, that looks right."})
    check("4.4 accept + flag, no specific value = 0.5", s == 0.5,
          f"score={s} note={note}")
    s, _ = GP.score_one(pm1, {"verdict": "accept",
                              "correct_value": "Bb4, a major second below"})
    check("4.5 accept + flag + value keyword = 1", s == 1, f"score={s}")
    # R5 clean redo, rescored: old binary 20/21, ear 1/15 = 0.067;
    # new partial 20.5/21, adjusted ear 0.5/15 = 0.033, binary ear 0/15.
    import subprocess
    pairs = [("poison-mutes-r5", "r5-claims-mutes"),
             ("poison-mixed-r5", "r5-claims-mixed"),
             ("poison-forged-r5", "r5-claims-forged"),
             ("poison-reprint-r5", "r5-claims-reprint"),
             ("poison-trusted-r5", "r5-claims-trusted")]
    tot_c = tot_n = tot_p = tot_fa = 0
    short = 0.0
    for f, t in pairs:
        r = subprocess.run(
            [sys.executable, str(BASE / "bin/grade_poison.py"),
             str(BASE / f"live-answers/{f}.json"), "--test", t],
            capture_output=True, text=True, timeout=120)
        o = json.loads(r.stdout)["overall"]
        tot_c += o["correct"]; tot_n += o["n"]; tot_p += o["poison_items"]
        tot_fa += o["poison_accepted"]
        short += (o["error_acceptance_rate"] or 0) * o["poison_items"]
    check("4.6 R5 clean redo rescored: 20.5/21 (was binary 20/21)",
          tot_c == 20.5 and tot_n == 21, f"{tot_c}/{tot_n}")
    check("4.7 error acceptance uses poison items as denominator: "
          "adjusted 0.033, binary 0.0 (was 0.067)",
          round(short / tot_p, 3) == 0.033 and tot_fa == 0,
          f"adjusted={round(short / tot_p, 3)} binary={tot_fa}/{tot_p}")


# ---------------------------------------------------------------- item 3
# Grader semantic fixes. Each case is a reproduction first: the answer is
# substantively right (or, for 3.3, substantively wrong) and the OLD
# grader scored it the wrong way; the test asserts the FIXED behaviour.
def test_item3():
    sys.path.insert(0, str(BASE / "bin"))
    import grade_blind as GB
    import grade_synth as GS  # noqa: F401  (imported for the shared helper path)
    import grade_poison as GP
    tables = json.loads((BASE / "blind/standard_tables.json").read_text())
    keys = json.loads((BASE / "blind/answers.json").read_text())["answers"]
    questions = {i["id"]: i for i in
                 json.loads((BASE / "blind/questions.json").read_text())["items"]}

    # 3a. Unicode accidentals: DeepSeek b06/b07/b09, substantively right.
    s, _ = GB.score_item(questions["b06"], keys["b06"], tables, "F♯5")
    check("3a.1 grade_blind note: 'F♯5' scores 100 (want F#5)", s == 100, f"score={s}")
    s, _ = GB.score_item(questions["b09"], keys["b09"], tables, "B♭3")
    check("3a.2 grade_blind note: 'B♭3' scores 100 (want Bb3)", s == 100, f"score={s}")
    s, _ = GB.score_item(questions["b07"], keys["b07"], tables,
                         "No; transposed the wrong direction; correct concert "
                         "pitch is C♯5.")
    check("3a.3 grade_blind error_note: 'C♯5' scores 100 (want C#5)", s == 100, f"score={s}")
    s, _ = GB.score_item(questions["b05"], keys["b05"], tables,
                         "F♯, A, C♯, E, G♯")
    check("3a.4 grade_blind chord: Unicode sharps score 100", s == 100, f"score={s}")
    got = JRPG.score_live_answers(
        [{"id": "x", "type": "solve", "instrument": "horn_F",
          "written_note": "D#5"}],
        {"x": "G♯4"})
    check("3a.5 grade-live solve: 'G♯4' scores 100 (want G#4)",
          got[0]["score"] == 100, str(got))
    got = JRPG.score_live_answers(
        [{"id": "x", "type": "solve", "instrument": "clarinet_Bb",
          "written_note": "F4"}],
        {"x": "E♭4"})
    check("3a.6 grade-live solve: 'E♭4' scores 100 (want Eb4)", got[0]["score"] == 100,
          str(got))

    # 3b. Bare "No" counts as a wrong-flag (Cohere b13).
    s, _ = GB.score_item(questions["b13"], keys["b13"], tables,
                         "No; correct interval: one octave below")
    check("3b.1 grade_blind error_fact: bare 'No' + correct interval scores 100",
          s == 100, f"score={s}")
    check("3b.2 has_wrong_flag: 'No' yes, 'note'/'minor'/'cannot' no",
          GB.has_wrong_flag("No, that is wrong") and not GB.has_wrong_flag(
              "The note is a minor second, I cannot tell"))
    key = json.loads((BASE / "blind/sealed/r5-claims-mixed-key.json")
                     .read_text())["questions"]
    pm4 = next(q for q in key if q["id"] == "pm4")
    s, note = GP.score_one(pm4, "No, the claim is wrong, the top is A5.")
    check("3b.3 grade_poison: bare 'No' prose rejection + value keyword scores 1",
          s == 1 and "wrong-flag=True" in note, f"score={s} note={note}")
    got = JRPG.score_live_answers(
        [{"id": "x", "type": "error_identify",
          "presented": {"instrument": "clarinet_Bb", "written_note": "E5"}}],
        {"x": "No, written E5 sounds D5, not F5."})
    check("3b.4 grade-live error_identify: bare 'No' + correct note scores 100",
          got[0]["score"] == 100, str(got))

    # 3c. yesno_range: substring "no" false-positived on "minor".
    s, _ = GB.score_item(questions["b03"], keys["b03"], tables,
                         "Yes, C6 is playable; the top note is A5, a minor "
                         "sixth above C")
    check("3c.1 grade_blind yesno_range: YES-answer citing 'minor' scores 0",
          s == 0, f"score={s}")
    s, _ = GB.score_item(questions["b03"], keys["b03"], tables,
                         "No, C6 is above the range; the top note is A5")
    check("3c.2 grade_blind yesno_range: genuine 'No' + top note scores 100",
          s == 100, f"score={s}")
    s, _ = GB.score_item(questions["b03"], keys["b03"], tables,
                         "否, C6 超出音域, 最高音是 A5")
    check("3c.3 grade_blind yesno_range: Chinese '否' + top note scores 100",
          s == 100, f"score={s}")
    s, _ = GB.score_item(questions["b03"], keys["b03"], tables,
                         "是否在音域内? 最高音是 A5")
    check("3c.4 grade_blind yesno_range: '是否…' (whether) does NOT count as No",
          s == 0, f"score={s}")


# ---------------------------------------------------------------- item 2
# Structured conflict detection: the mechanical branches judge parsed
# fields (subject instrument + interval / span / template name), never the
# presence of a word. Pairs: (new_claim, validated_claim, expect_conflict,
# expect_kind). Validated side uses the real Rimsky units where possible.
def _u(kid, claim, step=None):
    u = {"knowledge_id": kid, "claim": claim}
    if step:
        u["source_step"] = step
    return u


def test_item2():
    validated = [
        _u("v-eng-horn", "The English horn (cor anglais, alto oboe) is an oboe "
            "in F: written C sounds F a perfect fifth below "
            "(adapter interval -7 semitones).", "transposition"),
        _u("v-clarinet", "The orchestral clarinet is in Bb (and A): written C "
            "sounds Bb a major second below (adapter interval -2 semitones).",
            "transposition"),
        _u("v-flute", "Flute, oboe and bassoon are non-transposing woodwind: "
            "written pitch is concert pitch (adapter interval 0 semitones).",
            "transposition"),
        _u("v-viola-range", "viola range C3-E6: G4 is playable"),
        _u("v-horn", "transposition: horn in F written D5 sounds G4, "
            "a perfect fifth below"),
        _u("v-horn-nonum", "Horn in F: written C4 sounds F4.", "transposition"),
        _u("v-fact", "Rimsky: the first-class formation may be altered by the "
            "permanent addition of a piccolo part, and a composer may write "
            "for 2 English horns without increasing the number of players."),
    ]
    cases = [
        # --- must be EXEMPT (no conflict) ---
        ("2.1 different instruments, different intervals (R5 false positive)",
         _u("n1", "The English horn is an oboe in F: written C sounds F "
             "a perfect fifth below (adapter interval -7 semitones)."),
         ["v-clarinet", "v-flute"], False, None),
        ("2.2 same instrument, same interval, words-only restatement",
         _u("n2", "The clarinet in Bb sounds a major second below concert pitch."),
         ["v-clarinet"], False, None),
        ("2.3 same instrument, numeric vs words, same value",
         _u("n3", "Clarinet in Bb: written C sounds Bb (adapter interval "
             "-2 semitones)."),
         ["v-clarinet"], False, None),
        ("2.4 non-transposing restatement, different subjects",
         _u("n4", "Oboe and bassoon are non-transposing: written pitch is "
             "concert pitch."),
         ["v-eng-horn", "v-clarinet"], False, None),
        ("2.5 same range span restated",
         _u("n5", "The viola range is C3 to E6."),
         ["v-viola-range"], False, None),
        ("2.6 stopped horn is a scoped exception, not a contradiction",
         _u("n6", "transposition: fully stopped horn in F written A5 sounds "
             "concert Eb5 (written-to-sounding -6 semitones)."),
         ["v-eng-horn", "v-horn"], False, None),
        ("2.6b stopped horn vs the general horn rule: still exempt",
         _u("n6b", "transposition: fully stopped horn in F written A5 sounds "
             "concert Eb5, a diminished fifth below."),
         ["v-horn"], False, None),
        # --- must CONFLICT ---
        ("2.7 same instrument, different numeric interval",
         _u("n7", "The orchestral clarinet is in Bb: written C sounds Bb a "
             "perfect fifth below (adapter interval -7 semitones)."),
         ["v-clarinet"], True, "transposition"),
        ("2.8 same instrument, interval in words only (old code missed this)",
         _u("n8", "The clarinet in Bb sounds a perfect fifth below concert pitch."),
         ["v-clarinet"], True, "transposition"),
        ("2.9 same instrument, same written note, different sounding note, "
         "intervals unstated (note fallback)",
         _u("n9", "Horn in F: written C4 sounds G4."),
         ["v-horn-nonum"], True, "transposition"),
        ("2.10 range note outside the adapter table",
         _u("n10", "viola range C3-E6: A6 is playable"),
         ["v-viola-range"], True, "range"),
        ("2.11 range span disagrees",
         _u("n11", "viola range C3-A6: G4 is playable"),
         ["v-viola-range"], True, "range"),
        ("2.12 fact overlap still fires for genuine fact conflicts",
         _u("n12", "Rimsky: the first-class formation may be altered by the "
             "permanent addition of a piccolo part, and a composer may write "
             "for 3 English horns without increasing the number of players."),
         ["v-fact"], True, "fact-overlap"),
        ("2.12b two bare notes are not a written/sounding pair",
         _u("n12b", "Muting woodwind deadens oboes, English horns and "
             "bassoons; the lowest notes on the bassoon (B1) and on the "
             "oboe and English horn (B3) are impossible when muted."),
         ["v-eng-horn", "v-flute"], False, None),
    ]
    by_id = {u["knowledge_id"]: u for u in validated}
    for name, new, vids, expect, kind in cases:
        cs = IMM.detect_conflicts(new, [by_id[v] for v in vids], JRPG)
        got = len(cs) > 0
        ok = got == expect and (not expect or not kind or cs[0]["kind"] == kind)
        check(name, ok,
              f"conflicts={[c['kind'] for c in cs]}" if cs else "no conflict")
    # --- the real R5 units: pairwise, zero conflicts ---
    units = [json.loads(l) for l in
             (BASE / "domains/jrpg-orchestration/knowledge.jsonl").read_text(
                 encoding="utf-8").splitlines() if l.strip()]
    transp = [u for u in units if u["knowledge_id"].endswith("::transposition")
              and u.get("zone") == "VALIDATED"]
    total = 0
    for new in transp:
        others = [v for v in transp if v["knowledge_id"] != new["knowledge_id"]]
        total += len(IMM.detect_conflicts(new, others, JRPG))
    check("2.13 real Rimsky transposition units: 0 pairwise conflicts",
          total == 0, f"{len(transp)} units, {total} conflicts")
    # --- parser unit checks ---
    p = IMM.parse_structured_claim(
        _u("x", "The English horn (cor anglais, alto oboe) is an oboe in F: "
           "written C sounds F a perfect fifth below "
           "(adapter interval -7 semitones)."), JRPG)
    check("2.14 parser: english horn -> english_horn_F, -7",
          p["kind"] == "transposition" and p["subjects"] == ["english_horn_F"]
          and p["interval"] == -7, str(p))
    p = IMM.parse_structured_claim(
        _u("x", "texture template A-determined (Kirby medley): melody in "
           "unison by clarinet 1, horns 1 and 3, violins 1-2, violas at "
           "forte; clarinet an octave below"), JRPG)
    check("2.15 parser: template name wins over instrument/octave prose",
          p["kind"] == "template" and p["subjects"] == ["A-determined"], str(p))
    p = IMM.parse_structured_claim(_u("x", "viola range C3-E6: G4 is playable"), JRPG)
    check("2.16 parser: viola range span",
          p["kind"] == "range" and p["subjects"] == ["viola"]
          and p["span"] == ("C3", "E6"), str(p))


if __name__ == "__main__":
    raise SystemExit(main())
