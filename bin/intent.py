#!/usr/bin/env python3
"""AutoLearn Pro R7 group C — intent CLI (new file, no shared files touched).

Usage:
  python3 bin/intent.py generate --intent "学习这个视频，学透它" \
      --material https://www.youtube.com/watch?v=dJ-mUPY7FDk \
      --contract-id LEARN-R7C-VIDEO-001 --out contracts/LEARN-R7C-VIDEO-001.json
  python3 bin/intent.py identify --intent "..." --material <ref>

`generate` writes one contract JSON (DRAFT) and prints the domain
identification rationale as JSON. Activation is a separate, explicit
step (`autolearn validate` then `autolearn create-run`); this CLI never
creates a run, never spends anything, and never writes to a domain.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import firstrun as _firstrun
from core import intent as intent_api
from core import ioutil as _ioutil


def resolve_out_path(out, base=None):
    """Resolve --out for `generate` against the workspace boundary (RC1-A).

    Relative paths resolve under the workspace root, never the cwd;
    absolute paths are used as given (an explicit user choice). A relative
    path that escapes the workspace (e.g. ../outside.json) is refused
    with ValueError and nothing is written.
    """
    root = Path(base).resolve() if base is not None else intent_api.BASE.resolve()
    p = Path(out).expanduser()
    if p.is_absolute():
        return p
    target = (root / p).resolve()
    if target != root and root not in target.parents:
        raise ValueError(f"--out {out!r} escapes the workspace {root}")
    return target


def cmd_generate(args) -> int:
    if getattr(args, "workspace", None):
        # Same workspace selection as bin/autolearn.py --workspace; rebind
        # the intent module globals set_base() does not reach (RC1-A).
        _ioutil.set_base(args.workspace)
        intent_api.BASE = _ioutil.BASE
        intent_api.DOMAINS_DIR = _ioutil.DOMAINS
        intent_api.SEEDS_DIR = _ioutil.SEEDS
    # RC1-GATE: generating a learning contract is a learning entry, so
    # it is gated like the executor locked commands (decision=no still
    # allows it when the required dependencies are satisfied; an
    # uninitialized workspace is refused with exit 2).
    _block = _firstrun.gate_check("intent-generate", args)
    if _block is not None:
        _code, _msg = _block
        print(json.dumps({"ok": False, "error": _msg}, ensure_ascii=False))
        return _code
    contract, ident = intent_api.generate_contract(
        args.intent, args.material, contract_id=args.contract_id)
    try:
        out = resolve_out_path(args.out)
    except ValueError as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        return 2
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(contract, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")
    print(json.dumps({
        "ok": True,
        "contract_path": str(out),
        "contract_id": contract["contract_id"],
        "domain_decision": ident["decision"],
        "domain_id": contract["domain_id"],
        "seed_ids": contract["seed_ids"],
        "fee_authorization": contract["fee_authorization"],
        "max_steps": contract["max_steps"],
        "target_level": contract["target_level"],
        "tool_allowlist": contract["tool_allowlist"],
        "rationale": ident["rationale"],
    }, ensure_ascii=False, indent=2))
    return 0


def cmd_identify(args) -> int:
    material = intent_api.detect_material(args.material)
    ident = intent_api.identify_domain(args.intent, material)
    print(json.dumps({
        "material": material,
        "decision": ident["decision"],
        "domain_id": ident["domain_id"],
        "seed_ids": ident["seed_ids"],
        "scores": {k: {"total": v["total"], "anchors": v["anchors"],
                       "unit_overlap_count": v["unit_overlap_count"],
                       "seed_match": v.get("seed_match")}
                  for k, v in ident["scores"].items()},
        "rationale": ident["rationale"],
    }, ensure_ascii=False, indent=2))
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="intent")
    sub = p.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("generate", help="intent + material -> contract JSON")
    g.add_argument("--intent", required=True)
    g.add_argument("--material", required=True)
    g.add_argument("--contract-id", default=None)
    g.add_argument("--out", required=True,
                   help="contract output path: relative paths resolve under the workspace, absolute paths are used as given; ../ escapes are refused (RC1-A)")
    g.add_argument("--workspace", default=None,
                   help="workspace root (default: $AUTOLEARN_BASE or ~/workspace/autolearn)")
    g.set_defaults(fn=cmd_generate)
    i = sub.add_parser("identify", help="show domain identification only")
    i.add_argument("--intent", required=True)
    i.add_argument("--material", required=True)
    i.set_defaults(fn=cmd_identify)
    args = p.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
