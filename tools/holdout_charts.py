#!/usr/bin/env python3
"""
Draw the v2 fine-tune benchmark charts for docs/BENCHMARK_V2_HOLDOUT.md from docs/benchmarks/holdout_v2.json.

    pip install matplotlib
    python tools/holdout_charts.py [docs/benchmarks/holdout_v2.json] [--out docs/benchmarks]

Writes seven PNGs (v2_*.png). Colours: one blue ramp for ordered ranks, grey for "not listed", blue/orange for the
two evidence arms, a single blue for one-measure bars with the shipped model in the darkest step. Every bar carries
its value, so no reading depends on colour alone.
"""
import argparse
import json
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

SURFACE, INK, INK2, MUTED, GRID, AXIS = "#fcfcfb", "#0b0b0b", "#52514e", "#898781", "#e1e0d9", "#c3c2b7"
RANK1, RANK2, RANK3, NONE = "#1757ac", "#338ced", "#84b9f3", "#e9e8e3"
BAR, SHIP, WITH, WITHOUT = "#84b9f3", "#1757ac", "#257de0", "#f47230"
plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 10, "axes.edgecolor": AXIS, "text.color": INK,
                     "axes.labelcolor": INK2, "xtick.color": MUTED, "ytick.color": INK, "figure.facecolor": SURFACE,
                     "axes.facecolor": SURFACE, "savefig.facecolor": SURFACE})


def frame(ax, xlabel):
    for s in ("top", "right", "left"):
        ax.spines[s].set_visible(False)
    ax.spines["bottom"].set_color(AXIS)
    ax.xaxis.grid(True, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    ax.tick_params(axis="both", length=0)
    ax.set_xlabel(xlabel)


def fig_for(rows, extra=0.0):
    fig, ax = plt.subplots(figsize=(9.6, 1.7 + 0.5 * rows + extra), dpi=160)
    h = fig.get_figheight()
    fig.subplots_adjust(left=0.27, right=0.95, top=1 - 1.08 / h, bottom=0.72 / h)
    return fig, ax


def title(fig, head, sub):
    h = fig.get_figheight()
    fig.text(0.02, 1 - 0.14 / h, head, fontsize=13, fontweight="bold", va="top", ha="left")
    fig.text(0.02, 1 - 0.44 / h, sub, fontsize=9.5, color=INK2, va="top", ha="left")


def save(fig, out, name):
    p = os.path.join(out, name)
    fig.savefig(p)
    plt.close(fig)
    print("wrote", p)


def hbars(ax, labels, values, colors, fmt, xmax):
    y = list(range(len(labels)))[::-1]
    ax.barh(y, values, height=0.56, color=colors, edgecolor=SURFACE, linewidth=2)
    for yi, v in zip(y, values):
        ax.text(v + xmax * 0.012, yi, fmt(v), va="center", ha="left", fontsize=9.5, color=INK)
    ax.set_yticks(y)
    ax.set_yticklabels(labels)
    ax.set_xlim(0, xmax)


def ship_colors(models):
    return [SHIP if "shipped" in m["label"] else BAR for m in models]


def chart_top3(d, out):
    ms, fair = d["models"], d["fair"]
    fig, ax = fig_for(len(ms))
    vals = [m["rag"]["top3_fair"] for m in ms]
    hbars(ax, [m["label"] for m in ms], vals, ship_colors(ms), lambda v: f"{v}  ({v / fair:.0%})", fair)
    frame(ax, f"cases where the owner's fix is in the model's top 3 (of {fair} fair cases)")
    title(fig, "Owner's fix in the top 3, with the app's evidence",
          f"{d['n']} held-out repairs, {d['n'] - fair} long shots left out. Differences under ~6 cases are noise.")
    save(fig, out, "v2_top3_with_evidence.png")


def chart_ranks(d, out):
    ms, n = d["models"], d["n"]
    fig, ax = fig_for(len(ms), 0.35)
    y = list(range(len(ms)))[::-1]
    names = ("ranked #1", "ranked #2", "ranked #3", "not listed")
    for yi, m in zip(y, ms):
        left = 0
        for k, (v, c) in enumerate(zip(m["rag"]["rank_hist"], (RANK1, RANK2, RANK3, NONE))):
            ax.barh(yi, v, left=left, height=0.56, color=c, edgecolor=SURFACE, linewidth=2,
                    label=names[k] if yi == y[0] else None)
            if v >= 8:
                ax.text(left + v / 2, yi, str(v), va="center", ha="center", fontsize=9,
                        color="white" if k < 2 else INK)
            left += v
    ax.set_yticks(y)
    ax.set_yticklabels([m["label"] for m in ms])
    ax.set_xlim(0, n)
    frame(ax, f"cases (of {n}, long shots included)")
    ax.legend(ncol=4, loc="upper left", bbox_to_anchor=(-0.02, -0.16 - 0.2 / fig.get_figheight()), frameon=False,
              fontsize=9)
    fig.subplots_adjust(bottom=1.15 / fig.get_figheight())
    title(fig, "Where the owner's fix landed, with the app's evidence",
          "Rank of the confirmed fix in each model's suspect list. Darker = ranked higher.")
    save(fig, out, "v2_fix_rank.png")


def chart_first(d, out):
    ms, n = d["models"], d["n"]
    fig, ax = fig_for(len(ms), 0.35)
    y = list(range(len(ms)))[::-1]
    h = 0.34
    a = [m["rag"]["top1_all"] for m in ms]
    b = [m["norag"]["top1_all"] for m in ms]
    ax.barh([v + h / 2 for v in y], a, height=h, color=WITH, edgecolor=SURFACE, linewidth=2, label="with evidence")
    ax.barh([v - h / 2 for v in y], b, height=h, color=WITHOUT, edgecolor=SURFACE, linewidth=2,
            label="no evidence (model alone)")
    for yi, va, vb in zip(y, a, b):
        ax.text(va + 0.6, yi + h / 2, str(va), va="center", fontsize=9)
        ax.text(vb + 0.6, yi - h / 2, str(vb), va="center", fontsize=9)
    ax.set_yticks(y)
    ax.set_yticklabels([m["label"] for m in ms])
    ax.set_xlim(0, 60)
    frame(ax, f"cases where the owner's fix is ranked #1 (of {n})")
    ax.legend(ncol=2, loc="upper left", bbox_to_anchor=(-0.02, -0.16 - 0.2 / fig.get_figheight()), frameon=False,
              fontsize=9)
    fig.subplots_adjust(bottom=1.15 / fig.get_figheight())
    title(fig, "Fix ranked #1: the tunes learned the domain",
          "Without evidence the tuned models rank the right fix first about twice as often as stock.")
    save(fig, out, "v2_first_with_without_evidence.png")


def chart_unsourced(d, out):
    ms = d["models"]
    fig, ax = fig_for(len(ms))
    vals = [m["unsourced"] for m in ms]
    labels = {m["unsourced"]: m["answers_unsourced"] for m in ms}
    hbars(ax, [m["label"] for m in ms], vals, ship_colors(ms),
          lambda v: f"{v}  (in {labels[v]} of {d['n']} answers)", max(vals) * 1.45)
    frame(ax, "specs, torques, prices, labor times and part numbers stated with no page behind them")
    title(fig, "Invented numbers (app source check, with evidence)",
          "app/faithfulness.py on every answer: a number counts only if a page the model was given holds it.")
    save(fig, out, "v2_unsourced_numbers.png")


def chart_cost(d, out):
    ms = d["models"]
    fig, axes = plt.subplots(1, 2, figsize=(9.6, 1.7 + 0.5 * len(ms)), dpi=160, sharey=True)
    h = fig.get_figheight()
    fig.subplots_adjust(left=0.27, right=0.97, top=1 - 1.08 / h, bottom=0.72 / h, wspace=0.12)
    labels = [m["label"] for m in ms]
    hbars(axes[0], labels, [m["rag"]["avg_s"] for m in ms], ship_colors(ms), lambda v: f"{v:.1f} s", 22)
    frame(axes[0], "average seconds per answer (RTX 3070, Q8)")
    caps = [m["rag"]["cap"] for m in ms]
    hbars(axes[1], labels, caps, ship_colors(ms), lambda v: f"{v}", 60)
    frame(axes[1], f"answers cut off at the 1,300-token cap (of {d['n']})")
    title(fig, "Cost per answer, with evidence",
          "Stock writes the longest answers and runs out of room on a third of them.")
    save(fig, out, "v2_time_and_cutoffs.png")


def chart_weights(d, out):
    w = d["weights"]
    fig, ax = fig_for(2)
    hbars(ax, ["CPT -> SFT", "SFT -> DPO"], [w["cpt_to_sft_pct"], w["sft_to_dpo_pct"]], [BAR, SHIP],
          lambda v: f"{v:g}%", 70)
    frame(ax, "share of the 4.02 B bf16 weights that changed in that stage")
    title(fig, "The DPO stage barely moved the model",
          "LoRA r16, lr 1e-5, 1 epoch, merged into bf16: most updates rounded away. Soup = 0.7 DPO + 0.3 SFT.")
    save(fig, out, "v2_stage_weight_change.png")


def chart_abc(d, out):
    ms = d["abc_blind"]["models"]
    fig, ax = fig_for(len(ms))
    vals = [m["total"] for m in ms]
    hbars(ax, [m["label"] for m in ms], vals, ship_colors(ms), lambda v: f"{v:g} / 70  ({v / 70:.0%})", 70)
    frame(ax, "blind score, 35 cases x 0-2 points")
    title(fig, "Blind grade on the 35-case A/B/C set",
          "Final Diagnosis, ruled-out traps and chat. v2 is best at chat, behind v1 on multi-issue verdicts.")
    save(fig, out, "v2_abc_blind.png")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("data", nargs="?", default="docs/benchmarks/holdout_v2.json")
    ap.add_argument("--out", default="docs/benchmarks")
    a = ap.parse_args()
    d = json.load(open(a.data))
    for f in (chart_top3, chart_ranks, chart_first, chart_unsourced, chart_cost, chart_weights, chart_abc):
        f(d, a.out)


if __name__ == "__main__":
    main()
