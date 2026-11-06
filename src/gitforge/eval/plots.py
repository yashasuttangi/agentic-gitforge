"""Plots for the evaluation results (SVG). Needs matplotlib: ``uv sync --extra eval``.

The SVGs are deterministic (fixed ids, no date), so re-running reproduces them exactly.
Every number plotted is also in ``results.md``, which serves as the table view.
"""

from pathlib import Path
from typing import Any

from gitforge.eval.matching import VIEWS
from gitforge.eval.metrics import STAGE_ORDER, Stage
from gitforge.eval.report import Results

SURFACE = "#fcfcfb"
INK = "#0b0b0b"
INK_SECONDARY = "#52514e"
MUTED = "#898781"
GRID = "#e1e0d9"
BASELINE = "#c3c2b7"
SERIES = ["#2a78d6", "#eb6834"]  # categorical slots 1-2 (repos)
# Caught stages take categorical slots 1-4 in order; "clean" is neutral; "escaped" is the
# critical status color. Validated: adjacent CVD ΔE >= 9.1, labels carry the counts.
STAGE_COLORS = {
    Stage.PREDICTED: "#2a78d6",
    Stage.DETECTED: "#eb6834",
    Stage.CONFLICT: "#1baf7a",
    Stage.TESTS: "#eda100",
    Stage.CLEAN: "#d9d8d1",
    Stage.ESCAPED: "#d03b3b",
}
LABEL_ON = {Stage.TESTS: INK, Stage.CLEAN: INK}  # dark labels on light fills, white otherwise


class PlotsUnavailable(RuntimeError):
    pass


def write_plots(results: Results, out: Path) -> list[Path]:
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError as exc:
        raise PlotsUnavailable("plots need matplotlib: uv sync --extra eval") from exc

    plt.rcParams.update(
        {
            "svg.hashsalt": "gitforge-eval",
            "svg.fonttype": "none",
            "font.family": "sans-serif",
            "font.size": 10,
            "text.color": INK,
            "axes.labelcolor": INK_SECONDARY,
            "axes.edgecolor": BASELINE,
            "xtick.color": MUTED,
            "ytick.color": INK_SECONDARY,
            "figure.facecolor": SURFACE,
            "axes.facecolor": SURFACE,
        }
    )
    out.mkdir(parents=True, exist_ok=True)
    paths = [
        _stages(plt, results, out / "stages.svg"),
        _costs(plt, results, out / "costs.svg"),
        _matching(plt, results, out / "matching.svg"),
    ]
    plt.close("all")
    return paths


def _stages(plt: Any, results: Results, path: Path) -> Path:
    totals = results.totals()
    names = [c.name for c in results.configurations]
    fig, ax = plt.subplots(figsize=(8, 0.6 * len(names) + 1.6))
    for row, name in enumerate(reversed(names)):
        left = 0
        for stage in STAGE_ORDER:
            count = totals[name].stages[stage.value]
            if not count:
                continue
            ax.barh(row, count, left=left, height=0.6, color=STAGE_COLORS[stage],
                    edgecolor=SURFACE, linewidth=2)  # fmt: skip
            ax.text(left + count / 2, row, str(count), ha="center", va="center",
                    color=LABEL_ON.get(stage, "#ffffff"), fontsize=9)  # fmt: skip
            left += count
    ax.set_yticks(range(len(names)), list(reversed(names)))
    ax.set_xlabel("scenarios, by the stage that first caught the collision")
    _recessive(ax, grid_axis="x")
    handles = [plt.Rectangle((0, 0), 1, 1, color=STAGE_COLORS[s]) for s in STAGE_ORDER]
    ax.legend(handles, [s.value for s in STAGE_ORDER], ncol=len(STAGE_ORDER), frameon=False,
              loc="lower left", bbox_to_anchor=(0, 1.02), fontsize=9, handlelength=1)  # fmt: skip
    return _save(fig, path)


def _costs(plt: Any, results: Results, path: Path) -> Path:
    totals = results.totals()
    names = [c.name for c in results.configurations]
    measures = [
        ("broken_landed", "broken merges landed"),
        ("rework", "rework (rejected submissions)"),
        ("stale_calls", "stale calls (uninformed)"),
    ]
    fig, axes = plt.subplots(1, len(measures), figsize=(9, 2.8), sharey=False)
    for ax, (key, title) in zip(axes, measures, strict=True):
        values = [totals[n].sums[key] for n in names]
        bars = ax.bar(
            range(len(names)), values, width=0.6, color=SERIES[0], edgecolor=SURFACE, linewidth=2
        )
        ax.bar_label(bars, padding=2, color=INK_SECONDARY, fontsize=9)
        ax.set_xticks(range(len(names)), names, rotation=20, ha="right")
        ax.set_title(title, fontsize=10, color=INK, loc="left")
        ax.set_ylim(0, max([*values, 1]) * 1.25)
        _recessive(ax, grid_axis="y")
    fig.tight_layout()
    return _save(fig, path)


def _matching(plt: Any, results: Results, path: Path) -> Path:
    repos = sorted({repo for repo, _ in results.matching})
    views = [
        v
        for v in VIEWS
        if any(
            results.matching.get((r, v)) and results.matching[(r, v)].recall is not None
            for r in repos
        )
    ]
    fig, axes = plt.subplots(1, 2, figsize=(9, 3.2), sharey=True)
    width = 0.8 / len(repos)
    for ax, (metric, title) in zip(
        axes, [("precision", "precision"), ("recall", "recall")], strict=True
    ):
        for i, repo in enumerate(repos):
            values = []
            xs = [x + (i - (len(repos) - 1) / 2) * width for x in range(len(views))]
            for x, view in zip(xs, views, strict=True):
                score = results.matching.get((repo, view))
                value = getattr(score, metric) if score is not None else None
                values.append(value if value is not None else 0.0)
                if value is None:  # undefined: nothing matched (precision) or nothing to find
                    ax.text(x, 0.02, "n/a", ha="center", va="bottom", rotation=90,
                            color=MUTED, fontsize=8)  # fmt: skip
            ax.bar(
                xs,
                values,
                width=width,
                color=SERIES[i],
                edgecolor=SURFACE,
                linewidth=1.5,
                label=repo,
            )
        ax.set_xticks(range(len(views)), views, rotation=30, ha="right")
        ax.set_ylim(0, 1.05)
        ax.set_title(title, fontsize=10, color=INK, loc="left")
        _recessive(ax, grid_axis="y")
    axes[0].legend(
        frameon=False, fontsize=9, loc="lower left", bbox_to_anchor=(0, 1.08), ncol=len(repos)
    )
    fig.tight_layout()
    return _save(fig, path)


def _recessive(ax: Any, grid_axis: str) -> None:
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    ax.spines["left" if grid_axis == "y" else "bottom"].set_visible(False)
    ax.grid(axis=grid_axis, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    ax.tick_params(length=0)


def _save(fig: Any, path: Path) -> Path:
    fig.savefig(path, format="svg", bbox_inches="tight", metadata={"Date": None})
    return path
