"""Trusted GitHub PR integration; no PR code is downloaded or executed."""
from __future__ import annotations

import base64
import binascii
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .core import GateError, MAX_RESULTS, evaluate, load_policy, load_results, sha256
from .record import blocked_error, make_record, markdown, read_record, write_record

STATUS_CONTEXT = "launchgate/readiness"
_SHA = re.compile(r"[0-9a-f]{40}\Z")
_REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class GitHubAPI:
    def __init__(self):
        self.token = os.environ.get("LG_TOKEN", "")
        self.api = os.environ.get("GITHUB_API_URL", "https://api.github.com").rstrip("/")
        if not self.token or not self.api.startswith("https://"):
            raise GateError("GitHub token or API URL missing")
        self.opener = urllib.request.build_opener(NoRedirect())

    def call(self, method: str, path: str, data=None):
        headers = {"Authorization": "Bearer " + self.token, "Accept": "application/vnd.github+json",
                   "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "LaunchGate/1.0",
                   "Content-Type": "application/json"}
        req = urllib.request.Request(self.api + path, headers=headers, method=method,
                                     data=None if data is None else json.dumps(data).encode())
        try:
            with self.opener.open(req, timeout=30) as response:
                raw = response.read(5_000_001)
            if len(raw) > 5_000_000:
                raise GateError("GitHub API response too large")
            return json.loads(raw)
        except urllib.error.HTTPError as exc:
            # Do not log arbitrary response content or tokens.
            raise GateError(f"GitHub API returned HTTP {exc.code}") from exc
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            raise GateError("GitHub API request failed") from exc


def safe_repo(value):
    if not isinstance(value, str) or not _REPO.fullmatch(value):
        raise GateError("Invalid GitHub repository")
    return value


def safe_sha(value):
    if not isinstance(value, str) or not _SHA.fullmatch(value):
        raise GateError("Invalid GitHub commit SHA")
    return value


def event_context() -> dict:
    if os.environ.get("GITHUB_EVENT_NAME") != "pull_request_target":
        raise GateError("GitHub Action must run on pull_request_target")
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
    pr = event["pull_request"]
    number = pr["number"]
    if type(number) is not int or number < 1:
        raise GateError("Invalid PR number")
    repo = safe_repo(os.environ["GITHUB_REPOSITORY"])
    if safe_repo(pr["base"]["repo"]["full_name"]).lower() != repo.lower():
        raise GateError("PR base repository mismatch")
    run_id = os.environ.get("GITHUB_RUN_ID", "")
    attempt = os.environ.get("GITHUB_RUN_ATTEMPT", "")
    if not run_id.isdigit() or not attempt.isdigit():
        raise GateError("Invalid workflow run context")
    return {"repository": repo, "pr_number": number, "head_sha": safe_sha(pr["head"]["sha"]),
            "base_sha": safe_sha(pr["base"]["sha"]), "run_id": run_id, "run_attempt": attempt}


def run_url(context):
    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com").rstrip("/")
    return f"{server}/{context['repository']}/actions/runs/{context['run_id']}"


def set_status(api, context, state, description):
    return api.call("POST", f"/repos/{context['repository']}/statuses/{context['head_sha']}",
                    {"state": state, "context": STATUS_CONTEXT, "description": description[:140],
                     "target_url": run_url(context)})


def current_pr(api, context):
    pr = api.call("GET", f"/repos/{context['repository']}/pulls/{context['pr_number']}")
    if (pr.get("state") != "open" or pr["head"]["sha"] != context["head_sha"]
            or pr["base"]["sha"] != context["base_sha"]):
        raise GateError("PR head or base changed; rerun on the current revision")
    body = pr.get("body") or ""
    if not isinstance(body, str):
        raise GateError("Invalid PR body")
    return pr, body


def fetch_results(api, pr, path):
    if not path or path.startswith("/") or any(
        not part or part in (".", "..") for part in path.split("/")
    ) or len(path) > 512:
        raise GateError("Eval path must be a relative repository file path")
    # Only fetch the immutable head revision, never a branch name.
    repo = safe_repo(pr["head"]["repo"]["full_name"])
    sha = safe_sha(pr["head"]["sha"])
    quoted = urllib.parse.quote(path, safe="/")
    obj = api.call("GET", f"/repos/{repo}/contents/{quoted}?ref={sha}")
    if (not isinstance(obj, dict) or obj.get("type") != "file" or
            obj.get("encoding") != "base64" or obj.get("size", MAX_RESULTS+1) > MAX_RESULTS
            or obj.get("submodule_git_url")):
        raise GateError("Eval results must be an inline JSONL file of at most 1 MB")
    try:
        raw = base64.b64decode("".join(obj["content"].split()), validate=True)
    except (KeyError, TypeError, ValueError, binascii.Error) as exc:
        raise GateError("Invalid eval file encoding") from exc
    if len(raw) != obj.get("size") or len(raw) > MAX_RESULTS:
        raise GateError("Eval file size mismatch")
    return raw


def policy_bytes(path):
    workspace = Path(os.environ["GITHUB_WORKSPACE"]).resolve()
    candidate = (workspace / path).resolve()
    if not candidate.is_relative_to(workspace):
        raise GateError("Policy path must stay in the trusted base checkout")
    try:
        return candidate.read_bytes()
    except OSError as exc:
        raise GateError("Trusted policy file unavailable") from exc


def pending():
    context = event_context()
    set_status(GitHubAPI(), context, "pending", "Evaluating launch evidence")


def evaluate_pr(directory: Path):
    context = event_context()
    inputs = {"eval_sha256": None, "policy_sha256": None, "pr_body_sha256": None}
    try:
        api = GitHubAPI()
        pr, body = current_pr(api, context)
        inputs["pr_body_sha256"] = sha256(body.encode())
        policy_raw = policy_bytes(os.environ["LG_POLICY"])
        inputs["policy_sha256"] = sha256(policy_raw)
        policy = load_policy(policy_raw)
        results_raw = fetch_results(api, pr, os.environ["LG_RESULTS"])
        inputs["eval_sha256"] = sha256(results_raw)
        result = evaluate(load_results(results_raw), policy, body)
    except GateError as exc:
        result = blocked_error(str(exc))
    except Exception:
        result = blocked_error("Unexpected evaluation error; inspect the trusted workflow")
    record = make_record(result, inputs, context)
    write_record(directory, record)
    print(f"LaunchGate: {record['decision']} | Decision ID: {record['decision_id']}")


def publish(directory: Path, artifact_uploaded: bool, evaluated: bool) -> int:
    context = event_context()
    api = GitHubAPI()
    failed_reason = None
    record = None
    try:
        if not evaluated:
            raise GateError("Evaluation workflow did not complete")
        record = read_record(directory)
        if record["context"] != context:
            raise GateError("Decision record belongs to a different workflow run")
        # Never publish an old PR body as a current approval.
        _, body = current_pr(api, context)
        if record["decision"] == "PASS" and sha256(body.encode()) != record["inputs"]["pr_body_sha256"]:
            raise GateError("PR body changed during evaluation; rerun required")
        if not artifact_uploaded:
            raise GateError("Decision artifact upload failed")
    except GateError as exc:
        failed_reason = str(exc)

    if record is None:
        record = make_record(blocked_error(failed_reason or "Missing decision record"),
                             {"eval_sha256": None, "policy_sha256": None, "pr_body_sha256": None},
                             context)
    comment = markdown(record)
    if failed_reason:
        comment = ("## LaunchGate | BLOCK (publication incomplete)\n\n"
                   f"**Gate closed:** {failed_reason}.\n\n"
                   "The evaluation record below is historical and is not a merge approval.\n\n"
                   + comment)
    comment += f"\nWorkflow run: {run_url(context)}\n"
    try:
        api.call("POST", f"/repos/{context['repository']}/issues/{context['pr_number']}/comments",
                 {"body": comment})
    except GateError:
        set_status(api, context, "error", "Decision comment could not be published")
        print("LaunchGate: BLOCK (comment publication failed)")
        return 1

    # Status success is published only after the record artifact and comment succeed.
    passed = failed_reason is None and record["decision"] == "PASS"
    if passed:
        try:
            _, fresh_body = current_pr(api, context)
            if sha256(fresh_body.encode()) != record["inputs"]["pr_body_sha256"]:
                raise GateError("PR body changed before status publication")
        except GateError:
            passed = False
    set_status(api, context, "success" if passed else "failure",
               "Launch evidence meets policy" if passed else "Launch blocked; see decision record")
    print("LaunchGate:", "PASS" if passed else "BLOCK")
    return 0 if passed else 1
