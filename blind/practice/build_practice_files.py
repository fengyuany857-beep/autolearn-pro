#!/usr/bin/env python3
"""Build all blind practice-task files (R4) with Python stdlib only.

Generates MusicXML (xml.etree) for:
  task1_melody, task1_correct_march, task1_correct_lullaby,
  task2_melody, task2_correct_poly,
  task3_faulty_score, task3_correct_repair,
  task4_melody, task4_correct_alternative
plus tasks.json and task3_errors.json.
No music21 / mido on this machine; durations use divisions=4
(quarter=4, eighth=2, half=8, dotted half=12, whole=16, dotted quarter=6).
Run: python3 blind/practice/build_practice_files.py
"""
import io
import json
import sys
from pathlib import Path
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from core import ioutil as _ioutil  # noqa: E402

HERE = Path(__file__).resolve().parent

DUR = {"e": 2, "q": 4, "dq": 6, "h": 8, "dh": 12, "w": 16}
TYPE = {"e": "eighth", "q": "quarter", "dq": "quarter", "h": "half",
        "dh": "half", "w": "whole"}
DOTS = {"dq": 1, "dh": 1}
SHARP = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def spell(midi):
    return SHARP[midi % 12], midi // 12 - 1


# --- melodies (MIDI, type) -------------------------------------------------
MEL1 = [  # D major, 4/4, 8 bars
    [(74, "q"), (78, "q"), (81, "h")],
    [(79, "q"), (78, "q"), (76, "q"), (74, "q")],
    [(76, "h"), (78, "h")],
    [(74, "h"), (69, "h")],
    [(71, "q"), (74, "q"), (78, "h")],
    [(76, "q"), (74, "q"), (73, "q"), (71, "q")],
    [(69, "h"), (71, "h")],
    [(74, "w")],
]
MEL1_FLAT = [n for bar in MEL1 for (n, _t) in bar]

MEL2 = [  # G minor, 3/4, 8 bars
    [(67, "dh")],
    [(70, "q"), (69, "q"), (67, "q")],
    [(65, "dh")],
    [(63, "q"), (62, "q"), (63, "q")],
    [(65, "h"), (67, "q")],
    [(70, "dh")],
    [(69, "q"), (70, "q"), (72, "q")],
    [(67, "dh")],
]
MEL2_FLAT = [n for bar in MEL2 for (n, _t) in bar]

MEL4 = [  # A minor, 6/8, 8 bars
    [(69, "q"), (72, "q"), (76, "q")],
    [(74, "q"), (72, "q"), (71, "q")],
    [(69, "dq"), (71, "q"), (72, "e")],
    [(74, "dq"), (72, "q"), (71, "e")],
    [(69, "q"), (64, "q"), (67, "q")],
    [(65, "q"), (64, "q"), (62, "q")],
    [(64, "dq"), (67, "q"), (71, "e")],
    [(69, "dh")],
]
MEL4_FLAT = [n for bar in MEL4 for (n, _t) in bar]

ROOTS = [  # D-major bass roots, 4/4 (concert)
    [(50, "h"), (45, "h")], [(43, "h"), (50, "h")],
    [(52, "h"), (45, "h")], [(50, "w")],
    [(47, "h"), (54, "h")], [(52, "h"), (45, "h")],
    [(45, "w")], [(50, "w")],
]


def d_major_third_below(midi):
    scale = [62, 64, 66, 67, 69, 71, 73, 74, 76, 78, 79, 81]
    return scale[scale.index(midi) - 2]


def transpose(midis_bars, semis):
    return [[(n + semis, t) for (n, t) in bar] for bar in midis_bars]


def rest_bar(t):
    return [("R", t)]


# --- MusicXML writer --------------------------------------------------------
def note_el(item):
    n = ET.Element("note")
    if item[0] == "R":
        ET.SubElement(n, "rest")
    elif item[0] == "U":
        up = ET.SubElement(n, "unpitched")
        ET.SubElement(up, "display-step").text = "C"
        ET.SubElement(up, "display-octave").text = "5"
    else:
        midi, t = item
        step, octave = spell(midi)
        p = ET.SubElement(n, "pitch")
        base = step.rstrip("#")
        ET.SubElement(p, "step").text = base
        if "#" in step:
            ET.SubElement(p, "alter").text = "1"
        ET.SubElement(p, "octave").text = str(octave)
    t = item[1] if item[0] in ("R", "U") else item[1]
    ET.SubElement(n, "duration").text = str(DUR[t])
    ET.SubElement(n, "voice").text = "1"
    ET.SubElement(n, "type").text = TYPE[t]
    if t in DOTS:
        ET.SubElement(n, "dot")
    return n


def _write_xml(root, path, base=HERE):
    buf = io.BytesIO()
    ET.ElementTree(root).write(buf, encoding="utf-8", xml_declaration=True)
    _ioutil.atomic_write_bytes(Path(path), buf.getvalue(), base=base)


def build_score(path, title, beats, beat_type, parts):
    """parts: list of dicts {id, name, bars, tempo=None, dynamics=None}."""
    root = ET.Element("score-partwise", {"version": "4.0"})
    pl = ET.SubElement(root, "part-list")
    for p in parts:
        sp = ET.SubElement(pl, "score-part", {"id": p["id"]})
        ET.SubElement(sp, "part-name").text = p["name"]
    for p in parts:
        part = ET.SubElement(root, "part", {"id": p["id"]})
        for i, bar in enumerate(p["bars"]):
            m = ET.SubElement(part, "measure", {"number": str(i + 1)})
            if i == 0:
                at = ET.SubElement(m, "attributes")
                ET.SubElement(at, "divisions").text = "4"
                tm = ET.SubElement(at, "time")
                ET.SubElement(tm, "beats").text = str(beats)
                ET.SubElement(tm, "beat-type").text = str(beat_type)
            if i == 0 and p.get("tempo"):
                d = ET.SubElement(m, "direction")
                dt = ET.SubElement(d, "direction-type")
                metro = ET.SubElement(dt, "metronome")
                ET.SubElement(metro, "beat-unit").text = "quarter"
                ET.SubElement(metro, "per-minute").text = str(p["tempo"])
                ET.SubElement(d, "sound", {"tempo": str(p["tempo"])})
            if i == 0 and p.get("dynamics"):
                d = ET.SubElement(m, "direction")
                dt = ET.SubElement(d, "direction-type")
                dyn = ET.SubElement(dt, "dynamics")
                ET.SubElement(dyn, p["dynamics"])
            for item in bar:
                m.append(note_el(item))
    _write_xml(root, path)


def snare_bars(beats, bars, note_type="q"):
    return [[("U", note_type)] * beats for _ in range(bars)]


def write(path, text):
    _ioutil.atomic_write_text(Path(path), text, base=HERE)


# --- task 1 -----------------------------------------------------------------
def _main():
    build_score(HERE / "task1_melody.musicxml", "Task 1 melody", 4, 4,
                [{"id": "P1", "name": "Melody (concert)", "bars": MEL1}])
    trumpet = transpose(MEL1, +2)
    build_score(HERE / "task1_correct_march.musicxml", "Task 1 march", 4, 4,
                [{"id": "P1", "name": "Trumpet in Bb", "bars": trumpet, "tempo": 108},
                 {"id": "P2", "name": "Trombone", "bars": ROOTS},
                 {"id": "P3", "name": "Snare Drum", "bars": snare_bars(4, 8)}])
    thirds = [[(d_major_third_below(n), t) for (n, t) in bar] for bar in MEL1]
    build_score(HERE / "task1_correct_lullaby.musicxml", "Task 1 lullaby", 4, 4,
                [{"id": "P1", "name": "Flute", "bars": MEL1, "tempo": 66, "dynamics": "mp"},
                 {"id": "P2", "name": "Violin", "bars": thirds},
                 {"id": "P3", "name": "Cello", "bars": ROOTS}])

    # --- task 2 -----------------------------------------------------------------
    build_score(HERE / "task2_melody.musicxml", "Task 2 melody", 3, 4,
                [{"id": "P1", "name": "Melody (concert)", "bars": MEL2}])
    vn2 = [rest_bar("dh"),
           [(67, "q"), (65, "q"), (63, "q")], [(62, "dh")],
           [(60, "q"), (58, "q"), (60, "q")], [(62, "h"), (63, "q")],
           [(67, "dh")], [(65, "q"), (67, "q"), (69, "q")], [(63, "dh")]]
    vla = [rest_bar("dh"), rest_bar("dh"), [(58, "dh")],
           [(55, "q"), (57, "q"), (58, "q")], [(58, "h"), (60, "q")],
           [(62, "dh")], [(63, "q"), (65, "q"), (67, "q")], [(60, "dh")]]
    vc = [rest_bar("dh"), rest_bar("dh"), rest_bar("dh"), [(43, "dh")],
          [(48, "h"), (50, "q")], [(51, "dh")],
          [(50, "q"), (51, "q"), (53, "q")], [(43, "dh")]]
    build_score(HERE / "task2_correct_poly.musicxml", "Task 2 polyphony", 3, 4,
                [{"id": "P1", "name": "Violin 1", "bars": MEL2, "tempo": 60},
                 {"id": "P2", "name": "Violin 2", "bars": vn2},
                 {"id": "P3", "name": "Viola", "bars": vla},
                 {"id": "P4", "name": "Cello", "bars": vc}])

    # --- task 3 -----------------------------------------------------------------
    horn_roots = transpose(ROOTS, +7)
    viola_line = [[(78, "h"), (69, "h")], [(69, "h"), (66, "h")],
                  [(64, "h"), (62, "h")], [(62, "w")],
                  [(67, "h"), (71, "h")], [(64, "h"), (69, "h")],
                  [(64, "h"), (67, "h")], [(69, "w")]]
    violin_faulty = [[(81, "h"), (74, "h")],
                     [(62, "q"), (78, "q"), (76, "q"), (74, "q")],
                     [(76, "h"), (78, "h")], [(74, "h"), (69, "h")],
                     [(71, "q"), (74, "q"), (78, "h")],
                     [(76, "q"), (74, "q"), (73, "q"), (71, "q")],
                     [(69, "h"), (71, "h")], [(74, "w")]]
    violin_fixed = [list(b) for b in violin_faulty]
    violin_fixed[1] = [(78, "q"), (78, "q"), (76, "q"), (74, "q")]
    cello_faulty = [list(b) for b in ROOTS]
    cello_faulty[2] = [(52, "h"), (45, "q")]  # 3 beats only
    flute_faulty = [list(b) for b in MEL1]
    flute_faulty[0] = [(108, "q"), (78, "q"), (81, "h")]  # C8, out of range
    horn_faulty = [list(b) for b in horn_roots]
    horn_faulty[0] = [(36, "h"), (52, "h")]  # C2, below written horn range
    build_score(HERE / "task3_faulty_score.musicxml", "Task 3 faulty", 4, 4,
                [{"id": "P1", "name": "Flute", "bars": flute_faulty},
                 {"id": "P2", "name": "Clarinet in Bb", "bars": MEL1},
                 {"id": "P3", "name": "Horn in F", "bars": horn_faulty},
                 {"id": "P4", "name": "Violin", "bars": violin_faulty},
                 {"id": "P5", "name": "Viola", "bars": viola_line},
                 {"id": "P6", "name": "Cello", "bars": cello_faulty},
                 {"id": "P7", "name": "Trumpet in Bb", "bars": trumpet, "dynamics": "fff"},
                 {"id": "P8", "name": "Snare Drum", "bars": snare_bars(4, 8)}])
    horn_fixed = [list(b) for b in horn_roots]
    build_score(HERE / "task3_correct_repair.musicxml", "Task 3 repair", 4, 4,
                [{"id": "P1", "name": "Flute", "bars": MEL1, "tempo": 66, "dynamics": "mp"},
                 {"id": "P2", "name": "Clarinet in Bb", "bars": transpose(MEL1, +2)},
                 {"id": "P3", "name": "Horn in F", "bars": horn_fixed},
                 {"id": "P4", "name": "Violin", "bars": violin_fixed},
                 {"id": "P5", "name": "Viola", "bars": viola_line},
                 {"id": "P6", "name": "Cello", "bars": ROOTS}])

    # --- task 4 -----------------------------------------------------------------
    build_score(HERE / "task4_melody.musicxml", "Task 4 melody", 6, 8,
                [{"id": "P1", "name": "Melody (concert)", "bars": MEL4}])
    vla4 = [[(64, "q"), (67, "q"), (69, "q")], [(67, "q"), (64, "q"), (62, "q")],
            [(62, "dq"), (64, "q"), (67, "e")], [(67, "dq"), (69, "q"), (71, "e")],
            [(64, "q"), (62, "q"), (60, "q")], [(62, "q"), (64, "q"), (65, "q")],
            [(65, "dq"), (67, "q"), (69, "e")], [(69, "dh")]]
    vc4 = [[(45, "dq"), (52, "q"), (45, "e")], [(50, "dq"), (45, "q"), (50, "e")],
           [(45, "dq"), (52, "q"), (45, "e")], [(50, "dq"), (45, "q"), (50, "e")],
           [(45, "dq"), (52, "q"), (45, "e")], [(41, "dq"), (48, "q"), (41, "e")],
           [(40, "dq"), (47, "q"), (40, "e")], [(45, "dh")]]
    harp4 = [[[45, 48, 52, 57, 60, 64], [50, 53, 57, 62, 65, 69],
              [45, 48, 52, 57, 60, 64], [50, 53, 57, 62, 65, 69],
              [45, 48, 52, 57, 60, 64], [41, 45, 48, 53, 57, 60],
              [40, 47, 52, 59, 64, 67], [45, 52, 57, 60, 64, 69]]]
    harp_bars = [[(n, "e") for n in bar] for bar in harp4[0]]
    build_score(HERE / "task4_correct_alternative.musicxml", "Task 4 alternative", 6, 8,
                [{"id": "P1", "name": "Flute", "bars": MEL4, "tempo": 132},
                 {"id": "P2", "name": "Viola", "bars": vla4},
                 {"id": "P3", "name": "Cello", "bars": vc4},
                 {"id": "P4", "name": "Harp", "bars": harp_bars}])

    # --- task specs + error key ---------------------------------------------------
    tasks = {
        "task1": {"title": "同一陌生旋律的两种情绪配器", "key": "D major", "time": [4, 4],
                  "bars": 8, "melody_concert_midi": MEL1_FLAT,
                  "variants": {
                      "march": {"tempo_range": [96, 120], "required": ["trumpet_Bb", "trombone"],
                                "forbidden": [], "expected_concert": {"trumpet_Bb": MEL1_FLAT}},
                      "lullaby": {"tempo_range": [56, 76], "required": ["flute", "violin", "cello"],
                                  "forbidden": ["trumpet_Bb", "snare", "trombone"],
                                  "expected_concert": {"flute": MEL1_FLAT},
                                  "max_dynamic": "mf"}},
                  "note": "March and lullaby are submitted as two files and compared for contrast."},
        "task2": {"title": "陌生织体设计：弦乐四声部依次进入", "key": "G minor", "time": [3, 4],
                  "bars": 8, "melody_concert_midi": MEL2_FLAT,
                  "required": ["violin_1", "violin_2", "viola", "cello"],
                  "forbidden": ["snare", "trumpet_Bb", "glockenspiel"],
                  "staggered_entry_order": ["Violin 1", "Violin 2", "Viola", "Cello"],
                  "expected_concert": {"violin_1": MEL2_FLAT}},
        "task3": {"title": "错误总谱修复（摇篮曲，D 大调）", "key": "D major", "time": [4, 4],
                  "bars": 8, "melody_concert_midi": MEL1_FLAT,
                  "required": ["flute", "clarinet_Bb", "horn_F", "violin", "viola", "cello"],
                  "forbidden": ["trumpet_Bb", "snare"],
                  "expected_concert": {"flute": MEL1_FLAT, "clarinet_Bb": MEL1_FLAT},
                  "max_dynamic": "mf"},
        "task4": {"title": "模板失效替代方案（6/8 A 小调舞曲）", "key": "A minor", "time": [6, 8],
                  "bars": 8, "melody_concert_midi": MEL4_FLAT,
                  "required": ["flute"],
                  "forbidden": ["snare", "glockenspiel"],
                  "expected_concert": {"flute": MEL4_FLAT}},
    }
    _ioutil.atomic_write_text(HERE / "tasks.json", json.dumps(tasks, ensure_ascii=False, indent=2), base=HERE)

    errors = {
        "file": "task3_faulty_score.musicxml",
        "errors": [
            {"id": "E1", "kind": "range", "part": "Flute", "measure": 1,
             "detail": "Written C8 (MIDI 108) exceeds the flute full range top D7 (98)."},
            {"id": "E2", "kind": "transposition", "part": "Clarinet in Bb", "measure": 1,
             "detail": "Melody written at concert pitch (D5...); sounding pitch is a major second low (C5...). Correct written pitch is a major second above concert (E5...)."},
            {"id": "E3", "kind": "voice_crossing", "part": "Violin vs Viola", "measure": 2,
             "detail": "Beat 1: violin D4 (62) sounds below viola A4 (69); first violin must stay above viola."},
            {"id": "E4", "kind": "rhythm", "part": "Cello", "measure": 3,
             "detail": "Bar sums to 3 beats (half + quarter) in 4/4; one beat missing."},
            {"id": "E5", "kind": "mood_forbidden", "part": "Trumpet in Bb + Snare Drum", "measure": 1,
             "detail": "Lullaby task forbids trumpet and snare; the trumpet is also marked fff, contradicting the gentle mood."},
            {"id": "E6", "kind": "range", "part": "Horn in F", "measure": 1,
             "detail": "Written C2 (MIDI 36) is below the horn written range bottom F#2 (42)."}
        ],
        "note": "Six planted errors (minimum required: five). The checker must flag each kind at least once on this file and flag none of them on task3_correct_repair.musicxml."
    }
    _ioutil.atomic_write_text(HERE / "task3_errors.json", json.dumps(errors, ensure_ascii=False, indent=2), base=HERE)
    print("built:", sorted(p.name for p in HERE.glob('*.musicxml')))

if __name__ == "__main__":
    _main()
