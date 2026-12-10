"""Export the numeric profile of every healthy data-quality report as JSON lines.

Training data for the anomaly model (see benchmark/anomaly/colab_train_anomaly.ipynb).
Same as `python -m dataops_control_plane.anomaly_cli export`; kept for existing instructions.

    python scripts/export_dq_profiles.py --project-ref AndyAnh174/BanThuoc-SEO > profiles.jsonl
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from dataops_control_plane.anomaly_cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main(["export", *sys.argv[1:]]))
