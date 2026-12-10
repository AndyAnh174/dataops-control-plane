"""Train the Isolation Forest on normal batches and compare it with rule and z-score tests.

Usage (locally or in Colab, from benchmark/anomaly):

    python evaluate.py --out results --model-dir model

Writes:
- results/anomaly-eval.json   all metrics, per fault type, plus the configuration
- results/summary.md          table for the report
- results/figures/*.png       only when matplotlib is installed (Colab has it)
- model/model.joblib + model/model-card.json   the artefact the platform loads
"""

import argparse
import json
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1] / "src"))

from catalog_profile import FEATURE_NAMES, profile_catalog_rows, rule_based_checks  # noqa: E402
from simulate import OBVIOUS_FAULTS, SILENT_FAULTS, batches  # noqa: E402

from dataops_control_plane.services.anomaly_detection import AnomalyDetector  # noqa: E402


def _metrics(predicted: np.ndarray, actual: np.ndarray) -> dict[str, float]:
    tp = int(np.sum(predicted & actual))
    fp = int(np.sum(predicted & ~actual))
    fn = int(np.sum(~predicted & actual))
    tn = int(np.sum(~predicted & ~actual))
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "tn": tn,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "false_positive_rate": round(fp / (fp + tn), 4) if fp + tn else 0.0,
    }


def run(args: argparse.Namespace) -> dict[str, object]:
    train = list(batches(args.train_seed, normal=args.train_normal))
    calibration = list(batches(args.calibration_seed, normal=args.calibration_normal))
    test = list(
        batches(
            args.test_seed,
            normal=args.test_normal,
            per_silent_fault=args.per_fault,
            per_obvious_fault=args.per_obvious_fault,
        )
    )
    train_features = [profile_catalog_rows(batch.rows) for batch in train]
    test_features = [profile_catalog_rows(batch.rows) for batch in test]
    labels = np.array([batch.label for batch in test])
    actual = labels != "normal"

    detector = AnomalyDetector.train(
        train_features,
        calibration_rows=[profile_catalog_rows(batch.rows) for batch in calibration],
        feature_names=FEATURE_NAMES,
        fpr_budget=args.fpr_budget,
        n_estimators=args.n_estimators,
        random_state=args.random_state,
        version=args.model_version,
        notes="Trained on simulated BanThuoc catalogue import batches (normal only).",
    )
    scores, _ = detector.score_matrix(test_features)
    model_predictions = detector.predict(test_features)
    predictions = {
        "rules": np.array(
            [not all(check["success"] for check in rule_based_checks(batch.rows)) for batch in test]
        ),
    }
    train_matrix = np.array([[row[name] for name in FEATURE_NAMES] for row in train_features])
    mean = train_matrix.mean(axis=0)
    std = np.where(train_matrix.std(axis=0) > 0, train_matrix.std(axis=0), 1.0)
    test_matrix = np.array([[row[name] for name in FEATURE_NAMES] for row in test_features])
    predictions["z_score_classic"] = (np.abs((test_matrix - mean) / std) > args.z_threshold).any(
        axis=1
    )
    predictions.update(model_predictions)
    predictions["rules_or_hybrid"] = predictions["rules"] | predictions["hybrid"]

    silent = np.isin(labels, SILENT_FAULTS) | (labels == "normal")
    results: dict[str, object] = {
        "config": vars(args),
        "features": list(FEATURE_NAMES),
        "train_batches": len(train),
        "test_batches": len(test),
        "threshold": detector.card.threshold,
        "z_threshold": detector.card.z_threshold,
        "calibration_batches": len(calibration),
        "methods": {},
    }
    for method, predicted in predictions.items():
        per_fault = {
            fault: round(float(np.mean(predicted[labels == fault])), 4)
            for fault in (*SILENT_FAULTS, *OBVIOUS_FAULTS)
            if np.any(labels == fault)
        }
        results["methods"][method] = {
            "all_faults": _metrics(predicted, actual),
            "silent_faults_only": _metrics(predicted[silent], actual[silent]),
            "recall_per_fault": per_fault,
        }

    detector.card.evaluation = {
        name: values["all_faults"] for name, values in results["methods"].items()
    }
    model_dir = detector.save(args.model_dir)
    results["model_dir"] = str(model_dir)
    results["model_version"] = detector.card.version

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "anomaly-eval.json").write_text(
        json.dumps(results, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8"
    )
    (out / "summary.md").write_text(_markdown(results), encoding="utf-8")
    _figures(out / "figures", labels, scores, detector.card.threshold, results)
    return results


def _markdown(results: dict[str, object]) -> str:
    methods = results["methods"]
    lines = [
        "# Data-quality anomaly detection: evaluation",
        "",
        f"Train: {results['train_batches']} normal batches; calibration: "
        f"{results['calibration_batches']} held-out normal batches; test: "
        f"{results['test_batches']} batches. Isolation Forest threshold "
        f"{results['threshold']:.4f}, robust z threshold {results['z_threshold']:.2f}.",
        "",
        "| Method | Precision | Recall | F1 | FPR | Recall (silent faults) |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for name, values in methods.items():
        overall, silent = values["all_faults"], values["silent_faults_only"]
        lines.append(
            f"| {name} | {overall['precision']:.3f} | {overall['recall']:.3f} | "
            f"{overall['f1']:.3f} | {overall['false_positive_rate']:.3f} | {silent['recall']:.3f} |"
        )
    faults = list(next(iter(methods.values()))["recall_per_fault"])
    lines += ["", "Recall per fault type:", "", "| Fault | " + " | ".join(methods) + " |"]
    lines.append("|---|" + "---:|" * len(methods))
    for fault in faults:
        cells = " | ".join(f"{methods[m]['recall_per_fault'][fault]:.2f}" for m in methods)
        lines.append(f"| {fault} | {cells} |")
    lines += [
        "",
        "Silent faults pass every rule by construction; obvious faults are caught by rules.",
        "Data is simulated (seeded); see benchmark/anomaly/README.md for limitations.",
        "",
    ]
    return "\n".join(lines)


def _figures(directory: Path, labels, scores, threshold, results) -> None:
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return
    directory.mkdir(parents=True, exist_ok=True)
    figure, axis = plt.subplots(figsize=(8, 4))
    axis.hist(scores[labels == "normal"], bins=40, alpha=0.6, label="normal")
    axis.hist(scores[labels != "normal"], bins=40, alpha=0.6, label="faulty")
    axis.axvline(threshold, color="black", linestyle="--", label="threshold")
    axis.set_xlabel("Isolation Forest score (lower = more anomalous)")
    axis.set_ylabel("batches")
    axis.legend()
    figure.tight_layout()
    figure.savefig(directory / "score_distribution.png", dpi=200)
    plt.close(figure)

    methods = results["methods"]
    faults = list(next(iter(methods.values()))["recall_per_fault"])
    width = 0.8 / len(methods)
    figure, axis = plt.subplots(figsize=(11.5, 4.5))
    for offset, (name, values) in enumerate(methods.items()):
        positions = np.arange(len(faults)) + offset * width
        axis.bar(positions, [values["recall_per_fault"][f] for f in faults], width, label=name)
    axis.set_xticks(np.arange(len(faults)) + width * (len(methods) - 1) / 2)
    axis.set_xticklabels(faults, rotation=30, ha="right")
    axis.set_ylabel("recall")
    axis.set_ylim(0, 1.05)
    axis.legend(loc="upper left", bbox_to_anchor=(1.01, 1.0), fontsize=8)
    figure.tight_layout()
    figure.savefig(directory / "recall_per_fault.png", dpi=200)
    plt.close(figure)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--out", default=str(HERE / "results"))
    parser.add_argument("--model-dir", default=str(HERE / "model"))
    parser.add_argument("--model-version", default="iforest-catalog-v1")
    parser.add_argument("--train-seed", type=int, default=1)
    parser.add_argument("--test-seed", type=int, default=2)
    parser.add_argument("--calibration-seed", type=int, default=3)
    parser.add_argument("--calibration-normal", type=int, default=300)
    parser.add_argument("--train-normal", type=int, default=400)
    parser.add_argument("--test-normal", type=int, default=200)
    parser.add_argument("--per-fault", type=int, default=40)
    parser.add_argument("--per-obvious-fault", type=int, default=20)
    parser.add_argument("--fpr-budget", type=float, default=0.02)
    parser.add_argument("--n-estimators", type=int, default=300)
    parser.add_argument("--random-state", type=int, default=42)
    parser.add_argument("--z-threshold", type=float, default=3.0)
    results = run(parser.parse_args())
    print(_markdown(results))


if __name__ == "__main__":
    main()
