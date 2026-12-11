"""Render the captured log excerpts in docs/report/logs as terminal-style figures for the report.

    uv run --with matplotlib python docs/report/render_logs.py

The text is the real output of examples/demo/run_demo.py (CI side) and of the platform's
uvicorn access log during that run; only UUIDs are shortened so the lines fit the page.
"""

import re
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

HERE = Path(__file__).parent
OUT = HERE / "figures"
UUID = re.compile(r"([0-9a-f]{8})-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")

BACKGROUND = "#1e1f24"
TEXT = "#d7dae0"
COLOURS = [
    (re.compile(r"--- build|--- run|^\$ "), "#61afef"),
    (re.compile(r"FAILED|is_anomaly\": true|exit code 3|4\d\d |5\d\d "), "#ef6b73"),
    (re.compile(r"recovery job|recovered|verification|VERIFIED"), "#e5c07b"),
    (re.compile(r"SUCCESS|202 Accepted|200 OK|exit code 0|is_anomaly\": false|anomaly model iforest|40/40"), "#98c379"),
]


def colour(line: str) -> str:
    for pattern, value in COLOURS:
        if pattern.search(line):
            return value
    return TEXT


def render(source: str, target: str, title: str) -> None:
    lines = [UUID.sub(r"\1…", line.rstrip()) for line in (HERE / "logs" / source).read_text("utf-8").splitlines()]
    width = max(len(line) for line in lines)
    char_w, line_h = 0.072, 0.19
    fig_w = max(8.0, width * char_w + 0.6)
    fig_h = (len(lines) + 2.2) * line_h
    fig = plt.figure(figsize=(fig_w, fig_h), dpi=200)
    fig.patch.set_facecolor(BACKGROUND)
    ax = fig.add_axes((0, 0, 1, 1))
    ax.set_axis_off()
    ax.set_xlim(0, fig_w)
    ax.set_ylim(fig_h, 0)
    for x, dot in zip((0.22, 0.42, 0.62), ("#ff5f57", "#febc2e", "#28c840"), strict=True):
        ax.add_patch(plt.Circle((x, 0.2), 0.06, color=dot))
    ax.text(fig_w / 2, 0.2, title, color="#9da5b4", ha="center", va="center", fontsize=8, family="Segoe UI")
    for index, line in enumerate(lines):
        ax.text(0.3, (index + 1.9) * line_h, line, color=colour(line), fontsize=7.4, family="Consolas", va="center")
    fig.savefig(OUT / target, facecolor=BACKGROUND)
    plt.close(fig)
    print("wrote", target)


render("ci-build-log.txt", "c05-ci-build-log.png", "Jenkins job banthuoc-catalog-import — dataops-cli (builds #100–#103)")
render("platform-access-log.txt", "c06-platform-access-log.png", "DataOps Platform — uvicorn access log")
render("demo-app-ci-log.txt", "d10-demo-ci-log.png", "dataops-demo-app — data-quality stage + dataops-cli (runs #41–#44)")
