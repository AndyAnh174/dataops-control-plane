"""Diagrams and charts of the thesis report (docs/report/figures/*.png).

    python docs/report/make_figures.py

Needs matplotlib only. Numbers come from the benchmark result files in the repository.
"""

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent / "figures"
plt.rcParams["font.family"] = ["Segoe UI", "Arial", "DejaVu Sans"]

INK = "#1f2a44"
MUTED = "#5b6475"
BLUE = ("#e8f0fe", "#3367d6")
GREEN = ("#e6f4ea", "#1e8e3e")
ORANGE = ("#fef3e2", "#e37400")
RED = ("#fce8e6", "#c5221f")
PURPLE = ("#f3e8fd", "#8430ce")
GREY = ("#f1f3f4", "#5f6368")


def canvas(width, height):
    fig, ax = plt.subplots(figsize=(width, height))
    ax.set_xlim(0, width * 10)
    ax.set_ylim(0, height * 10)
    ax.axis("off")
    return fig, ax


def box(ax, x, y, w, h, text, colors=BLUE, size=10, bold=False, round_=1.2, align="center"):
    fill, edge = colors
    ax.add_patch(
        FancyBboxPatch(
            (x, y), w, h, boxstyle=f"round,pad=0,rounding_size={round_}",
            facecolor=fill, edgecolor=edge, linewidth=1.4, zorder=3,
        )
    )
    tx = x + w / 2 if align == "center" else x + 1.2
    ax.text(tx, y + h / 2, text, ha=align, va="center", fontsize=size, color=INK,
            fontweight="bold" if bold else "normal", linespacing=1.35, wrap=True, zorder=4)


def group(ax, x, y, w, h, title, colors=GREY):
    fill, edge = colors
    ax.add_patch(
        FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0,rounding_size=1.5",
                       facecolor=fill, edgecolor=edge, linewidth=1.2, linestyle="--", alpha=0.55)
    )
    ax.text(x + 1.2, y + h - 1.6, title, ha="left", va="center", fontsize=11, color=edge,
            fontweight="bold")


def arrow(ax, a, b, label="", color=INK, style="-|>", curve=0.0, size=8.5, dashed=False,
          label_pos=0.5, offset=(0, 1.0)):
    patch = FancyArrowPatch(
        a, b, arrowstyle=style, mutation_scale=13, color=color, linewidth=1.3,
        connectionstyle=f"arc3,rad={curve}", linestyle="--" if dashed else "-",
    )
    ax.add_patch(patch)
    if label:
        lx = a[0] + (b[0] - a[0]) * label_pos + offset[0]
        ly = a[1] + (b[1] - a[1]) * label_pos + offset[1]
        ax.text(lx, ly, label, ha="center", va="center", fontsize=size, color=MUTED,
                bbox={"facecolor": "white", "edgecolor": "none", "pad": 1.0, "alpha": 0.9})


def save(fig, name):
    OUT.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT / name, dpi=180, bbox_inches="tight", facecolor="white")
    plt.close(fig)


# --------------------------------------------------------------------------- diagrams


def architecture():
    fig, ax = canvas(16, 9.6)
    group(ax, 1, 8, 36, 86, "Dự án sử dụng (CI/CD)", BLUE)
    box(ax, 4, 74, 30, 9, "Jenkins / GitLab CI /\nGitHub Actions", BLUE, bold=True)
    box(ax, 4, 52, 30, 15, "dataops-cli (1 file Python)\nevent · logs · profile CSV\nreport --gate · verify", BLUE)
    box(ax, 4, 34, 30, 11, "Cấu hình kiểm thử dữ liệu\n(JSON: cột, luật, đặc trưng)", GREY, size=9)
    box(ax, 4, 14, 30, 13, "Job phục hồi\nRETRY · QUARANTINE ·\nROLLBACK (blue/green)", ORANGE)

    group(ax, 42, 8, 70, 86, "DataOps Platform (FastAPI, một image Docker)", GREEN)
    box(ax, 45, 74, 30, 11, "Ingestion API\n/events · /logs · /reports", GREEN, bold=True)
    box(ax, 79, 74, 30, 11, "Web Console\nproject · token · incident · duyệt", GREEN, bold=True)
    box(ax, 45, 56, 30, 12, "Chấm điểm bất thường\nIsolation Forest + robust z\n(model riêng mỗi project)", PURPLE, size=9)
    box(ax, 79, 56, 30, 12, "Incident Automation Worker\nhàng đợi job, retry có giới hạn", GREEN, size=9)
    box(ax, 45, 37, 20, 12, "Evidence\nCollector", GREEN, size=9.5)
    box(ax, 68, 37, 20, 12, "Agentic RCA\n(LangGraph +\nHybrid RAG)", PURPLE, size=9.5)
    box(ax, 91, 37, 18, 12, "Policy\n3 mức", ORANGE, size=9.5)
    box(ax, 45, 14, 64, 14, "Recovery Executors\nJenkins buildWithParameters · GitHub workflow_dispatch · Webhook ký HMAC-SHA256\n→ chờ verification callback → RESOLVED / ACTION_REQUIRED", ORANGE, size=9.5)

    group(ax, 117, 8, 42, 86, "Lưu trữ và AI", GREY)
    box(ax, 120, 72, 36, 12, "PostgreSQL\nrun · incident · RCA · plan · audit", BLUE, size=9)
    box(ax, 120, 52, 36, 14, "Elasticsearch\nlog pipeline +\nknowledge index (BM25 + vector)", BLUE, size=9)
    box(ax, 120, 31, 36, 15, "LLM / Embedding provider\nOllama · OpenAI · Gemini ·\nAnthropic · DeepSeek ·\nrules (offline)", PURPLE, size=9)
    box(ax, 120, 14, 36, 11, "Thư mục model\nprovider__owner__repo/", PURPLE, size=9)

    arrow(ax, (19, 74), (19, 67))
    arrow(ax, (19, 45), (19, 52), "")
    arrow(ax, (34, 60), (45, 79), "HTTPS + token\nproject", offset=(0, 0))
    arrow(ax, (60, 74), (60, 68), "data-quality\nreport", offset=(6, 0))
    arrow(ax, (75, 62), (79, 62))
    arrow(ax, (94, 56), (94, 49))
    arrow(ax, (79, 56), (55, 49), curve=0.0)
    arrow(ax, (65, 43), (68, 43))
    arrow(ax, (88, 43), (91, 43))
    arrow(ax, (100, 37), (90, 28))
    arrow(ax, (45, 21), (34, 21), "kích hoạt", offset=(0, 1.5))
    arrow(ax, (19, 27), (42, 32), "verify → API", curve=-0.25, dashed=True, offset=(-4, 2))
    arrow(ax, (112, 78), (120, 78), "SQL", offset=(0, 2))
    arrow(ax, (112, 59), (120, 59), "log,\ntri thức", offset=(0, 3.5))
    arrow(ax, (112, 39), (120, 39), "LLM,\nembed", offset=(0, 3.5))
    arrow(ax, (120, 20), (112, 20), "nạp\nmodel", offset=(0, 3.5))
    save(fig, "01-kien-truc-tong-the.png")


def closed_loop():
    fig, ax = canvas(16, 5.2)
    steps = [
        (2, "Build CI\nchạy kiểm thử", BLUE),
        (22, "Thất bại / batch\nbất thường", RED),
        (42, "Incident\nOPEN", RED),
        (62, "Thu thập\nevidence", GREEN),
        (82, "RCA\n(luật hoặc LLM)", PURPLE),
        (102, "Policy\n3 mức", ORANGE),
        (122, "Executor\nkích hoạt job", ORANGE),
        (142, "Job phục hồi\nkiểm thử lại", BLUE),
    ]
    for x, text, color in steps:
        box(ax, x, 34, 16, 14, text, color, size=9.5)
    for (x1, *_), (x2, *_) in zip(steps, steps[1:]):
        arrow(ax, (x1 + 16, 41), (x2, 41))
    box(ax, 122, 6, 36, 11, "verify PASSED → RESOLVED\nverify FAILED → ACTION_REQUIRED", GREEN, size=9.5)
    arrow(ax, (150, 34), (145, 17))
    box(ax, 88, 6, 28, 11, "Người duyệt trên console\n(mức 3: rollback)", GREY, size=9.5)
    arrow(ax, (110, 34), (104, 17), dashed=True)
    arrow(ax, (116, 14), (126, 34), "duyệt", dashed=True, curve=-0.2, offset=(-3, 0))
    box(ax, 2, 6, 80, 11, "Mức 1 RETRY lỗi nguồn tạm thời · Mức 2 QUARANTINE batch dữ liệu xấu (tự động, có giới hạn)\n"
        "Mức 3 ROLLBACK / CREATE_PR luôn chờ người duyệt · độ tin cậy RCA < 0,80 → không tự động", GREY, size=9)
    save(fig, "02-vong-tu-dong-hoa.png")


def sequence():
    fig, ax = canvas(16, 11)
    actors = ["Jenkins\npipeline", "dataops-cli", "Platform API", "Automation\nworker", "RCA + Policy", "Executor", "Job phục hồi"]
    xs = [10 + i * 23 for i in range(len(actors))]
    for x, name in zip(xs, actors):
        box(ax, x - 9, 98, 18, 9, name, BLUE, size=9.5, bold=True)
        ax.plot([x, x], [20, 98], color="#9aa0a6", linewidth=1, linestyle=":")
    rows = [
        (0, 1, "event RUNNING", 92),
        (1, 2, "POST /events/pipeline", 88),
        (0, 1, "profile batch.csv --config", 83),
        (1, 2, "POST /reports/data-quality", 79),
        (2, 1, "anomaly: is_anomaly = true", 75),
        (1, 0, "exit 3 → giữ batch", 71),
        (0, 1, "logs · event FAILED", 66),
        (1, 2, "POST /logs, /events (FAILED)", 62),
        (2, 3, "mở incident + job tự động", 58),
        (3, 4, "evidence → RCA → plan", 53),
        (4, 3, "QUARANTINE, mức 2 tự duyệt", 49),
        (3, 5, "execute(plan)", 44),
        (5, 6, "webhook ký / buildWithParameters", 40),
        (6, 1, "kiểm thử lại → verify PASSED", 33),
        (1, 2, "POST /verification", 29),
        (2, 3, "incident RESOLVED", 25),
    ]
    for a, b, label, y in rows:
        arrow(ax, (xs[a], y), (xs[b], y), label, size=8.5, offset=(0, 1.6),
              dashed=a > b)
    ax.text(5, 10, "Ví dụ batch catalogue bị nhập giá theo nghìn đồng (kịch bản #202 của demo).\n"
            "Mũi tên nét đứt: phản hồi. Mức 3 (rollback) dừng ở bước plan và chờ người duyệt trên console.",
            fontsize=9, color=MUTED, ha="left", va="center")
    save(fig, "03-sequence-batch-bat-thuong.png")


def state_machine():
    fig, ax = canvas(15, 6.5)
    nodes = {
        "OPEN": (2, 30, RED),
        "COLLECTING_EVIDENCE": (24, 30, GREEN),
        "ANALYZING": (52, 30, PURPLE),
        "ANALYSIS_FAILED": (52, 6, RED),
        "ACTION_REQUIRED": (84, 6, ORANGE),
        "RECOVERING": (84, 50, ORANGE),
        "RESOLVED": (120, 50, GREEN),
    }
    for name, (x, y, color) in nodes.items():
        box(ax, x, y, 24 if len(name) > 12 else 20, 10, name, color, size=9, bold=True)
    arrow(ax, (22, 35), (24, 35))
    arrow(ax, (48, 35), (52, 35), "")
    arrow(ax, (62, 30), (62, 16), "LLM lỗi /\nsai schema", offset=(8, 0))
    arrow(ax, (72, 35), (84, 52), "mức 1–2\ntự duyệt", offset=(-4, 3))
    arrow(ax, (72, 33), (86, 16), "cần duyệt /\nbị từ chối", offset=(4, 2))
    arrow(ax, (76, 11), (84, 11))
    arrow(ax, (96, 16), (96, 50), "được duyệt\n+ thực thi", offset=(8, 0))
    arrow(ax, (104, 55), (120, 55), "verify PASSED", offset=(0, 2))
    arrow(ax, (100, 50), (104, 16), "verify FAILED\n/ dispatch lỗi", curve=-0.35, offset=(12, 0))
    ax.plot([34, 34, 100], [30, 1.5, 1.5], color=INK, linewidth=1.3, linestyle="--")
    arrow(ax, (100, 1.5), (100, 6), dashed=True)
    ax.text(42, 3.4, "thiếu evidence", fontsize=8.5, color=MUTED, ha="left", va="center")
    save(fig, "04-state-machine-incident.png")


def policy():
    fig, ax = canvas(14, 5.6)
    box(ax, 2, 40, 40, 12, "Mức 1 — tự động\nRETRY khi SOURCE_TIMEOUT\n(tối đa 2 lần / commit)", GREEN, size=9.5)
    box(ax, 48, 40, 42, 12, "Mức 2 — tự động\nQUARANTINE khi SCHEMA_DRIFT, MISSING_VALUES,\nDATA_QUALITY_VALIDITY, VOLUME_ANOMALY", GREEN, size=9)
    box(ax, 96, 40, 42, 12, "Mức 3 — chờ người duyệt\nROLLBACK_IMAGE, CREATE_PR,\nmọi hành động thay đổi khác", ORANGE, size=9.5)
    box(ax, 2, 14, 64, 16, "Điều kiện chung để tự động: RCA hợp lệ theo schema, mọi khẳng định có citation\n"
        "tới evidence của chính incident, độ tin cậy ≥ 0,80, hành động đúng loại lỗi,\n"
        "DATAOPS_AUTOMATIC_RECOVERY_ENABLED = true", GREY, size=9)
    box(ax, 72, 14, 66, 16, "ESCALATE / UNKNOWN → DENIED (chỉ thông báo)\nExecutor tự kiểm tra lại tham số: rollback chỉ cho frontend/backend,\n"
        "idempotency key mỗi lần thử, verification callback bắt buộc", RED, size=9)
    save(fig, "05-policy-3-muc.png")


def benchmark_pipeline():
    fig, ax = canvas(16, 6.4)
    box(ax, 2, 36, 26, 18, "simulate.py (có seed)\nCSV catalogue giống\nfile import thật", BLUE, size=9.5)
    box(ax, 34, 46, 30, 10, "Train: 400 batch bình thường", GREEN, size=9.5)
    box(ax, 34, 33, 30, 10, "Hiệu chỉnh: 300 batch bình thường", GREEN, size=9.5)
    box(ax, 34, 14, 30, 16, "Test: 480 batch\n200 bình thường + 240 lỗi lặng\n(6 loại) + 40 lỗi hiển nhiên (2 loại)", ORANGE, size=9.5)
    box(ax, 70, 30, 24, 16, "Profile số\n14 đặc trưng\n(dataops-cli profile)", PURPLE, size=9.5)
    box(ax, 100, 30, 28, 22, "So sánh 5 phương pháp\nrules · z-score cổ điển ·\nIsolation Forest · robust z ·\nhybrid (IF hoặc robust z)", PURPLE, size=9.5)
    box(ax, 134, 30, 24, 22, "Precision · Recall\nF1 · FPR\nRecall lỗi lặng\nRecall theo loại lỗi", GREY, size=9.5)
    box(ax, 70, 4, 88, 14, "Chạy 2 nơi: máy local (Python 3.11) và Google Colab (Python 3.13, scikit-learn 1.9.1)\n"
        "→ cùng ngưỡng (IF −0,5382; robust z 3,148) và cùng toàn bộ chỉ số", BLUE, size=9.5)
    arrow(ax, (28, 47), (34, 51))
    arrow(ax, (28, 44), (34, 38))
    arrow(ax, (28, 40), (34, 24))
    arrow(ax, (64, 45), (70, 41))
    arrow(ax, (64, 22), (70, 34))
    arrow(ax, (94, 38), (100, 40))
    arrow(ax, (128, 41), (134, 41))
    save(fig, "06-quy-trinh-benchmark.png")


def deployment():
    fig, ax = canvas(15, 6.6)
    group(ax, 1, 2, 92, 60, "docker compose -f compose.release.yaml up -d", GREEN)
    box(ax, 62, 34, 28, 18, "platform\nghcr.io/andyanh174/\ndataops-control-plane", GREEN, size=9.5, bold=True)
    box(ax, 34, 40, 22, 12, "postgres:17.6", BLUE, size=9.5)
    box(ax, 34, 22, 22, 12, "elasticsearch:9.4.4", BLUE, size=9.5)
    box(ax, 5, 40, 22, 12, "ollama\n(profile tuỳ chọn)", GREY, size=9)
    box(ax, 62, 8, 28, 14, "./models (read-only)\nprovider__owner__repo/", PURPLE, size=9)
    box(ax, 5, 8, 51, 10, ".env: mật khẩu Postgres, provider AI\n(mặc định offline: rules + none)", GREY, size=9)
    arrow(ax, (62, 46), (56, 46))
    arrow(ax, (62, 40), (56, 29))
    arrow(ax, (76, 22), (76, 34))
    arrow(ax, (68, 52), (16, 52), "LLM khi bật", dashed=True, curve=0.12, offset=(0, 4.5))
    group(ax, 98, 2, 50, 60, "CI của dự án", BLUE)
    box(ax, 101, 36, 44, 16, "curl $DATAOPS_URL/agent/dataops-cli.py\n(hoặc commit sẵn vào repo)", BLUE, size=9)
    box(ax, 101, 12, 44, 16, "Jenkinsfile / .gitlab-ci.yml /\nworkflow GitHub Actions", BLUE, size=9)
    arrow(ax, (101, 44), (90, 44), "HTTP\n:8000", offset=(0, 4))
    arrow(ax, (123, 28), (123, 36))
    save(fig, "07-trien-khai-compose.png")


def data_model():
    fig, ax = canvas(17, 9.4)
    tables = {
        "users / memberships": (2, 76), "workspaces": (30, 76), "projects": (58, 76),
        "integration_tokens": (88, 76),
        "processed_events": (30, 56), "pipeline_runs": (58, 56), "pipeline_reports": (88, 56),
        "evidence": (30, 36), "incidents": (58, 36), "automation_jobs": (88, 36),
        "rca_reports": (58, 16), "recovery_plans": (88, 16), "recovery_attempts": (116, 16),
        "recovery_events": (144, 16),
    }
    links = [
        ("users / memberships", "workspaces"), ("workspaces", "projects"),
        ("projects", "integration_tokens"), ("projects", "pipeline_runs"),
        ("pipeline_runs", "processed_events"), ("pipeline_runs", "pipeline_reports"),
        ("pipeline_runs", "incidents"), ("incidents", "evidence"), ("incidents", "automation_jobs"),
        ("incidents", "rca_reports"), ("rca_reports", "recovery_plans"),
        ("recovery_plans", "recovery_attempts"), ("recovery_attempts", "recovery_events"),
    ]
    for a, b in links:
        (x1, y1), (x2, y2) = tables[a], tables[b]
        ax.plot([x1 + 12, x2 + 12], [y1 + 5, y2 + 5], color="#9aa0a6", linewidth=1.3)
    for name, (x, y) in tables.items():
        box(ax, x, y, 24, 10, name, ORANGE if "recovery" in name else BLUE, size=9.5, bold=True)
    ax.text(2, 5, "Mọi bản ghi gắn với project qua pipeline_runs.project_id; token chỉ ghi được vào project của nó.\n"
            "incidents.trigger_event_id → processed_events (khoá ngoại); evidence có checksum và citation_id.",
            fontsize=9, color=MUTED, ha="left", va="center")
    save(fig, "08-mo-hinh-du-lieu.png")


# --------------------------------------------------------------------------- charts


def method_chart():
    data = json.loads((ROOT / "benchmark/anomaly/report/anomaly-eval.json").read_text("utf-8"))
    metrics = data["methods"]
    names = [n for n in ("rules", "z_score_classic", "isolation_forest", "robust_z", "hybrid")]
    labels = ["Luật tĩnh", "z-score cổ điển", "Isolation Forest", "Robust z", "Hybrid"]
    silent = [metrics[n]["silent_faults_only"]["recall"] for n in names]
    fpr = [metrics[n]["all_faults"]["false_positive_rate"] for n in names]
    f1 = [metrics[n]["all_faults"]["f1"] for n in names]
    fig, ax = plt.subplots(figsize=(10, 4.6))
    x = range(len(names))
    width = 0.27
    for offset, values, label, color in (
        (-width, silent, "Recall lỗi lặng", "#3367d6"),
        (0, f1, "F1", "#1e8e3e"),
        (width, fpr, "Tỉ lệ báo động giả (FPR)", "#e37400"),
    ):
        bars = ax.bar([i + offset for i in x], values, width, label=label, color=color)
        for bar, value in zip(bars, values):
            ax.text(bar.get_x() + bar.get_width() / 2, value + 0.015, f"{value:.3f}".replace(".", ","),
                    ha="center", fontsize=8)
    ax.set_xticks(list(x), labels)
    ax.set_ylim(0, 1.12)
    ax.set_ylabel("Giá trị")
    ax.set_title("So sánh phương pháp trên 480 batch test (dữ liệu mô phỏng có seed)")
    ax.legend(frameon=False, ncols=3, loc="upper left")
    ax.spines[["top", "right"]].set_visible(False)
    save(fig, "09-so-sanh-phuong-phap.png")


if __name__ == "__main__":
    architecture()
    closed_loop()
    sequence()
    state_machine()
    policy()
    benchmark_pipeline()
    deployment()
    data_model()
    method_chart()
    print("written to", OUT)
