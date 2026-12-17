"""Content-addressed, append-only decision records."""
from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

from . import __version__
from .core import DIMENSIONS, SCHEMA_VERSION, GateError, canonical, sha256


def make_record(result: dict, inputs: dict, context: dict) -> dict:
    payload = {"schema_version": SCHEMA_VERSION, "gate_version": __version__,
               "context": context, "inputs": inputs, **result}
    return {"decision_id": sha256(canonical(payload)), **payload}


def verify(record: dict) -> bool:
    if not isinstance(record, dict):
        return False
    payload = {key: value for key, value in record.items() if key != "decision_id"}
    return record.get("decision_id") == sha256(canonical(payload))


def blocked_error(reason: str) -> dict:
    return {"decision": "BLOCK", "score": None, "threshold": None,
            "reasons": [reason], "required_pr_fields_present": {},
            "evidence": None, "dimensions": {}}


def fmt(value: str, places=4) -> str:
    return f"{Decimal(value):.{places}f}"


def markdown(record: dict) -> str:
    score = record["score"]
    decision = record["decision"]
    lines = [f"## LaunchGate | {decision}", ""]
    if score is not None:
        lines += [f"**Readiness: {fmt(score, 2)} / 100** · Threshold: {fmt(record['threshold'], 2)}",
                  "", "| Dimension | Observed | Target | Weight | Points |",
                  "|---|---:|---:|---:|---:|"]
        for name in DIMENSIONS:
            d = record["dimensions"][name]
            observed, target = d["observed"], d["target"]
            if name in ("quality_delta", "safety_incident_rate"):
                observed, target = (f"{Decimal(v)*100:.2f}%" for v in (observed, target))
            elif name == "cost_per_request":
                observed, target = (f"${Decimal(v):.6f}" for v in (observed, target))
            elif name == "p95_latency":
                observed, target = (f"{fmt(v, 2)} ms" for v in (observed, target))
            else:
                observed, target = ("present" if observed == "1" else "missing", "present")
            lines.append(f"| {name} | {observed} | {target} | {Decimal(d['weight'])*100:.0f}% | {fmt(d['points'], 2)} |")
        e = record["evidence"]
        lines += ["", f"Evidence: {e['passed']}/{e['total']} passed; {e['safety_flags']} safety flags; "
                  f"baseline {Decimal(e['baseline_pass_rate'])*100:.2f}%.",
                  "Threshold comparison uses the unrounded score."]
    else:
        lines += ["**No valid readiness score. Gate closed.**"]
    if record["reasons"]:
        lines.extend(["", "Reasons:", *[f"- {reason}" for reason in record["reasons"]]])
    context = record["context"]
    lines += ["", f"Decision ID (SHA-256): `{record['decision_id']}`"]
    if context.get("head_sha"):
        lines.append(f"PR head: `{context['head_sha']}`")
    for name, digest in record["inputs"].items():
        if digest is not None:
            lines.append(f"- {name}: `{digest}`")
    lines += ["", "A new decision record is appended per run; previous comments are not edited.",
              "Download the run's decision artifact to verify the ID. A rollback field checks documentation, not execution.",
              ""]
    return "\n".join(lines)


def write_record(directory: Path, record: dict) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "decision.json").open("x", encoding="utf-8") as file:
        json.dump(record, file, indent=2, sort_keys=True, ensure_ascii=True, allow_nan=False)
        file.write("\n")
    with (directory / "decision.md").open("x", encoding="utf-8") as file:
        file.write(markdown(record))


def read_record(directory: Path) -> dict:
    try:
        record = json.loads((directory / "decision.json").read_text(encoding="utf-8"))
        if not verify(record):
            raise GateError("Decision record digest mismatch")
        return record
    except (OSError, ValueError, TypeError) as exc:
        raise GateError("Decision record unavailable or invalid") from exc
