"""Server-side Matplotlib PNG chart generation using a strict non-pink palette."""

from __future__ import annotations

import os
from pathlib import Path

_MPL_CACHE_DIR = Path(__file__).resolve().parent.parent.parent / "instance" / "mplconfig"
_MPL_CACHE_DIR.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("MPLCONFIGDIR", str(_MPL_CACHE_DIR))

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter

from app.services.analytics import (
    AssetAllocationItem,
    CategoryBreakdownItem,
    HoldingAllocationItem,
    MonthlyCashflowPoint,
)
from app.services.projections import ProjectionResult

# Non-pink visual palette aligned with Section 8 design system
NAVY = "#14213D"
SLATE = "#263449"
EMERALD = "#168B68"
TEAL = "#20A4A6"
AMBER = "#E6A23C"
RED = "#D9534F"
MUTED = "#667085"
BORDER = "#E2E8F0"

CATEGORY_PALETTE = [
    "#14213D",
    "#20A4A6",
    "#168B68",
    "#E6A23C",
    "#3B6E8C",
    "#263449",
    "#2E8B57",
    "#C98A2B",
    "#D9534F",
    "#667085",
]


def _inr_axis_formatter(value: float, _pos: int) -> str:
    abs_val = abs(value)
    sign = "-" if value < 0 else ""
    if abs_val >= 1_00_00_000:
        return f"{sign}₹{abs_val / 1_00_00_000:.1f}Cr"
    if abs_val >= 1_00_000:
        return f"{sign}₹{abs_val / 1_00_000:.1f}L"
    if abs_val >= 1_000:
        return f"{sign}₹{abs_val / 1_000:.0f}k"
    return f"{sign}₹{abs_val:.0f}"


def _style_axes(ax: plt.Axes) -> None:
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_color(BORDER)
    ax.spines["bottom"].set_color(BORDER)
    ax.tick_params(colors=SLATE, labelsize=9)
    ax.grid(axis="y", color=BORDER, linestyle="--", linewidth=0.7, alpha=0.8)
    ax.set_axisbelow(True)


def _save_empty_chart(output_path: Path, message: str) -> Path:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig, ax = plt.subplots(figsize=(7.5, 3.6), dpi=150)
    fig.patch.set_facecolor("#FFFFFF")
    ax.set_facecolor("#FFFFFF")
    ax.text(
        0.5,
        0.5,
        message,
        ha="center",
        va="center",
        fontsize=11,
        color=MUTED,
        transform=ax.transAxes,
    )
    ax.axis("off")
    fig.tight_layout()
    fig.savefig(output_path, facecolor="#FFFFFF")
    plt.close(fig)
    return output_path


def generate_cashflow_chart(
    points: list[MonthlyCashflowPoint], output_path: Path
) -> Path:
    """Render monthly income vs expense grouped bar chart to PNG."""
    has_activity = any(p.income_paise > 0 or p.expense_paise > 0 for p in points)
    if not points or not has_activity:
        return _save_empty_chart(output_path, "No income or expense transactions in this period.")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    labels = [p.month_label for p in points]
    incomes = [p.income_paise / 100.0 for p in points]
    expenses = [p.expense_paise / 100.0 for p in points]

    x = list(range(len(labels)))
    width = 0.36

    fig, ax = plt.subplots(figsize=(8.4, 3.8), dpi=150)
    fig.patch.set_facecolor("#FFFFFF")
    ax.set_facecolor("#FFFFFF")

    ax.bar([i - width / 2 for i in x], incomes, width=width, label="Income", color=EMERALD)
    ax.bar([i + width / 2 for i in x], expenses, width=width, label="Expenses", color=RED)

    ax.set_xticks(x)
    ax.set_xticklabels(labels, rotation=28 if len(labels) > 6 else 0, ha="right" if len(labels) > 6 else "center")
    ax.yaxis.set_major_formatter(FuncFormatter(_inr_axis_formatter))
    _style_axes(ax)
    ax.legend(frameon=False, loc="upper left", ncol=2, fontsize=9)
    ax.set_title("Monthly Income vs Expenses", fontsize=11, fontweight="bold", color=NAVY, loc="left", pad=10)

    fig.tight_layout()
    fig.savefig(output_path, facecolor="#FFFFFF")
    plt.close(fig)
    return output_path


def generate_expense_breakdown_chart(
    items: list[CategoryBreakdownItem], output_path: Path
) -> Path:
    """Render horizontal bar chart of category-wise expenses to PNG."""
    if not items:
        return _save_empty_chart(output_path, "No expenses recorded for the selected period.")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    top_items = items[:8]
    names = [item.category_name for item in reversed(top_items)]
    values = [item.total_paise / 100.0 for item in reversed(top_items)]
    colors = [CATEGORY_PALETTE[idx % len(CATEGORY_PALETTE)] for idx in range(len(names))]

    fig, ax = plt.subplots(figsize=(7.6, 3.8), dpi=150)
    fig.patch.set_facecolor("#FFFFFF")
    ax.set_facecolor("#FFFFFF")

    bars = ax.barh(names, values, color=colors, height=0.58)
    ax.xaxis.set_major_formatter(FuncFormatter(_inr_axis_formatter))
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_color(BORDER)
    ax.spines["bottom"].set_color(BORDER)
    ax.tick_params(colors=SLATE, labelsize=9)
    ax.grid(axis="x", color=BORDER, linestyle="--", linewidth=0.7, alpha=0.8)
    ax.set_axisbelow(True)
    ax.set_title("Expense Breakdown by Category", fontsize=11, fontweight="bold", color=NAVY, loc="left", pad=10)

    max_val = max(values) if values else 1
    for bar, item in zip(bars, reversed(top_items)):
        ax.text(
            bar.get_width() + (max_val * 0.015),
            bar.get_y() + bar.get_height() / 2,
            f"{item.share_percent}%",
            va="center",
            fontsize=8.5,
            color=SLATE,
        )
    ax.set_xlim(0, max_val * 1.18)

    fig.tight_layout()
    fig.savefig(output_path, facecolor="#FFFFFF")
    plt.close(fig)
    return output_path


def generate_asset_allocation_chart(
    items: list[AssetAllocationItem], output_path: Path
) -> Path:
    """Render asset allocation horizontal bar chart to PNG."""
    if not items:
        return _save_empty_chart(output_path, "No active investment holdings recorded yet.")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    labels = [item.label for item in reversed(items)]
    values = [item.total_paise / 100.0 for item in reversed(items)]
    colors = [CATEGORY_PALETTE[idx % len(CATEGORY_PALETTE)] for idx in range(len(labels))]

    fig, ax = plt.subplots(figsize=(7.6, 3.4), dpi=150)
    fig.patch.set_facecolor("#FFFFFF")
    ax.set_facecolor("#FFFFFF")

    bars = ax.barh(labels, values, color=colors, height=0.55)
    ax.xaxis.set_major_formatter(FuncFormatter(_inr_axis_formatter))
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_color(BORDER)
    ax.spines["bottom"].set_color(BORDER)
    ax.tick_params(colors=SLATE, labelsize=9)
    ax.grid(axis="x", color=BORDER, linestyle="--", linewidth=0.7, alpha=0.8)
    ax.set_axisbelow(True)
    ax.set_title("Investment Asset Allocation", fontsize=11, fontweight="bold", color=NAVY, loc="left", pad=10)

    max_val = max(values) if values else 1
    for bar, item in zip(bars, reversed(items)):
        ax.text(
            bar.get_width() + (max_val * 0.015),
            bar.get_y() + bar.get_height() / 2,
            f"{item.share_percent}%",
            va="center",
            fontsize=8.5,
            color=SLATE,
        )
    ax.set_xlim(0, max_val * 1.18)

    fig.tight_layout()
    fig.savefig(output_path, facecolor="#FFFFFF")
    plt.close(fig)
    return output_path


def generate_holding_allocation_chart(
    items: list[HoldingAllocationItem], output_path: Path
) -> Path:
    """Render holding/share-name-wise asset allocation horizontal bar chart to PNG."""
    if not items:
        return _save_empty_chart(output_path, "No active investment holdings recorded yet.")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    if len(items) > 10:
        top_items = items[:9]
        rest_total = sum(i.total_paise for i in items[9:])
        rest_pct = sum(i.share_percent for i in items[9:])
        display_entries = [(i.name, i.total_paise, i.share_percent) for i in top_items] + [
            (f"Other ({len(items) - 9} holdings)", rest_total, rest_pct)
        ]
    else:
        display_entries = [(i.name, i.total_paise, i.share_percent) for i in items]

    def _short(name: str) -> str:
        return name if len(name) <= 26 else name[:24] + "…"

    labels = [_short(name) for name, _, _ in reversed(display_entries)]
    values = [val / 100.0 for _, val, _ in reversed(display_entries)]
    shares = [pct for _, _, pct in reversed(display_entries)]
    colors = [CATEGORY_PALETTE[idx % len(CATEGORY_PALETTE)] for idx in range(len(labels))]

    fig_height = max(3.4, min(6.2, 1.4 + 0.42 * len(labels)))
    fig, ax = plt.subplots(figsize=(7.8, fig_height), dpi=150)
    fig.patch.set_facecolor("#FFFFFF")
    ax.set_facecolor("#FFFFFF")

    bars = ax.barh(labels, values, color=colors, height=0.58)
    ax.xaxis.set_major_formatter(FuncFormatter(_inr_axis_formatter))
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_color(BORDER)
    ax.spines["bottom"].set_color(BORDER)
    ax.tick_params(colors=SLATE, labelsize=8.5)
    ax.grid(axis="x", color=BORDER, linestyle="--", linewidth=0.7, alpha=0.8)
    ax.set_axisbelow(True)
    ax.set_title(
        "Portfolio Allocation by Share / Holding Name",
        fontsize=11,
        fontweight="bold",
        color=NAVY,
        loc="left",
        pad=10,
    )

    max_val = max(values) if values else 1
    for bar, pct in zip(bars, shares):
        ax.text(
            bar.get_width() + (max_val * 0.015),
            bar.get_y() + bar.get_height() / 2,
            f"{pct}%",
            va="center",
            fontsize=8.5,
            color=SLATE,
        )
    ax.set_xlim(0, max_val * 1.18)

    fig.tight_layout()
    fig.savefig(output_path, facecolor="#FFFFFF")
    plt.close(fig)
    return output_path


def generate_projection_chart(
    projection: ProjectionResult, output_path: Path
) -> Path:
    """Render future corpus projection vs cumulative contributions line chart."""
    if not projection.schedule or len(projection.schedule) < 2:
        return _save_empty_chart(output_path, "Enter projection assumptions to render estimate.")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    labels = [pt.label for pt in projection.schedule]
    corpus_vals = [pt.projected_corpus_paise / 100.0 for pt in projection.schedule]
    contrib_vals = [pt.total_contributed_paise / 100.0 for pt in projection.schedule]
    x = list(range(len(labels)))

    fig, ax = plt.subplots(figsize=(8.0, 3.5), dpi=150)
    fig.patch.set_facecolor("#FFFFFF")
    ax.set_facecolor("#FFFFFF")

    ax.plot(x, corpus_vals, marker="o", linewidth=2.4, color=TEAL, label="Estimated Corpus")
    ax.plot(x, contrib_vals, marker="s", linewidth=1.8, linestyle="--", color=NAVY, label="Principal + Surplus")
    ax.fill_between(x, contrib_vals, corpus_vals, color=TEAL, alpha=0.12)

    ax.set_xticks(x)
    ax.set_xticklabels(labels)
    ax.yaxis.set_major_formatter(FuncFormatter(_inr_axis_formatter))
    _style_axes(ax)
    ax.legend(frameon=False, loc="upper left", fontsize=9)
    ax.set_title(
        f"Estimated Corpus Growth ({projection.months} Months @ {projection.annual_return_percent}% p.a.)",
        fontsize=11,
        fontweight="bold",
        color=NAVY,
        loc="left",
        pad=10,
    )

    fig.tight_layout()
    fig.savefig(output_path, facecolor="#FFFFFF")
    plt.close(fig)
    return output_path
