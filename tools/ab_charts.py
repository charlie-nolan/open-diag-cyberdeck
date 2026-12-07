#!/usr/bin/env python3
"""
Draw the model A/B charts for docs/BENCHMARK_QWEN4.md from docs/benchmarks/qwen4_ab.json.

    pip install matplotlib
    python tools/ab_charts.py [docs/benchmarks/qwen4_ab.json] [--out docs/benchmarks]

The JSON holds, per test arm, the rank of the owner-confirmed fix in each case's list (0 = not listed), the
seconds per diagnosis, and the decode speeds. Three PNGs are written: where the fix landed, time per diagnosis,
decode speed before and after tuning. Colours: one blue ramp (ordered steps), grey for "not listed".
"""
import argparse
import json
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

SURFACE, INK, INK2, MUTED, GRID, AXIS = "#fcfcfb", "#0b0b0b", "#52514e", "#898781", "#e1e0d9", "#c3c2b7"
RANK1, RANK3, RANK5, NONE = "#184f95", "#3987e5", "#86b6ef", "#e9e8e3"
BAR, BEFORE, AFTER = "#2a78d6", "#86b6ef", "#184f95"
plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 10, "axes.edgecolor": AXIS, "text.color": INK,
                     "axes.labelcolor": INK2, "xtick.color": MUTED, "ytick.color": INK, "figure.facecolor": SURFACE,
                     "axes.facecolor": SURFACE, "savefig.facecolor": SURFACE})


def frame(ax, xlabel):
    for s in ("top", "right", "left"):
        ax.spines[s].set_visible(False)
    ax.spines["bottom"].set_color(AXIS)
    ax.xaxis.grid(True, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    ax.tick_params(axis="y", length=0)
    ax.tick_params(axis="x", length=0)
    ax.set_xlabel(xlabel)


def title(fig, ax, head, sub):
    h = fig.get_figheight()
    fig.text(0.02, 1 - 0.14 / h, head, fontsize=13, fontweight="bold", va="top", ha="left")
    fig.text(0.02, 1 - 0.44 / h, sub, fontsize=9.5, color=INK2, va="top", ha="left")


def chart_ranks(data, out):
    arms = data["arms"]
    n = len(data["cases"])
    fig, ax = plt.subplots(figsize=(9.6, 1.5 + 0.52 * len(arms)), dpi=160)
    fig.subplots_adjust(left=0.36, right=0.97, top=1 - 1.08 / fig.get_figheight(), bottom=0.62 / fig.get_figheight())
    for i, a in enumerate(arms):
        r = a["ranks"]
        parts = [(sum(x == 1 for x in r), RANK1, "#ffffff"), (sum(x in (2, 3) for x in r), RANK3, "#ffffff"),
                 (sum(x in (4, 5) for x in r), RANK5, INK)]
        parts.append((n - sum(p[0] for p in parts), NONE, INK2))
        left = 0
        for count, color, ink in parts:
            if count:
                ax.barh(i, count, left=left, height=0.5, color=color, edgecolor=SURFACE, linewidth=2)
                ax.text(left + count / 2, i, str(count), ha="center", va="center", fontsize=9, color=ink)
            left += count
        ax.text(-0.5, i, a["label"], ha="right", va="center", fontsize=9.5)
        if a.get("note"):
            ax.text(-0.5, i + 0.3, a["note"], ha="right", va="center", fontsize=7.5, color=MUTED)
    ax.set_yticks([])
    ax.set_ylim(len(arms) - 0.5, -0.6)
    ax.set_xlim(0, n)
    frame(ax, f"cases (of {n} owner-confirmed repairs)")
    handles = [plt.Rectangle((0, 0), 1, 1, color=c) for c in (RANK1, RANK3, RANK5, NONE)]
    ax.legend(handles, ["ranked first", "ranked 2-3", "ranked 4-5", "not in the list"], ncol=4, frameon=False,
              loc="lower left", bbox_to_anchor=(0, 1.0), fontsize=9, handlelength=1.2, columnspacing=1.4)
    title(fig, ax, "Where the owner-confirmed fix landed in each model's list",
          "Same cases for every arm; the case's own thread is held out. Raw arms give 3 guesses, the others up to 5.")
    fig.savefig(os.path.join(out, "qwen4_fix_rank.png"))
    plt.close(fig)


def chart_time(data, out):
    arms = [a for a in data["arms"] if a.get("seconds")]
    fig, ax = plt.subplots(figsize=(9.6, 1.4 + 0.46 * len(arms)), dpi=160)
    fig.subplots_adjust(left=0.36, right=0.95, top=1 - 0.85 / fig.get_figheight(), bottom=0.62 / fig.get_figheight())
    top = max(a["seconds"] for a in arms)
    for i, a in enumerate(arms):
        ax.barh(i, a["seconds"], height=0.42, color=BAR)
        ax.text(a["seconds"] + top * 0.012, i, f"{a['seconds']:.0f} s", va="center", fontsize=9, color=INK2)
        ax.text(-top * 0.015, i, a["label"], ha="right", va="center", fontsize=9.5)
    ax.set_yticks([])
    ax.set_ylim(len(arms) - 0.5, -0.6)
    ax.set_xlim(0, top * 1.1)
    frame(ax, "seconds per diagnosis (median, model calls only)")
    title(fig, ax, "Time for one Final Diagnosis", data.get("time_note", ""))
    fig.savefig(os.path.join(out, "qwen4_time_per_diagnosis.png"))
    plt.close(fig)


def chart_speed(data, out):
    rows = data["speed"]
    fig, ax = plt.subplots(figsize=(9.6, 1.5 + 0.5 * len(rows)), dpi=160)
    fig.subplots_adjust(left=0.36, right=0.95, top=1 - 1.08 / fig.get_figheight(), bottom=0.62 / fig.get_figheight())
    top = max(max(r.get("before") or 0, r.get("after") or 0) for r in rows)
    for i, r in enumerate(rows):
        b, a = r.get("before"), r.get("after")
        if b and a:
            ax.plot([b, a], [i, i], color=AXIS, linewidth=2, zorder=1)
        if b:
            ax.scatter([b], [i], s=90, color=BEFORE, edgecolor=SURFACE, linewidth=2, zorder=2)
            ax.text(b - top * 0.02, i, f"{b:g}", ha="right", va="center", fontsize=9, color=INK2)
        if a:
            ax.scatter([a], [i], s=90, color=AFTER if b else INK2, edgecolor=SURFACE, linewidth=2, zorder=3)
            ax.text(a + top * 0.02, i, f"{a:g}", ha="left", va="center", fontsize=9, color=INK)
        ax.text(-top * 0.015, i, r["label"], ha="right", va="center", fontsize=9.5)
        if r.get("note"):
            ax.text(-top * 0.015, i + 0.3, r["note"], ha="right", va="center", fontsize=7.5, color=MUTED)
    ax.set_yticks([])
    ax.set_ylim(len(rows) - 0.5, -0.6)
    ax.set_xlim(0, top * 1.12)
    frame(ax, "decode speed, tokens per second")
    handles = [plt.Line2D([], [], marker="o", linestyle="", markersize=8, color=c) for c in (BEFORE, AFTER, INK2)]
    ax.legend(handles, ["first run", "tuned", "measured as it runs today"], ncol=3, frameon=False, loc="lower left", bbox_to_anchor=(0, 1.0),
              fontsize=9, columnspacing=1.4, handletextpad=0.3)
    title(fig, ax, "Decode speed before and after tuning", data.get("speed_note", ""))
    fig.savefig(os.path.join(out, "qwen4_decode_speed.png"))
    plt.close(fig)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("data", nargs="?", default="docs/benchmarks/qwen4_ab.json")
    ap.add_argument("--out", default="docs/benchmarks")
    a = ap.parse_args()
    d = json.load(open(a.data))
    os.makedirs(a.out, exist_ok=True)
    chart_ranks(d, a.out)
    chart_time(d, a.out)
    chart_speed(d, a.out)
    print("wrote 3 charts to", a.out)
