"""Synthetic BanThuoc catalogue import batches with labelled faults.

Real import history is short and contains no labelled failures, so the evaluation uses a
seeded simulation of the supplier CSV (same headers as `import_csv`). Normal batches vary
in size, category mix, price level and stock; faulty batches inject one failure each.

Faults are split into two groups:
- obvious: rule-based tests are expected to catch them (schema drift, mass nulls).
- silent:  every rule passes, yet the batch is wrong. This is where the model must help.
"""

import math
from collections.abc import Iterator
from dataclasses import dataclass

import numpy as np
from catalog_profile import CATEGORY, KNOWN_CATEGORIES, NAME, PRICE, SKU, STATUS, STOCK_COLUMNS

CATEGORY_PRICE = {  # median VND price per category
    "Thuốc": 95_000,
    "Thực phẩm chức năng": 260_000,
    "Dược mỹ phẩm": 310_000,
    "Thiết bị và vật tư y tế": 180_000,
    "Hàng tiêu dùng": 60_000,
}
CATEGORY_SHARE = np.array([0.50, 0.20, 0.12, 0.10, 0.08])
STATUSES = ("Có giới hạn", "Tạm hết hàng", "Ngưng bán")
STATUS_SHARE = np.array([0.80, 0.15, 0.05])

SILENT_FAULTS = (
    "volume_drop",
    "price_unit_error",
    "subtle_missing_prices",
    "duplicate_creep",
    "category_missing",
    "stock_sync_reset",
)
OBVIOUS_FAULTS = ("schema_drift", "mass_missing_prices")


@dataclass(frozen=True)
class Batch:
    rows: list[dict[str, str]]
    label: str  # "normal" or a fault name

    @property
    def is_fault(self) -> bool:
        return self.label != "normal"


def normal_rows(rng: np.random.Generator, size: int | None = None) -> list[dict[str, str]]:
    size = size or max(150, int(rng.normal(600, 60)))
    shares = rng.dirichlet(CATEGORY_SHARE * 200)
    categories = rng.choice(len(KNOWN_CATEGORIES), size=size, p=shares)
    statuses = rng.choice(len(STATUSES), size=size, p=STATUS_SHARE)
    level = rng.normal(0.0, 0.05)  # batch-level price drift (supplier price list)
    rows = []
    sku_numbers = rng.choice(900_000, size=size, replace=False) + 100_000
    for index in range(size):
        category = KNOWN_CATEGORIES[categories[index]]
        status = STATUSES[statuses[index]]
        price = CATEGORY_PRICE[category] * math.exp(level + rng.normal(0, 0.8))
        price = max(1_000, round(price / 1_000) * 1_000)
        if status == "Tạm hết hàng":
            stock = (0, 0, 0)
        else:
            stock = tuple(int(value) for value in rng.negative_binomial(3, 0.06, size=3))
        row = {
            SKU: f"SP{sku_numbers[index]:06d}",
            NAME: f"Sản phẩm {sku_numbers[index]}",
            CATEGORY: category,
            STATUS: status,
            PRICE: "" if rng.random() < 0.004 else str(price),
        }
        row.update({column: str(value) for column, value in zip(STOCK_COLUMNS, stock, strict=True)})
        rows.append(row)
    return rows


def inject(
    rng: np.random.Generator, rows: list[dict[str, str]], fault: str
) -> list[dict[str, str]]:
    rows = [dict(row) for row in rows]
    count = len(rows)

    def pick(fraction: float) -> np.ndarray:
        return rng.choice(count, size=max(1, int(count * fraction)), replace=False)

    if fault == "volume_drop":  # supplier export truncated, still above the 100-row rule
        keep = max(110, int(count * rng.uniform(0.45, 0.70)))
        return rows[:keep]
    if fault == "price_unit_error":  # part of the list priced in thousand VND
        for index in pick(rng.uniform(0.15, 0.35)):
            price = float(rows[index][PRICE] or 0)
            if price:
                rows[index][PRICE] = str(max(1, round(price / 1_000)))
        return rows
    if fault == "subtle_missing_prices":  # below the 10 % null rule
        for index in pick(rng.uniform(0.04, 0.08)):
            rows[index][PRICE] = ""
        return rows
    if fault == "duplicate_creep":  # below the 5 % duplicate rule
        for index in pick(rng.uniform(0.02, 0.045)):
            rows[index][SKU] = rows[int(rng.integers(count))][SKU]
        return rows
    if fault == "category_missing":  # one category mapping broke upstream
        lost = "Thuốc"
        remaining = [row for row in rows if row[CATEGORY] != lost]
        return remaining if len(remaining) >= 110 else remaining + rows[:110]
    if fault == "stock_sync_reset":  # warehouse sync wrote zeros
        for index in pick(rng.uniform(0.35, 0.60)):
            for column in STOCK_COLUMNS:
                rows[index][column] = "0"
        return rows
    if fault == "schema_drift":  # column renamed by the supplier
        for row in rows:
            row["Giá bán"] = row.pop(PRICE)
        return rows
    if fault == "mass_missing_prices":
        for index in pick(rng.uniform(0.3, 0.6)):
            rows[index][PRICE] = ""
        return rows
    raise ValueError(f"Unknown fault: {fault}")


def batches(
    seed: int,
    *,
    normal: int,
    per_silent_fault: int = 0,
    per_obvious_fault: int = 0,
) -> Iterator[Batch]:
    rng = np.random.default_rng(seed)
    for _ in range(normal):
        yield Batch(normal_rows(rng), "normal")
    for fault in SILENT_FAULTS:
        for _ in range(per_silent_fault):
            yield Batch(inject(rng, normal_rows(rng), fault), fault)
    for fault in OBVIOUS_FAULTS:
        for _ in range(per_obvious_fault):
            yield Batch(inject(rng, normal_rows(rng), fault), fault)
