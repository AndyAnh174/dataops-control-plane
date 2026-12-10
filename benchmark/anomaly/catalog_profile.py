"""BanThuoc catalogue profile: the generic dataops-cli profiler with the BanThuoc config.

The feature contract is `examples/banthuoc-catalog.json`; the profiling code is the same file
the CI runs (`src/dataops_control_plane/agent/dataops_cli.py`), so the model is trained on
exactly what the pipeline sends. Verified value-for-value against the original hand-written
profile used for the 2026-12-10 Colab run (only the feature names changed).
"""

import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from dataops_control_plane.agent.dataops_cli import profile_rows, rule_checks  # noqa: E402

CONFIG = json.loads((ROOT / "examples" / "banthuoc-catalog.json").read_text(encoding="utf-8"))

SKU = "Mã SKU"
NAME = "Tên sản phẩm"
CATEGORY = "Ngành hàng"
STATUS = "Trạng thái"
PRICE = "Giá (đã VAT)"
STOCK_COLUMNS = ("Tồn kho DN", "Tồn kho HN", "Tồn kho BD")
REQUIRED_COLUMNS = tuple(CONFIG["required_columns"])
KNOWN_CATEGORIES = tuple(CONFIG["fields"]["category"]["allowed"])

# Same order as the original profile, so the Isolation Forest sees identical columns.
FEATURE_NAMES = (
    "row_count",
    "null_rate.sku",
    "null_rate.name",
    "null_rate.price",
    "duplicate_rate.sku",
    "zero_rate.price",
    "log10_price.mean",
    "log10_price.std",
    "log10_price.p05",
    "log10_price.p95",
    "zero_rate.stock",
    "log1p_stock.mean",
    "rate.inactive",
    "unknown_rate.category",
    "entropy.category",
)


def profile_catalog_rows(rows: Sequence[Mapping[str, object]]) -> dict[str, float]:
    return profile_rows(list(rows), CONFIG)


def rule_based_checks(rows: Sequence[Mapping[str, object]]) -> list[dict[str, object]]:
    return rule_checks(list(rows), CONFIG)
