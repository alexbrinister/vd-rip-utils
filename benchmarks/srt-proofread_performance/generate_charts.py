#!/usr/bin/env python3
"""Phase 4: Render heat maps and Pareto frontier PNGs from scored_results.json."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

os.environ.setdefault("MPLCONFIGDIR", "/tmp/matplotlib-vd-rip-bench")

import matplotlib
matplotlib.use("Agg")
import matplotlib.patches as mpatches
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
import numpy as np

MODEL_ORDER = [
    ("OpenAI", "gpt-6-luna", "gpt-6-luna  ($0.10/$0.50)"),
    ("OpenAI", "gpt-6.2-sol", "gpt-6.2-sol  ($2.00/$10)"),
    ("OpenAI", "gpt-6.3-astra", "gpt-6.3-astra  ($8.00/$40)"),
    ("Gemini", "gemini-4-helium", "gemini-4-helium  ($1.50/$7.50)"),
    ("Gemini", "gemini-4-neon", "gemini-4-neon  ($3.00/$15)"),
    ("Gemini", "gemini-4-carbon", "gemini-4-carbon  ($4.00/$20)"),
    ("Claude", "claude-haiku-5-5", "claude-haiku-5-5  ($0.10/$0.50)"),
    ("Claude", "claude-sonnet-5-5", "claude-sonnet-5-5  ($2.00/$10)"),
    ("Claude", "claude-opus-5-6", "claude-opus-5-6  ($4.00/$20)"),
    ("Muse", "muse-ember", "muse-ember  ($0.10/$0.50)"),
    ("Muse", "muse-spark", "muse-spark  ($1.25/$4.25)"),
    ("Muse", "muse-wonder", "muse-wonder  ($4.00/$20)"),
]
EFF_COLS = ["low", "medium", "high", "xhigh/max"]
PROV_COLORS = {"openai": "#10a37f", "gemini": "#1a73e8", "anthropic": "#d97706", "meta": "#7c3aed"}
PROV_LABELS = {"openai": "OpenAI (GPT-6)", "gemini": "Google (Gemini 4)", "anthropic": "Anthropic (Claude 5)", "meta": "Meta (Muse)"}
EFF_SIZES = {"low": 55, "medium": 85, "high": 125, "xhigh": 175, "max": 175}


def prov_of(model: str) -> str:
    if model.startswith("gpt-"):
        return "openai"
    if model.startswith("gemini-"):
        return "gemini"
    if model.startswith("claude-"):
        return "anthropic"
    return "meta"


def render_all(scored_path: Path, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    results = json.loads(scored_path.read_text(encoding="utf-8"))
    p1 = [r for r in results if r["phase"] == "p1"]
    p2 = [r for r in results if r["phase"] == "p2"]
    by_id = {r["run_id"]: r for r in results}

    plt.rcParams.update({
        "font.family": "DejaVu Sans",
        "axes.edgecolor": "#cccccc",
        "axes.linewidth": 0.8,
        "text.parse_math": False,
    })

    # --- Chart 1: Single-Pass Heat Map ---
    p1_lookup = {
        (r["model"], "xhigh/max" if r["effort"] in ("xhigh", "max") else r["effort"]): r
        for r in p1
    }
    mat = np.full((len(MODEL_ORDER), len(EFF_COLS)), np.nan)
    for i, (_, m, _) in enumerate(MODEL_ORDER):
        for j, col in enumerate(EFF_COLS):
            if (m, col) in p1_lookup:
                mat[i, j] = p1_lookup[(m, col)]["d_f1"] * 100.0

    fig, ax = plt.subplots(figsize=(11.5, 9.2), dpi=200)
    cmap = plt.cm.YlGnBu.copy()
    cmap.set_bad(color="#f0f0f0")
    im = ax.imshow(mat, cmap=cmap, vmin=20, vmax=95, aspect="auto")
    ax.set_xticks(range(len(EFF_COLS)))
    ax.set_xticklabels(["low", "medium", "high", "xhigh / max*"], fontsize=11, fontweight="bold")
    ax.xaxis.tick_top()
    ax.set_yticks(range(len(MODEL_ORDER)))
    ax.set_yticklabels([lbl for _, _, lbl in MODEL_ORDER], fontsize=10)
    for sep in (2.5, 5.5, 8.5):
        ax.axhline(sep, color="#333333", linewidth=1.8)

    for i, (_, m, _) in enumerate(MODEL_ORDER):
        for j, col in enumerate(EFF_COLS):
            r = p1_lookup.get((m, col))
            if r is None:
                note = "unsupported" if (m == "gemini-4-carbon" and col == "xhigh/max") else "—"
                ax.text(j, i, note, ha="center", va="center", fontsize=8.5, color="#888888", style="italic")
                continue
            f1, rec, prc = r["d_f1"] * 100, r["d_rec"] * 100, r["d_prec"] * 100
            bad, cost = r["d_wrong"] + r["d_reg"], r["cost"]
            fg = "white" if f1 >= 62 else "#111111"
            c_str = f"${cost:.3f}" if cost < 0.10 else f"${cost:.2f}"
            txt = f"{f1:.1f}%\nR:{rec:.0f}%  P:{prc:.0f}%  (bad:{bad})\n{c_str}"
            ax.text(j, i, txt, ha="center", va="center", fontsize=8.5, color=fg,
                    fontweight="bold" if f1 >= 85 else "normal", linespacing=1.25)

    cbar = fig.colorbar(im, ax=ax, fraction=0.032, pad=0.02)
    cbar.set_label("Dialogue F1 (%)  [111 Hand-Audited ASR Errors]", fontsize=10, fontweight="bold")
    ax.set_title(
        "vd-rip-utils (srt-proofread): Single-Pass Dialogue F1 & Cost Heat Map\n"
        "Scooby-Doo! Where Are You! Season 1 Stratified Subset (5 eps: E01, E02, E07, E11, E16; 1,292 cues)",
        fontsize=12.5, fontweight="bold", pad=28,
    )
    fig.text(
        0.5, 0.012,
        "*xhigh used on gpt-6.3-astra, gemini-4-neon, muse-wonder; max used on claude-opus-5-6; gemini-4-carbon tops out at high in LiteLLM.\n"
        "Cost shown is USD for all 5 episodes (~28.5% of a 17-episode season). 'bad' = wrong fixes + regressions (excludes benign capitalization polish).",
        ha="center", fontsize=8.5, color="#444444", linespacing=1.35,
    )
    plt.tight_layout(rect=[0, 0.055, 1, 0.96])
    fig.savefig(out_dir / "heatmap_single_pass.png", dpi=200)
    plt.close(fig)

    # --- Chart 2: Pareto Frontier ---
    fig, ax = plt.subplots(figsize=(11.5, 7.0), dpi=200)
    for r in p1:
        pr = prov_of(r["model"])
        ax.scatter(r["cost"], r["d_f1"] * 100, c=PROV_COLORS[pr], s=EFF_SIZES[r["effort"]],
                   alpha=0.88, edgecolors="#222222", linewidths=0.7, zorder=4)

    pareto, best_f1 = [], -1.0
    for r in sorted(p1, key=lambda x: x["cost"]):
        if r["d_f1"] > best_f1 + 1e-6:
            pareto.append(r)
            best_f1 = r["d_f1"]
    ax.plot([r["cost"] for r in pareto], [r["d_f1"] * 100 for r in pareto],
            color="#111111", linestyle="--", linewidth=1.6, zorder=3)

    for r in p2:
        mk = "D" if r["mode"] == "diff" else "*"
        sz = 75 if r["mode"] == "diff" else 170
        ax.scatter(r["cost"], r["d_f1"] * 100, facecolors="none",
                   edgecolors="#dc2626" if r["mode"] == "diff" else "#111111",
                   marker=mk, s=sz, linewidths=1.3, zorder=5)

    labels = {
        "p1_gpt-6-luna_low": ("luna@low\n$0.006 | 41.6%", (10, -14)),
        "p1_muse-ember_low": ("ember@low\n$0.008 | 50.6%", (10, -2)),
        "p1_gpt-6-luna_high": ("luna@high\n$0.026 | 60.2%", (10, -4)),
        "p1_gpt-6.2-sol_low": ("sol@low\n$0.087 | 73.1%", (-58, 14)),
        "p1_gpt-6.2-sol_medium": ("sol@med\n$0.14 | 77.4%", (10, -12)),
        "p1_gemini-4-carbon_low": ("carbon@low\n$0.23 | 85.7%", (-74, 14)),
        "p1_gpt-6.3-astra_medium": ("astra@med\n$0.44 | 86.3%", (-65, -36)),
        "p1_gemini-4-helium_high": ("helium@high\n$0.45 | 82.5% (0 bad)", (12, -32)),
        "p1_gpt-6.3-astra_high": ("astra@high\n$0.75 | 87.6%", (-55, 22)),
        "p1_gemini-4-neon_high": ("neon@high\n$1.08 | 88.4% (0 bad)", (-48, -32)),
        "p1_gpt-6.3-astra_xhigh": ("astra@xhigh\n$1.91 | 90.0%", (-60, 28)),
        "p1_gemini-4-neon_xhigh": ("neon@xhigh\n$3.58 | 93.1%", (12, 10)),
        "p1_gemini-4-carbon_high": ("carbon@high\n$5.98 | 90.1% (0 bad)", (-25, -42)),
        "p1_claude-opus-5-6_max": ("opus@max\n$2.32 | 86.3%", (-12, -32)),
        "p2_diff_luna_by_claude-opus-5-6_max": ("Pass-2 diff: luna+opus\n$2.27 | 57.3%", (-12, -26)),
        "p2_diff_luna_by_gemini-4-carbon_high": ("Pass-2 diff: luna+carbon\n$4.10 | 58.6% (0 bad)", (10, -4)),
        "p2_full_luna_by_gpt-6.3-astra_xhigh": ("Pass-2 full: luna+astra\n$2.60 | 89.4%", (14, -10)),
    }
    for rid, (lbl, offset) in labels.items():
        r = by_id.get(rid)
        if not r:
            continue
        ax.annotate(lbl, xy=(r["cost"], r["d_f1"] * 100), xytext=offset, textcoords="offset points",
                    fontsize=7.8, color="#111111",
                    bbox=dict(boxstyle="round,pad=0.18", fc="white", ec="none", alpha=0.75),
                    arrowprops=dict(arrowstyle="-", color="#666666", lw=0.7), zorder=6)

    dollar_fmt = mticker.FuncFormatter(lambda x, _: f"${x:g}")
    ax.set_xscale("log")
    ax.set_xlim(0.004, 15.0)
    ax.xaxis.set_major_formatter(dollar_fmt)
    ax.set_ylim(15, 104)
    ax.grid(True, which="both", linestyle=":", alpha=0.45)
    ax.set_xlabel("Total Cost for 5 Episodes — Log Scale (USD)", fontsize=10.5, fontweight="bold")
    ax.set_ylabel("Dialogue F1 (%)", fontsize=10.5, fontweight="bold")

    scale_17 = 4540.0 / 1292.0
    ax_top = ax.twiny()
    ax_top.set_xscale("log")
    ax_top.set_xlim(0.004 * scale_17, 15.0 * scale_17)
    ax_top.xaxis.set_major_formatter(dollar_fmt)
    ax_top.set_xlabel("Extrapolated Full 17-Episode Season Cost (USD)", fontsize=9.5, color="#555555")
    ax_top.tick_params(colors="#555555")

    handles = [mpatches.Patch(color=PROV_COLORS[k], label=PROV_LABELS[k]) for k in ("openai", "gemini", "anthropic", "meta")]
    handles.append(plt.Line2D([0], [0], color="#111111", lw=1.6, ls="--", label="Single-Pass Pareto Frontier"))
    handles.append(plt.Line2D([0], [0], marker="D", color="w", markeredgecolor="#dc2626", markersize=7, markeredgewidth=1.3, label="Pass-2 diff judge (below frontier)"))
    handles.append(plt.Line2D([0], [0], marker="*", color="w", markeredgecolor="#111111", markersize=10, markeredgewidth=1.2, label="Pass-2 full audit on luna@med"))
    ax.legend(handles=handles, loc="lower right", fontsize=8.5, framealpha=0.95)
    ax.set_title(
        "Cost vs. Dialogue F1 Pareto Frontier (Single-Pass vs. Two-Pass Judging)\n"
        "Marker size = reasoning effort (low -> xhigh/max). Notice Pass-2 diff runs sit well below single-pass mid/flagship models.",
        fontsize=11.5, fontweight="bold", pad=16,
    )
    plt.tight_layout()
    fig.savefig(out_dir / "pareto_cost_vs_f1.png", dpi=200)
    plt.close(fig)

    # --- Chart 3: Pass-2 Judge Comparison ---
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(14.4, 5.6), dpi=200, gridspec_kw={"width_ratios": [1.65, 1.0]})
    p1_rows = [
        ("gpt-6-luna", "gpt-6-luna@med\n($0.014)"),
        ("gemini-4-helium", "gemini-4-helium@med\n($0.23)"),
        ("muse-ember", "muse-ember@med\n($0.013)"),
        ("claude-haiku-5-5", "claude-haiku-5-5@med\n($0.014)"),
    ]
    j_cols = [
        ("base", "Pass 1 Only\n(Baseline)"),
        ("gemini-4-carbon_high", "+ Carbon@high\n(diff judge)"),
        ("claude-opus-5-6_max", "+ Opus@max\n(diff judge)"),
        ("gpt-6.3-astra_xhigh", "+ Astra@xhigh\n(diff judge)"),
        ("muse-wonder_xhigh", "+ Wonder@xhigh\n(diff judge)"),
    ]
    p1_med = {r["model"]: r for r in p1 if r["effort"] == "medium"}
    p2_diff_map = {(r["p1_model"], f"{r['model']}_{r['effort']}"): r for r in p2 if r["mode"] == "diff"}

    m_prec = np.zeros((len(p1_rows), len(j_cols)))
    for i, (m_full, _) in enumerate(p1_rows):
        for j, (jkey, _) in enumerate(j_cols):
            r = p1_med[m_full] if jkey == "base" else p2_diff_map[(m_full, jkey)]
            m_prec[i, j] = r["d_prec"] * 100.0

    ax1.imshow(m_prec, cmap=plt.cm.YlGn, vmin=65, vmax=100, aspect="auto")
    ax1.set_xticks(range(len(j_cols)))
    ax1.set_xticklabels([lbl for _, lbl in j_cols], fontsize=9, fontweight="bold")
    ax1.xaxis.tick_top()
    ax1.set_yticks(range(len(p1_rows)))
    ax1.set_yticklabels([lbl for _, lbl in p1_rows], fontsize=9.5)

    for i, (m_full, _) in enumerate(p1_rows):
        base = p1_med[m_full]
        b_bad = base["d_wrong"] + base["d_reg"]
        for j, (jkey, _) in enumerate(j_cols):
            r = base if jkey == "base" else p2_diff_map[(m_full, jkey)]
            prc, f1, bad = r["d_prec"] * 100, r["d_f1"] * 100, r["d_wrong"] + r["d_reg"]
            fg = "white" if prc >= 90 else "#111111"
            txt = f"P: {prc:.1f}%\nF1: {f1:.1f}%\nbad: {bad}" if jkey == "base" else f"P: {prc:.1f}%\nF1: {f1:.1f}%\nbad: {b_bad}→{bad}\n${r['cost']:.2f}"
            ax1.text(j, i, txt, ha="center", va="center", fontsize=8.3, color=fg, fontweight="bold" if prc >= 95 else "normal")
    ax1.set_title("A. Pass-2 Diff Judge: Precision & Bad-Edit Cleanup\n(Color = Dialogue Precision %)", fontsize=10.5, fontweight="bold", pad=24)

    comp_items = [
        ("Single: sol@med\n($0.14)", by_id["p1_gpt-6.2-sol_medium"], "#10a37f"),
        ("Single: astra@med\n($0.44)", by_id["p1_gpt-6.3-astra_medium"], "#059669"),
        ("Single: astra@xhigh\n($1.91)", by_id["p1_gpt-6.3-astra_xhigh"], "#047857"),
        ("P2 full: luna+astra\n($2.60)", by_id["p2_full_luna_by_gpt-6.3-astra_xhigh"], "#dc2626"),
        ("Single: opus@max\n($2.32)", by_id["p1_claude-opus-5-6_max"], "#d97706"),
        ("P2 full: luna+opus\n($3.76)", by_id["p2_full_luna_by_claude-opus-5-6_max"], "#b91c1c"),
        ("Single: wonder@xhigh\n($1.50)", by_id["p1_muse-wonder_xhigh"], "#7c3aed"),
        ("P2 full: luna+wonder\n($1.61)", by_id["p2_full_luna_by_muse-wonder_xhigh"], "#991b1b"),
    ]
    y_pos = np.arange(len(comp_items))
    ax2.barh(y_pos, [x[1]["d_f1"] * 100 for x in comp_items], color=[x[2] for x in comp_items], alpha=0.88, edgecolor="#222222", linewidth=0.6)
    ax2.set_yticks(y_pos)
    ax2.set_yticklabels([x[0] for x in comp_items], fontsize=8.5)
    ax2.invert_yaxis()
    ax2.set_xlim(60, 102)
    ax2.set_xlabel("Dialogue F1 (%)", fontsize=9.5, fontweight="bold")
    ax2.grid(axis="x", linestyle=":", alpha=0.5)
    for idx, (_, r, _) in enumerate(comp_items):
        bad = r["d_wrong"] + r["d_reg"]
        ax2.text(r["d_f1"] * 100 + 0.6, idx, f"{r['d_f1']*100:.1f}% (bad:{bad})", va="center", fontsize=8, fontweight="bold")
    ax2.set_title("B. Single-Pass Frontier vs. Pass-2 Full Audit\n(Direct single-pass beats or ties Pass-2 for less $)", fontsize=10.5, fontweight="bold", pad=12)

    plt.tight_layout()
    fig.savefig(out_dir / "heatmap_pass2_judges.png", dpi=200)
    plt.close(fig)

    # --- Chart 4: Speed, Latency & Throughput Performance ---
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(15.0, 6.8), dpi=200, gridspec_kw={"width_ratios": [1.45, 1.0]})

    for r in p1:
        pr = prov_of(r["model"])
        ax1.scatter(r["elapsed_sec"], r["d_f1"] * 100, c=PROV_COLORS[pr], s=EFF_SIZES[r["effort"]],
                    alpha=0.88, edgecolors="#222222", linewidths=0.7, zorder=4)

    # Speed-Accuracy Pareto frontier
    sp_pareto, best_f1 = [], -1.0
    for r in sorted(p1, key=lambda x: x["elapsed_sec"]):
        if r["d_f1"] > best_f1 + 1e-6:
            sp_pareto.append(r)
            best_f1 = r["d_f1"]
    ax1.plot([r["elapsed_sec"] for r in sp_pareto], [r["d_f1"] * 100 for r in sp_pareto],
             color="#111111", linestyle="--", linewidth=1.6, zorder=3)

    # Local Whisper makesub reference line (~36.3 min / 17 eps * 5 eps ≈ 641s on GTX 1060 Vulkan)
    whisper_5ep_s = 641.0
    ax1.axvline(whisper_5ep_s, color="#dc2626", linestyle=":", linewidth=1.6, zorder=2)
    ax1.text(whisper_5ep_s * 1.08, 43.0, "Local Whisper makesub\n(~10.7m / 5 eps, GTX 1060)",
             fontsize=7.6, color="#b91c1c", fontweight="bold", va="center",
             bbox=dict(boxstyle="round,pad=0.22", fc="#fef2f2", ec="#fca5a5", lw=0.7, alpha=0.92))

    sp_labels = {
        "p1_claude-sonnet-5-5_low": ("sonnet@low\n16s | 27.6%", (10, -14)),
        "p1_muse-ember_low": ("ember@low\n36s | 50.6%", (-16, 16)),
        "p1_muse-wonder_low": ("wonder@low\n49s | 71.3%", (-66, 10)),
        "p1_gpt-6.2-sol_low": ("sol@low\n61s | 73.1%", (10, -16)),
        "p1_gpt-6.3-astra_low": ("astra@low\n69s | 85.6%", (-72, 2)),
        "p1_gemini-4-carbon_low": ("carbon@low\n77s | 85.7%", (-28, 28)),
        "p1_gpt-6.3-astra_medium": ("astra@med\n91s | 86.3%\n(1.2k rsn)", (22, -26)),
        "p1_gpt-6.3-astra_high": ("astra@high\n195s | 87.6%", (-18, 24)),
        "p1_gemini-4-neon_high": ("neon@high\n448s | 88.4% (0 bad)", (-46, -34)),
        "p1_gpt-6.3-astra_xhigh": ("astra@xhigh\n640s | 90.0%", (-38, 26)),
        "p1_claude-opus-5-6_max": ("opus@max\n914s | 86.3%\n(101k rsn)", (-22, -46)),
        "p1_gemini-4-neon_xhigh": ("neon@xhigh\n1609s | 93.1%", (-40, 18)),
        "p1_gemini-4-carbon_high": ("carbon@high\n2869s | 90.1%\n(286k rsn)", (-28, -46)),
    }
    for rid, (lbl, offset) in sp_labels.items():
        r = by_id.get(rid)
        if not r:
            continue
        ax1.annotate(lbl, xy=(r["elapsed_sec"], r["d_f1"] * 100), xytext=offset, textcoords="offset points",
                     fontsize=7.3, color="#111111",
                     bbox=dict(boxstyle="round,pad=0.18", fc="white", ec="none", alpha=0.82),
                     arrowprops=dict(arrowstyle="-", color="#666666", lw=0.7), zorder=6)

    def fmt_dur(sec: float, _pos: object = None) -> str:
        if sec < 60:
            return f"{sec:g}s"
        return f"{sec / 60:.0f}m" if (sec / 60) >= 10 else f"{sec / 60:g}m"

    ax1.set_xscale("log")
    ax1.set_xlim(12, 4600)
    ax1.set_xticks([15, 30, 60, 120, 300, 600, 1200, 2400, 3600])
    ax1.xaxis.set_major_formatter(mticker.FuncFormatter(fmt_dur))
    ax1.set_ylim(15, 105)
    ax1.grid(True, which="both", linestyle=":", alpha=0.45)
    ax1.set_xlabel("Wall-Clock Time for 5 Episodes — Log Scale (sequential)", fontsize=10, fontweight="bold")
    ax1.set_ylabel("Dialogue F1 (%)", fontsize=10, fontweight="bold")

    ax1_top = ax1.twiny()
    ax1_top.set_xscale("log")
    ax1_top.set_xlim(12 * scale_17, 4600 * scale_17)
    ax1_top.set_xticks([60, 180, 300, 600, 1800, 3600, 7200, 14400])
    ax1_top.xaxis.set_major_formatter(mticker.FuncFormatter(fmt_dur))
    ax1_top.set_xlabel("Extrapolated Full 17-Episode Season Wall Time", fontsize=9, color="#555555")
    ax1_top.tick_params(colors="#555555")

    sp_handles = [mpatches.Patch(color=PROV_COLORS[k], label=PROV_LABELS[k]) for k in ("openai", "gemini", "anthropic", "meta")]
    sp_handles.append(plt.Line2D([0], [0], color="#111111", lw=1.6, ls="--", label="Speed-Accuracy Pareto Frontier"))
    ax1.legend(handles=sp_handles, loc="lower right", fontsize=7.8, framealpha=0.95)
    ax1.set_title("A. Wall-Clock Latency vs. Dialogue F1\n(Marker size = effort; rsn = reasoning tokens across 5 eps)", fontsize=10.5, fontweight="bold", pad=18)

    # Panel B: Median effective output throughput (out_tok / elapsed_sec) by model
    model_tps = []
    for _, m, _ in MODEL_ORDER:
        m_runs = [r for r in p1 if r["model"] == m and r["elapsed_sec"] > 0]
        vals = [r["out_tok"] / r["elapsed_sec"] for r in m_runs]
        med = float(np.median(vals))
        model_tps.append((m, med, min(vals), max(vals), PROV_COLORS[prov_of(m)]))
    model_tps.sort(key=lambda x: x[1], reverse=True)

    y_pos = np.arange(len(model_tps))
    ax2.barh(y_pos, [x[1] for x in model_tps], color=[x[4] for x in model_tps],
             alpha=0.88, edgecolor="#222222", linewidth=0.6)
    ax2.set_yticks(y_pos)
    ax2.set_yticklabels([x[0] for x in model_tps], fontsize=9)
    ax2.invert_yaxis()
    ax2.set_xlim(0, 425)
    ax2.set_xlabel("Median Effective Output Speed (output tokens / sec)", fontsize=9.5, fontweight="bold")
    ax2.grid(axis="x", linestyle=":", alpha=0.5)
    for idx, (_, med, lo, hi, _) in enumerate(model_tps):
        ax2.text(med + 6, idx, f"{med:.0f} tok/s", va="center", fontsize=8.3, fontweight="bold", color="#222222")
    ax2.set_title("B. Raw Generation Speed by Model (Median tok/s)\n(Higher tok/s != faster wall time: reasoning verbosity dominates)", fontsize=10.5, fontweight="bold", pad=14)

    plt.tight_layout()
    fig.savefig(out_dir / "speed_and_throughput.png", dpi=200)
    plt.close(fig)
    print(f"Generated 4 charts in {out_dir}")


def main() -> int:
    p = argparse.ArgumentParser(description="Generate benchmark heat maps and Pareto frontier PNGs.")
    p.add_argument("--scored", default=str(Path(__file__).resolve().parent / "scored_results.json"))
    p.add_argument("--out-dir", default=str(Path(__file__).resolve().parent / "images"))
    args = p.parse_args()
    render_all(Path(args.scored).expanduser().resolve(), Path(args.out_dir).expanduser().resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
