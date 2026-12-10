# Data-quality anomaly detection: evaluation

Train: 400 normal batches; calibration: 300 held-out normal batches; test: 480 batches. Isolation Forest threshold -0.5382, robust z threshold 3.15.

| Method | Precision | Recall | F1 | FPR | Recall (silent faults) |
|---|---:|---:|---:|---:|---:|
| rules | 1.000 | 0.143 | 0.250 | 0.000 | 0.000 |
| z_score_classic | 0.975 | 0.846 | 0.906 | 0.030 | 0.821 |
| isolation_forest | 0.974 | 0.543 | 0.697 | 0.020 | 0.525 |
| robust_z | 0.989 | 0.986 | 0.988 | 0.015 | 0.983 |
| hybrid | 0.982 | 0.989 | 0.986 | 0.025 | 0.988 |
| rules_or_hybrid | 0.982 | 0.989 | 0.986 | 0.025 | 0.988 |

Recall per fault type:

| Fault | rules | z_score_classic | isolation_forest | robust_z | hybrid | rules_or_hybrid |
|---|---:|---:|---:|---:|---:|---:|
| volume_drop | 0.00 | 0.93 | 0.23 | 0.90 | 0.93 | 0.93 |
| price_unit_error | 0.00 | 1.00 | 0.97 | 1.00 | 1.00 | 1.00 |
| subtle_missing_prices | 0.00 | 1.00 | 0.20 | 1.00 | 1.00 | 1.00 |
| duplicate_creep | 0.00 | 0.00 | 0.05 | 1.00 | 1.00 | 1.00 |
| category_missing | 0.00 | 1.00 | 0.82 | 1.00 | 1.00 | 1.00 |
| stock_sync_reset | 0.00 | 1.00 | 0.88 | 1.00 | 1.00 | 1.00 |
| schema_drift | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 |
| mass_missing_prices | 1.00 | 1.00 | 0.30 | 1.00 | 1.00 | 1.00 |

Silent faults pass every rule by construction; obvious faults are caught by rules.
Data is simulated (seeded); see benchmark/anomaly/README.md for limitations.
