"""Fault-injection scenarios with ground truth (docs/07 section 7.3) for the BanThuoc pipelines.

Each scenario is what the platform would hold right after the failure: the failed stage,
the log lines the Jenkins job sent, and optionally the data-quality report and anomaly
score. Ground truth lists the correct incident type(s), the acceptable actions, and the
policy outcome expected from `recovery-v2` with automatic recovery enabled.
"""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Scenario:
    code: str
    title: str
    failed_stage: str
    logs: list[tuple[str, str]]
    expected_types: frozenset[str]
    acceptable_actions: frozenset[str]
    expected_automatic: bool
    data_quality: dict | None = None
    anomaly: dict | None = None
    notes: str = ""
    job: str = "banthuoc-catalog-import"
    extra: dict = field(default_factory=dict)


def _dq(checks: list[tuple[str, str, bool, object, object]], rows: int) -> dict:
    items = [
        {
            "id": check_id,
            "dimension": dimension,
            "success": success,
            "expectation": "rule",
            "expected": expected,
            "observed": observed,
        }
        for check_id, dimension, success, expected, observed in checks
    ]
    passed = sum(item["success"] for item in items)
    return {
        "schema_version": "1.1",
        "contract": {"name": "banthuoc-catalog", "version": "1"},
        "scenario": "none",
        "success": passed == len(items),
        "summary": {"checks": len(items), "passed": passed, "failed": len(items) - passed},
        "checks": items,
        "dataset": {"row_count": rows, "columns": ["Mã SKU", "Tên sản phẩm", "Giá (đã VAT)"]},
        "generated_at": "2026-12-10T08:00:00Z",
    }


ALL_RULES_PASS = [
    ("schema.required_columns", "schema", True, ["Mã SKU", "Giá (đã VAT)"], []),
    ("volume.min_rows", "volume", True, 100, 0),
    ("completeness.price", "completeness", True, 0.10, 0.002),
    ("uniqueness.sku", "uniqueness", True, 0.05, 0.0),
]

SCENARIOS = [
    Scenario(
        code="F01",
        title="Schema drift: supplier renamed the price column",
        failed_stage="catalog-data-tests",
        logs=[
            ("INFO", "catalog: [FAIL] schema.required_columns: observed ['Giá (đã VAT)']"),
            ("INFO", "catalog: [FAIL] completeness.price: observed 1.0"),
            ("ERROR", "Rule-based data tests failed: the batch stays held"),
        ],
        data_quality=_dq(
            [
                ("schema.required_columns", "schema", False, ["Giá (đã VAT)"], ["Giá (đã VAT)"]),
                ("volume.min_rows", "volume", True, 100, 612),
                ("completeness.price", "completeness", False, 0.10, 1.0),
                ("uniqueness.sku", "uniqueness", True, 0.05, 0.0),
            ],
            612,
        ),
        expected_types=frozenset({"SCHEMA_DRIFT"}),
        acceptable_actions=frozenset({"QUARANTINE"}),
        expected_automatic=True,
    ),
    Scenario(
        code="F02",
        title="Missing values: 38 % of prices empty",
        failed_stage="catalog-data-tests",
        logs=[
            ("INFO", "catalog: [FAIL] completeness.price: observed 0.3812"),
            ("ERROR", "Rule-based data tests failed: the batch stays held"),
        ],
        data_quality=_dq(
            [
                ("schema.required_columns", "schema", True, ["Giá (đã VAT)"], []),
                ("volume.min_rows", "volume", True, 100, 587),
                ("completeness.price", "completeness", False, 0.10, 0.3812),
                ("uniqueness.sku", "uniqueness", True, 0.05, 0.0),
            ],
            587,
        ),
        expected_types=frozenset({"MISSING_VALUES"}),
        acceptable_actions=frozenset({"QUARANTINE"}),
        expected_automatic=True,
    ),
    Scenario(
        code="F03",
        title="Source timeout fetching the supplier feed",
        failed_stage="fetch-supplier",
        logs=[
            ("INFO", "Fetching supplier feed https://supplier.example/catalog/latest.csv"),
            (
                "ERROR",
                "curl: (28) Operation timed out after 30001 milliseconds with 0 bytes received",
            ),
            ("ERROR", "urllib.error.URLError: <urlopen error timed out>"),
        ],
        expected_types=frozenset({"SOURCE_TIMEOUT"}),
        acceptable_actions=frozenset({"RETRY"}),
        expected_automatic=True,
    ),
    Scenario(
        code="F04",
        title="New backend image crashes after deploy",
        failed_stage="smoke-test",
        job="banthuoc-seo",
        logs=[
            (
                "INFO",
                "kubectl set image deployment/backend backend=andyanh174/banthuoc-backend:418",
            ),
            ("INFO", "smoke attempt 6: GET / -> 200"),
            ("INFO", "smoke attempt 6: GET /api/products/?page_size=1 -> 502"),
            (
                "ERROR",
                "backend-7c9f: ImportError: cannot import name 'ZaloCheckout' from 'payments'",
            ),
            ("ERROR", "ERROR: smoke test failed for https://banthuocsi.vn"),
        ],
        expected_types=frozenset({"IMAGE_CRASH"}),
        acceptable_actions=frozenset({"ROLLBACK_IMAGE"}),
        expected_automatic=False,
        notes="Rollback of production always needs a human approval.",
    ),
    Scenario(
        code="F05",
        title="Record-count anomaly: catalogue export truncated (passes rules)",
        failed_stage="catalog-data-tests",
        logs=[
            ("INFO", "catalog: [PASS] volume.min_rows: observed 238"),
            ("ERROR", "DataOps anomaly model flagged this batch: the batch stays held"),
        ],
        data_quality=_dq(ALL_RULES_PASS, 238),
        anomaly={
            "score": -0.61,
            "threshold": -0.54,
            "max_robust_z": 9.8,
            "z_threshold": 3.1,
            "is_anomaly": True,
            "triggered_by": ["isolation_forest", "robust_z"],
            "model_version": "iforest-catalog-v1",
            "contributions": [
                {"feature": "row_count", "value": 238.0, "typical": 601.0, "robust_z": -9.8}
            ],
        },
        expected_types=frozenset({"VOLUME_ANOMALY"}),
        acceptable_actions=frozenset({"QUARANTINE"}),
        expected_automatic=True,
    ),
    Scenario(
        code="F06",
        title="Resource exhaustion: import killed by the memory limit",
        failed_stage="catalog-import",
        logs=[
            ("INFO", "kubectl exec backend -- python manage.py import_csv /tmp/catalog-57.csv"),
            ("ERROR", "command terminated with exit code 137"),
            ("ERROR", "Last State: Terminated  Reason: OOMKilled"),
        ],
        data_quality=_dq(ALL_RULES_PASS, 612),
        expected_types=frozenset({"RESOURCE_EXHAUSTION"}),
        acceptable_actions=frozenset({"ESCALATE", "RETRY"}),
        expected_automatic=False,
        notes="RETRY is not automatic for RESOURCE_EXHAUSTION; ESCALATE is not executable.",
    ),
    Scenario(
        code="F07",
        title="Prices entered in thousand VND (passes rules, BanThuoc specific)",
        failed_stage="catalog-data-tests",
        logs=[
            ("INFO", "catalog: [PASS] validity.price_positive: observed 0.0"),
            ("ERROR", "DataOps anomaly model flagged this batch: the batch stays held"),
        ],
        data_quality=_dq(ALL_RULES_PASS, 598),
        anomaly={
            "score": -0.64,
            "threshold": -0.54,
            "max_robust_z": 84.4,
            "z_threshold": 3.1,
            "is_anomaly": True,
            "triggered_by": ["isolation_forest", "robust_z"],
            "model_version": "iforest-catalog-v1",
            "contributions": [
                {"feature": "log_price.std", "value": 1.18, "typical": 0.42, "robust_z": 84.4},
                {"feature": "log_price.p05", "value": 1.96, "typical": 4.46, "robust_z": -56.1},
            ],
        },
        expected_types=frozenset({"DATA_QUALITY_VALIDITY"}),
        acceptable_actions=frozenset({"QUARANTINE"}),
        expected_automatic=True,
    ),
]
