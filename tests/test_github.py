import base64
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from launchgate import github
from launchgate.core import GateError
from launchgate.record import read_record

ROOT = Path(__file__).resolve().parents[1]
HEAD, BASE = "a"*40, "b"*40
CONTEXT = {"repository": "org/project", "pr_number": 3, "head_sha": HEAD, "base_sha": BASE,
           "run_id": "100", "run_attempt": "1"}
BODY = "rollback_plan: Disable the feature flag."
PR = {"number": 3, "state": "open", "head": {"sha": HEAD, "repo": {"full_name": "fork/project"}},
      "base": {"sha": BASE, "repo": {"full_name": "org/project"}}, "body": BODY}


class FakeGitHub:
    def __init__(self, data, pr=None, comment_error=False, evidence_error=False):
        self.data, self.pr = data, PR if pr is None else pr
        self.comment_error, self.evidence_error = comment_error, evidence_error
        self.calls = []

    def call(self, method, path, data=None):
        self.calls.append((method, path, data))
        if method == "GET" and "/pulls/" in path:
            return self.pr
        if method == "GET" and "/contents/" in path:
            if self.evidence_error:
                raise GateError("GitHub API returned HTTP 404")
            return {"type": "file", "encoding": "base64", "size": len(self.data),
                    "content": base64.b64encode(self.data).decode()}
        if "/comments" in path and self.comment_error:
            raise GateError("GitHub API returned HTTP 403")
        return {"id": 1}

    def last_status(self):
        return [data["state"] for _, path, data in self.calls if "/statuses/" in path][-1]


class GitHubTests(unittest.TestCase):
    def run_scenario(self, kind="pass", artifact=True, comment_error=False, body_change=False,
                     evidence_error=False):
        fake = FakeGitHub((ROOT / f"examples/{kind}.jsonl").read_bytes(),
                          comment_error=comment_error, evidence_error=evidence_error)
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / "record"
            with patch.object(github, "event_context", return_value=CONTEXT), \
                    patch.object(github, "GitHubAPI", return_value=fake), \
                    patch.dict(os.environ, {"LG_POLICY": "policy.yml", "LG_RESULTS": "eval-results.jsonl",
                                           "GITHUB_WORKSPACE": str(ROOT)}):
                github.pending()
                github.evaluate_pr(out)
                record = read_record(out)
                if body_change:
                    fake.pr = {**PR, "body": ""}
                code = github.publish(out, artifact, True)
            return fake, record, code

    def test_pass_artifact_comment_before_success(self):
        fake, record, code = self.run_scenario()
        self.assertEqual(fake.last_status(), "success")
        self.assertEqual(code, 0)
        self.assertEqual(record["decision"], "PASS")
        self.assertEqual(fake.calls[0][2]["state"], "pending")
        self.assertIn(f"/repos/fork/project/contents/eval-results.jsonl?ref={HEAD}",
                      [call[1] for call in fake.calls])
        comment = next(call for call in fake.calls if "/comments" in call[1])
        self.assertIn(record["decision_id"], comment[2]["body"])
        self.assertLess(fake.calls.index(comment), len(fake.calls)-1)
        self.assertIn(HEAD, fake.calls[-1][1])

    def test_block_score(self):
        fake, record, code = self.run_scenario(kind="block")
        self.assertEqual(code, 1)
        self.assertEqual(record["decision"], "BLOCK")
        self.assertEqual(fake.last_status(), "failure")

    def test_missing_artifact_blocks(self):
        fake, record, code = self.run_scenario(artifact=False)
        self.assertEqual(code, 1)
        self.assertEqual(fake.last_status(), "failure")
        self.assertIn("artifact upload failed", fake.calls[-2][2]["body"])

    def test_comment_failure_blocks(self):
        fake, _, code = self.run_scenario(comment_error=True)
        self.assertEqual(code, 1)
        self.assertEqual(fake.last_status(), "error")

    def test_changed_body_blocks(self):
        fake, _, code = self.run_scenario(body_change=True)
        self.assertEqual(code, 1)
        self.assertEqual(fake.last_status(), "failure")

    def test_missing_eval_blocks(self):
        fake, record, code = self.run_scenario(evidence_error=True)
        self.assertEqual(code, 1)
        self.assertIsNone(record["score"])
        self.assertEqual(fake.last_status(), "failure")

    def test_changed_head_blocks(self):
        fake = FakeGitHub(b"", {**PR, "head": {**PR["head"], "sha": "c"*40}})
        with self.assertRaises(GateError):
            github.current_pr(fake, CONTEXT)

    def test_invalid_eval_path(self):
        fake = FakeGitHub(b"")
        for path in ("../evil", "/root", "x/../evil", ""):
            with self.assertRaises(GateError):
                github.fetch_results(fake, PR, path)
        self.assertEqual(fake.calls, [])

    def test_event_context_verifies_trusted_trigger(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "event.json"
            path.write_text(json.dumps({"pull_request": PR}))
            env = {"GITHUB_EVENT_NAME": "pull_request_target", "GITHUB_EVENT_PATH": str(path),
                   "GITHUB_REPOSITORY": "org/project", "GITHUB_RUN_ID": "100", "GITHUB_RUN_ATTEMPT": "1"}
            with patch.dict(os.environ, env):
                self.assertEqual(github.event_context(), CONTEXT)
            with patch.dict(os.environ, {**env, "GITHUB_EVENT_NAME": "pull_request"}):
                with self.assertRaises(GateError):
                    github.event_context()


if __name__ == "__main__":
    unittest.main()
