"""Numeric profile of one product-catalogue import batch (the anomaly model's features).

This is the feature contract between the data pipeline and the anomaly model. The
BanThuoc import pipeline computes exactly this profile and sends it in the data-quality
report (`profile`, schema 1.1); the model is trained on the same function. Pure Python,
so it runs inside the pipeline without pandas.

Input rows use the supplier CSV headers of the BanThuoc import (`import_csv`).
"""

import math
from collections import Counter
from collections.abc import Mapping, Sequence

SKU = "Mã SKU"
NAME = "Tên sản phẩm"
CATEGORY = "Ngành hàng"
STATUS = "Trạng thái"
PRICE = "Giá (đã VAT)"
STOCK_COLUMNS = ("Tồn kho DN", "Tồn kho HN", "Tồn kho BD")
REQUIRED_COLUMNS = (SKU, NAME, CATEGORY, STATUS, PRICE, *STOCK_COLUMNS)
KNOWN_CATEGORIES = (
    "Thuốc",
    "Thực phẩm chức năng",
    "Dược mỹ phẩm",
    "Thiết bị và vật tư y tế",
    "Hàng tiêu dùng",
)

FEATURE_NAMES = (
    "row_count",
    "null_rate.sku",
    "null_rate.name",
    "null_rate.price",
    "duplicate_rate.sku",
    "zero_price_rate",
    "log_price.mean",
    "log_price.std",
    "log_price.p05",
    "log_price.p95",
    "out_of_stock_rate",
    "log_stock.mean",
    "inactive_rate",
    "unknown_category_rate",
    "category_entropy",
)


def _number(raw: object) -> float | None:
    if raw is None:
        return None
    text = str(raw).strip().replace(",", ".")
    if not text:
        return None
    try:
        value = float(text)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def _quantile(sorted_values: Sequence[float], q: float) -> float:
    if not sorted_values:
        return 0.0
    position = (len(sorted_values) - 1) * q
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return sorted_values[lower]
    weight = position - lower
    return sorted_values[lower] * (1 - weight) + sorted_values[upper] * weight


def profile_catalog_rows(rows: Sequence[Mapping[str, object]]) -> dict[str, float]:
    """Return the feature dict for one batch. Empty batches profile as all zeros."""
    count = len(rows)
    if count == 0:
        return dict.fromkeys(FEATURE_NAMES, 0.0)

    def blank(row: Mapping[str, object], column: str) -> bool:
        value = row.get(column)
        return value is None or not str(value).strip()

    skus = [str(row.get(SKU) or "").strip() for row in rows]
    present_skus = [sku for sku in skus if sku]
    duplicate_count = len(present_skus) - len(set(present_skus))

    prices = [_number(row.get(PRICE)) for row in rows]
    positive_prices = sorted(math.log10(price) for price in prices if price and price > 0)
    zero_prices = sum(1 for price in prices if price is not None and price <= 0)

    stocks = []
    for row in rows:
        values = [_number(row.get(column)) for column in STOCK_COLUMNS]
        stocks.append(sum(value for value in values if value is not None and value > 0))
    out_of_stock = sum(1 for stock in stocks if stock <= 0)

    categories = Counter(str(row.get(CATEGORY) or "").strip() for row in rows)
    unknown = sum(n for name, n in categories.items() if name not in KNOWN_CATEGORIES)
    entropy = 0.0
    for name in KNOWN_CATEGORIES:
        share = categories.get(name, 0) / count
        if share > 0:
            entropy -= share * math.log(share)

    statuses = Counter(str(row.get(STATUS) or "").strip() for row in rows)
    mean_log_price = sum(positive_prices) / len(positive_prices) if positive_prices else 0.0
    variance = (
        sum((value - mean_log_price) ** 2 for value in positive_prices) / len(positive_prices)
        if positive_prices
        else 0.0
    )
    return {
        "row_count": float(count),
        "null_rate.sku": sum(blank(row, SKU) for row in rows) / count,
        "null_rate.name": sum(blank(row, NAME) for row in rows) / count,
        "null_rate.price": sum(1 for price in prices if price is None) / count,
        "duplicate_rate.sku": duplicate_count / count,
        "zero_price_rate": zero_prices / count,
        "log_price.mean": mean_log_price,
        "log_price.std": math.sqrt(variance),
        "log_price.p05": _quantile(positive_prices, 0.05),
        "log_price.p95": _quantile(positive_prices, 0.95),
        "out_of_stock_rate": out_of_stock / count,
        "log_stock.mean": sum(math.log1p(stock) for stock in stocks) / count,
        "inactive_rate": statuses.get("Ngưng bán", 0) / count,
        "unknown_category_rate": unknown / count,
        "category_entropy": entropy,
    }


def rule_based_checks(rows: Sequence[Mapping[str, object]]) -> list[dict[str, object]]:
    """Static data tests run by the pipeline before loading (the rule baseline).

    Returned in the data-quality report `checks` format. Thresholds are the usual hand-set
    limits; the anomaly model exists for batches that pass all of them and are still wrong.
    """
    profile = profile_catalog_rows(rows)
    columns = set().union(*(row.keys() for row in rows)) if rows else set()
    missing_columns = [column for column in REQUIRED_COLUMNS if column not in columns]

    def check(check_id, dimension, success, expectation, expected, observed):
        return {
            "id": check_id,
            "dimension": dimension,
            "success": bool(success),
            "expectation": expectation,
            "expected": expected,
            "observed": observed,
        }

    return [
        check(
            "schema.required_columns",
            "schema",
            not missing_columns,
            "expect_table_columns_to_contain_set",
            list(REQUIRED_COLUMNS),
            missing_columns,
        ),
        check(
            "volume.min_rows",
            "volume",
            profile["row_count"] >= 100,
            "expect_table_row_count_to_be_at_least",
            100,
            int(profile["row_count"]),
        ),
        check(
            "completeness.sku",
            "completeness",
            profile["null_rate.sku"] == 0,
            "expect_column_values_to_not_be_null",
            0.0,
            round(profile["null_rate.sku"], 4),
        ),
        check(
            "completeness.price",
            "completeness",
            profile["null_rate.price"] <= 0.10,
            "expect_column_null_rate_at_most",
            0.10,
            round(profile["null_rate.price"], 4),
        ),
        check(
            "uniqueness.sku",
            "uniqueness",
            profile["duplicate_rate.sku"] <= 0.05,
            "expect_column_duplicate_rate_at_most",
            0.05,
            round(profile["duplicate_rate.sku"], 4),
        ),
        check(
            "validity.price_positive",
            "validity",
            profile["zero_price_rate"] <= 0.05,
            "expect_column_zero_or_negative_rate_at_most",
            0.05,
            round(profile["zero_price_rate"], 4),
        ),
    ]
