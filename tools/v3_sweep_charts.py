"""Charts for docs/BLEND_SWEEP_V3.md from docs/benchmarks/v3_sweep.json.

    pip install matplotlib
    python tools/v3_sweep_charts.py docs/benchmarks/v3_sweep.json --out docs/benchmarks
"""
import argparse
import json
import os

import matplotlib.pyplot as plt

SURFACE, INK, INK2, MUTED, GRID, AXIS = "#fcfcfb", "#0b0b0b", "#52514e", "#898781", "#e1e0d9", "#c3c2b7"
DARK, MID, LIGHT, ORANGE, GREY = "#1757ac", "#338ced", "#84b9f3", "#f47230", "#b9b7ae"
plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 10, "axes.edgecolor": AXIS, "text.color": INK,
                     "axes.labelcolor": INK2, "xtick.color": MUTED, "ytick.color": INK, "figure.facecolor": SURFACE,
                     "axes.facecolor": SURFACE, "savefig.facecolor": SURFACE})
WS = ["0.0", "0.3", "0.5", "0.7", "0.85", "1.0"]


def frame(ax, grid="y"):
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    (ax.yaxis if grid == "y" else ax.xaxis).grid(True, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    ax.tick_params(axis="both", length=0)


def title(fig, head, sub):
    fig.text(0.02, 0.975, head, fontsize=13, fontweight="bold", va="top", ha="left")
    fig.text(0.02, 0.915, sub, fontsize=9.5, color=INK2, va="top", ha="left")


def save(fig, out, name):
    p = os.path.join(out, name)
    fig.savefig(p)
    plt.close(fig)
    print("wrote", p)


def by(d, size):
    ms = {m["w"]: m for m in d["models"] if m["size"] == size}
    return ms, [ms[w] for w in WS]


def chart_blend(d, out):
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.6), dpi=160, sharey=True)
    fig.subplots_adjust(left=0.06, right=0.98, top=0.78, bottom=0.16, wspace=0.08)
    x = [float(w) for w in WS]
    for ax, size in zip(axes, ("1.7B", "4B")):
        ms, row = by(d, size)
        ax.plot(x, [m["judge_top3"] for m in row], "-o", color=DARK, label="top 3 (gemma judge)", lw=2)
        ax.plot(x, [m["claude_top3"] for m in row], "--o", color=MID, label="top 3 (Claude audit)", lw=1.6)
        ax.plot(x, [m["judge_top1"] for m in row], "-s", color=ORANGE, label="#1 (gemma judge)", lw=1.6)
        ax.axhline(ms["stock"]["judge_top3"], color=GREY, ls=":", lw=1.5)
        ax.text(1.0, ms["stock"]["judge_top3"] + 0.15, "stock top 3", color=MUTED, ha="right", fontsize=8.5)
        if size == "4B":
            v2 = next(m for m in d["models"] if m["w"] == "v2")
            ax.scatter([0.7], [v2["judge_top3"]], marker="D", color=INK2, zorder=5)
            ax.text(0.72, v2["judge_top3"] - 0.45, "v2 Soup", color=INK2, fontsize=8.5)
        ax.set_xticks(x)
        ax.set_xticklabels(["0\nSFT", "0.3", "0.5", "0.7\nSoup", "0.85", "1.0\nDPO"])
        ax.set_ylim(0, 10.5)
        ax.set_title(f"Qwen3-{size}", loc="left", fontsize=11, fontweight="bold")
        ax.set_xlabel("DPOv3 share in the blend (w)")
        frame(ax)
    axes[0].set_ylabel("cases out of 10")
    axes[0].legend(frameon=False, fontsize=8.5, loc="lower left")
    title(fig, "Owner's fix found, by blend weight",
          "10 held-out repairs with the app's evidence; blend = w x DPOv3 + (1 - w) x SFT; 2,000-token cap")
    save(fig, out, "v3_sweep_by_blend.png")


def short(m):
    return f"{m['size']} " + ("v2 Soup" if m["w"] == "v2" else ("stock" if m["w"] == "stock" else f"w{m['w']}"))


def chart_speed(d, out):
    fig, ax = plt.subplots(figsize=(9.6, 5.4), dpi=160)
    fig.subplots_adjust(left=0.09, right=0.97, top=0.84, bottom=0.11)
    placed = []
    for m in sorted(d["models"], key=lambda m: (-(m["judge_top3"] + m["claude_top3"]), m["avg_s_1300"])):
        acc = (m["judge_top3"] + m["claude_top3"]) / 2
        c = DARK if m["size"] == "4B" else ORANGE
        mk = "s" if m["w"] in ("stock", "v2") else "o"
        ax.scatter(m["avg_s_1300"], acc, s=60, color=c, marker=mk, zorder=3,
                   edgecolor=SURFACE if mk == "o" else INK2)
        near = sum(1 for x, y in placed if abs(x - m["avg_s_1300"]) < 1.6 and abs(y - acc) < 0.3)
        placed.append((m["avg_s_1300"], acc))
        ax.annotate(short(m), (m["avg_s_1300"], acc), xytext=(7, 4 - 11 * near), textcoords="offset points",
                    fontsize=8, color=INK2)
    ax.set_xlabel("seconds per answer (RTX 3070, Q8_0, 1,300-token cap)")
    ax.set_ylabel("owner's fix in top 3 (mean of judge and audit, of 10)")
    ax.set_xlim(0, 22)
    ax.set_ylim(3, 9.5)
    frame(ax, "both")
    ax.xaxis.grid(True, color=GRID, linewidth=0.8)
    title(fig, "Speed against accuracy",
          "orange = 1.7B, blue = 4B, squares = untuned or shipped reference. Up and left is better.")
    save(fig, out, "v3_sweep_speed_vs_accuracy.png")


def chart_length(d, out):
    ms = [m for m in d["models"]]
    fig, ax = plt.subplots(figsize=(9.6, 6.2), dpi=160)
    fig.subplots_adjust(left=0.2, right=0.95, top=0.86, bottom=0.09)
    y = list(range(len(ms)))[::-1]
    ax.barh(y, [m["avg_tokens"] for m in ms], height=0.6, color=[DARK if m["size"] == "4B" else ORANGE for m in ms],
            edgecolor=SURFACE)
    for yi, m in zip(y, ms):
        ax.text(m["avg_tokens"] + 20, yi, f"{m['avg_tokens']}  ({m['over_1300']}/10 over 1,300)", va="center",
                fontsize=8.5)
    ax.axvline(1300, color=INK2, ls="--", lw=1)
    ax.text(1310, len(ms) - 0.4, "old cap 1,300", color=INK2, fontsize=8.5)
    ax.set_yticks(y)
    ax.set_yticklabels([short(m) for m in ms])
    ax.set_xlim(0, 2200)
    ax.set_xlabel("average tokens per answer with room to finish (2,000 cap)")
    frame(ax, "x")
    title(fig, "More DPO, longer answers", "how much each model writes, and how often it would have been cut at 1,300")
    save(fig, out, "v3_sweep_length.png")


def chart_manual(d, out):
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.4), dpi=160, sharey=True)
    fig.subplots_adjust(left=0.06, right=0.98, top=0.78, bottom=0.16, wspace=0.08)
    keys = ["stock"] + WS
    for ax, size in zip(axes, ("1.7B", "4B")):
        ms = {m["w"]: m for m in d["models"] if m["size"] == size}
        x = range(len(keys))
        ax.bar([i - 0.2 for i in x], [ms[k]["manual_cites_per_answer"] for k in keys], width=0.4, color=DARK,
               label="manual citations per answer")
        ax.bar([i + 0.2 for i in x], [ms[k]["first_check_from_manual"] for k in keys], width=0.4, color=LIGHT,
               label="first check taken from the manual (of 10)")
        ax.set_xticks(list(x))
        ax.set_xticklabels(["stock", "0\nSFT", "0.3", "0.5", "0.7", "0.85", "1.0\nDPO"])
        ax.set_title(f"Qwen3-{size}", loc="left", fontsize=11, fontweight="bold")
        frame(ax)
    axes[0].legend(frameon=False, fontsize=8.5, loc="upper left")
    title(fig, "Use of the car's manual", "[M] citations that point at a manual page the app supplied; no answer cited "
          "a page it wasn't given")
    save(fig, out, "v3_sweep_manual_use.png")


def chart_weights(d, out):
    wc = d["weight_change"]
    fig, ax = plt.subplots(figsize=(9.6, 3.3), dpi=160)
    fig.subplots_adjust(left=0.24, right=0.93, top=0.72, bottom=0.18)
    labels = list(wc)[::-1]
    ax.barh(range(len(labels)), [wc[k] for k in labels], color=[GREY if k.startswith("v2") else (ORANGE if "1.7B" in k else DARK) for k in labels], height=0.55)
    for i, k in enumerate(labels):
        ax.text(wc[k] + 0.4, i, f"{wc[k]}%", va="center", fontsize=9.5)
    ax.set_yticks(range(len(labels)))
    ax.set_yticklabels(labels)
    ax.set_xlim(0, 30)
    ax.set_xlabel("share of bf16 weights that differ from the SFT model")
    frame(ax, "x")
    title(fig, "v3 DPO actually moved the model", "v2's DPO rounded away in bf16; v3 merged in fp32 with a stronger "
          "adapter and a gate that stops a no-op run")
    save(fig, out, "v3_dpo_weight_change.png")


def chart_full(d, out):
    if "full_140" not in d:
        return
    ms = d["full_140"]["models"]
    fig, ax = plt.subplots(figsize=(1.2 * len(ms) + 2, 5.4), dpi=160)
    fig.subplots_adjust(left=0.06, right=0.99, top=0.8, bottom=0.17)
    x = range(len(ms))
    bars = (("rag_top3", DARK, "top 3, with evidence"), ("norag_top3", LIGHT, "top 3, model alone"),
            ("rag_top1", ORANGE, "#1, with evidence"))
    for k, (key, col, lab) in enumerate(bars):
        xs = [i + (k - 1) * 0.27 for i in x]
        ax.bar(xs, [m[key] for m in ms], width=0.27, color=col, label=lab)
        for xi, m in zip(xs, ms):
            ax.text(xi, m[key] + 1.2, str(m[key]), ha="center", fontsize=8)
    ax.set_xticks(list(x))
    ax.set_xticklabels([f"{m['label']}\n{m['rag_s']} s" for m in ms], fontsize=9)
    ax.set_ylim(0, 118)
    ax.set_ylabel("cases out of 140")
    frame(ax)
    ax.legend(frameon=False, fontsize=8.5, ncol=3, loc="upper left")
    title(fig, "Full 140-case test: every v3 blend against stock, v2 and Qwen4-35B",
          "owner's fix found by each model; seconds per answer with evidence under each label (RTX 3070, Q8_0)")
    save(fig, out, "v3_full140_1p7b_vs_4b.png")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("data")
    ap.add_argument("--out", default="docs/benchmarks")
    a = ap.parse_args()
    d = json.load(open(a.data))
    for f in (chart_blend, chart_speed, chart_length, chart_manual, chart_weights, chart_full):
        f(d, a.out)


if __name__ == "__main__":
    main()
