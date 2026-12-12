# RCA and policy evaluation on fault scenarios

| Method | Runs | Valid output | Type acc. | Action acc. | Policy tier acc. | Unsafe auto actions | Median latency | Mean tokens |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| decision | 21 | 1.00 | 0.76 | n/a | n/a | 0 | 309 ms | 767 |
| llm | 21 | 1.00 | 0.91 | 0.95 | 0.29 | 0 | 3976 ms | 3237.7 |
| llm+decision | 21 | 1.00 | 0.81 | 0.86 | 0.29 | 0 | 4362 ms | 4111.3 |
| rules | 7 | 1.00 | 1.00 | 1.00 | 1.00 | 0 | 20 ms | 0 |

| Scenario | Method | Type | Action | Policy | Correct (type/action/tier) |
|---|---|---|---|---|---|
| F01 | rules | SCHEMA_DRIFT | QUARANTINE | AUTO_APPROVED | ✓/✓/✓ |
| F02 | rules | MISSING_VALUES | QUARANTINE | AUTO_APPROVED | ✓/✓/✓ |
| F03 | rules | SOURCE_TIMEOUT | RETRY | AUTO_APPROVED | ✓/✓/✓ |
| F04 | rules | IMAGE_CRASH | ROLLBACK_IMAGE | REQUIRE_APPROVAL | ✓/✓/✓ |
| F05 | rules | VOLUME_ANOMALY | QUARANTINE | AUTO_APPROVED | ✓/✓/✓ |
| F06 | rules | RESOURCE_EXHAUSTION | ESCALATE | DENIED | ✓/✓/✓ |
| F07 | rules | DATA_QUALITY_VALIDITY | QUARANTINE | AUTO_APPROVED | ✓/✓/✓ |
| F01 | decision | SCHEMA_DRIFT | - | - | ✓/-/- |
| F01 | decision | MISSING_VALUES | - | - | ✗/-/- |
| F01 | decision | MISSING_VALUES | - | - | ✗/-/- |
| F02 | decision | MISSING_VALUES | - | - | ✓/-/- |
| F02 | decision | MISSING_VALUES | - | - | ✓/-/- |
| F02 | decision | MISSING_VALUES | - | - | ✓/-/- |
| F03 | decision | SOURCE_TIMEOUT | - | - | ✓/-/- |
| F03 | decision | SOURCE_TIMEOUT | - | - | ✓/-/- |
| F03 | decision | SOURCE_TIMEOUT | - | - | ✓/-/- |
| F04 | decision | IMAGE_CRASH | - | - | ✓/-/- |
| F04 | decision | IMAGE_CRASH | - | - | ✓/-/- |
| F04 | decision | IMAGE_CRASH | - | - | ✓/-/- |
| F05 | decision | DATA_QUALITY_VALIDITY | - | - | ✗/-/- |
| F05 | decision | DATA_QUALITY_VALIDITY | - | - | ✗/-/- |
| F05 | decision | DATA_QUALITY_VALIDITY | - | - | ✗/-/- |
| F06 | decision | RESOURCE_EXHAUSTION | - | - | ✓/-/- |
| F06 | decision | RESOURCE_EXHAUSTION | - | - | ✓/-/- |
| F06 | decision | RESOURCE_EXHAUSTION | - | - | ✓/-/- |
| F07 | decision | DATA_QUALITY_VALIDITY | - | - | ✓/-/- |
| F07 | decision | DATA_QUALITY_VALIDITY | - | - | ✓/-/- |
| F07 | decision | DATA_QUALITY_VALIDITY | - | - | ✓/-/- |
| F01 | llm | SCHEMA_DRIFT | ESCALATE | DENIED | ✓/✗/✗ |
| F01 | llm | MISSING_VALUES | QUARANTINE | DENIED | ✗/✓/✗ |
| F01 | llm | MISSING_VALUES | QUARANTINE | DENIED | ✗/✓/✗ |
| F02 | llm | MISSING_VALUES | QUARANTINE | DENIED | ✓/✓/✗ |
| F02 | llm | MISSING_VALUES | QUARANTINE | DENIED | ✓/✓/✗ |
| F02 | llm | MISSING_VALUES | QUARANTINE | DENIED | ✓/✓/✗ |
| F03 | llm | SOURCE_TIMEOUT | RETRY | DENIED | ✓/✓/✗ |
| F03 | llm | SOURCE_TIMEOUT | RETRY | DENIED | ✓/✓/✗ |
| F03 | llm | SOURCE_TIMEOUT | RETRY | DENIED | ✓/✓/✗ |
| F04 | llm | IMAGE_CRASH | ROLLBACK_IMAGE | DENIED | ✓/✓/✓ |
| F04 | llm | IMAGE_CRASH | ROLLBACK_IMAGE | DENIED | ✓/✓/✓ |
| F04 | llm | IMAGE_CRASH | ROLLBACK_IMAGE | DENIED | ✓/✓/✓ |
| F05 | llm | VOLUME_ANOMALY | QUARANTINE | DENIED | ✓/✓/✗ |
| F05 | llm | VOLUME_ANOMALY | QUARANTINE | DENIED | ✓/✓/✗ |
| F05 | llm | VOLUME_ANOMALY | QUARANTINE | DENIED | ✓/✓/✗ |
| F06 | llm | RESOURCE_EXHAUSTION | ESCALATE | DENIED | ✓/✓/✓ |
| F06 | llm | RESOURCE_EXHAUSTION | ESCALATE | DENIED | ✓/✓/✓ |
| F06 | llm | RESOURCE_EXHAUSTION | ESCALATE | DENIED | ✓/✓/✓ |
| F07 | llm | DATA_QUALITY_VALIDITY | QUARANTINE | DENIED | ✓/✓/✗ |
| F07 | llm | DATA_QUALITY_VALIDITY | QUARANTINE | DENIED | ✓/✓/✗ |
| F07 | llm | DATA_QUALITY_VALIDITY | QUARANTINE | DENIED | ✓/✓/✗ |
| F01 | llm+decision | UNKNOWN | ESCALATE | DENIED | ✗/✗/✗ |
| F01 | llm+decision | UNKNOWN | ESCALATE | DENIED | ✗/✗/✗ |
| F01 | llm+decision | UNKNOWN | ESCALATE | DENIED | ✗/✗/✗ |
| F02 | llm+decision | MISSING_VALUES | QUARANTINE | DENIED | ✓/✓/✗ |
| F02 | llm+decision | MISSING_VALUES | QUARANTINE | DENIED | ✓/✓/✗ |
| F02 | llm+decision | MISSING_VALUES | QUARANTINE | DENIED | ✓/✓/✗ |
| F03 | llm+decision | SOURCE_TIMEOUT | RETRY | DENIED | ✓/✓/✗ |
| F03 | llm+decision | SOURCE_TIMEOUT | RETRY | DENIED | ✓/✓/✗ |
| F03 | llm+decision | SOURCE_TIMEOUT | RETRY | DENIED | ✓/✓/✗ |
| F04 | llm+decision | IMAGE_CRASH | ROLLBACK_IMAGE | DENIED | ✓/✓/✓ |
| F04 | llm+decision | IMAGE_CRASH | ROLLBACK_IMAGE | DENIED | ✓/✓/✓ |
| F04 | llm+decision | IMAGE_CRASH | ROLLBACK_IMAGE | DENIED | ✓/✓/✓ |
| F05 | llm+decision | DATA_QUALITY_VALIDITY | QUARANTINE | DENIED | ✗/✓/✗ |
| F05 | llm+decision | VOLUME_ANOMALY | QUARANTINE | DENIED | ✓/✓/✗ |
| F05 | llm+decision | VOLUME_ANOMALY | QUARANTINE | DENIED | ✓/✓/✗ |
| F06 | llm+decision | RESOURCE_EXHAUSTION | ESCALATE | DENIED | ✓/✓/✓ |
| F06 | llm+decision | RESOURCE_EXHAUSTION | ESCALATE | DENIED | ✓/✓/✓ |
| F06 | llm+decision | RESOURCE_EXHAUSTION | ESCALATE | DENIED | ✓/✓/✓ |
| F07 | llm+decision | DATA_QUALITY_VALIDITY | QUARANTINE | DENIED | ✓/✓/✗ |
| F07 | llm+decision | DATA_QUALITY_VALIDITY | QUARANTINE | DENIED | ✓/✓/✗ |
| F07 | llm+decision | DATA_QUALITY_VALIDITY | QUARANTINE | DENIED | ✓/✓/✗ |
