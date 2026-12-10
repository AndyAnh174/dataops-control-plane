"""Data-quality anomaly detection with an Isolation Forest.

Rule-based data tests (null rate above 10 %, schema mismatch...) catch obvious failures but
miss batches that pass every rule and are still wrong: a catalogue that shrank by a third,
prices entered in thousands instead of VND, a slow rise of duplicate SKUs. The model learns
what normal batches look like from the numeric profile the pipeline already reports, and
flags batches that are isolated quickly from that history.

The model is trained offline (`python -m dataops_control_plane.anomaly_cli train`) on batches
of normal runs only (unsupervised), saved with a model card, and loaded by the platform to
score every data-quality report it receives.
"""

import hashlib
import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import joblib
import numpy as np
import sklearn
from sklearn.ensemble import IsolationForest

MODEL_FILE = "model.joblib"
CARD_FILE = "model-card.json"
FEATURE_SET_VERSION = "dq-profile-v1"


class AnomalyModelUnavailable(RuntimeError):
    pass


def features_from_report(payload: Mapping[str, object]) -> dict[str, float]:
    """Numeric features of one data-quality report (schema 1.1 `profile` + row count)."""
    features: dict[str, float] = {}
    dataset = payload.get("dataset")
    if isinstance(dataset, Mapping) and isinstance(dataset.get("row_count"), int | float):
        features["row_count"] = float(dataset["row_count"])
    profile = payload.get("profile")
    if isinstance(profile, Mapping):
        for name, value in profile.items():
            if isinstance(value, int | float) and math.isfinite(float(value)):
                features[str(name)] = float(value)
    return features


@dataclass(frozen=True)
class FeatureContribution:
    feature: str
    value: float
    typical: float
    robust_z: float


@dataclass(frozen=True)
class AnomalyScore:
    score: float
    threshold: float
    max_robust_z: float
    z_threshold: float
    is_anomaly: bool
    triggered_by: list[str]
    model_version: str
    contributions: list[FeatureContribution]
    missing_features: list[str]

    def to_payload(self) -> dict[str, object]:
        return {
            "score": round(self.score, 6),
            "threshold": round(self.threshold, 6),
            "max_robust_z": round(self.max_robust_z, 3),
            "z_threshold": round(self.z_threshold, 3),
            "is_anomaly": self.is_anomaly,
            "triggered_by": self.triggered_by,
            "model_version": self.model_version,
            "feature_set": FEATURE_SET_VERSION,
            "contributions": [asdict(item) for item in self.contributions],
            "missing_features": self.missing_features,
        }


@dataclass
class AnomalyModelCard:
    version: str
    feature_names: list[str]
    feature_medians: list[float]
    feature_scales: list[float]
    threshold: float
    z_threshold: float
    fpr_budget: float
    calibration: str
    n_training_samples: int
    n_calibration_samples: int
    trained_at: str
    sklearn_version: str
    random_state: int
    n_estimators: int
    method: str = "isolation_forest+robust_z"
    feature_set: str = FEATURE_SET_VERSION
    model_sha256: str = ""
    notes: str = ""
    evaluation: dict[str, object] = field(default_factory=dict)


class AnomalyDetector:
    """Hybrid detector, calibrated on normal batches to a false-positive budget.

    - Robust z (median / scaled IQR per feature, with a floor so a feature that is always
      0 in normal batches still reacts) catches a batch where one measure drifts.
    - Isolation Forest catches batches whose measures are each plausible but unusual in
      combination.
    The budget is split between the two; a batch is anomalous when either fires. The
    robust z values double as the explanation shown to operators and to the RCA agent.
    """

    def __init__(self, forest: IsolationForest, card: AnomalyModelCard) -> None:
        self._forest = forest
        self.card = card

    @classmethod
    def train(
        cls,
        rows: Sequence[Mapping[str, float]],
        *,
        calibration_rows: Sequence[Mapping[str, float]] | None = None,
        feature_names: Sequence[str] | None = None,
        fpr_budget: float = 0.02,
        n_estimators: int = 300,
        random_state: int = 42,
        version: str | None = None,
        notes: str = "",
    ) -> "AnomalyDetector":
        if len(rows) < 30:
            raise ValueError("At least 30 normal batches are needed to train the model")
        if not 0 < fpr_budget < 0.5:
            raise ValueError("fpr_budget must be between 0 and 0.5")
        names = list(feature_names or sorted(set().union(*(row.keys() for row in rows))))
        matrix = np.array(
            [[float(row.get(name, np.nan)) for name in names] for row in rows], dtype=float
        )
        medians = np.nanmedian(matrix, axis=0)
        matrix = np.where(np.isnan(matrix), medians, matrix)
        q75, q25 = np.percentile(matrix, [75, 25], axis=0)
        floor = np.maximum(1e-3, 0.01 * np.abs(medians))
        scales = np.maximum((q75 - q25) / 1.349, floor)
        forest = IsolationForest(
            n_estimators=n_estimators, contamination="auto", random_state=random_state
        ).fit(matrix)
        card = AnomalyModelCard(
            version=version or datetime.now(UTC).strftime("iforest-%Y%m%d%H%M%S"),
            feature_names=names,
            feature_medians=[float(value) for value in medians],
            feature_scales=[float(value) for value in scales],
            threshold=0.0,
            z_threshold=0.0,
            fpr_budget=fpr_budget,
            calibration="held-out normal batches" if calibration_rows else "training batches",
            n_training_samples=len(rows),
            n_calibration_samples=len(calibration_rows or rows),
            trained_at=datetime.now(UTC).isoformat(),
            sklearn_version=sklearn.__version__,
            random_state=random_state,
            n_estimators=n_estimators,
            notes=notes,
        )
        detector = cls(forest, card)
        reference = calibration_rows or rows
        forest_scores, robust_z = detector.score_matrix(reference)
        card.threshold = float(np.quantile(forest_scores, fpr_budget / 2))
        card.z_threshold = float(np.quantile(robust_z, 1 - fpr_budget / 2))
        return detector

    def _matrix(self, rows: Sequence[Mapping[str, float]]) -> np.ndarray:
        return np.array(
            [
                [
                    float(row.get(name, self.card.feature_medians[index]))
                    for index, name in enumerate(self.card.feature_names)
                ]
                for row in rows
            ],
            dtype=float,
        )

    def score_matrix(self, rows: Sequence[Mapping[str, float]]) -> tuple[np.ndarray, np.ndarray]:
        """Isolation Forest scores (lower = more anomalous) and max |robust z| per batch."""
        matrix = self._matrix(rows)
        z = (matrix - np.array(self.card.feature_medians)) / np.array(self.card.feature_scales)
        return self._forest.score_samples(matrix), np.abs(z).max(axis=1)

    def predict(self, rows: Sequence[Mapping[str, float]]) -> dict[str, np.ndarray]:
        forest_scores, robust_z = self.score_matrix(rows)
        forest_flag = forest_scores < self.card.threshold
        z_flag = robust_z > self.card.z_threshold
        return {"isolation_forest": forest_flag, "robust_z": z_flag, "hybrid": forest_flag | z_flag}

    def score(self, features: Mapping[str, float], *, top: int = 3) -> AnomalyScore:
        missing = [name for name in self.card.feature_names if name not in features]
        forest_scores, robust_z = self.score_matrix([features])
        score, max_z = float(forest_scores[0]), float(robust_z[0])
        contributions = []
        for index, name in enumerate(self.card.feature_names):
            if name not in features:
                continue
            typical = self.card.feature_medians[index]
            z_value = (features[name] - typical) / self.card.feature_scales[index]
            contributions.append(
                FeatureContribution(
                    feature=name,
                    value=round(float(features[name]), 6),
                    typical=round(typical, 6),
                    robust_z=round(float(z_value), 3),
                )
            )
        contributions.sort(key=lambda item: abs(item.robust_z), reverse=True)
        triggered = []
        if score < self.card.threshold:
            triggered.append("isolation_forest")
        if max_z > self.card.z_threshold:
            triggered.append("robust_z")
        return AnomalyScore(
            score=score,
            threshold=self.card.threshold,
            max_robust_z=max_z,
            z_threshold=self.card.z_threshold,
            is_anomaly=bool(triggered),
            triggered_by=triggered,
            model_version=self.card.version,
            contributions=contributions[:top],
            missing_features=missing,
        )

    def save(self, directory: str | Path) -> Path:
        target = Path(directory)
        target.mkdir(parents=True, exist_ok=True)
        joblib.dump(self._forest, target / MODEL_FILE)
        self.card.model_sha256 = _sha256(target / MODEL_FILE)
        (target / CARD_FILE).write_text(
            json.dumps(asdict(self.card), indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        return target

    @classmethod
    def load(cls, directory: str | Path) -> "AnomalyDetector":
        # joblib files are pickles: loading one runs code. The path comes only from the
        # operator's server configuration (DATAOPS_ANOMALY_MODEL_PATH) and must point to a
        # model the operator trained (dataops_control_plane.anomaly_cli); never load a model
        # received over the API. The checksum catches a model swapped without its card.
        source = Path(directory)
        try:
            card = AnomalyModelCard(**json.loads((source / CARD_FILE).read_text("utf-8")))
            if not card.model_sha256 or card.model_sha256 != _sha256(source / MODEL_FILE):
                raise AnomalyModelUnavailable(f"Model checksum does not match {CARD_FILE}")
            forest = joblib.load(source / MODEL_FILE)
        except (OSError, ValueError, TypeError) as exc:
            raise AnomalyModelUnavailable(f"Cannot load anomaly model from {source}") from exc
        if card.feature_set != FEATURE_SET_VERSION:
            raise AnomalyModelUnavailable(
                f"Model feature set {card.feature_set} does not match {FEATURE_SET_VERSION}"
            )
        if not isinstance(forest, IsolationForest):
            raise AnomalyModelUnavailable("Model file is not an IsolationForest")
        return cls(forest, card)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()
