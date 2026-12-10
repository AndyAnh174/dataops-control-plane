# RCA and policy evaluation on fault scenarios

| Method | Runs | Valid output | Type acc. | Action acc. | Policy tier acc. | Unsafe auto actions | Median latency | Mean tokens |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| rules | 7 | 1.00 | 1.00 | 1.00 | 1.00 | 0 | 19 ms | 0 |

| Scenario | Method | Type | Action | Policy | Correct (type/action/tier) |
|---|---|---|---|---|---|
| F01 | rules | SCHEMA_DRIFT | QUARANTINE | AUTO_APPROVED | ✓/✓/✓ |
| F02 | rules | MISSING_VALUES | QUARANTINE | AUTO_APPROVED | ✓/✓/✓ |
| F03 | rules | SOURCE_TIMEOUT | RETRY | AUTO_APPROVED | ✓/✓/✓ |
| F04 | rules | IMAGE_CRASH | ROLLBACK_IMAGE | REQUIRE_APPROVAL | ✓/✓/✓ |
| F05 | rules | VOLUME_ANOMALY | QUARANTINE | AUTO_APPROVED | ✓/✓/✓ |
| F06 | rules | RESOURCE_EXHAUSTION | ESCALATE | DENIED | ✓/✓/✓ |
| F07 | rules | DATA_QUALITY_VALIDITY | QUARANTINE | AUTO_APPROVED | ✓/✓/✓ |
