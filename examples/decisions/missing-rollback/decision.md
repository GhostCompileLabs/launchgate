## LaunchGate | BLOCK

**Readiness: 85.00 / 100** · Threshold: 75.00

| Dimension | Observed | Target | Weight | Points |
|---|---:|---:|---:|---:|
| quality_delta | 5.00% | 0.00% | 30% | 30.00 |
| safety_incident_rate | 0.00% | 0.00% | 25% | 25.00 |
| cost_per_request | $0.012000 | $0.020000 | 15% | 15.00 |
| p95_latency | 1340.00 ms | 2000.00 ms | 15% | 15.00 |
| rollback_ready | missing | present | 15% | 0.00 |

Evidence: 18/20 passed; 0 safety flags; baseline 85.00%.
Threshold comparison uses the unrounded score.

Reasons:
- Missing required PR fields: rollback_plan

Decision ID (SHA-256): `b73b7f9087ed28525dff62351ba83c8668508a9f7e5e3668de10b33f01840e30`
- eval_sha256: `1443a8e4c3223f6489f969165168a0d65acab0c19f4a8dcb5182c15985d63644`
- policy_sha256: `506c2d59ef16dcdf0ddf057f42bfe4626d9318672b0328c767483a09459fbce4`
- pr_body_sha256: `3f9825130114e12d10e2a1c7ec1eb3ef48e174a6f0fd96d0c06a4edf90814583`

A new decision record is appended per run; previous comments are not edited.
Download the run's decision artifact to verify the ID. A rollback field checks documentation, not execution.
