"""One anomaly model per project: every dataset has its own idea of a normal batch.

`DATAOPS_ANOMALY_MODEL_PATH` is either one model directory (used for every project) or a
directory of model directories named after the project, `<provider>__<owner>__<repo>`
(lower case, "/" replaced by "__"), with an optional `default` used by the others.
"""

import logging
from pathlib import Path

from dataops_control_plane.services.anomaly_detection import (
    CARD_FILE,
    AnomalyDetector,
    AnomalyModelUnavailable,
)

logger = logging.getLogger(__name__)


def project_model_key(provider: str, project_ref: str) -> str:
    return f"{provider}__{project_ref}".replace("/", "__").lower()


class AnomalyModelRegistry:
    def __init__(
        self,
        models: dict[str, AnomalyDetector] | None = None,
        default: AnomalyDetector | None = None,
    ) -> None:
        self._models = dict(models or {})
        self._default = default

    @classmethod
    def load(cls, path: str | Path) -> "AnomalyModelRegistry":
        root = Path(path)
        if (root / CARD_FILE).exists():
            return cls(default=AnomalyDetector.load(root))
        models: dict[str, AnomalyDetector] = {}
        default = None
        for directory in sorted(item for item in root.iterdir() if item.is_dir()):
            if not (directory / CARD_FILE).exists():
                continue
            try:
                detector = AnomalyDetector.load(directory)
            except AnomalyModelUnavailable:
                logger.warning("Skipping anomaly model %s", directory)
                continue
            if directory.name == "default":
                default = detector
            else:
                models[directory.name.lower()] = detector
        return cls(models, default)

    def for_project(self, provider: str, project_ref: str) -> AnomalyDetector | None:
        return self._models.get(project_model_key(provider, project_ref), self._default)

    @property
    def names(self) -> list[str]:
        return sorted(self._models) + (["default"] if self._default else [])
