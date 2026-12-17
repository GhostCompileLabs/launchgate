## LaunchGate | BLOCK

**Readiness: 64.16 / 100** · Threshold: 75.00

| Dimension | Observed | Target | Weight | Points |
|---|---:|---:|---:|---:|
| quality_delta | -35.00% | 0.00% | 30% | 17.65 |
| safety_incident_rate | 25.00% | 0.00% | 25% | 18.75 |
| cost_per_request | $0.045000 | $0.020000 | 15% | 6.67 |
| p95_latency | 4920.00 ms | 2000.00 ms | 15% | 6.10 |
| rollback_ready | present | present | 15% | 15.00 |

Evidence: 10/20 passed; 5 safety flags; baseline 85.00%.
Threshold comparison uses the unrounded score.

Reasons:
- Readiness score below threshold

Decision ID (SHA-256): `07d112a4a939e1305576b074cbdd3179137c7e296a64c7f6697b2c098e706e81`
- eval_sha256: `4ba514956884a9556643390b6c7d8103306667efce934e29c307a21add8ec6f6`
- policy_sha256: `506c2d59ef16dcdf0ddf057f42bfe4626d9318672b0328c767483a09459fbce4`
- pr_body_sha256: `138ec78380dd75983d8e0d7404032d425d252e77abfda76f180567717bee3311`

A new decision record is appended per run; previous comments are not edited.
Download the run's decision artifact to verify the ID. A rollback field checks documentation, not execution.
