"""CLI and composite action entrypoint."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .core import GateError, evaluate, load_policy, load_results, sha256
from .record import blocked_error, make_record, read_record, write_record


def local(args):
    inputs = {"eval_sha256": None, "policy_sha256": None, "pr_body_sha256": None}
    try:
        policy_raw = args.policy.read_bytes()
        inputs["policy_sha256"] = sha256(policy_raw)
        results_raw = args.results.read_bytes()
        inputs["eval_sha256"] = sha256(results_raw)
        body_raw = args.pr_body.read_bytes()
        inputs["pr_body_sha256"] = sha256(body_raw)
        result = evaluate(load_results(results_raw), load_policy(policy_raw), body_raw.decode("utf-8"))
    except GateError as exc:
        result = blocked_error(str(exc))
    except (OSError, UnicodeError):
        result = blocked_error("An input file is unreadable or not UTF-8")
    record = make_record(result, inputs, {"mode": "local"})
    write_record(args.output, record)
    print(f"{record['decision']} | score={record['score']} | threshold={record['threshold']} | id={record['decision_id']}")
    return 0 if record["decision"] == "PASS" else 1


def main(argv=None):
    parser = argparse.ArgumentParser(prog="launchgate")
    sub = parser.add_subparsers(dest="command", required=True)
    local_parser = sub.add_parser("evaluate", help="Evaluate local JSONL and policy")
    for name in ("results", "policy", "pr-body", "output"):
        local_parser.add_argument("--" + name, type=Path, required=True)
    verify_parser = sub.add_parser("verify", help="Verify a decision.json digest")
    verify_parser.add_argument("directory", type=Path)
    sub.add_parser("github-pending")
    gh_eval = sub.add_parser("github-evaluate")
    gh_eval.add_argument("--output", type=Path, required=True)
    gh_publish = sub.add_parser("github-publish")
    gh_publish.add_argument("--output", type=Path, required=True)
    gh_publish.add_argument("--artifact-outcome", required=True)
    gh_publish.add_argument("--evaluate-outcome", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "evaluate":
            return local(args)
        if args.command == "verify":
            record = read_record(args.directory)
            print(f"Verified decision ID: {record['decision_id']}")
            return 0
        from . import github
        if args.command == "github-pending":
            github.pending()
            return 0
        if args.command == "github-evaluate":
            github.evaluate_pr(args.output)
            return 0
        return github.publish(args.output, args.artifact_outcome == "success",
                              args.evaluate_outcome == "success")
    except GateError as exc:
        print(f"LaunchGate BLOCK: {exc}", file=sys.stderr)
        return 1
    except Exception:
        print("LaunchGate BLOCK: workflow error; check trusted configuration and output paths", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
