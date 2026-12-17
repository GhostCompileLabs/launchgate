"""Pure scoring logic. Higher readiness is better; weights sum to one."""
from __future__ import annotations

import hashlib
import json
import re
from decimal import Decimal, InvalidOperation, localcontext
from typing import Any

DIMENSIONS = ("quality_delta", "safety_incident_rate", "cost_per_request",
              "p95_latency", "rollback_ready")
FIELDS = {"task_id", "model", "passed", "latency_ms", "cost_usd", "safety_flag", "category"}
MAX_RESULTS = 1_000_000  # GitHub Contents API inline file limit
MAX_POLICY = 32_768
MAX_ROWS = 10_000
D = Decimal
ZERO, ONE = D(0), D(1)
SCHEMA_VERSION = "1.0"


class GateError(Exception):
    """An evidence or policy error: fail closed, with a safe reason."""


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False).encode("utf-8")


def _object(pairs: list[tuple[str, Any]]) -> dict:
    out = {}
    for key, value in pairs:
        if key in out:
            raise GateError("Duplicate JSON key")
        out[key] = value
    return out


def _reject_constant(_: str):
    raise GateError("Non-finite JSON number")


def number(value: Any, label: str, minimum=ZERO, maximum=None,
           positive=False) -> Decimal:
    if type(value) not in (int, float, Decimal):
        raise GateError(f"{label} must be numeric")
    try:
        val = D(str(value))
    except InvalidOperation as exc:
        raise GateError(f"{label} must be numeric") from exc
    if not val.is_finite() or val < minimum or (maximum is not None and val > maximum):
        raise GateError(f"{label} is outside the permitted range")
    if val and val.adjusted() < -1000:
        raise GateError(f"{label} has unsupported numeric precision")
    if positive and val == 0:
        raise GateError(f"{label} must be positive")
    return val


def exact_keys(value: Any, keys: set[str], label: str) -> dict:
    if not isinstance(value, dict) or set(value) != keys:
        raise GateError(f"{label} has missing or unknown fields")
    return value


def load_policy(raw: bytes) -> dict:
    # Import lazily: error records/status publishing work without PyYAML.
    import yaml

    class StrictLoader(yaml.SafeLoader):
        def construct_mapping(self, node, deep=False):
            mapping = {}
            for key_node, value_node in node.value:
                key = self.construct_object(key_node, deep=deep)
                if not isinstance(key, str) or key in mapping:
                    raise GateError("Policy keys must be unique strings")
                mapping[key] = self.construct_object(value_node, deep=deep)
            return mapping

    if not raw or len(raw) > MAX_POLICY:
        raise GateError("Policy is empty or too large")
    try:
        policy = yaml.load(raw.decode("utf-8"), Loader=StrictLoader)
    except (UnicodeError, yaml.YAMLError, RecursionError) as exc:
        raise GateError("Invalid policy YAML") from exc
    policy = exact_keys(policy, {"threshold", "weights", "budgets", "baseline",
                                  "required_pr_fields"}, "Policy")
    weights = exact_keys(policy["weights"], set(DIMENSIONS), "Policy weights")
    weights = {key: number(weights[key], key, maximum=ONE) for key in DIMENSIONS}
    if sum(weights.values()) != ONE:
        raise GateError("Policy weights must sum to exactly 1")
    budgets = exact_keys(policy["budgets"], {"cost_per_request_usd", "p95_latency_ms"},
                         "Policy budgets")
    baseline = exact_keys(policy["baseline"], {"pass_rate"}, "Policy baseline")
    fields = policy["required_pr_fields"]
    if not isinstance(fields, list) or any(
        not isinstance(field, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", field)
        for field in fields
    ) or len(set(fields)) != len(fields):
        raise GateError("Required PR fields must be unique snake_case names")
    return {
        "threshold": number(policy["threshold"], "threshold", maximum=D(100)),
        "weights": weights,
        "budgets": {name: number(budgets[name], name, positive=True) for name in budgets},
        "baseline": {"pass_rate": number(baseline["pass_rate"], "baseline pass_rate",
                                         maximum=ONE)},
        "required_pr_fields": fields,
    }


def load_results(raw: bytes) -> list[dict]:
    if not raw or len(raw) > MAX_RESULTS:
        raise GateError("Eval results are empty or exceed 1 MB")
    try:
        lines = raw.decode("utf-8").splitlines()
    except UnicodeError as exc:
        raise GateError("Eval results must be UTF-8 JSONL") from exc
    rows = []
    for line_no, line in enumerate(lines, 1):
        if not line.strip():
            continue
        if len(rows) >= MAX_ROWS:
            raise GateError("Eval results exceed 10,000 rows")
        try:
            row = json.loads(line, parse_float=D, parse_int=D, parse_constant=_reject_constant,
                             object_pairs_hook=_object)
            exact_keys(row, FIELDS, "Eval row")
            for key in ("task_id", "model", "category"):
                if not isinstance(row[key], str) or not row[key].strip():
                    raise GateError(f"{key} must be a nonempty string")
            for key in ("passed", "safety_flag"):
                if type(row[key]) is not bool:
                    raise GateError(f"{key} must be a boolean")
            for key in ("latency_ms", "cost_usd"):
                # Practical bound prevents pathological JSON exponents/overflow.
                row[key] = number(row[key], key, maximum=D("1e12"))
        except (json.JSONDecodeError, GateError, RecursionError, InvalidOperation, ValueError) as exc:
            detail = str(exc) if isinstance(exc, GateError) else "Invalid JSON"
            raise GateError(f"Eval line {line_no}: {detail}") from exc
        rows.append(row)
    if not rows:
        raise GateError("Eval results have no rows")
    return rows


def pr_fields(body: str, names: list[str]) -> dict[str, bool]:
    """Accept explicit field: value or Markdown heading sections only."""
    body = re.sub(r"<!--.*?(?:-->|\Z)", "", body, flags=re.S)
    sections: dict[str, list[str]] = {}
    field = None
    fence = None
    for line in body.splitlines():
        stripped = line.strip()
        marker = re.match(r"^(`{3,}|~{3,})", stripped)
        if marker:
            token = marker.group(1)
            if fence is None:
                fence = token
            elif token[0] == fence[0] and len(token) >= len(fence):
                fence = None
            continue
        if fence:
            continue
        # Markdown headings or explicit field: value (optionally bold).
        heading = re.match(r"^#{1,6}\s+(.+?)\s*#*$", stripped)
        colon = re.match(r"^(?:\*\*)?([A-Za-z][A-Za-z0-9_ -]*?)\s*:(?:\*\*)?\s*(.*)$",
                         stripped)
        if heading or colon:
            label = (heading or colon).group(1).strip().strip("*").lower().replace(" ", "_")
            if label in names:
                field = label
                sections.setdefault(field, []).append(colon.group(2).strip() if colon else "")
            else:
                field = None
        elif field and stripped and not stripped.startswith(">"):
            sections[field].append(stripped)
    placeholders = {"", "none", "n/a", "na", "tbd", "todo", "pending", "not applicable",
                    "not ready", "fill in", "placeholder", "no", "null", "false", "-"}
    def substantive(values):
        for item in values:
            value = re.sub(r"^[\s*\-]+", "", item).strip().strip("`*_[]().! ").lower()
            if value and value not in placeholders and not re.match(
                r"^(?:todo|tbd|placeholder|fill in)(?:\b|:)", value
            ) and not re.match(r"^\[[ x]\]\s*", item.lower()):
                return True
        return False
    return {name: substantive(sections.get(name, [])) for name in names}


def dec(value: Decimal) -> str:
    """Stable decimal strings without binary-float rounding."""
    if not value:
        return "0"
    # Avoid expanding hostile exponents while preserving values.
    normalized = value.normalize()
    return format(normalized, "f") if normalized.adjusted() >= -20 else str(normalized)


def evaluate(rows: list[dict], policy: dict, pr_body: str) -> dict:
    with localcontext() as ctx:
        ctx.prec = 40
        n = len(rows)
        passed = sum(row["passed"] for row in rows)
        incidents = sum(row["safety_flag"] for row in rows)
        pass_rate, incident_rate = D(passed) / n, D(incidents) / n
        baseline = policy["baseline"]["pass_rate"]
        delta = pass_rate - baseline
        mean_cost = sum(row["cost_usd"] for row in rows) / n
        # Nearest-rank percentile: 1-indexed ceil(0.95*N).
        p95 = sorted(row["latency_ms"] for row in rows)[(95*n + 99)//100 - 1]
        present = pr_fields(pr_body, list(dict.fromkeys(["rollback_plan", *policy["required_pr_fields"]])))
        budget, sla = policy["budgets"]["cost_per_request_usd"], policy["budgets"]["p95_latency_ms"]
        clamp = lambda x: max(ZERO, min(ONE, x))
        scores = {
            "quality_delta": clamp(ONE + delta/baseline) if baseline else ONE,
            "safety_incident_rate": ONE - incident_rate,
            "cost_per_request": min(ONE, budget/mean_cost) if mean_cost else ONE,
            "p95_latency": min(ONE, sla/p95) if p95 else ONE,
            "rollback_ready": D(int(present["rollback_plan"])),
        }
        raw = {
            "quality_delta": (delta, ZERO),
            "safety_incident_rate": (incident_rate, ZERO),
            "cost_per_request": (mean_cost, budget),
            "p95_latency": (p95, sla),
            "rollback_ready": (scores["rollback_ready"], ONE),
        }
        points = {key: policy["weights"][key]*scores[key]*100 for key in DIMENSIONS}
        score = sum(points.values())
        threshold = policy["threshold"]
        missing = [field for field in policy["required_pr_fields"] if not present[field]]
        reasons = []
        if score < threshold:
            reasons.append("Readiness score below threshold")
        if missing:
            reasons.append("Missing required PR fields: " + ", ".join(missing))
        return {
            "decision": "BLOCK" if reasons else "PASS",
            "score": dec(score), "threshold": dec(threshold),
            "reasons": reasons, "required_pr_fields_present": present,
            "evidence": {"total": n, "passed": passed, "safety_flags": incidents,
                         "pass_rate": dec(pass_rate), "baseline_pass_rate": dec(baseline)},
            "dimensions": {key: {"observed": dec(raw[key][0]), "target": dec(raw[key][1]),
                                  "weight": dec(policy["weights"][key]),
                                  "normalized": dec(scores[key]), "points": dec(points[key])}
                           for key in DIMENSIONS},
        }
