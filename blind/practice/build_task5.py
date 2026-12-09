#!/usr/bin/env python3
"""Build practice task 5 files (R5) with Python stdlib only.

Task 5: a C-minor melody (4/4, 8 bars, chromatic B natural in bar 6,
range G4-Ab5) orchestrated in three variants, plus two negative-control
scores that demonstrate mechanically why two candidate templates fail:
  task5M: melody on piccolo (+ glockenspiel doubling) -- written notes
          fall below both instruments' written ranges.
  task5N: melody on tuba -- top note Ab5 is 15 semitones above the tuba's
          sounding top F4.

Generates MusicXML (xml.etree) for:
  task5_melody, task5_correct_dramatic, task5_correct_tender,
  task5_correct_alternative, task5_templateM_piccolo, task5_templateN_tuba
Durations use divisions=4 (quarter=4, eighth=2, half=8, whole=16).
Run: python3 blind/practice/build_task5.py
The task specs (task5 / task5M / task5N) live in blind/practice/tasks.json.
"""
import io
import json
import sys
from pathlib import Path
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from core import ioutil as _ioutil  # noqa: E402

HERE = Path(__file__).resolve().parent

DUR = {"e": 2, "q": 4, "h": 8, "w": 16}
TYPE = {"e": "eighth", "q": "quarter", "h": "half", "w": "whole"}
SHARP = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def spell(midi):
    return SHARP[midi % 12], midi // 12 - 1


# --- melody: C minor, 4/4, 8 bars -------------------------------------------
MEL5 = [
    [(72, "q"), (75, "q"), (79, "h")],
    [(80, "q"), (79, "q"), (77, "q"), (75, "q")],
    [(74, "h"), (75, "h")],
    [(72, "h"), (67, "h")],
    [(70, "q"), (72, "q"), (75, "h")],
    [(77, "q"), (75, "q"), (74, "q"), (71, "q")],
    [(72, "h"), (74, "h")],
    [(72, "w")],
]
MEL5_FLAT = [n for bar in MEL5 for (n, _t) in bar]

# C natural minor scale (pitch classes) for the third-below harmony.
SCALE_PCS = [0, 2, 3, 5, 7, 8, 10]


def third_below(midi):
    """Two scale degrees down in C natural minor. The chromatic B4 (71,
    the raised leading tone) is not in the scale; harmonise it with G4,
    the dominant root's third below the leading tone's resolution."""
    if midi == 71:
        return 67
    scale = [12 * o + pc for o in range(3, 8) for pc in SCALE_PCS]
    scale = [n for n in scale if 48 <= n <= 96]
    idx = scale.index(midi)
    return scale[idx - 2]


THIRDS = [[(third_below(n), t) for (n, t) in bar] for bar in MEL5]

ROOTS5 = [  # C-minor bass roots (concert), half notes
    [(48, "h"), (43, "h")], [(44, "h"), (43, "h")],
    [(41, "h"), (43, "h")], [(48, "w")],
    [(51, "h"), (46, "h")], [(41, "h"), (43, "h")],
    [(48, "h"), (43, "h")], [(48, "w")],
]
TIMPANI5 = [[(r, "q")] * 4 for r in (48, 44, 41, 48, 51, 41, 48, 48)]

HARP5 = [  # 8 eighth-note arpeggios per bar (chord tones)
    [(48, "e"), (51, "e"), (55, "e"), (60, "e"), (63, "e"), (67, "e"), (72, "e"), (75, "e")],
    [(44, "e"), (48, "e"), (51, "e"), (56, "e"), (60, "e"), (63, "e"), (68, "e"), (72, "e")],
    [(41, "e"), (44, "e"), (48, "e"), (53, "e"), (56, "e"), (60, "e"), (65, "e"), (68, "e")],
    [(48, "e"), (43, "e"), (51, "e"), (55, "e"), (60, "e"), (67, "e"), (63, "e"), (72, "e")],
    [(51, "e"), (55, "e"), (58, "e"), (63, "e"), (67, "e"), (70, "e"), (75, "e"), (79, "e")],
    [(43, "e"), (47, "e"), (50, "e"), (55, "e"), (59, "e"), (62, "e"), (67, "e"), (71, "e")],
    [(48, "e"), (51, "e"), (55, "e"), (60, "e"), (63, "e"), (67, "e"), (72, "e"), (74, "e")],
    [(48, "e"), (51, "e"), (55, "e"), (60, "e"), (63, "e"), (67, "e"), (72, "e"), (75, "e")],
]
HORN5 = [  # written = concert + 7 (horn in F), half notes
    [(67, "h"), (70, "h")], [(63, "h"), (67, "h")],
    [(60, "h"), (63, "h")], [(67, "w")],
    [(70, "h"), (62, "h")], [(62, "h"), (66, "h")],
    [(67, "h"), (62, "h")], [(67, "w")],
]


def transpose(midis_bars, semis):
    return [[(n + semis, t) for (n, t) in bar] for bar in midis_bars]


def note_el(item):
    n = ET.Element("note")
    midi, t = item
    step, octave = spell(midi)
    p = ET.SubElement(n, "pitch")
    ET.SubElement(p, "step").text = step.rstrip("#")
    if "#" in step:
        ET.SubElement(p, "alter").text = "1"
    ET.SubElement(p, "octave").text = str(octave)
    ET.SubElement(n, "duration").text = str(DUR[t])
    ET.SubElement(n, "voice").text = "1"
    ET.SubElement(n, "type").text = TYPE[t]
    return n


def _write_xml(root, path, base=HERE):
    buf = io.BytesIO()
    ET.ElementTree(root).write(buf, encoding="utf-8", xml_declaration=True)
    _ioutil.atomic_write_bytes(Path(path), buf.getvalue(), base=base)


def build_score(path, beats, beat_type, parts):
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


def _main():
    build_score(HERE / "task5_melody.musicxml", 4, 4,
                [{"id": "P1", "name": "Melody (concert)", "bars": MEL5}])
    build_score(HERE / "task5_correct_dramatic.musicxml", 4, 4,
                [{"id": "P1", "name": "Trumpet in Bb", "bars": transpose(MEL5, +2),
                  "tempo": 112, "dynamics": "f"},
                 {"id": "P2", "name": "Trombone", "bars": ROOTS5},
                 {"id": "P3", "name": "Timpani", "bars": TIMPANI5}])
    build_score(HERE / "task5_correct_tender.musicxml", 4, 4,
                [{"id": "P1", "name": "Flute", "bars": MEL5,
                  "tempo": 60, "dynamics": "mp"},
                 {"id": "P2", "name": "Violin", "bars": THIRDS},
                 {"id": "P3", "name": "Cello", "bars": ROOTS5},
                 {"id": "P4", "name": "Harp", "bars": HARP5}])
    violin_high = transpose(THIRDS, +12)
    build_score(HERE / "task5_correct_alternative.musicxml", 4, 4,
                [{"id": "P1", "name": "Viola", "bars": MEL5,
                  "tempo": 80, "dynamics": "mp"},
                 {"id": "P2", "name": "Violin", "bars": violin_high},
                 {"id": "P3", "name": "Cello", "bars": ROOTS5},
                 {"id": "P4", "name": "Horn in F", "bars": HORN5}])
    build_score(HERE / "task5_templateM_piccolo.musicxml", 4, 4,
                [{"id": "P1", "name": "Piccolo", "bars": transpose(MEL5, -12)},
                 {"id": "P2", "name": "Glockenspiel", "bars": transpose(MEL5, -24)}])
    build_score(HERE / "task5_templateN_tuba.musicxml", 4, 4,
                [{"id": "P1", "name": "Tuba", "bars": MEL5},
                 {"id": "P2", "name": "Trombone", "bars": ROOTS5}])

    print("melody flat:", MEL5_FLAT)
    print("thirds flat:", [n for bar in THIRDS for (n, _t) in bar])
    print("built:", sorted(p.name for p in HERE.glob('task5_*.musicxml')))

if __name__ == "__main__":
    _main()
