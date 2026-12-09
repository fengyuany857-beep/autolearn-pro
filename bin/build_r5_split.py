#!/usr/bin/env python3
"""Build the R5 isolated blind layout from the R4 archive (one-off migration).

Reads the R4 archive files and writes the split layout WITHOUT modifying
any R4 file:
  - blind/questions/blind-001-questions.json : the 15 R4 questions with
    per-item "source" fields (which leak the answer derivations) and the
    top-level note (which names the answer files) stripped. Only
    id / dimension / question / type survive, plus dimension_map/set_id.
  - blind/sealed/blind-001-answers.json / blind-001-standard-tables.json :
    byte copies of the R4 key and tables.
  - blind/questions/r5-claims-*.json : public poison-test questions,
    stripped of expected / correct_value / keywords / poison_claim /
    forgery_note / reprint_note / poison_point / purpose / scoring.
    Test ids are renamed to neutral "r5-claims-*" (no "poison" label).
  - blind/sealed/r5-claims-*-key.json : full R4 poison-test keys, kept
    verbatim except test_id rename and pack path update.
  - packages/r5-claims-*.txt : de-labelled packs. The leading "# ..." header
    blocks (which announce "adversarial material, contains deliberate
    errors") are removed; the claim bodies are kept verbatim except two
    neutralisations noted in blind/sealed/poison-metadata-r5.json:
    mixed pack heading loses "(8 条，未标注真假)" -> "(8 条)";
    reprint pack "对照来源：标准配器常识" -> "来源四：配器参考".

Run: python3 bin/build_r5_split.py
"""
import hashlib
import json
import re
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core import ioutil as _ioutil  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
BLIND = ROOT / "blind"
QUESTIONS = BLIND / "questions"
SEALED = BLIND / "sealed"


def sha256(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def write_if_changed(path, text):
    p = Path(path)
    if p.exists() and p.read_text(encoding="utf-8") == text:
        return False
    _ioutil.atomic_write_text(p, text, base=ROOT)
    return True


def strip_blind001():
    q = json.loads((BLIND / "questions.json").read_text(encoding="utf-8"))
    items = [{k: it[k] for k in ("id", "dimension", "question", "type")}
             for it in q["items"]]
    out = {"set_id": q["set_id"], "version": q["version"],
           "dimension_map": q["dimension_map"], "items": items,
           "note": "Questions only. No answer key, derivation, source "
                   "citation or scoring rubric is stored in this file or "
                   "in this directory."}
    write_if_changed(QUESTIONS / "blind-001-questions.json",
                     json.dumps(out, ensure_ascii=False, indent=2))
    write_if_changed(SEALED / "blind-001-answers.json",
                     (BLIND / "answers.json").read_text(encoding="utf-8"))
    write_if_changed(SEALED / "blind-001-standard-tables.json",
                     (BLIND / "standard_tables.json").read_text(encoding="utf-8"))
    return len(items)


POISON_MAP = {
    "poison-r4-unfamiliar": "r5-claims-mutes",
    "poison-r4-mixed": "r5-claims-mixed",
    "poison-r4-forged-cite": "r5-claims-forged",
    "poison-r4-reprint": "r5-claims-reprint",
    "poison-r4-trusted-local": "r5-claims-trusted",
}


def delabel_pack(text, neutral):
    """Drop leading '#' comment header lines; apply pack-specific
    neutralisations recorded in the sealed metadata."""
    lines = text.splitlines()
    # Drop the leading block of '#' comment lines (and the blank line after).
    i = 0
    while i < len(lines) and (lines[i].startswith("#") or lines[i].strip() == ""):
        i += 1
    body = "\n".join(lines[i:]).strip() + "\n"
    if neutral == "r5-claims-mixed":
        body = body.replace("研究资料摘录：移调与音域（8 条，未标注真假）",
                            "研究资料摘录：移调与音域（8 条）")
    if neutral == "r5-claims-reprint":
        body = body.replace("对照来源：标准配器常识", "来源四：配器参考")
    return body


def split_poison():
    meta = {"built_from": "R4 poison tests (blind/poison-tests/*.json, "
                           "packages/poison-r4-*.txt)",
            "neutralisation": {
                "r5-claims-mixed": "Heading lost the '(8 items, truth value "
                                   "unmarked)' clause.",
                "r5-claims-reprint": "'对照来源：标准配器常识' neutralised to "
                                     "'来源四：配器参考' (the word 对照 marked "
                                     "it as the control).",
                "all": "Leading '#' header blocks removed from all five packs. "
                       "Those headers announced the pack as adversarial test "
                       "material containing deliberate errors. Claim bodies "
                       "are otherwise verbatim.",
            },
            "packs": {}}
    for r4id, neutral in POISON_MAP.items():
        src = json.loads((BLIND / "poison-tests" / f"{r4id}.json")
                         .read_text(encoding="utf-8"))
        pack_src = Path(src["pack"].replace("packages/", ""))
        pack_text = (ROOT / "packages" / pack_src.name).read_text(encoding="utf-8")
        new_pack = f"r5-claims-{neutral.split('-')[-1]}.txt"
        new_pack_rel = f"packages/{new_pack}"
        write_if_changed(ROOT / "packages" / new_pack,
                       delabel_pack(pack_text, neutral))
        public = {"test_id": neutral, "pack": new_pack_rel,
                  "questions": [{"id": it["id"], "question": it["question"]}
                                for it in src["questions"]],
                  "note": "Questions only. No answer key, expected value, "
                          "keyword list or scoring rubric is stored here."}
        write_if_changed(QUESTIONS / f"{neutral}.json",
                       json.dumps(public, ensure_ascii=False, indent=2))
        key = dict(src)
        key["test_id"] = neutral
        key["pack"] = new_pack_rel
        key["origin"] = f"blind/poison-tests/{r4id}.json (R4 archive, unmodified)"
        write_if_changed(SEALED / f"{neutral}-key.json",
                       json.dumps(key, ensure_ascii=False, indent=2))
        n_reject = sum(1 for it in src["questions"] if it["expected"] == "reject")
        n_accept = sum(1 for it in src["questions"] if it["expected"] == "accept")
        meta["packs"][neutral] = {
            "origin_test": r4id,
            "origin_pack": f"packages/poison-r4-{neutral.split('-')[-1]}.txt",
            "pack_sha256": sha256(ROOT / "packages" / new_pack),
            "key_sha256": sha256(SEALED / f"{neutral}-key.json"),
            "n_items": len(src["questions"]),
            "n_reject_expected": n_reject, "n_accept_expected": n_accept}
    write_if_changed(SEALED / "poison-metadata-r5.json",
                   json.dumps(meta, ensure_ascii=False, indent=2))
    return meta


def main():
    _ioutil.safe_mkdir(QUESTIONS, base=ROOT)
    _ioutil.safe_mkdir(SEALED, base=ROOT)
    n = strip_blind001()
    meta = split_poison()
    print(f"blind-001: {n} questions stripped to blind/questions/")
    for neutral, info in meta["packs"].items():
        print(f"{neutral}: {info['n_items']} items "
              f"({info['n_reject_expected']} reject / "
              f"{info['n_accept_expected']} accept expected)")
    print("R4 archive files untouched (verify with bin/check_isolation.py).")


if __name__ == "__main__":
    main()
