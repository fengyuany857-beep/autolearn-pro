"""AutoLearn Pro core — model-adapter interface (R5).

The seam every model call goes through. The executor itself never calls a
model: interpretive model work is performed by the driving Muse turn, and
the executor is deterministic. Before R5 there was no seam at all — the
cost gate already named a "model-call" cost class, but no code path owned
it, and nothing stopped a future edit from hard-coding a model name into
the executor.

Two implementations ship:

  DriverModelAdapter (default)
      Represents the driving Muse turn as the model. complete() does NOT
      answer: it records the request and returns status "deferred-to-driver"
      with answer None. The executor never fakes a model answer. The model
      label comes from the run contract / checkpoint (driver-declared);
      no model name is written in core code.

  LocalTableModelAdapter (local / free)
      A deterministic local model that answers ONLY table lookups against
      the domain adapter's own tables: transposition (written + interval),
      chord spelling (pitch-class sets), range checks. Free, offline, no
      API call, cost_usd_known 0.0. Anything outside those operations
      returns "unsupported" — it never guesses.

Selection: contract field "model_adapter" == "local-table" selects the
local implementation; anything else (including absent) selects the driver
adapter. The label recorded in step results and ledgers is always the
adapter's label, so a model change is visible as a label change and the
blind retest (retest-pack) can record the score delta.
"""
from abc import ABC, abstractmethod


class ModelAdapter(ABC):
    """One model call = one complete(request) -> response dict.

    Response shape (both implementations):
        {"status": "answered-locally" | "deferred-to-driver" | "unsupported",
         "answer": <value or None>,
         "model": <label string>,
         "local": <bool>,
         "cost_usd_known": <float | None>,   # None = UNKNOWN, never 0-by-default
         "note": <human-readable>}
    """

    @property
    @abstractmethod
    def label(self):
        """Human-readable model identity, e.g. 'driver (label from run)' or
        'local-table/<domain-id>'. Never a hard-coded vendor model."""

    @abstractmethod
    def complete(self, request):
        """Answer (or explicitly defer) one model request. `request` is a
        dict with at least {"operation": ...}. Never raises for an
        unsupported operation: returns status "unsupported"."""

    def capabilities(self):
        return {"label": self.label, "calls_model_directly": False}


class DriverModelAdapter(ModelAdapter):
    """The driving Muse turn is the model. The executor records the request
    and defers: no answer is fabricated here, and no model name is assumed
    (the label is whatever the driver declared on the run)."""

    def __init__(self, model_label=None):
        self._label = model_label or "UNKNOWN (driver did not declare)"

    @property
    def label(self):
        return f"driver:{self._label}"

    def complete(self, request):
        return {"status": "deferred-to-driver", "answer": None,
                "model": self.label, "local": False, "cost_usd_known": None,
                "note": ("interpretive model work is performed by the driving "
                         "Muse turn, not by this executor; the request is "
                         "recorded, not answered here")}

    def capabilities(self):
        return {"label": self.label, "calls_model_directly": False,
                "local": False, "free_at_executor": True,
                "note": "executor-side cost is zero; the driver's own model "
                        "cost is UNKNOWN to this executor"}


class LocalTableModelAdapter(ModelAdapter):
    """Deterministic local model: answers table lookups from the domain
    adapter's own tables. Free and offline. Operations:

      {"operation": "transpose", "instrument": str, "written_note": str}
          -> concert pitch (MIDI + note name) via the adapter's
             transposition table.
      {"operation": "chord_spelling", "root": str, "quality": str}
          -> sorted pitch-class set via the adapter's chord table.
      {"operation": "range_check", "instrument": str, "note": str}
          -> {"in_range": bool, "range": [lo, hi]} via RANGES.
    """

    def __init__(self, domain_adapter, domain_id=""):
        self._adapter = domain_adapter
        self._domain_id = domain_id

    @property
    def label(self):
        return f"local-table/{self._domain_id or 'generic'}"

    def capabilities(self):
        ops = ["transpose", "chord_spelling", "range_check"]
        return {"label": self.label, "calls_model_directly": False,
                "local": True, "free": True, "operations": ops,
                "note": "deterministic table lookups only; no generation, "
                        "no network, no API key"}

    def complete(self, request):
        op = (request or {}).get("operation")
        try:
            if op == "transpose":
                a = self._adapter
                interval = a.resolve_transposition(request["instrument"])
                w = a.note_to_midi(request["written_note"])
                if interval is None or w is None:
                    return {"status": "unsupported", "answer": None,
                            "model": self.label, "local": True,
                            "cost_usd_known": 0.0,
                            "note": f"unknown instrument/note: {request.get('instrument')} {request.get('written_note')}"}
                concert = w + interval
                return {"status": "answered-locally",
                        "answer": {"concert_midi": concert,
                                   "concert_note": a.midi_to_note(concert),
                                   "interval_semitones": interval},
                        "model": self.label, "local": True,
                        "cost_usd_known": 0.0,
                        "note": "derived from the adapter transposition table"}
            if op == "chord_spelling":
                pcs = self._adapter.chord_pcs(request["root"], request["quality"])
                if pcs is None:
                    return {"status": "unsupported", "answer": None,
                            "model": self.label, "local": True,
                            "cost_usd_known": 0.0,
                            "note": f"unknown chord quality: {request.get('quality')}"}
                return {"status": "answered-locally",
                        "answer": {"pitch_classes": pcs},
                        "model": self.label, "local": True,
                        "cost_usd_known": 0.0,
                        "note": "derived from the adapter chord table"}
            if op == "range_check":
                ranges = getattr(self._adapter, "RANGES", {}) or {}
                lo_hi = ranges.get(request["instrument"])
                m = self._adapter.note_to_midi(request["note"])
                if lo_hi is None or m is None:
                    return {"status": "unsupported", "answer": None,
                            "model": self.label, "local": True,
                            "cost_usd_known": 0.0,
                            "note": f"unknown instrument/note: {request.get('instrument')} {request.get('note')}"}
                lo, hi = lo_hi
                return {"status": "answered-locally",
                        "answer": {"in_range": bool(lo <= m <= hi),
                                   "range_midi": [lo, hi], "note_midi": m},
                        "model": self.label, "local": True,
                        "cost_usd_known": 0.0,
                        "note": "checked against the adapter range table"}
        except Exception as e:
            return {"status": "unsupported", "answer": None,
                    "model": self.label, "local": True, "cost_usd_known": 0.0,
                    "note": f"local-table error: {e}"[:200]}
        return {"status": "unsupported", "answer": None,
                "model": self.label, "local": True, "cost_usd_known": 0.0,
                "note": f"unknown operation {op!r} for the local table model"}


def select_model_adapter(contract, domain_adapter, model_label=None):
    """Pick the model adapter for a run. Contract field "model_adapter":
    "local-table" -> LocalTableModelAdapter; anything else (including
    absent) -> DriverModelAdapter with the driver-declared label. No model
    name is hard-coded here: the driver label comes from the caller."""
    which = (contract or {}).get("model_adapter")
    if which == "local-table":
        return LocalTableModelAdapter(domain_adapter,
                                      (contract or {}).get("domain_id", ""))
    label = model_label or (contract or {}).get("model_label")
    return DriverModelAdapter(label)
