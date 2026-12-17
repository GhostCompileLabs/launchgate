# LaunchGate

**Ship AI features with evidence, not a green-looking dashboard.**

LaunchGate is a reusable GitHub Action and local CLI that converts evaluation
evidence into a policy-driven launch decision. It posts an append-only
decision comment and sets the required `launchgate/readiness` commit status
on the exact PR head. A failed required status prevents a protected branch merge.

No dashboard. No hosted backend. No LLM calls. No API keys besides GitHub's
automatically provided workflow token.

## How it works

```mermaid
flowchart LR
    A[PR head: eval JSONL] --> C[Validate evidence]
    B[Trusted base: YAML policy] --> C
    P[Current PR body] --> C
    C --> D[Score five dimensions]
    D --> E{Meets threshold and required fields?}
    E -->|Yes| F[PASS]
    E -->|No| G[BLOCK]
    F --> H[SHA-256 decision record]
    G --> H
    H --> I[Run artifact + PR comment]
    I --> J[Required head commit status]
```

The action uses `pull_request_target` so its code and policy come from the
trusted base SHA. It fetches only the JSONL file at the immutable PR head SHA
through GitHub's API. It does **not** check out or execute contributor code.
It sets a pending status before evaluation and publishes success only after
the decision artifact and comment have been written. Invalid inputs are
blocked, not silently ignored.

## Interactive demo

**[Live browser playground](https://ghostcompilelabs.github.io/launchgate/)** — try the three synthetic scenarios, upload evaluation evidence, edit policy budgets and weights, and download a content-addressed simulation record. No data is sent to a server. The playground does not authorize GitHub merges; the CI gate remains authoritative.

See actual GitHub enforcement in [blocked PR #1](https://github.com/GhostCompileLabs/launchgate/pull/1) and [passing PR #2](https://github.com/GhostCompileLabs/launchgate/pull/2).

## Demonstration

The checked-in files are **synthetic fixtures**, not real model measurements.
Inspect the generated [passing](examples/decisions/pass/decision.md),
[blocked](examples/decisions/block/decision.md), and
[missing rollback](examples/decisions/missing-rollback/decision.md) decisions.

| Scenario | Pass rate | Safety flags | Mean cost | p95 latency | Rollback | Score | Decision |
| --- | ---: | ---: | ---: | ---: | --- | ---: | --- |
| Healthy evidence | 90% | 0/20 | $0.012 | 1,340 ms | Present | 100.00 | PASS |
| Degraded evidence | 50% | 5/20 | $0.045 | 4,920 ms | Present | 64.16 | BLOCK |
| Healthy but no rollback plan | 90% | 0/20 | $0.012 | 1,340 ms | Missing | 85.00 | BLOCK |

The third scenario exceeds the score threshold but is blocked because
`rollback_plan` is explicitly required.

## Local quick start

Python 3.10+ (CI uses 3.12).

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v

python -m launchgate evaluate \
  --results examples/pass.jsonl --policy policy.yml \
  --pr-body examples/pr-ready.md --output decision/pass

python -m launchgate evaluate \
  --results examples/block.jsonl --policy policy.yml \
  --pr-body examples/pr-ready.md --output decision/block

python -m launchgate verify decision/pass
```

Exit code 0 = PASS; exit code 1 = BLOCK or a processing error. A new output
directory is required on each execution to preserve records. The CLI works
offline once dependencies are installed.

## Evidence contract

UTF-8 JSON Lines, one complete eval measurement per line (blank lines ignored).
Every row must contain exactly these fields:

```json
{"task_id":"task-001","model":"demo-model","passed":true,"latency_ms":1120,"cost_usd":0.012,"safety_flag":false,"category":"retrieval"}
```

Strings must be nonempty; `passed` and `safety_flag` must be actual JSON
booleans; latency and cost must be finite and nonnegative. Invalid/empty
evidence, duplicate JSON keys, unknown fields and malformed policy fail
closed. Evidence is capped at 1 MB and 10,000 rows to fit the GitHub API.
Every row is weighted equally across all models and categories; provide
comparable test populations and keep baseline and candidate scope aligned.

## Policy

```yaml
threshold: 75
weights:
  quality_delta: 0.30
  safety_incident_rate: 0.25
  cost_per_request: 0.15
  p95_latency: 0.15
  rollback_ready: 0.15
budgets:
  cost_per_request_usd: 0.02
  p95_latency_ms: 2000
baseline:
  pass_rate: 0.85
required_pr_fields: [rollback_plan]
```

All five dimension keys are mandatory; weights must be nonnegative and sum
to 1. Threshold is in [0,100]; baseline pass rate in [0,1]; budgets positive.
Required PR fields must use unique snake_case names. A non-placeholder value
can be supplied as `rollback_plan: Disable the feature flag...` or in a
`## Rollback plan` Markdown section. HTML comments, code fences and common
empty placeholders do not count.

### Scoring convention

Raw metrics use different scales, so LaunchGate converts each to a bounded
readiness value between 0 and 1, with **higher = better**.

| Dimension | Raw measurement | Normalized readiness | Weight |
| --- | --- | --- | ---: |
| quality_delta | candidate pass rate minus baseline | clamp(1 + delta / baseline, 0, 1); if baseline = 0, 1 | 30% |
| safety_incident_rate | flagged rows / total | 1 - incident rate | 25% |
| cost_per_request | mean cost | min(1, budget / mean), 1 for zero cost | 15% |
| p95_latency | nearest-rank p95, rank ceil(0.95 × N) | min(1, SLA / p95), 1 for zero latency | 15% |
| rollback_ready | plan documented (1/0) | measured value | 15% |

`readiness = 100 × Σ(weight × normalized_readiness)`

Meeting a baseline or budget earns full credit; improvements never exceed
a dimension's weight. Score equal to threshold passes. Missing required PR
fields independently block the launch. No additional risk dimensions or
hard safety veto: a sufficiently high overall score can compensate for a
safety incident under this policy. For high-risk production use, a stricter
policy and independent safety review are necessary.

Decimal arithmetic uses 40 digits of precision; comparison does not round
the score to its displayed two decimals.

## Deploy on GitHub

1. Create a public GitHub repository named `launchgate` and push this project
   to the `main` branch. The included workflow
   `.github/workflows/launchgate.yml` becomes active.
2. In the repository's **Settings → Actions → General**, ensure Actions is
   enabled. The workflow declares only `contents: read`,
   `pull-requests: write` and `statuses: write`.
3. Open a demo pull request from a feature branch. For the first passing
   run, keep the healthy eval results file and include the rollback plan
   below in the PR description. You can make a small README change.
4. Under **Settings → Rules → Rulesets** (or **Settings → Branches**),
   create an active rule for `main`. Require pull requests, require status
   checks to pass, select the status named **launchgate/readiness** (it
   appears after a run has reported it), require branches up to date, and
   disallow bypass for ordinary contributors. If available, require the
   expected GitHub Actions source. Protect policy/workflow changes through
   reviewer approval. Merely failing a workflow does not block merges
   until the required status rule is enabled.
5. Demonstrate a blocked PR by replacing the evidence on a feature branch:

   ```bash
   git switch main
   git switch -c demo/blocked-launch
   cp examples/block.jsonl eval-results.jsonl
   git add eval-results.jsonl
   git commit -m "Demonstrate a blocked AI launch"
   git push -u origin demo/blocked-launch
   ```

   Open the PR with a rollback plan, for example:

   ```markdown
   ## Rollback plan
   Disable the feature flag, restore the previous model version, and run smoke tests.
   ```

   Expected: score 64.16, decision comment appears, required status fails.
6. Remediate the same PR by restoring the healthy fixture and pushing:

   ```bash
   cp examples/pass.jsonl eval-results.jsonl
   git add eval-results.jsonl
   git commit -m "Restore launch evidence within policy"
   git push
   ```

   Expected: score 100, a **new** decision comment and a green required
   status on the new commit. No previous decision is overwritten.

For the passing demo, do not represent fixture results as production evals.
Public hosted GitHub Actions standard runner usage is generally free,
subject to GitHub availability and usage policies.

### Reuse in another repository

Copy `policy.yml` and the included PR workflow into the **protected base**
branch of the consumer repository. Replace the local `uses: ./` with the
published LaunchGate action pinned to the verified full commit SHA.

```yaml
- uses: GhostCompileLabs/launchgate@<verified-full-commit-SHA>
  with:
    eval-results: eval-results.jsonl
    policy: policy.yml
    github-token: ${{ github.token }}
```

Keep the base checkout step exactly as supplied. Never use a PR-head
checkout or execute code from an untrusted PR on this privileged workflow.
If GitHub restricts a token or fork's file access, the gate fails closed.
For generated evals, run the evaluator separately under unprivileged CI
and arrange for trusted evidence delivery. V1 reads a committed JSONL file.

## Decision record and verification

Each run produces `decision.json` and `decision.md`. The JSON includes the
decision, unrounded decimal score (stored as a string), threshold,
per-dimension observations/targets/weights/normalized values/points,
required-field checks, counts, reasons, repository, PR number, exact base
and head SHA, run ID/attempt, and SHA-256 digests of the eval file, policy,
and PR body. Input content and secrets are not pasted into comments.

The decision ID is SHA-256 of canonical sorted-key compact JSON excluding
the `decision_id` field itself. Download the artifact from the Actions
run and use `python -m launchgate verify <artifact-directory>`. Compare the
printed ID with the original PR comment and the decision's input hashes
with the reviewed evidence. Local records are deterministic; each GitHub
run context produces its own record ID.

The action creates a new comment per decision and uploads a uniquely named,
non-overwritten workflow artifact, with 90-day requested retention. This
provides an append-only workflow history and content-addressed,
tamper-evident records, **not a legally immutable or permanent audit store**:
GitHub users/admins may delete comments or artifacts, retention can expire,
and someone who can replace a record can recompute its digest. Use external
WORM storage/signing if your governance requires that stronger guarantee.

## Security and operational limits

- Require the `launchgate/readiness` status on protected `main`, including
  for admins where appropriate. Protect the gate workflow, code and policy.
  Prefer review of production policy changes by a separate owner.
- Commit statuses are scoped to commits, not PR descriptions. PR edits
  trigger re-evaluation, and the action rechecks body and revision before
  approval, but GitHub event delivery is asynchronous. Avoid sharing the
  same head SHA across different open PRs to the protected branch; review
  the latest decision after a PR description edit. Require up-to-date
  branches so changes to base policy cannot leave old evidence approvals.
- The gate verifies evidence structure and hashes, not the authenticity of
  claimed eval metrics. A contributor can fabricate JSONL. Production
  adoption needs an authenticated eval pipeline and independent review.
- A rollback plan is a documentation-presence check, not a tested rollback.
- If dependency installation or GitHub APIs fail, the workflow fails or the
  status remains pending/error; publication is best effort when GitHub is
  unavailable. A valid record is required before a success status is sent.
- The reference workflow uses major versions of the official setup,
  checkout and artifact actions; production adopters should pin trusted
  full SHAs and maintain dependency review.
- GitHub documentation: [required status checks](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches),
  [secure pull_request_target usage](https://docs.github.com/en/actions/reference/security/securely-using-pull_request_target).

## Project layout

```
action.yml                         Reusable GitHub Action
.github/workflows/launchgate.yml  Protected-base PR workflow
.github/workflows/tests.yml       Test CI
launchgate/core.py                 Validation and five-dimension scoring
launchgate/record.py               Content-addressed decision records
launchgate/github.py               GitHub API and status/comment integration
launchgate/__main__.py             Local CLI
policy.yml                         Protected YAML policy
eval-results.jsonl                 Synthetic passing fixture
examples/                           Passing, blocked and missing rollback fixtures
tests/                              Unit and mocked GitHub integration tests
```

MIT License.
