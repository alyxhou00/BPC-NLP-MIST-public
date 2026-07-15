"""
Aggregate saved experiment results into a single per-task CSV and render the
poster figures (bar charts of item/question accuracy by task type, language and
translation direction).

Reads only the saved ``results/*.json`` files -- no API calls. Open and Run from
the IDE; configure which result files to include (and how to label them) in the
CONFIG block below.

Outputs (under ``analysis_output/`` by default):
  * per_task_per_run_results.csv -- one row per task across all runs (load into pandas
                             to re-aggregate / re-visualize however you like).
  * fig_*.png/pdf         -- one chart per "chart spec" (see build_specs):
                             by model (English-only, over the shared-problem
                             intersection), by task type (Taiwanese excluded; + a
                             main-3-types variant), by language (two intersection
                             charts: EN/DE/ZH and Chinese vs Taiwanese, both
                             GPT-4o), by direction, and by IOL year (line chart).
                             Plus the source-length translation figures (the
                             4-bucket view and a coarse 1-word-vs-2+ companion).
  * results_analysis.xlsx -- workbook with the raw Data sheet, three text-summary
                             sheets that reproduce the console output verbatim
                             (Run summaries = per-run print_summary; Language
                             comparison = the two INTERSECTION cross-language
                             tables; Model comparison = the cross-model
                             counterpart, English-only), a copy-ready per-task
                             matrix sheet per cross-language/cross-model
                             comparison (task type x language/model, exact-match
                             accuracy + translation chrF / combined-score rows),
                             one chart sheet per spec (live SUMIFS formulas +
                             native bar chart), and the figures embedded.

Figures and the Excel chart sheets are generated from the same list of specs
(build_specs), so they always stay in lockstep. A series (model/run) with no
results anywhere in a chart is dropped from that chart automatically.

The headline metric is *question accuracy* (a.k.a. item accuracy): correct
questions / total questions, weighted across tasks -- the same metric the
evaluator reports. It is recomputed here from the per-task n_correct/n_questions
columns, so any subset you slice in pandas re-aggregates correctly.
"""

import sys
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

from pathlib import Path

import pandas as pd
import matplotlib
matplotlib.use("Agg")  # headless: just write files, never open a window
import matplotlib.pyplot as plt

import re
import io
import contextlib
import zipfile

from openpyxl import Workbook
from openpyxl.chart import BarChart, LineChart, Reference
from openpyxl.chart.marker import Marker
from openpyxl.chart.shapes import GraphicalProperties
from openpyxl.drawing.colors import ColorChoice, SchemeColor
from openpyxl.drawing.line import LineProperties
from openpyxl.writer.theme import theme_xml
from openpyxl.drawing.image import Image as XLImage
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from PIL import Image as PILImage

from evaluator import (evaluate, load_results, evaluation_to_rows,
                       evaluation_to_item_rows, SOURCE_LENGTH_BUCKETS,
                       intersection_base_ids, filter_to_base_ids,
                       print_summary, print_language_comparison)

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

HERE = Path(__file__).parent
OUTPUT_DIR = HERE / "analysis_output"

# Which saved result files to include, and how to label each run. Keys are paths
# relative to this script's dir (llm_experiments/). `model`/`language` become
# columns in the CSV and drive how bars are grouped/coloured. Comment a line out
# to drop a run; add a line to include another file.
#
# results/ is the canonical set of all runs -- the Colab-only models (Qwen, Llama)
# are copied here alongside the locally-run ones, so everything reads from one
# place. mist-colab-uploads/ holds the original Colab artifacts (caches, logs,
# partial *_first-half.json and pre-fix *_bad-parsing-backup.json snapshots);
# those are archival provenance and are intentionally not loaded here.
RUNS = {
    "results/results_gpt4o.json":       dict(model="GPT-4o",         language="English"),
    "results/results_gpt4o_de.json":    dict(model="GPT-4o",         language="German"),
    "results/results_gpt4o_zh.json":    dict(model="GPT-4o",         language="Chinese"),
    "results/results_gemini25pro.json": dict(model="Gemini 2.5 Pro", language="English"),
    "results/results_qwen32b.json":     dict(model="Qwen3 32B",      language="English"),
    "results/results_llama70b.json":    dict(model="Llama 3 70B",    language="English"),
    # --- Taiwanese script variants (instruction-language id_prefix 04-07, see
    # translation_llm/instr_lang_metadata.json). Only cover IOL 2023-2024; the
    # `language` labels match LANGUAGE_ORDER below, so they slot straight into the
    # by-language charts. (id_prefix 08 / Taiwanese-Hangul is not yet produced.) ---
    "results/results_gpt4o_nanhan.json":    dict(model="GPT-4o", language="Taiwanese-allHan"),
    "results/results_gpt4o_nanhntl.json":   dict(model="GPT-4o", language="Taiwanese-HanLo"),
    "results/results_gpt4o_nanpoj.json":    dict(model="GPT-4o", language="Taiwanese-POJ"),
    "results/results_gpt4o_nantl.json":     dict(model="GPT-4o", language="Taiwanese-TL"),
}

# Task types kept in the focused "main types" chart (the three best-populated).
MAIN_TASK_TYPES = ["fill_blanks", "match_letters", "translation"]

# Preferred left-to-right order for the instruction-language axis. Languages not
# present in the data are skipped, so the Taiwanese variants (id_prefix 04-08)
# are listed now and a future Taiwanese extension slots in automatically once
# those runs are added to RUNS above.
LANGUAGE_ORDER = [
    "English", "German", "Chinese",
    "Taiwanese-allHan", "Taiwanese-HanLo", "Taiwanese-POJ",
    "Taiwanese-TL", "Taiwanese-Hangul",
]

# Left-to-right order for the source-length axis (the translation-item analysis);
# taken straight from the evaluator's bucket definitions so the two never drift.
SOURCE_LENGTH_LABELS = [label for label, _pred in SOURCE_LENGTH_BUCKETS]

# The two INTERSECTION cross-language comparisons reproduced on the "Language
# comparison" sheet -- mirrors main.py's LANGUAGE_RESULT_FILES / TAIWANESE_RESULT_FILES.
# Each is (group label, [language labels]); every language listed must be a GPT-4o
# run in RUNS (GPT-4o is the only multilingual model). Each comparison is scored
# over just the base ids all its languages share, so it's apples-to-apples.
LANGUAGE_COMPARISON_GROUPS = [
    ("EN / DE / ZH",     ["English", "German", "Chinese"]),
    ("ZH vs Taiwanese",  ["Chinese", "Taiwanese-allHan", "Taiwanese-HanLo",
                          "Taiwanese-POJ", "Taiwanese-TL"]),
]

# The cross-MODEL counterpart to LANGUAGE_COMPARISON_GROUPS: every model that was
# run in English (the one language every model shares), scored over the base ids
# they all share -- mirrors main.py's MODEL_RESULT_FILES. Each label must be a
# model in RUNS with language="English".
MODEL_COMPARISON_GROUPS = [
    ("All models (English)", ["GPT-4o", "Gemini 2.5 Pro", "Qwen3 32B", "Llama 3 70B"]),
]

# Figures are saved in each of these formats (PDF is vector -> crisp on a poster).
FIG_FORMATS = ("png", "pdf")
FIG_DPI = 150


def _savefig(fig, out: Path) -> None:
    """fig.savefig, with the PDF's /CreationDate stripped so re-running the
    script on unchanged data produces byte-identical PDFs (matplotlib otherwise
    stamps the current time into the file, which makes git see every PDF as
    modified on every run even when nothing actually changed)."""
    kwargs = dict(dpi=FIG_DPI, bbox_inches="tight")
    if out.suffix == ".pdf":
        kwargs["metadata"] = {"CreationDate": None}
    fig.savefig(out, **kwargs)

# --- Poster colour scheme -------------------------------------------------
# The poster is assembled in PowerPoint with a custom theme. Full palette
# (name: hex, PowerPoint theme slot):
#   Regal Navy    073763  dk2 (文字2)
#   Papaya Whip   fef1d3  lt2 (背景2)
#   Soft Peach    fde3a6  accent6 (輔色6)
#   Baby Blue Ice 9dc6f2  accent1 (輔色1)
#   Icy Blue      b7d5f6  -- tint of Baby Blue Ice, not an actual theme slot
#   Powder Blue   9fb2de  accent2 (輔色2)
#   Powder Blue 2 b3c2e5  -- tint of Powder Blue, not an actual theme slot
#   Burnt Peach   d2846a  accent3 (輔色3)
#   Tropical Teal 65a6a0  accent4 (輔色4)
#   Rich Cerulean 4a77a4  accent5 (輔色5)
#
# Chart series take colours starting from the *end* of that list (Burnt
# Peach, Tropical Teal, Rich Cerulean, ...) working backwards. Entries that
# map to a real theme slot are given to the Excel charts as schemeClr
# references, not literal RGB, so a chart pasted into PowerPoint with "Use
# Destination Theme" re-colours itself from the poster theme automatically.
# The two tint colours (Icy Blue, Powder Blue 2) aren't theme slots, so those
# two positions fall back to literal RGB even in the Excel charts -- there is
# no theme reference for them to use.
SERIES_SCHEME = [
    ("scheme", "accent3"),  # Burnt Peach   d2846a
    ("scheme", "accent4"),  # Tropical Teal 65a6a0
    ("scheme", "accent5"),  # Rich Cerulean 4a77a4
    ("rgb",    "B3C2E5"),   # Powder Blue 2 (tint, no theme slot)
    ("scheme", "accent2"),  # Powder Blue   9fb2de
    ("rgb",    "B7D5F6"),   # Icy Blue      (tint, no theme slot)
    ("scheme", "accent1"),  # Baby Blue Ice 9dc6f2
    ("scheme", "accent6"),  # Soft Peach    fde3a6
    ("scheme", "lt2"),      # Papaya Whip   fef1d3
    ("scheme", "dk2"),      # Regal Navy    073763
]

# The workbook's own theme gets the real accent1-6/dk2/lt2 slots patched to
# the poster colours, so schemeClr references already display correctly
# inside Excel too (see _poster_theme()).
THEME_SLOT_RGB = {
    "accent1": "9DC6F2", "accent2": "9FB2DE", "accent3": "D2846A",
    "accent4": "65A6A0", "accent5": "4A77A4", "accent6": "FDE3A6",
    "dk2": "073763", "lt2": "FEF1D3",
}

# matplotlib PNG/PDF figures cannot reference a theme, so they use the same
# palette as literal RGB, in the same series order as SERIES_SCHEME.
SERIES_COLORS = ["#D2846A", "#65A6A0", "#4A77A4", "#B3C2E5", "#9FB2DE",
                 "#B7D5F6", "#9DC6F2", "#FDE3A6", "#FEF1D3", "#073763"]

# ---------------------------------------------------------------------------
# Load + flatten every run into one tidy per-task table
# ---------------------------------------------------------------------------


def load_runs() -> list[dict]:
    """Load + score each configured run exactly once. Returns a list of run
    records, each ``{model, language, run_label, results, evaluation}`` -- the
    single source the per-task table, the Run summaries sheet and the Language
    comparison sheet all read from (so no run is evaluated twice)."""
    runs = []
    for relpath, meta in RUNS.items():
        path = HERE / relpath
        if not path.exists():
            print(f"[skip] {relpath} not found -- skipping.", file=sys.stderr)
            continue
        results = load_results(path)
        evaluation = evaluate(results)
        run_label = f"{meta['model']} ({meta['language']})"
        runs.append(dict(model=meta["model"], language=meta["language"],
                         run_label=run_label, results=results, evaluation=evaluation))
        n_err = len(evaluation.get("errored", []))
        print(f"[load] {relpath}: {len(evaluation['per_problem']) + n_err} tasks "
              f"({n_err} errored) -> '{run_label}'")
    if not runs:
        raise SystemExit("No result files found -- nothing to do. Check the RUNS paths.")
    return runs


def build_table(runs: list[dict]) -> pd.DataFrame:
    """Flatten the loaded runs into one DataFrame with one row per task (plus
    `run`/`model`/`language` tags)."""
    all_rows = []
    for r in runs:
        all_rows.extend(evaluation_to_rows(
            r["evaluation"],
            run=r["run_label"],
            run_model=r["model"],
            language=r["language"],
        ))
    return pd.DataFrame(all_rows)


def build_item_table() -> pd.DataFrame:
    """Load each run with source-length bucketing on and concatenate into one
    DataFrame with one row per *translation item* (plus `run`/`model`/`language`
    tags and its `source_length_bucket`). `n_questions`/`n_correct`/`is_error`
    are added per item (1 / 0-or-1 / False) so the same acc_matrix() that powers
    the per-task charts re-aggregates these item rows unchanged."""
    all_rows = []
    for relpath, meta in RUNS.items():
        path = HERE / relpath
        if not path.exists():
            continue
        evaluation = evaluate(load_results(path), by_source_length=True)
        run_label = f"{meta['model']} ({meta['language']})"
        rows = evaluation_to_item_rows(
            evaluation,
            run=run_label,
            run_model=meta["model"],
            language=meta["language"],
        )
        for r in rows:
            r["n_questions"] = 1
            r["n_correct"]   = int(r["correct"])
            r["is_error"]    = False
        all_rows.extend(rows)
        unaligned = evaluation.get("source_length_unaligned") or []
        print(f"[items] {relpath}: {len(rows)} translation items "
              f"({len(unaligned)} base id(s) unaligned) -> '{run_label}'")
    return pd.DataFrame(all_rows)


# ---------------------------------------------------------------------------
# Accuracy aggregation
# ---------------------------------------------------------------------------


def accuracy_matrix(df: pd.DataFrame, index: str, columns: str | None = None) -> pd.DataFrame:
    """Weighted question accuracy = sum(n_correct) / sum(n_questions), grouped by
    *index* (and optionally split into *columns*). Errored rows carry no question
    counts, so they drop out of the sums automatically. Returns a DataFrame of
    accuracies in [0, 1]; a single unnamed column when *columns* is None."""
    scorable = df[~df["is_error"]]
    group_keys = [index] + ([columns] if columns else [])
    grouped = scorable.groupby(group_keys)[["n_correct", "n_questions"]].sum()
    acc = (grouped["n_correct"] / grouped["n_questions"]).rename("accuracy")
    if columns:
        return acc.unstack(columns)
    return acc.to_frame()


def _reorder(labels, order):
    """labels ordered by *order* (preferred ones first, in that order), with any
    not mentioned appended in their original order."""
    if order is None:
        return list(labels)
    preferred = [x for x in order if x in labels]
    rest = [x for x in labels if x not in set(order)]
    return preferred + rest


def acc_matrix(df: pd.DataFrame, index: str, columns: str | None = None,
               index_order: list | None = None,
               columns_order: list | None = None) -> pd.DataFrame:
    """accuracy_matrix + presentation tidy-up: order rows/columns by the given
    preferred orders, then drop rows/columns that are entirely empty -- i.e. a
    category or a model/run with no results at all is removed from the chart
    (so an unrun model never shows up as an empty column)."""
    m = accuracy_matrix(df, index, columns)
    m = m.reindex(_reorder(m.index, index_order))
    if columns is not None:
        m = m[_reorder(m.columns, columns_order)]
    m = m.dropna(axis=0, how="all")
    if columns is not None:
        m = m.dropna(axis=1, how="all")
    return m


def intersect_on(df: pd.DataFrame, group_col: str) -> pd.DataFrame:
    """Restrict *df* to the base ids present (and scorable) in *every* group of
    *group_col* -- the language-independent intersection, so an accuracy chart
    grouped by that column is an apples-to-apples comparison over one identical
    problem set rather than confounded by differing coverage.

    Only non-errored rows define the shared set (a problem that errored in one
    run isn't comparable there), but all matching rows are returned. Returns an
    empty frame when a group has no scorable rows / nothing is shared."""
    scorable = df[~df["is_error"]]
    id_sets = [set(g["base_id"]) for _, g in scorable.groupby(group_col)]
    keep = set.intersection(*id_sets) if id_sets else set()
    return df[df["base_id"].isin(keep)]


# ---------------------------------------------------------------------------
# Plotting
# ---------------------------------------------------------------------------


def _annotate_bars(ax, acc: pd.DataFrame) -> None:
    """Print each bar's value as a percentage above it. Labels come from *acc*
    (not the bar heights) so missing model/category combos -- NaN, which pandas
    renders as a zero-height bar -- stay blank instead of showing a bogus "0%";
    a genuine 0.0 still prints "0%"."""
    # df.plot draws one container per column, in column order.
    for col_idx, container in enumerate(ax.containers):
        labels = [f"{v:.0%}" if pd.notna(v) else ""
                  for v in acc.iloc[:, col_idx]]
        ax.bar_label(container, labels=labels, fontsize=8, padding=2)


def plot_grouped_accuracy(acc: pd.DataFrame, title: str, xlabel: str,
                          filename: str, legend_title: str | None = "Run",
                          style: str = "bar", ymax: float | str = 1.0) -> None:
    """Render a grouped bar chart (or, with style="line", a marked line chart --
    used for the by-year trend) of accuracies (rows = x categories, columns =
    series) and save it to OUTPUT_DIR in every FIG_FORMATS format.

    *ymax* fixes the y-axis top (default 1.0 = a full 0-100% scale, so charts are
    comparable at a glance). Pass "auto" to instead fit the axis to the data (top
    bar + headroom) -- useful when every value is small and a 0-100% axis would
    squash the bars into an unreadable strip along the bottom."""
    n_series = acc.shape[1]
    if style == "line":
        width = max(7.0, 0.35 * len(acc) + 3)
    else:
        width = max(7.0, 1.1 * len(acc) * max(1, n_series) * 0.6 + 2)
    fig, ax = plt.subplots(figsize=(width, 5.0))

    colors = [SERIES_COLORS[i % len(SERIES_COLORS)] for i in range(n_series)]
    if style == "line":
        # Years arrive as strings; a numeric index gives a true time axis (so a
        # skipped year, e.g. the cancelled IOL 2020, shows as a gap, not a lie).
        try:
            acc = acc.set_axis(acc.index.astype(int))
        except (TypeError, ValueError):
            pass
        acc.plot(kind="line", ax=ax, marker="o", markersize=4, linewidth=1.8,
                 color=colors)
        ax.set_xticks(list(acc.index))
    else:
        acc.plot(kind="bar", ax=ax, width=0.8, edgecolor="white", linewidth=0.5,
                 color=colors)
    ax.set_title(title, fontsize=13, fontweight="bold")
    ax.set_xlabel(xlabel)
    ax.set_ylabel("Question accuracy")
    if ymax == "auto":
        top = acc.max(numeric_only=True).max()  # largest bar, NaNs ignored
        top = float(top) if pd.notna(top) else 1.0
        ax.set_ylim(0, top * 1.25 + 0.01)
    else:
        ax.set_ylim(0, ymax)
    ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda y, _: f"{y:.0%}"))
    # Rotate when there are many categories OR any label is long, else keep flat.
    longest = max((len(str(x)) for x in acc.index), default=0)
    rotate = len(acc) > 6 or longest > 10
    ax.tick_params(axis="x", rotation=30 if rotate else 0)
    if rotate:
        for lbl in ax.get_xticklabels():
            lbl.set_ha("right")
    ax.grid(axis="y", linestyle=":", alpha=0.5)
    ax.set_axisbelow(True)

    # A single-series chart (overall, or one model) needs no legend.
    if n_series == 1:
        leg = ax.get_legend()
        if leg is not None:
            leg.remove()
    else:
        ax.legend(title=legend_title, fontsize=9, title_fontsize=9)

    if style != "line":  # per-point labels would clutter a 22-year trend line
        _annotate_bars(ax, acc)
    fig.tight_layout()
    for fmt in FIG_FORMATS:
        out = OUTPUT_DIR / f"{filename}.{fmt}"
        _savefig(fig, out)
        print(f"[fig]  {out.name}")
    plt.close(fig)


# A coarser 1-word vs many-words split, shown alongside the finer 4-bucket view:
# the single-word case (isolated vocabulary) is where exact match is realistic,
# so pooling everything longer into one "2+ words" bar makes that contrast pop.
TWO_BUCKETS = [
    ("1 word",   lambda w: w == 1),
    ("2+ words", lambda w: w >= 2),
]
TWO_BUCKET_LABELS = [label for label, _pred in TWO_BUCKETS]


def _assign_buckets(items: pd.DataFrame, buckets: list) -> pd.DataFrame:
    """Return *items* with its ``source_length_bucket`` recomputed from
    ``word_count`` under the given (label, predicate) *buckets* -- so the same
    per-item table can be re-bucketed (e.g. into the coarse 1-vs-2+ split) without
    touching how it was built."""
    def which(w):
        for label, pred in buckets:
            if pred(w):
                return label
        return None
    return items.assign(source_length_bucket=items["word_count"].map(which))


def _bucket_stats(items: pd.DataFrame, labels: list) -> pd.DataFrame:
    """Per source-length bucket (in *labels* order): exact-match item accuracy
    (sum n_correct / sum n_questions), mean chrF (per-item mean -- each row is one
    item), the combined translation score √(EM · chrF) of those two bucket
    aggregates (the geometric mean is taken of the aggregates, not averaged per
    item, matching how the evaluator defines the metric) and the item count `n`."""
    g = items.groupby("source_length_bucket").agg(
        n_correct=("n_correct", "sum"),
        n=("n_questions", "sum"),
        chrf=("chrf", "mean"),
    ).reindex(labels)
    g["accuracy"] = g["n_correct"] / g["n"]
    g["score"] = (g["accuracy"] * g["chrf"]) ** 0.5
    return g


# Translation directions shown in the source-length figure, in panel order, with
# the note that makes "word count" interpretable: the count is always of the
# *source* text, so which language that is depends on the direction.
SOURCE_LENGTH_DIRECTIONS = [
    ("to_unknown", "to_unknown  (source = English)"),
    ("to_eng",     "to_eng  (source = unknown lang.)"),
]


def _panel_bar_top(items: pd.DataFrame, labels: list) -> float:
    """Highest chrF/score bar `_draw_acc_chrf_panel` would draw for *items* --
    used to find a shared y-axis ceiling across panels before any are drawn."""
    st = _bucket_stats(items, labels)

    def col(metric):
        return [st[metric][b] if (pd.notna(st["accuracy"][b]) and st["n"][b] >= 15)
                else float("nan") for b in labels]

    return max([v for v in col("chrf") + col("score") if pd.notna(v)] + [0.0])


def _draw_acc_chrf_panel(ax, items: pd.DataFrame, title: str, labels: list,
                         ymax: float | None = None) -> None:
    """One panel: exact-match accuracy, chrF and the combined score √(EM · chrF)
    across the source-length buckets (*labels*), as grouped bars. chrF (graded,
    partial-credit) sits above exact match and degrades more gently, since a long
    item can be mostly-right yet score 0 on exact match; the combined score sits
    between the two (it's their geometric mean). Thin buckets (n<15) are dropped
    to NaN (no bar).

    *ymax* lets the caller fix a shared ceiling across multiple panels (e.g. one
    per translation direction) -- otherwise each panel scales to its own tallest
    bar, which makes accuracy differences between panels visually incomparable."""
    st = _bucket_stats(items, labels)
    x = list(range(len(labels)))
    w = 0.27

    def col(metric):
        return [st[metric][b] if (pd.notna(st["accuracy"][b]) and st["n"][b] >= 15)
                else float("nan") for b in labels]

    acc_vals, chrf_vals, score_vals = col("accuracy"), col("chrf"), col("score")
    b1 = ax.bar([i - w for i in x], acc_vals, width=w, color=SERIES_COLORS[0],
                edgecolor="white", label="Exact-match accuracy")
    b2 = ax.bar(x, chrf_vals, width=w, color=SERIES_COLORS[1],
                edgecolor="white", label="chrF (partial credit)")
    b3 = ax.bar([i + w for i in x], score_vals, width=w, color=SERIES_COLORS[2],
                edgecolor="white", label="Combined score √(EM·chrF)")
    ax.set_title(title, fontsize=12, fontweight="bold")
    ax.set_ylabel("Score")
    ax.set_xlabel("Words in source text")
    ax.set_xticks(x)
    ax.set_xticklabels([f"{b}\n(n={int(st['n'][b])})" if pd.notna(st['n'][b]) else b
                        for b in labels])
    top = ymax if ymax is not None else max(
        [v for v in chrf_vals + score_vals if pd.notna(v)] + [0.0])
    ax.set_ylim(0, top * 1.25 + 0.02)
    ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda y, _: f"{y:.0%}"))
    ax.grid(axis="y", linestyle=":", alpha=0.5)
    ax.set_axisbelow(True)
    for bars, vals, fmt in ((b1, acc_vals, "{:.0%}"), (b2, chrf_vals, "{:.2f}"),
                            (b3, score_vals, "{:.2f}")):
        for bar, v in zip(bars, vals):
            if pd.notna(v):
                ax.text(bar.get_x() + bar.get_width() / 2, v + 0.004,
                        fmt.format(v), ha="center", va="bottom", fontsize=8)
    ax.legend(fontsize=9)


def plot_source_length(items: pd.DataFrame, filename: str,
                       buckets: list = SOURCE_LENGTH_BUCKETS) -> None:
    """Translation-item figure, one panel per translation direction, each showing
    exact-match accuracy, chrF and the combined score √(EM·chrF) across the
    source-length *buckets* (defaults to the 4-way SOURCE_LENGTH_BUCKETS; pass
    TWO_BUCKETS for the coarse 1-vs-2+ view).

    Split by direction because the word count is always of the *source* text, so
    the bucket means different things per direction: for to_unknown the source is
    English (word count tracks semantic length, and exact-match accuracy falls off
    with length), whereas for to_eng the source is the unknown language, where a
    single agglutinative 'word' can encode a whole clause -- so length barely
    predicts difficulty. Pooling the two would mix non-comparable units."""
    labels = [label for label, _pred in buckets]
    items = _assign_buckets(items, buckets)
    present = [(d, lbl) for d, lbl in SOURCE_LENGTH_DIRECTIONS
               if not items[items["translation_direction"] == d].empty]
    if not present:
        return
    # Shared y-axis ceiling across panels, so the to_eng / to_unknown subplots
    # are visually comparable instead of each scaling to its own tallest bar.
    ymax = max(_panel_bar_top(items[items["translation_direction"] == d], labels)
              for d, _lbl in present)
    fig, axes = plt.subplots(1, len(present), figsize=(6.25 * len(present), 5.0),
                             squeeze=False)
    for ax, (dirn, label) in zip(axes[0], present):
        _draw_acc_chrf_panel(ax, items[items["translation_direction"] == dirn],
                             label, labels, ymax=ymax)

    fig.tight_layout()
    for fmt in FIG_FORMATS:
        out = OUTPUT_DIR / f"{filename}.{fmt}"
        _savefig(fig, out)
        print(f"[fig]  {out.name}")
    plt.close(fig)


# The four models run on the full English-instruction benchmark. The by-model
# source-length dot plot is restricted to these: they're the only ones with
# coverage in both translation directions, so the comparison is apples-to-apples
# (same restriction the other model-comparison charts in build_specs use).
SOURCE_LENGTH_MODELS = ["GPT-4o", "Gemini 2.5 Pro", "Qwen3 32B", "Llama 3 70B"]


def _source_length_by_model_table(items: pd.DataFrame, buckets: list,
                                  models: list[str]) -> pd.DataFrame:
    """Tidy table -- one row per (direction, bucket, model) with accuracy/chrF/
    score/n -- restricted to English-instruction runs of *models*. Thin cells
    (n<15) are dropped. This is the single source of numbers for both
    `plot_source_length_by_model` (the matplotlib dot-plot PNG) and
    `_write_source_length_by_model_sheet` (the Excel chart), so the two always
    agree."""
    labels = [label for label, _pred in buckets]
    items = items[(items["language"] == "English") & (items["run_model"].isin(models))]
    items = _assign_buckets(items, buckets)
    rows = []
    for dirn, dir_label in SOURCE_LENGTH_DIRECTIONS:
        sub = items[items["translation_direction"] == dirn]
        if sub.empty:
            continue
        st_by_model = {m: _bucket_stats(sub[sub["run_model"] == m], labels) for m in models}
        for b in labels:
            for m in models:
                st = st_by_model[m]
                if pd.isna(st["accuracy"][b]) or st["n"][b] < 15:
                    continue
                rows.append(dict(
                    direction=dirn, direction_label=dir_label, bucket=b, model=m,
                    category=f"{b} · {m}", accuracy=st["accuracy"][b],
                    chrf=st["chrf"][b], score=st["score"][b], n=int(st["n"][b])))
    return pd.DataFrame(rows)


def _draw_model_dot_panel(ax, table: pd.DataFrame, title: str, labels: list,
                          models: list[str], ymax: float | None = None) -> None:
    """One panel: for each model, one cluster per source-length bucket, each
    cluster showing exact-match accuracy / chrF / combined score as three
    colour-coded points instead of three bars -- so the grouping (x-axis
    clusters + legend) reads as "model", not "metric"."""
    metrics = [("accuracy", "Exact-match accuracy"), ("chrf", "chrF (partial credit)"),
               ("score", "Combined score √(EM·chrF)")]
    jitter = [-0.13, 0.0, 0.13]
    bucket_gap, model_gap = 1.0, 0.9

    positions, tick_x, tick_labels, model_bounds = {}, [], [], []
    x = 0.0
    for m in models:
        start = x
        for b in labels:
            positions[(b, m)] = x
            tick_x.append(x)
            tick_labels.append(b)
            x += bucket_gap
        model_bounds.append((start, x - bucket_gap, m))
        x += model_gap

    idx = table.set_index(["bucket", "model"])
    all_vals = []
    for metric_idx, (metric, mlabel) in enumerate(metrics):
        xs, ys = [], []
        for m in models:
            for b in labels:
                if (b, m) not in idx.index:
                    continue
                xs.append(positions[(b, m)] + jitter[metric_idx])
                ys.append(idx.loc[(b, m), metric])
        ax.scatter(xs, ys, color=SERIES_COLORS[metric_idx], s=130, zorder=3,
                  edgecolor="white", linewidth=1.0, label=mlabel)
        all_vals.extend(ys)

    trans = ax.get_xaxis_transform()
    for i in range(len(model_bounds) - 1):
        sep = (model_bounds[i][1] + model_bounds[i + 1][0]) / 2
        ax.axvline(sep, color="#CCCCCC", lw=1.0, ls="--", zorder=0)
    for start, end, m in model_bounds:
        ax.text((start + end) / 2, -0.28, m, transform=trans,
                ha="center", va="top", fontsize=19, fontweight="bold")

    ax.set_title(title, fontsize=21, fontweight="bold")
    ax.set_ylabel("Score", fontsize=18)
    ax.set_xticks(tick_x)
    ax.set_xticklabels(tick_labels, rotation=30, ha="right", fontsize=15)
    ax.set_xlim(tick_x[0] - 0.6, tick_x[-1] + 0.6)
    top = ymax if ymax is not None else max(all_vals + [0.0])
    ax.set_ylim(0, top * 1.25 + 0.05)
    ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda y, _: f"{y:.0%}"))
    ax.tick_params(axis="y", labelsize=16)
    ax.grid(axis="y", linestyle=":", alpha=0.5)
    ax.set_axisbelow(True)
    ax.legend(fontsize=15, loc="upper left")


def plot_source_length_by_model(items: pd.DataFrame, filename: str,
                                models: list[str] = SOURCE_LENGTH_MODELS,
                                buckets: list = TWO_BUCKETS) -> pd.DataFrame:
    """Dot-plot variant of `plot_source_length`: same source-length buckets and
    per-direction panels, but grouped by *model* rather than metric (see
    `_draw_model_dot_panel`). Returns the underlying tidy table so the caller can
    hand the identical numbers to the Excel chart sheet."""
    labels = [label for label, _pred in buckets]
    table = _source_length_by_model_table(items, buckets, models)
    if table.empty:
        return table
    present = [(d, lbl) for d, lbl in SOURCE_LENGTH_DIRECTIONS
               if not table[table["direction"] == d].empty]
    ymax = table[["chrf", "score"]].to_numpy().max()
    fig, axes = plt.subplots(1, len(present), figsize=(10.0 * len(present), 7.4),
                             squeeze=False)
    for ax, (dirn, label) in zip(axes[0], present):
        _draw_model_dot_panel(ax, table[table["direction"] == dirn], label, labels,
                             models, ymax=ymax)
    fig.tight_layout()
    fig.subplots_adjust(bottom=0.34)
    for fmt in FIG_FORMATS:
        out = OUTPUT_DIR / f"{filename}.{fmt}"
        _savefig(fig, out)
        print(f"[fig]  {out.name}")
    plt.close(fig)
    return table


# ---------------------------------------------------------------------------
# Excel workbook (data + live-formula summary charts + embedded figures)
# ---------------------------------------------------------------------------

# Data-sheet column letters referenced by the SUMIFS formulas below. These must
# stay in sync with the column order written by _write_data_sheet (i.e. the
# DataFrame column order from evaluation_to_rows + the run/model/language tags).
COL = {
    "run": "A", "run_model": "B", "language": "C", "year": "F", "task_type": "H",
    "eval_type": "I", "translation_direction": "J", "n_questions": "K", "n_correct": "L",
}

HEADER_FILL = PatternFill("solid", fgColor="305496")
HEADER_FONT = Font(name="Arial", bold=True, color="FFFFFF")
TITLE_FONT = Font(name="Arial", bold=True, size=14)


def _cell(v):
    """Coerce a DataFrame value to something openpyxl writes cleanly (NaN/None ->
    empty cell, numpy scalars -> native Python)."""
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    if isinstance(v, (pd.Series,)):  # defensive; shouldn't happen per-cell
        return str(v)
    item = getattr(v, "item", None)
    return item() if callable(item) else v


def _write_data_sheet(ws, df: pd.DataFrame) -> None:
    """The raw per-task table: one row per task, frozen+styled header, autofilter,
    sensible number formats. This is the sheet to pivot/aggregate in Sheets."""
    ws.append(list(df.columns))
    for row in df.itertuples(index=False):
        ws.append([_cell(v) for v in row])

    last_row = ws.max_row
    last_col = get_column_letter(ws.max_column)
    for c in ws[1]:
        c.fill, c.font = HEADER_FILL, HEADER_FONT
        c.alignment = Alignment(horizontal="center")
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{last_col}{last_row}"

    # Number formats: keep the id a plain integer (no thousands separators),
    # show the per-task accuracy as a %, chrF to 3 dp, cost as USD. (Cost is blank
    # on errored rows -- evaluate() drops their cost; the per-run total on the Run
    # summaries sheet is the authoritative figure that includes them.)
    fmt = {"id": "0", "question_accuracy": "0%", "chrf": "0.000",
           "points": "0", "score": "0.000", "cost": "$0.00000"}
    col_idx = {name: i + 1 for i, name in enumerate(df.columns)}
    for name, number_format in fmt.items():
        letter = get_column_letter(col_idx[name])
        for r in range(2, last_row + 1):
            ws[f"{letter}{r}"].number_format = number_format

    widths = {"run": 22, "run_model": 14, "language": 9, "id": 14, "base_id": 11,
              "year": 6, "model": 14, "task_type": 14, "eval_type": 10,
              "translation_direction": 20}
    for name, w in widths.items():
        ws.column_dimensions[get_column_letter(col_idx[name])].width = w


def _write_chart_sheet(wb: Workbook, sheet_name: str, title: str, cat_label: str,
                       cats: list, cat_col: str, series: list,
                       series_col: str | None, style: str = "bar",
                       values: list[list] | None = None,
                       y_max: float | str = 1.0) -> None:
    """Add a sheet with an accuracy matrix (rows = *cats*, columns = *series*) and
    a clustered-column chart over it.

    By default each cell is a *live* weighted question accuracy =
    SUMIFS(n_correct) / SUMIFS(n_questions) over the Data sheet, so the numbers
    (and chart) recompute if the data changes. Missing combinations divide
    0/0 -> blank (IFERROR), which the chart simply skips. *cat_col* / *series_col*
    are Data-sheet column letters to match against; pass series_col=None for a
    single-series chart.

    When *values* is given (a cats x series grid, from the already-tidied pandas
    matrix), those numbers are written *statically* instead of as SUMIFS. This is
    used for the intersection charts (by model, by language), whose shared-problem
    filtering can't be expressed as a plain SUMIFS over the full Data sheet -- so
    for those the pandas matrix, not a formula, is the source of truth."""
    ws = wb.create_sheet(sheet_name)
    ws["A1"] = title
    ws["A1"].font = TITLE_FONT

    hdr = 3
    ws.cell(hdr, 1, cat_label)
    for j, s in enumerate(series):
        ws.cell(hdr, 2 + j, s)
    for c in ws[hdr]:
        c.fill, c.font = HEADER_FILL, HEADER_FONT
        c.alignment = Alignment(horizontal="center")

    ncorr, nq = COL["n_correct"], COL["n_questions"]
    first = hdr + 1
    for i, cat in enumerate(cats):
        r = first + i
        ws.cell(r, 1, cat).font = Font(name="Arial")
        for j in range(len(series)):
            col = 2 + j
            if values is not None:
                v = values[i][j]
                cell = ws.cell(r, col, None if (v is None or pd.isna(v)) else float(v))
            else:
                sl = get_column_letter(col)
                common = f"Data!${cat_col}:${cat_col},$A{r}"
                if series_col:
                    crit = f"{common},Data!${series_col}:${series_col},{sl}${hdr}"
                else:
                    crit = common
                formula = (f'=IFERROR(SUMIFS(Data!${ncorr}:${ncorr},{crit})'
                           f'/SUMIFS(Data!${nq}:${nq},{crit}),"")')
                cell = ws.cell(r, col, formula)
            cell.number_format = "0%"
    last = first + len(cats) - 1

    ws.column_dimensions["A"].width = max(len(cat_label), *(len(str(c)) for c in cats)) + 2
    for j in range(len(series)):
        ws.column_dimensions[get_column_letter(2 + j)].width = max(10, len(str(series[j])) + 2)

    if style == "line":
        chart = LineChart()
    else:
        chart = BarChart()
        chart.type = "col"
        chart.grouping = "clustered"
    chart.title = title
    chart.y_axis.title = "Question accuracy"
    chart.y_axis.numFmt = "0%"
    chart.y_axis.scaling.min = 0
    # Fixed full-scale top by default; "auto"/None lets Excel fit the axis to the
    # data (used for the small-valued by-language charts, matching the figures).
    if isinstance(y_max, (int, float)):
        chart.y_axis.scaling.max = y_max
    chart.x_axis.title = cat_label
    # openpyxl quirk: axis lines/labels only render when delete is explicitly off.
    chart.x_axis.delete = chart.y_axis.delete = False
    data = Reference(ws, min_col=2, max_col=1 + len(series), min_row=hdr, max_row=last)
    chart.add_data(data, titles_from_data=True)
    chart.set_categories(Reference(ws, min_col=1, min_row=first, max_row=last))
    def _accent_fill(i):
        kind, val = SERIES_SCHEME[i % len(SERIES_SCHEME)]
        if kind == "scheme":
            return ColorChoice(schemeClr=SchemeColor(val=val))
        return ColorChoice(srgbClr=val)

    for i, ser in enumerate(chart.series):
        # Theme accent reference where possible, literal RGB only for the two
        # tint colours that have no theme slot (see SERIES_SCHEME).
        if style == "line":
            ser.smooth = False
            ser.graphicalProperties = GraphicalProperties(
                ln=LineProperties(solidFill=_accent_fill(i), w=22225))
            ser.marker = Marker(symbol="circle", size=5,
                                spPr=GraphicalProperties(solidFill=_accent_fill(i)))
        else:
            ser.graphicalProperties = GraphicalProperties(solidFill=_accent_fill(i))
    chart.height = 9.5
    chart.width = max(16, 4 + 2.6 * len(cats) * max(1, len(series)) ** 0.5)
    if series_col is None:
        chart.legend = None
    anchor = f"{get_column_letter(2 + len(series) + 1)}3"
    ws.add_chart(chart, anchor)


def _write_source_length_by_model_sheet(wb: Workbook, table: pd.DataFrame) -> None:
    """'Source length by model' sheet: the tidy per-(direction, bucket, model)
    table plus one marker-only "dot plot" chart per translation direction -- the
    Excel-native counterpart to `plot_source_length_by_model`'s matplotlib PNG.
    Values are written statically, not as SUMIFS: they come from per-*item*
    translation rows (source-length buckets), a different granularity than the
    per-task Data sheet the other chart sheets pivot from.

    Each series is a LineChart with its connecting line hidden (noFill) and only
    the circular marker shown -- openpyxl has no dedicated "dot plot" chart type,
    so a line chart with the line suppressed is the standard way to get
    marker-only points against a categorical axis."""
    if table.empty:
        return
    ws = wb.create_sheet("Source length by model")
    ws["A1"] = "Translation accuracy by source length and model (English instructions)"
    ws["A1"].font = TITLE_FONT

    headers = ["Direction", "Bucket", "Model", "Category",
              "Exact-match accuracy", "chrF", "Combined score", "N"]
    hdr = 3
    for j, h in enumerate(headers, start=1):
        c = ws.cell(hdr, j, h)
        c.fill, c.font = HEADER_FILL, HEADER_FONT
        c.alignment = Alignment(horizontal="center")

    row_bounds = {}  # direction_label -> (first_row, last_row)
    r = hdr + 1
    for dir_label in dict.fromkeys(table["direction_label"]):
        sub = table[table["direction_label"] == dir_label]
        first = r
        for _, row in sub.iterrows():
            ws.cell(r, 1, row["direction_label"])
            ws.cell(r, 2, row["bucket"])
            ws.cell(r, 3, row["model"])
            ws.cell(r, 4, row["category"])
            ws.cell(r, 5, float(row["accuracy"])).number_format = "0%"
            ws.cell(r, 6, float(row["chrf"])).number_format = "0.000"
            ws.cell(r, 7, float(row["score"])).number_format = "0.000"
            ws.cell(r, 8, int(row["n"]))
            r += 1
        row_bounds[dir_label] = (first, r - 1)

    for j, w in enumerate([22, 10, 16, 24, 20, 10, 16, 8], start=1):
        ws.column_dimensions[get_column_letter(j)].width = w

    anchor_col = len(headers) + 2
    for dir_label, (first, last) in row_bounds.items():
        chart = LineChart()
        chart.title = f"Translation accuracy by source length — {dir_label}"
        chart.y_axis.title = "Score"
        chart.y_axis.numFmt = "0%"
        chart.y_axis.scaling.min = 0
        chart.x_axis.title = "Bucket · Model"
        chart.x_axis.delete = chart.y_axis.delete = False
        data = Reference(ws, min_col=5, max_col=7, min_row=hdr, max_row=last)
        chart.add_data(data, titles_from_data=True)
        chart.set_categories(Reference(ws, min_col=4, min_row=first, max_row=last))
        for i, ser in enumerate(chart.series):
            ser.smooth = False
            ser.graphicalProperties = GraphicalProperties(ln=LineProperties(noFill=True))
            ser.marker = Marker(symbol="circle", size=7,
                                spPr=GraphicalProperties(solidFill=SERIES_COLORS[i].lstrip("#")))
        chart.height, chart.width = 10, 20
        ws.add_chart(chart, f"{get_column_letter(anchor_col)}3")
        anchor_col += 11


# --- Text-summary sheets (reproduce the console print_summary / cross-language
# tables verbatim, so every number those printouts show is also in the workbook,
# not just re-derivable from the raw Data sheet) ------------------------------

def _write_tidy_sheet(ws, title: str, columns: list[str], rows: list[dict],
                      number_formats: dict[str, str],
                      widths: dict[str, int] | None = None) -> int:
    """Write a tidy (one-record-per-row) table: title, styled header, autofilter
    and per-column number formats. Missing/None cells are left blank. Returns the
    last written row (so a console-text block can be appended below it)."""
    ws["A1"] = title
    ws["A1"].font = TITLE_FONT
    hdr = 3
    for j, col in enumerate(columns, start=1):
        c = ws.cell(hdr, j, col)
        c.fill, c.font = HEADER_FILL, HEADER_FONT
        c.alignment = Alignment(horizontal="center")
    for i, row in enumerate(rows):
        for j, col in enumerate(columns, start=1):
            ws.cell(hdr + 1 + i, j, _cell(row.get(col)))
    last = hdr + len(rows)

    for col, number_format in number_formats.items():
        if col not in columns:
            continue
        letter = get_column_letter(columns.index(col) + 1)
        for r in range(hdr + 1, last + 1):
            ws[f"{letter}{r}"].number_format = number_format

    ws.auto_filter.ref = f"A{hdr}:{get_column_letter(len(columns))}{last}"
    for j, col in enumerate(columns, start=1):
        default = max(10, len(str(col)) + 2)
        ws.column_dimensions[get_column_letter(j)].width = (widths or {}).get(col, default)
    return last


# Columns in a console table are separated by runs of 2+ spaces (single spaces sit
# *within* a field, e.g. "(2 tasks)" or "Gemini 2.5 Pro (English)"), so splitting
# on 2+ whitespace turns each printed line back into its logical cells.
_CONSOLE_COL_SPLIT = re.compile(r"\s{2,}")


def _capture(fn, *args, **kwargs) -> str:
    """Run *fn* (a print_* helper) capturing everything it writes to stdout."""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        fn(*args, **kwargs)
    return buf.getvalue()


def _set_text(cell, value: str) -> None:
    """Write *value* as literal text. openpyxl turns a string that starts with '='
    into a formula (the title lines like '=== ... ===' would otherwise be stored as
    invalid formulas -- which is what makes Excel 'repair' the file and drop them),
    so force the cell's type back to string in that case."""
    cell.value = value
    if value.startswith("="):
        cell.data_type = "s"


def _append_console_text(ws, start_row: int, text: str) -> None:
    """Lay a captured console table out as a real grid: one printed line per row,
    each line split on 2+-space column gaps into its own cells (so a row like
    'other  n=5  question=20.0%  (2 tasks)' becomes four columns). Blank printed
    lines are kept as blank rows so the block still reads like the console."""
    label = ws.cell(start_row, 1, "Console format (columns split on whitespace):")
    label.font = TITLE_FONT
    r = start_row + 2
    for line in text.rstrip("\n").split("\n"):
        stripped = line.strip()
        if stripped:
            for j, token in enumerate(_CONSOLE_COL_SPLIT.split(stripped), start=1):
                _set_text(ws.cell(r, j), token)
        r += 1


def _run_summary_text(runs: list[dict]) -> str:
    """The per-run print_summary blocks (overall + by task/eval type + direction +
    incorrect count) concatenated -- exactly what main.py prints per selection."""
    return "\n".join(_capture(print_summary, r["evaluation"], title=r["run_label"])
                     for r in runs)


def _comparison_text(runs: list[dict], groups: list[tuple], key_field: str,
                     fixed_field: str, fixed_value: str, axis_label: str) -> str:
    """The INTERSECTION cross-*axis_label* comparison table(s) for *groups*
    (overall + per-task breakdown) concatenated -- exactly what main.py prints
    for the equivalent group. *key_field* is the run-record field that varies
    across columns ("language" or "model"); *fixed_field*/*fixed_value* pin the
    other dimension (e.g. model="GPT-4o" for a language comparison, or
    language="English" for a model comparison)."""
    by_key = {r[key_field]: r["results"] for r in runs if r[fixed_field] == fixed_value}
    blocks = []
    for _label, keys in groups:
        present = [k for k in keys if k in by_key]
        if len(present) < 2:
            continue
        results_by_key = {k: by_key[k] for k in present}
        blocks.append(_capture(print_language_comparison, results_by_key,
                               intersection_only=True, axis_label=axis_label,
                               fixed_label=fixed_field.capitalize(), fixed_value=fixed_value))
    return "\n".join(blocks)


# Columns for the Run summaries sheet (a tidy version of print_summary).
RUN_SUMMARY_COLUMNS = [
    "run", "model", "breakdown", "category", "n_questions", "n_tasks",
    "question_acc", "chrf", "score", "total_cost", "n_errored", "errored_ids",
    "n_incorrect",
]


def _run_summary_rows(runs: list[dict]) -> list[dict]:
    """One row per (run, breakdown, category), reproducing every number in each
    run's print_summary: the overall line plus the by-task-type, by-eval-type and
    by-translation-direction breakdowns, each with questions/tasks/accuracy/chrF
    and the combined translation score √(EMw · chrFw) (blank for groups without
    translation tasks). The run-level scalars (total cost, #errored + their ids,
    #incorrect tasks) ride on that run's single ``overall`` row."""
    rows = []
    for r in runs:
        ev = r["evaluation"]
        errored = ev.get("errored", [])
        n_incorrect = sum(1 for s in ev["per_problem"] if not s["problem_correct"])

        def _row(breakdown, category, agg, **extra):
            return dict(run=r["run_label"], model=r["model"], breakdown=breakdown,
                        category=category, n_questions=agg["n"], n_tasks=agg["n_problems"],
                        question_acc=agg["question_accuracy"], chrf=agg.get("chrf"),
                        score=agg.get("score"), **extra)

        rows.append(_row("overall", "—", ev["overall"],
                         total_cost=ev.get("total_cost"),
                         n_errored=len(errored),
                         errored_ids=", ".join(str(i) for i in errored),
                         n_incorrect=n_incorrect))
        for task, agg in ev["by_task_type"].items():
            rows.append(_row("task_type", task, agg))
        for et, agg in ev["by_eval_type"].items():
            rows.append(_row("eval_type", et, agg))
        for d, agg in ev["by_direction"].items():
            rows.append(_row("direction", d, agg))
    return rows


# Columns for the Language comparison sheet (the two INTERSECTION cross-language tables)
# and its cross-model counterpart (the Model comparison sheet).
LANGUAGE_COMPARISON_COLUMNS = [
    "comparison", "language", "task_type", "n_questions", "question_acc", "chrf",
    "score",
]
MODEL_COMPARISON_COLUMNS = [
    "comparison", "model", "task_type", "n_questions", "question_acc", "chrf",
    "score",
]


def _comparison_rows(runs: list[dict], groups: list[tuple], key_field: str,
                     fixed_field: str, fixed_value: str) -> list[dict]:
    """Reproduce main.py's INTERSECTION cross-*key_field* tables: for each group in
    *groups*, restrict every key_field value (among runs where
    row[fixed_field] == fixed_value) to the base ids they all share, then emit one
    OVERALL row per key plus one row per task type (questions / question accuracy
    / chrF / combined translation score). A group with fewer than two of its keys
    present is skipped. Used for both LANGUAGE_COMPARISON_GROUPS (key_field=
    "language", fixed on model="GPT-4o") and MODEL_COMPARISON_GROUPS (key_field=
    "model", fixed on language="English")."""
    by_key = {r[key_field]: r["results"] for r in runs if r[fixed_field] == fixed_value}
    rows = []
    for group_label, keys in groups:
        present = [k for k in keys if k in by_key]
        if len(present) < 2:
            continue
        keep = intersection_base_ids(*(by_key[k] for k in present))
        comparison = f"{group_label} ({len(keep)} shared)"
        for key in present:
            ev = evaluate(filter_to_base_ids(by_key[key], keep))
            o = ev["overall"]
            rows.append({"comparison": comparison, key_field: key, "task_type": "OVERALL",
                        "n_questions": o["n"], "question_acc": o["question_accuracy"],
                        "chrf": o["chrf"], "score": o.get("score")})
            for task, agg in ev["by_task_type"].items():
                rows.append({"comparison": comparison, key_field: key, "task_type": task,
                            "n_questions": agg["n"], "question_acc": agg["question_accuracy"],
                            "chrf": agg.get("chrf"), "score": agg.get("score")})
    return rows


def _write_task_matrix_sheet(wb: Workbook, sheet_name: str, title_lines: list[str],
                             col_labels: list[str], task_types: list[str],
                             n_by_task: dict, acc_by_col: dict, overall_by_col: dict,
                             chrf_by_col: dict, score_by_col: dict) -> None:
    """A copy-ready 2-D table matching the console per-task breakdown: a few
    *title_lines* (banner), then one row per task type -- labelled
    ``task_type (n=<#questions>)`` -- one column per label in *col_labels*, an
    OVERALL row, and two translation-only rows (chrF and the combined score
    √(EMw · chrFw)).

    Values are written *statically* (these are intersection comparisons -- a
    shared-problem subset that can't be expressed as a plain SUMIFS over the Data
    sheet). The ``*_by_col`` maps mirror _print_accuracy_table: ``acc_by_col[col]``
    is a ``{task_type: accuracy}`` dict; overall/chrf/score map col -> float."""
    ws = wb.create_sheet(sheet_name)
    for i, line in enumerate(title_lines, start=1):
        cell = ws.cell(i, 1, line)
        cell.font = TITLE_FONT if i == 1 else Font(name="Arial", italic=True)
    hdr = len(title_lines) + 2
    ws.cell(hdr, 1, "task type")
    for j, c in enumerate(col_labels):
        ws.cell(hdr, 2 + j, c)
    for c in ws[hdr]:
        c.fill, c.font = HEADER_FILL, HEADER_FONT
        c.alignment = Alignment(horizontal="center")

    def _put(row: int, label: str, valmap: dict, number_format: str, bold: bool) -> None:
        ws.cell(row, 1, label).font = Font(name="Arial", bold=bold)
        for j, c in enumerate(col_labels):
            v = valmap.get(c)
            cell = ws.cell(row, 2 + j, None if (v is None or pd.isna(v)) else float(v))
            cell.number_format = number_format
            if bold:
                cell.font = Font(name="Arial", bold=True)

    task_labels = [f"{t} (n={n_by_task.get(t, '?')})" for t in task_types]
    r = hdr + 1
    for t, lbl in zip(task_types, task_labels):
        _put(r, lbl, {c: acc_by_col[c].get(t) for c in col_labels}, "0.0%", bold=False)
        r += 1
    _put(r, "OVERALL", overall_by_col, "0.0%", bold=True); r += 1
    _put(r, "chrF (transl.)", chrf_by_col, "0.000", bold=True); r += 1
    _put(r, "score (transl.)", score_by_col, "0.000", bold=True)

    ws.column_dimensions["A"].width = max(
        len("task type"), len("score (transl.)"), *(len(x) for x in task_labels)) + 2
    for j, c in enumerate(col_labels):
        ws.column_dimensions[get_column_letter(2 + j)].width = max(10, len(str(c)) + 2)


def _write_per_task_matrix_sheets(wb: Workbook, runs: list[dict], groups: list[tuple],
                                  key_field: str, axis_label: str,
                                  fixed_field: str, fixed_value: str) -> None:
    """One copy-ready per-task-breakdown table per group in *groups* (task type x
    key_field), each restricted to that group's shared base ids so it reproduces
    the console per-task breakdown exactly (banner + (n=…) task labels + chrF/
    score rows). Runs are restricted to those with row[fixed_field] == fixed_value
    (e.g. model="GPT-4o" for a language comparison, or language="English" for a
    model comparison); a group with fewer than two of its *key_field* values
    present is skipped."""
    by_key = {r[key_field]: r["results"] for r in runs if r[fixed_field] == fixed_value}
    for group_label, keys in groups:
        present = [k for k in keys if k in by_key]
        if len(present) < 2:
            continue
        keep = intersection_base_ids(*(by_key[k] for k in present))
        evals = {k: evaluate(filter_to_base_ids(by_key[k], keep)) for k in present}
        task_types = sorted({t for ev in evals.values() for t in ev["by_task_type"]})
        n_by_task = {}
        for t in task_types:
            for k in present:
                agg = evals[k]["by_task_type"].get(t)
                if agg is not None:
                    n_by_task[t] = agg["n"]
                    break
        acc = {k: {t: agg["question_accuracy"]
                   for t, agg in evals[k]["by_task_type"].items()} for k in present}
        overall = {k: evals[k]["overall"]["question_accuracy"] for k in present}
        chrf = {k: evals[k]["overall"]["chrf"] for k in present}
        score = {k: evals[k]["overall"]["score"] for k in present}
        shared = evals[present[0]]["overall"]
        title_lines = [
            f"Cross-{axis_label} comparison — INTERSECTION ONLY "
            f"({len(keep)} problems shared across {len(present)} {axis_label}s)",
            "Per-task breakdown (EM question accuracy; chrF & combined score are translation-only)",
            f"{fixed_field.capitalize()}: {fixed_value}．#_questions={shared['n']}．#_tasks={shared['n_problems']}",
        ]
        # Sheet names can't contain \ / ? * : [ ]; collapse the group label to a
        # safe, <=31-char name (e.g. "EN / DE / ZH" -> "Per-task EN DE ZH").
        sheet = ("Per-task " + re.sub(r"[\\/?*:\[\]]", "", group_label)).replace("  ", " ")[:31]
        _write_task_matrix_sheet(wb, sheet, title_lines, present, task_types,
                                 n_by_task, acc, overall, chrf, score)


def _write_figures_sheet(ws, fig_dir: Path, order: list[str]) -> None:
    """Embed the matplotlib PNGs (the polished poster figures) one under another,
    scaled to a readable width while preserving aspect ratio."""
    ws["A1"] = "Poster figures (also saved as standalone PNG/PDF in analysis_output/)"
    ws["A1"].font = TITLE_FONT
    anchor_row = 3
    for name in order:
        png = fig_dir / f"{name}.png"
        if not png.exists():
            continue
        img = XLImage(str(png))
        with PILImage.open(png) as im:
            w0, h0 = im.size
        target_w = 1150 if "task_type" in name else 760
        scale = min(1.0, target_w / w0)
        img.width, img.height = int(w0 * scale), int(h0 * scale)
        ws.add_image(img, f"A{anchor_row}")
        anchor_row += int(img.height / 18) + 3  # ~18 px per row, + a gap


def _poster_theme() -> str:
    """openpyxl's stock Office theme with accent1-6/dk2/lt2 swapped for the
    poster palette (THEME_SLOT_RGB), so the schemeClr series colours already
    *display* as the poster colours inside Excel (and still re-map to
    whatever theme a chart is pasted into)."""
    xml = theme_xml
    for slot, rgb in THEME_SLOT_RGB.items():
        xml, n = re.subn(
            rf'(<a:{slot}>\s*<a:srgbClr val=")[0-9A-Fa-f]{{6}}("\s*/>)',
            rf'\g<1>{rgb}\g<2>', xml)
        if n != 1:
            print(f"[warn] theme slot {slot} not patched (found {n} matches) -- "
                  f"workbook keeps the stock Office colour there.", file=sys.stderr)
    return xml


# xlsx is a zip: (1) Python's zipfile stamps every entry with the current time
# (writestr's default when given a plain name), and (2) openpyxl's save() itself
# unconditionally sets docProps/core.xml's dcterms:modified to datetime.now()
# right before writing -- so setting wb.properties beforehand has no effect. Both
# make git see the workbook as changed on every re-run even when the data is
# identical. _freeze_xlsx re-zips the just-saved file with every entry's
# timestamp pinned and core.xml's created/modified patched to a fixed value, so
# unchanged data produces a byte-identical file.
_FIXED_ZIP_DATETIME = (1980, 1, 1, 0, 0, 0)  # zip format's own minimum date
_FIXED_XLSX_TIMESTAMP = "2000-01-01T00:00:00Z"


def _freeze_xlsx(path: Path) -> None:
    with zipfile.ZipFile(path, "r") as zin:
        entries = [(item, zin.read(item.filename)) for item in zin.infolist()]

    tmp = path.with_suffix(".tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for item, data in entries:
            if item.filename == "docProps/core.xml":
                text = data.decode("utf-8")
                for tag in ("created", "modified"):
                    text = re.sub(rf"(<dcterms:{tag}[^>]*>).*?(</dcterms:{tag}>)",
                                 rf"\g<1>{_FIXED_XLSX_TIMESTAMP}\g<2>", text)
                data = text.encode("utf-8")
            zi = zipfile.ZipInfo(item.filename, date_time=_FIXED_ZIP_DATETIME)
            zi.compress_type = item.compress_type
            zi.external_attr = item.external_attr
            zout.writestr(zi, data)
    tmp.replace(path)


def build_workbook(df: pd.DataFrame, specs: list[dict], path: Path,
                   runs: list[dict] = (), extra_figures: list[str] = (),
                   source_length_table: pd.DataFrame | None = None) -> None:
    """Assemble the full .xlsx: the raw Data sheet, the Run summaries, Language
    comparison and Model comparison text-summary sheets, a copy-ready per-task
    matrix sheet per cross-language/cross-model comparison, one chart sheet per
    spec, and the embedded figures. Each chart sheet's categories/series come
    straight from that spec's (already tidied) accuracy matrix, so the same
    series get dropped in Excel as in the figures. Chart-sheet summary numbers
    are live SUMIFS formulas (Excel/Sheets recompute them on open); the
    text-summary sheets are static, built from *runs* (each ``{run_label, model,
    results, evaluation}``) so they reproduce the console print_summary /
    cross-language / cross-model tables verbatim.

    *extra_figures* are figure filename stems (no extension) embedded in the
    Figures sheet after the per-spec ones -- used for figures produced outside the
    spec system (e.g. the source-length translation-item figures)."""
    wb = Workbook()
    wb.loaded_theme = _poster_theme()
    _write_data_sheet(wb.active, df)
    wb.active.title = "Data"

    # Text-summary sheets: a tidy (filterable) table at the top, then the verbatim
    # console output below it -- the per-run print_summary and the two INTERSECTION
    # cross-language comparisons, laid out exactly as main.py prints them.
    if runs:
        ws = wb.create_sheet("Run summaries")
        last = _write_tidy_sheet(
            ws,
            "Per-run summary (overall + by task / eval type / translation direction)",
            RUN_SUMMARY_COLUMNS, _run_summary_rows(runs),
            number_formats={"n_questions": "0", "n_tasks": "0", "question_acc": "0.0%",
                            "chrf": "0.000", "score": "0.000", "total_cost": "$0.00000",
                            "n_errored": "0", "n_incorrect": "0"},
            widths={"run": 24, "model": 16, "breakdown": 11, "category": 20,
                    "errored_ids": 24})
        _append_console_text(ws, last + 3, _run_summary_text(runs))

        lang_rows = _comparison_rows(runs, LANGUAGE_COMPARISON_GROUPS,
                                    "language", "model", "GPT-4o")
        if lang_rows:
            ws = wb.create_sheet("Language comparison")
            last = _write_tidy_sheet(
                ws,
                "Cross-language comparison (INTERSECTION only -- shared problems per group)",
                LANGUAGE_COMPARISON_COLUMNS, lang_rows,
                number_formats={"n_questions": "0", "question_acc": "0.0%",
                                "chrf": "0.000", "score": "0.000"},
                widths={"comparison": 22, "language": 18, "task_type": 16})
            _append_console_text(ws, last + 3, _comparison_text(
                runs, LANGUAGE_COMPARISON_GROUPS, "language", "model", "GPT-4o",
                axis_label="language"))

        # Cross-MODEL comparison: same shape as the above, but grouped by model
        # (English instructions only -- the one language every model shares).
        model_rows = _comparison_rows(runs, MODEL_COMPARISON_GROUPS,
                                      "model", "language", "English")
        if model_rows:
            ws = wb.create_sheet("Model comparison")
            last = _write_tidy_sheet(
                ws,
                "Cross-model comparison (INTERSECTION only -- shared problems per group)",
                MODEL_COMPARISON_COLUMNS, model_rows,
                number_formats={"n_questions": "0", "question_acc": "0.0%",
                                "chrf": "0.000", "score": "0.000"},
                widths={"comparison": 22, "model": 18, "task_type": 16})
            _append_console_text(ws, last + 3, _comparison_text(
                runs, MODEL_COMPARISON_GROUPS, "model", "language", "English",
                axis_label="model"))

        # One copy-ready per-task-breakdown table per cross-language / cross-model
        # comparison (task type x language/model, exact-match accuracy + chrF/score
        # rows) -- the structured, paste-friendly twin of the console tables above.
        _write_per_task_matrix_sheets(wb, runs, LANGUAGE_COMPARISON_GROUPS,
                                      key_field="language", axis_label="language",
                                      fixed_field="model", fixed_value="GPT-4o")
        _write_per_task_matrix_sheets(wb, runs, MODEL_COMPARISON_GROUPS,
                                      key_field="model", axis_label="model",
                                      fixed_field="language", fixed_value="English")

    for s in specs:
        m = s["matrix"]
        cats = [str(x) for x in m.index]
        series = (["Question accuracy"] if s["series_col"] is None
                  else [str(c) for c in m.columns])
        # Intersection charts can't be a plain SUMIFS over the full Data sheet, so
        # they carry their (already shared-problem-filtered) matrix in statically.
        values = (m.values.tolist() if s.get("static") else None)
        _write_chart_sheet(wb, s["sheet"], s["title"], s["xlabel"],
                           cats, s["cat_col"], series, s["series_col"],
                           style=s.get("style", "bar"), values=values,
                           y_max=s.get("ymax", 1.0))

    if source_length_table is not None and not source_length_table.empty:
        _write_source_length_by_model_sheet(wb, source_length_table)

    _write_figures_sheet(wb.create_sheet("Figures"), OUTPUT_DIR,
                         [s["name"] for s in specs] + list(extra_figures))

    # openpyxl writes formula strings without cached results; force a full
    # recalculation when the file is opened (Excel honours this; Google Sheets
    # recomputes on import anyway) so the summary cells and charts populate
    # without needing LibreOffice locally.
    wb.calculation.fullCalcOnLoad = True
    wb.save(path)
    _freeze_xlsx(path)


# ---------------------------------------------------------------------------
# Chart specs (shared by the figures and the Excel chart sheets)
# ---------------------------------------------------------------------------


def build_specs(df: pd.DataFrame) -> list[dict]:
    """Define every chart once -- as an (already tidied) accuracy matrix plus the
    Data-sheet columns its axes map to -- so the matplotlib figures and the Excel
    chart sheets render from identical numbers. Specs whose matrix comes out empty
    (e.g. a filter matched nothing, or a future language has no runs yet) are
    dropped.

    Each spec: name (fig filename), sheet (xlsx sheet), title, xlabel (category
    axis label), matrix, cat_col/series_col (Data column letters for the SUMIFS),
    legend_title (matplotlib). series_col=None marks a single-series chart whose
    categories are matched directly against cat_col."""
    run_order   = list(dict.fromkeys(df["run"]))
    model_order = list(dict.fromkeys(df["run_model"]))
    # Task-type charts exclude the Taiwanese script variants: they only cover 25
    # of the 2023-2024 problems, so their per-task-type bars sit on a tiny, non-
    # comparable sample next to the full runs.
    df_no_tw = df[~df["language"].str.startswith("Taiwanese-")]
    df_main = df_no_tw[df_no_tw["task_type"].isin(MAIN_TASK_TYPES)]
    df_gpt  = df[df["run_model"] == "GPT-4o"]
    # By-direction chart: every non-Taiwanese run that carries a direction label.
    # The GPT-4o German/Chinese result files were backfilled with directions (see
    # .claude_scripts/backfill_translation_direction.py), so this now shows GPT-4o
    # EN/DE/ZH + Gemini EN. Qwen/Llama were never given directions (still n/a ->
    # filtered out); the Taiwanese script variants are excluded by request.
    transl  = df[~df["language"].str.startswith("Taiwanese-")]
    transl  = transl[transl["translation_direction"].notna()
                     & (transl["translation_direction"] != "n/a")]
    # By-year trends compare models, so only the full-coverage English runs are
    # included (the DE/ZH runs cover just the translated subset and would produce
    # sparse, non-comparable per-year lines).
    df_eng  = df[df["language"] == "English"]
    year_order = sorted(df["year"].dropna().unique())

    # The two by-language comparison groups. GPT-4o is the only model run in any
    # non-English language, so both are GPT-4o-only and each is restricted to the
    # problems its languages share (intersect_on), keeping the comparison honest.
    # Orders follow LANGUAGE_ORDER; absent languages are dropped by acc_matrix.
    ENDEZH       = ["English", "German", "Chinese"]
    ZH_TAIWANESE = [l for l in LANGUAGE_ORDER if l == "Chinese" or l.startswith("Taiwanese-")]

    candidates = [
        # Overall model comparison: English instructions only (the one language
        # every model was run in), over the base ids all those models share, so
        # the bars compare models on an identical problem set rather than on
        # whatever each happened to cover.
        dict(name="fig_by_model", sheet="By model",
             title="Question accuracy by model (English instructions, shared problems)",
             xlabel="Model",
             matrix=acc_matrix(intersect_on(df_eng, "run_model"), "run_model",
                               index_order=model_order),
             cat_col=COL["run_model"], series_col=None, legend_title=None,
             static=True),

        dict(name="fig_by_task_type", sheet="By task type",
             title="Question accuracy by task type",
             xlabel="Task type",
             matrix=acc_matrix(df_no_tw, "task_type", "run", columns_order=run_order),
             cat_col=COL["task_type"], series_col=COL["run"], legend_title="Run"),

        # Focused variant: just the three best-populated task types.
        dict(name="fig_by_task_type_main3", sheet="By task type (main 3)",
             title="Question accuracy by task type (fill_blanks, match_letters, translation)",
             xlabel="Task type",
             matrix=acc_matrix(df_main, "task_type", "run",
                               index_order=MAIN_TASK_TYPES, columns_order=run_order),
             cat_col=COL["task_type"], series_col=COL["run"], legend_title="Run"),

        # By eval type (single / multi_any / multi_all) -- the one per-run summary
        # breakdown that wasn't charted before. Same Taiwanese-excluded scope as
        # the by-task-type charts, so the bars sit on comparable samples.
        dict(name="fig_by_eval_type", sheet="By eval type",
             title="Question accuracy by eval type",
             xlabel="Eval type",
             matrix=acc_matrix(df_no_tw, "eval_type", "run", columns_order=run_order),
             cat_col=COL["eval_type"], series_col=COL["run"], legend_title="Run"),

        # By instruction language, split into two apples-to-apples comparisons,
        # each over its languages' shared problems (GPT-4o, the only multilingual
        # model). (1) English / German / Chinese.
        dict(name="fig_by_language_endezh", sheet="By language (EN-DE-ZH)",
             title="Question accuracy by instruction language "
                   "(GPT-4o, EN/DE/ZH shared problems)",
             xlabel="Instruction language",
             matrix=acc_matrix(
                 intersect_on(df_gpt[df_gpt["language"].isin(ENDEZH)], "language"),
                 "language", index_order=ENDEZH),
             cat_col=COL["language"], series_col=None, legend_title=None,
             static=True, ymax="auto"),

        # (2) Chinese vs the Taiwanese script variants (their shared 2023-2024
        # subset -- the Taiwanese runs only cover those years).
        dict(name="fig_by_language_taiwanese", sheet="By language (ZH vs Taiwanese)",
             title="Question accuracy by instruction language "
                   "(GPT-4o, Chinese vs Taiwanese shared problems)",
             xlabel="Instruction language",
             matrix=acc_matrix(
                 intersect_on(df_gpt[df_gpt["language"].isin(ZH_TAIWANESE)], "language"),
                 "language", index_order=ZH_TAIWANESE),
             cat_col=COL["language"], series_col=None, legend_title=None,
             static=True, ymax="auto"),

        # Per-task-type versions of the two by-language comparisons: the same
        # shared-problem intersections, but broken down by task type (series =
        # language) -- i.e. the "Per-task breakdown" table under each cross-language
        # comparison, drawn as grouped bars. Static, since the intersection filter
        # can't be a plain SUMIFS over the full Data sheet.
        dict(name="fig_by_language_endezh_task", sheet="By language EN-DE-ZH (task)",
             title="Question accuracy by task type (GPT-4o, EN/DE/ZH shared problems)",
             xlabel="Task type",
             matrix=acc_matrix(
                 intersect_on(df_gpt[df_gpt["language"].isin(ENDEZH)], "language"),
                 "task_type", "language", columns_order=ENDEZH),
             cat_col=COL["task_type"], series_col=COL["language"],
             legend_title="Language", static=True, ymax="auto"),

        dict(name="fig_by_language_taiwanese_task", sheet="By language ZH-TW (task)",
             title="Question accuracy by task type (GPT-4o, Chinese vs Taiwanese shared problems)",
             xlabel="Task type",
             matrix=acc_matrix(
                 intersect_on(df_gpt[df_gpt["language"].isin(ZH_TAIWANESE)], "language"),
                 "task_type", "language", columns_order=ZH_TAIWANESE),
             cat_col=COL["task_type"], series_col=COL["language"],
             legend_title="Language", static=True, ymax="auto"),

        dict(name="fig_by_translation_direction", sheet="By translation direction",
             title="Question accuracy by translation direction",
             xlabel="Translation direction",
             matrix=acc_matrix(transl, "translation_direction", "run", columns_order=run_order),
             cat_col=COL["translation_direction"], series_col=COL["run"], legend_title="Run"),

        dict(name="fig_by_year", sheet="By IOL year",
             title="Question accuracy by IOL year (English instructions)",
             xlabel="IOL year",
             matrix=acc_matrix(df_eng, "year", "run",
                               index_order=year_order, columns_order=run_order),
             cat_col=COL["year"], series_col=COL["run"], legend_title="Run",
             style="line"),
    ]

    specs = []
    for s in candidates:
        if s["matrix"].empty or s["matrix"].shape[1] == 0:
            print(f"[skip] {s['name']}: no data after filtering -- omitted.", file=sys.stderr)
            continue
        specs.append(s)
    return specs


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main() -> None:
    OUTPUT_DIR.mkdir(exist_ok=True)
    runs = load_runs()
    df = build_table(runs)

    # --- CSV: one row per task, every run, for downstream pandas aggregation ---
    csv_path = OUTPUT_DIR / "per_task_per_run_results.csv"
    df.to_csv(csv_path, index=False, encoding="utf-8")
    print(f"\nWrote {len(df)} task rows to {csv_path}")

    # --- Figures (one per spec) ---
    specs = build_specs(df)
    for s in specs:
        plot_grouped_accuracy(s["matrix"], title=s["title"], xlabel=s["xlabel"],
                              filename=s["name"], legend_title=s["legend_title"],
                              style=s.get("style", "bar"), ymax=s.get("ymax", 1.0))

    # --- Translation items bucketed by source-text length (one-word vs longer) ---
    # A per-*item* table (not per-task), so it lives alongside but separate from
    # the per-task pipeline above. Produces its own CSV + figures, embedded in the
    # workbook's Figures sheet.
    extra_figures: list[str] = []
    source_length_table = None
    items = build_item_table()
    if not items.empty:
        item_csv = OUTPUT_DIR / "translation_source_length_items.csv"
        items.drop(columns=["n_questions", "n_correct", "is_error"]).to_csv(
            item_csv, index=False, encoding="utf-8")
        print(f"Wrote {len(items)} translation-item rows to {item_csv}")

        # The full 4-bucket view (metric-grouped bars, pooled across models), plus
        # a coarse 1-word vs 2+-words companion (model-grouped dot plot) that
        # isolates the single-word (vocabulary-lookup) case where exact match is
        # actually attainable.
        plot_source_length(items, "fig_by_translation_source_length", buckets=SOURCE_LENGTH_BUCKETS)
        source_length_table = plot_source_length_by_model(
            items, "fig_by_translation_source_length_1word")
        extra_figures += ["fig_by_translation_source_length",
                          "fig_by_translation_source_length_1word"]

    # --- Excel workbook: data + live-formula summary charts + embedded figures ---
    xlsx_path = OUTPUT_DIR / "results_analysis.xlsx"
    build_workbook(df, specs, xlsx_path, runs=runs, extra_figures=extra_figures,
                  source_length_table=source_length_table)
    print(f"[xlsx] {xlsx_path.name} (Data + Run summaries + Language comparison + "
          f"{len(specs)} chart sheets + figures)")

    print(f"\nDone. CSV + figures + workbook in {OUTPUT_DIR}")


if __name__ == "__main__":
    main()
