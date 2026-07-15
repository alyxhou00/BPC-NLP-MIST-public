"""
Evaluator for do_task_pipeline results.

Import and call evaluate(results) from main.py, or run standalone
by pointing RESULTS_PATH at a saved JSON results file.
"""

from __future__ import annotations

import json
import math
import pathlib
import re
import string
from collections import Counter, defaultdict


# ---------------------------------------------------------------------------
# Matching
# ---------------------------------------------------------------------------

_PUNCT_TABLE = str.maketrans("", "", string.punctuation)


def _normalize(s: str) -> str:
    return s.strip().lower().translate(_PUNCT_TABLE)


def _flatten_strings(obj) -> list[str]:
    """Recursively collect all strings from a possibly nested list."""
    if isinstance(obj, str):
        return [obj]
    if isinstance(obj, list):
        out = []
        for item in obj:
            out.extend(_flatten_strings(item))
        return out
    return []


def _char_ngrams(s: str, n: int) -> Counter:
    return Counter(s[i:i + n] for i in range(max(0, len(s) - n + 1)))


def _chrf_item(hyp: str, ref: str, max_n: int = 6, beta: float = 2.0) -> float:
    """Sentence-level chrF between two strings (character n-gram F-score)."""
    hyp = hyp.strip().lower()
    ref = ref.strip().lower()
    if not hyp or not ref:
        return 0.0
    total_prec = total_rec = 0.0
    valid = 0
    for n in range(1, max_n + 1):
        hyp_ng = _char_ngrams(hyp, n)
        ref_ng = _char_ngrams(ref, n)
        if not hyp_ng or not ref_ng:
            break
        matches       = sum((hyp_ng & ref_ng).values())
        total_prec   += matches / sum(hyp_ng.values())
        total_rec    += matches / sum(ref_ng.values())
        valid        += 1
    if valid == 0:
        return 0.0
    p = total_prec / valid
    r = total_rec  / valid
    if p + r == 0:
        return 0.0
    return (1 + beta ** 2) * p * r / (beta ** 2 * p + r)


def _chrf_problem(llm: list, true: list) -> float:
    """Average per-item chrF: for each position, best match across all string pairs."""
    n = min(len(llm), len(true))
    if n == 0:
        return 0.0
    scores = []
    for i in range(n):
        hyp_strings = _flatten_strings(llm[i])
        ref_strings = _flatten_strings(true[i])
        if not hyp_strings or not ref_strings:
            scores.append(0.0)
        else:
            best = max(_chrf_item(h, r) for h in hyp_strings for r in ref_strings)
            scores.append(best)
    # unanswered items score 0
    scores += [0.0] * (len(true) - n)
    return sum(scores) / len(true)


def _item_correct(llm_item, true_item, eval_type: str) -> bool:
    """
    Evaluate one item based on eval_type:
      single    — LLM's answer must match the single true string.
      multi_any — true_item is a list of alternatives; LLM must match any one.
      multi_all — true_item is a list of required entries; LLM must provide all.
    """
    if eval_type == "single":
        true_norm = _normalize(str(true_item))
        return any(_normalize(s) == true_norm for s in _flatten_strings(llm_item))
    elif eval_type == "multi_any":
        true_options = {_normalize(t) for t in _flatten_strings(true_item)}
        return any(_normalize(s) in true_options for s in _flatten_strings(llm_item))
    elif eval_type == "multi_all":
        required = {_normalize(t) for t in _flatten_strings(true_item)}
        provided = {_normalize(s) for s in _flatten_strings(llm_item)}
        return required.issubset(provided)
    return False


# ---------------------------------------------------------------------------
# Combined translation score
# ---------------------------------------------------------------------------

# Official IOL point value of a problem. Every IOL problem is worth a flat 20
# points (verified across the raw booklets in dataset/raw_pdf_extracted), so
# the points-weighting below is currently uniform. Result entries may carry a
# per-task "points" field to override this if finer-grained (e.g. marking
# scheme) values are ever added to the dataset.
DEFAULT_TASK_POINTS = 20.0


def final_score(em_weighted: float | None, chrf_weighted: float | None) -> float | None:
    """Combined translation score on a 0-1 scale: the geometric mean
    √(EMw · chrFw) of points-weighted exact match and points-weighted chrF.
    Being a geometric mean, fuzzy overlap alone or a few exact hits alone
    won't get far — a model needs both. None if either input is missing."""
    if em_weighted is None or chrf_weighted is None:
        return None
    return math.sqrt(em_weighted * chrf_weighted)


# ---------------------------------------------------------------------------
# Per-problem scoring
# ---------------------------------------------------------------------------

def evaluate_problem(result: dict, verbose: bool = False) -> dict:
    """
    Score a single result entry from do_task_pipeline.

    Returns a dict with:
        problem_correct   — bool, whether all questions are correct
        question_accuracy — float [0, 1], fraction of questions answered correctly
        n_questions       — int, number of expected questions
        n_correct         — int, number of questions answered correctly
        length_match      — bool, whether LLM produced the right number of questions
    """
    llm       = result["llm_answer"]
    true      = result["true_answer"]
    eval_type = result["eval_type"]

    n_true = len(true)
    n_llm  = len(llm)
    n      = min(n_true, n_llm)

    matches = [_item_correct(llm[i], true[i], eval_type) for i in range(n)]
    matches += [False] * (n_true - n)  # unanswered questions count as wrong

    n_correct         = sum(matches)
    question_accuracy = n_correct / n_true if n_true > 0 else 0.0
    length_match       = n_llm == n_true
    problem_correct     = bool(all(matches))

    if verbose:
        for i in range(n_true):
            status = "✓" if matches[i] else "✗"
            llm_val = llm[i] if i < n_llm else "<missing>"
            print(f"  [{status}] question {i}  llm={llm_val!r}  true={true[i]!r}")

    chrf = _chrf_problem(llm, true) if result["task_type"] == "translation" else None

    return {
        "id":                result["id"],
        # Older saved result files (pre model-tracking) omit "model" -- tolerate it.
        "model":             str(result.get("model", "unknown")),
        "task_type":         result["task_type"],
        "eval_type":         eval_type,
        "translation_direction": result.get("translation_direction", "n/a"),
        "problem_correct":   problem_correct,
        "question_accuracy": question_accuracy,
        "n_questions":       n_true,
        "n_correct":         n_correct,
        "length_match":      length_match,
        "chrf":              chrf,
        "points":            float(result.get("points", DEFAULT_TASK_POINTS)),
        # Per-task combined score √(EM · chrF); translation tasks only.
        "score":             final_score(question_accuracy, chrf),
        # Per-task original API cost (cache hits carry their first call's cost).
        # None on result files saved before cost tracking existed.
        "cost":              result.get("cost"),
    }


# ---------------------------------------------------------------------------
# Aggregate scoring
# ---------------------------------------------------------------------------

def _aggregate(scored: list[dict]) -> dict:
    """
    Compute accuracy stats over a list of evaluate_problem results.

    The unit of aggregation is the *question*: "n" is the total number of
    questions across all tasks (JSON files), and "question_accuracy" is the
    headline metric. There used to be an all-or-nothing "problem_accuracy"
    (fraction of tasks with every question correct), but that's ~0% for any
    non-trivial LLM and isn't a meaningful metric, so it's not computed here.

    Translation tasks additionally get one combined metric:

        em_weighted   — exact-match accuracy, each task weighted by its IOL
                        point value (see DEFAULT_TASK_POINTS)
        chrf_weighted — chrF, same points-weighting
        score         — √(em_weighted · chrf_weighted), the headline
                        translation metric on a 0-1 scale (see final_score)

    All three are None when the group contains no translation tasks.
    """
    if not scored:
        return {"n": 0, "n_problems": 0,
                "question_accuracy": None, "chrf": None,
                "em_weighted": None, "chrf_weighted": None, "score": None}
    n_problems        = len(scored)
    total_questions    = sum(s["n_questions"] for s in scored)
    correct_questions   = sum(s["n_correct"]   for s in scored)
    # Weight each task's chrF by its question count so the average is per-question.
    chrf_pairs     = [(s["chrf"], s["n_questions"]) for s in scored if s["chrf"] is not None]
    chrf_items     = sum(w for _, w in chrf_pairs)
    # Combined translation score: points-weighted EM and chrF over the
    # translation tasks (the ones with a chrF), combined by geometric mean.
    transl       = [s for s in scored if s["chrf"] is not None]
    total_points = sum(s["points"] for s in transl)
    em_w   = (sum(s["points"] * s["question_accuracy"] for s in transl) / total_points
              if total_points else None)
    chrf_w = (sum(s["points"] * s["chrf"] for s in transl) / total_points
              if total_points else None)
    return {
        "n":                  total_questions,
        "n_problems":         n_problems,
        "question_accuracy":  correct_questions / total_questions if total_questions else None,
        "chrf":               sum(c * w for c, w in chrf_pairs) / chrf_items if chrf_items else None,
        "em_weighted":        em_w,
        "chrf_weighted":      chrf_w,
        "score":              final_score(em_w, chrf_w),
    }


def evaluate(results: dict, by_source_length: bool = False,
             split_json_dir: str | pathlib.Path | None = None) -> dict:
    """
    Score all results from do_task_pipeline.

    Entries marked is_error=True (request failures -- API errors, missing
    finish_reason, timeouts, etc. -- see do_task_pipeline) reflect that the
    request itself failed, not that the model gave a wrong answer. They're
    excluded entirely from scoring (and thus from every accuracy/chrF
    denominator) and reported separately under "errored" instead.

    When *by_source_length* is True, three extra keys are added that bucket the
    individual *translation* items by the number of words in their source text
    (the text being translated *from*): "by_source_length" (accuracy per bucket),
    "source_length_items" (one record per scored item) and
    "source_length_unaligned" (base ids whose query couldn't be aligned). This
    needs the dataset's per-problem JSON -- *split_json_dir* (defaults to
    DEFAULT_SPLIT_JSON_DIR, the English source-of-truth split). It's opt-in and
    off by default, so the common case stays dataset-free and unchanged.

    Returns:
        {
          "per_problem":  [...],         # evaluate_problem output for each *scorable* entry
          "overall":      {...},         # aggregate over all scorable problems
          "by_task_type": {...},         # aggregate per task_type (scorable only)
          "by_eval_type": {...},         # aggregate per eval_type (scorable only)
          "by_direction": {...},         # aggregate per translation_direction, excl. n/a (scorable only)
          "by_year":      {...},         # aggregate per IOL year (scorable only)
          "errored":      [...],         # ids of entries excluded for being request failures
          "total_cost":   float|None,   # sum of original API cost; None if no cost data
          # --- only when by_source_length=True: ---
          "by_source_length":        {...},  # accuracy per source-length bucket (translation items)
          "source_length_items":     [...],  # per-item records (id, base_id, direction, word_count, correct)
          "source_length_unaligned": [...],  # base ids skipped (query not line-alignable to answers)
        }
    """
    scorable = [r for r in results.values() if not r.get("is_error")]
    errored  = [r for r in results.values() if r.get("is_error")]

    per_problem = [evaluate_problem(r) for r in scorable]

    by_task: dict[str, list] = defaultdict(list)
    by_eval: dict[str, list] = defaultdict(list)
    by_dir:  dict[str, list] = defaultdict(list)
    by_year: dict[str, list] = defaultdict(list)
    for s in per_problem:
        by_task[s["task_type"]].append(s)
        by_eval[s["eval_type"]].append(s)
        # Only the translation-family directions are interesting here; "n/a"
        # (non-translation rows) would just lump everything else together.
        if s["translation_direction"] != "n/a":
            by_dir[s["translation_direction"]].append(s)
        by_year[year_of(s["id"])].append(s)

    # Sum original_cost across entries that have the field. Cache hits carry the
    # cost of their first API call. Returns None when no entry has cost data
    # (e.g. result files saved before cost tracking was added).
    costs = [r["cost"] for r in results.values() if "cost" in r]
    total_cost = sum(costs) if costs else None

    out = {
        "per_problem":  per_problem,
        "overall":      _aggregate(per_problem),
        "by_task_type": {k: _aggregate(v) for k, v in sorted(by_task.items())},
        "by_eval_type": {k: _aggregate(v) for k, v in sorted(by_eval.items())},
        "by_direction": {k: _aggregate(v) for k, v in sorted(by_dir.items())},
        "by_year":      {k: _aggregate(v) for k, v in sorted(by_year.items())},
        "errored":      [r["id"] for r in errored],
        "total_cost":   total_cost,
    }

    if by_source_length:
        records, unaligned = source_length_items(results, split_json_dir)
        out["source_length_items"]     = records
        out["by_source_length"]        = _bucket_source_length(records)
        out["source_length_unaligned"] = sorted(unaligned)

    return out


# ---------------------------------------------------------------------------
# Cross-language comparison
# ---------------------------------------------------------------------------

def base_id(problem_id) -> str:
    """Strip the 2-digit instruction-language prefix from a problem id, yielding
    the language-independent *base id* that the same problem shares across
    languages.

    The 12-digit id encodes the instruction language in digits 1-2
    ('01'=English, '02'=German, '03'=Chinese, ... see instr_lang_metadata.json);
    the remaining 10 digits identify the problem itself. So English
    012003030200 and German 022003030200 both map to base id '2003030200'.

    Accepts the id as either a str or an int. Saved result files store it as an
    int, so the leading zero is gone (e.g. Chinese 032014010100 -> 32014010100);
    zfill(12) restores the fixed width before slicing off the prefix.
    """
    return str(problem_id).zfill(12)[2:]


def year_of(problem_id) -> str:
    """Extract the 4-digit IOL year from a problem id (digits 3-6 of the
    zero-padded 12-digit id, e.g. 012003030200 -> '2003'). Language-independent:
    the year sits in the same position regardless of the language prefix."""
    return str(problem_id).zfill(12)[2:6]


def intersection_base_ids(*results_by_lang: dict) -> set[str]:
    """Return the base ids present in *every* given results dict -- i.e. the set
    of problems that exist in all the languages, matched language-independently
    via base_id. Returns an empty set when called with no arguments.
    """
    id_sets = [{base_id(r["id"]) for r in results.values()} for results in results_by_lang]
    return set.intersection(*id_sets) if id_sets else set()


def filter_to_base_ids(results: dict, keep: set[str]) -> dict:
    """Return the subset of *results* whose base id is in *keep* (keys preserved)."""
    return {k: v for k, v in results.items() if base_id(v["id"]) in keep}


# Enum-name → display-name for the model line (results store the enum's str(),
# e.g. "Model.GPT_4O"). Unknown names fall back to their bare enum name.
_MODEL_DISPLAY = {
    "GPT_4O": "GPT-4o",
    "GPT_4O_MINI": "GPT-4o-mini",
    "GEMINI_25_PRO": "Gemini 2.5 Pro",
}


def _display_model(raw) -> str:
    """A friendly model name from a stored model value ("Model.GPT_4O" -> "GPT-4o")."""
    name = str(raw).split(".")[-1]
    return _MODEL_DISPLAY.get(name, name)


def _print_accuracy_table(col_labels: list[str], task_types: list[str],
                          n_by_task: dict, acc_by_col: dict, overall_by_col: dict,
                          chrf_by_col: dict, score_by_col: dict,
                          col_totals: dict | None = None) -> None:
    """Render the per-task breakdown grid: one row per task type -- labelled
    ``task_type (n=<#questions>)`` -- showing that column's question (exact-match)
    accuracy, then an OVERALL row and two translation-only rows on a 0-1 scale,
    ``chrF (transl.)`` (question-weighted chrF) and ``score (transl.)`` (the
    combined score √(EMw · chrFw)).

    All rows -- header, per-task, and the OVERALL/chrF/score summary rows --
    share one label-column width (the widest of any row label, including the
    ``(n=…)`` annotations) so the value columns line up throughout.

    The ``*_by_col`` maps carry the values: ``acc_by_col[col]`` is a
    ``{task_type: accuracy}`` dict, while overall/chrf/score map each column label
    to a single float; ``n_by_task`` maps task type -> its question count. A
    missing value (None) renders as '—'.

    *col_totals* (optional) maps each column label to its ``(n_questions, n_tasks)``
    pair; when given, a sub-header line prints those per-column totals under the
    labels -- used when the columns don't share a single total (FULL coverage)."""
    total_str = ({c: f"q={q} t={t}" for c, (q, t) in col_totals.items()}
                 if col_totals else {})
    col_w = {c: max(len(c), len(total_str.get(c, "")), 7) for c in col_labels}
    task_label = {t: f"{t} (n={n_by_task.get(t, '?')})" for t in task_types}
    task_w = max([len("task type")] + [len(task_label[t]) for t in task_types]
                + [len("OVERALL"), len("chrF (transl.)"), len("score (transl.)")])

    def _pct(v) -> str:
        return f"{v:.1%}" if v is not None else "—"

    def _num(v) -> str:
        return f"{v:.3f}" if v is not None else "—"

    def _row(label: str, width: int, cells: dict, fmt) -> str:
        return f"{label:<{width}}" + "".join(
            f"  {fmt(cells.get(c)):>{col_w[c]}}" for c in col_labels)

    header = f"{'task type':<{task_w}}" + "".join(f"  {c:>{col_w[c]}}" for c in col_labels)
    sep = "─" * len(header)
    print(header)
    if total_str:
        print(" " * task_w + "".join(f"  {total_str[c]:>{col_w[c]}}" for c in col_labels))
    print(sep)
    for t in task_types:
        print(_row(task_label[t], task_w, {c: acc_by_col[c].get(t) for c in col_labels}, _pct))
    print(sep)
    print(_row("OVERALL", task_w, overall_by_col, _pct))
    print(sep)
    print(_row("chrF (transl.)", task_w, chrf_by_col, _num))
    print(_row("score (transl.)", task_w, score_by_col, _num))


def print_language_comparison(results_by_lang: dict[str, dict],
                              intersection_only: bool = False,
                              per_language_detail: bool = False,
                              per_task_type_table: bool = True,
                              per_problem_table: bool = False,
                              axis_label: str = "language",
                              fixed_label: str | None = None,
                              fixed_value: str | None = None) -> None:
    """Print a cross-language (or, via *axis_label*, cross-model) per-task
    breakdown for several columns side by side.

    *results_by_lang* maps a column label (e.g. a language like "English", or --
    with axis_label="model" -- a model like "GPT-4o") to a results dict as
    produced by do_task_pipeline / load_results.

    A banner reports the comparison scope plus a fixed-dimension / shared-total
    line: normally every column shares the same model and only the language
    varies, so that line reads "Model: <name>"; pass axis_label="model" (columns
    vary by model instead) together with fixed_label="Language" and
    fixed_value="English" (or whatever the fixed dimension actually is) to get
    "Language: English" there instead. When *fixed_label*/*fixed_value* are left
    as None, the model is auto-detected from an arbitrary entry (the original
    behaviour, correct whenever the columns all share one model).

    When *intersection_only* is True, every column is first restricted to the
    problems present in ALL of them (matched by language-independent base id, so
    a column having a different id prefix or a different number of instances
    doesn't matter). The reported numbers are then an apples-to-apples
    comparison over an identical problem set (the banner then carries one shared
    #_questions / #_tasks total). When False, each column is scored over
    whatever it happens to contain, so coverage differs and cross-column
    differences are confounded by which problems each column includes -- useful
    for reporting real coverage, not for head-to-head claims; the banner drops the
    shared total and each column's own (n_questions, n_tasks) is shown in its
    header instead.

    *per_task_type_table* prints an exact-match accuracy table: one row per task
    type -- labelled ``task_type (n=<#questions>)`` -- and one column per label
    (question accuracy), followed by an OVERALL row and two translation-only rows
    (chrF and the combined score √(EMw · chrFw)). Default True.

    *per_problem_table* prints a row per individual IOL problem with question%
    and (for translation) chrF per column. Default False.

    *per_language_detail* additionally prints the full print_summary breakdown
    (by task/eval type + incorrect list) for each column.
    """
    labels = list(results_by_lang)
    if intersection_only:
        keep = intersection_base_ids(*results_by_lang.values())
        scored = {lbl: filter_to_base_ids(res, keep) for lbl, res in results_by_lang.items()}
        header = (f"Cross-{axis_label} comparison — INTERSECTION ONLY "
                  f"({len(keep)} problems shared across {len(labels)} {axis_label}s)")
    else:
        scored = dict(results_by_lang)
        header = (f"Cross-{axis_label} comparison — FULL coverage "
                  "(problem sets differ; not directly comparable)")

    # Precompute all evaluations (reused for both tables below).
    evals = {lbl: evaluate(scored[lbl]) for lbl in labels}

    # Banner: the comparison line, the metric note, and a fixed-dimension line.
    # Under intersection_only every column shares the same problem set, so
    # #_questions and #_tasks are identical -> one totals line on the banner.
    # Under FULL coverage they differ, so the banner drops the totals and each
    # column's own (n_questions, n_tasks) is shown in its header instead
    # (col_totals).
    if fixed_label is None:
        any_entry = next((e for lbl in labels for e in scored[lbl].values()), None)
        fixed_label = "Model"
        fixed_value = _display_model(any_entry.get("model", "—")) if any_entry is not None else "—"
    print("=" * 78)
    print(header)
    print("Per-task breakdown (EM question accuracy; chrF & combined score are translation-only)")
    if intersection_only:
        shared = evals[labels[0]]["overall"]
        print(f"{fixed_label}: {fixed_value}．#_questions={shared['n']}．#_tasks={shared['n_problems']}")
        col_totals = None
    else:
        print(f"{fixed_label}: {fixed_value}")
        col_totals = {lbl: (evals[lbl]["overall"]["n"], evals[lbl]["overall"]["n_problems"])
                      for lbl in labels}
    print("=" * 78)

    # Per-task breakdown: exact-match question accuracy, one row per task type
    # (annotated with its question count), one column per language, then OVERALL +
    # translation-only chrF / score rows.
    if per_task_type_table:
        all_tasks = sorted({task for lbl in labels for task in evals[lbl]["by_task_type"]})
        if all_tasks:
            n_by_task = {}
            for t in all_tasks:
                for lbl in labels:
                    agg = evals[lbl]["by_task_type"].get(t)
                    if agg is not None:
                        n_by_task[t] = agg["n"]
                        break
            print()
            _print_accuracy_table(
                labels, all_tasks, n_by_task,
                acc_by_col={lbl: {t: agg["question_accuracy"]
                                  for t, agg in evals[lbl]["by_task_type"].items()}
                            for lbl in labels},
                overall_by_col={lbl: evals[lbl]["overall"]["question_accuracy"]
                                for lbl in labels},
                chrf_by_col={lbl: evals[lbl]["overall"]["chrf"] for lbl in labels},
                score_by_col={lbl: evals[lbl]["overall"]["score"] for lbl in labels},
                col_totals=col_totals,
            )

    # Per-problem table (one row per individual IOL problem).
    # Columns per language: question% and chrF (translation only).
    if per_problem_table:
        # Build base_id -> scored problem lookup for each language.
        lookup = {
            lbl: {base_id(s["id"]): s for s in evals[lbl]["per_problem"]}
            for lbl in labels
        }
        all_bids = sorted(set().union(*[set(d) for d in lookup.values()]))

        if all_bids:
            def _task_type_for(bid: str) -> str:
                for lbl in labels:
                    s = lookup[lbl].get(bid)
                    if s:
                        return s["task_type"]
                return "—"

            bid_w  = 10
            type_w = max(len(_task_type_for(bid)) for bid in all_bids)
            # Per language: 2-char gap + 9 (question%) + 1 + 7 (chrF) = 19
            col_w  = 19
            sub_hdr = f"{'question%':>9} {'chrF':>7}"
            sep = "─" * (bid_w + 1 + type_w + len(labels) * col_w)

            print()
            print("Per-problem breakdown:")
            print(f"{'base_id':<{bid_w}} {'task_type':<{type_w}}"
                  + "".join(f"  {lbl:^17}" for lbl in labels))
            print(f"{'':<{bid_w}} {'':<{type_w}}"
                  + "".join(f"  {sub_hdr}" for _ in labels))
            print(sep)
            for bid in all_bids:
                tt = _task_type_for(bid)
                is_translation = (tt == "translation")
                row = f"{bid:<{bid_w}} {tt:<{type_w}}"
                for lbl in labels:
                    s = lookup[lbl].get(bid)
                    if s is None:
                        row += f"  {'—':>9} {'—':>7}"
                    else:
                        qa   = f"{s['question_accuracy']:.1%}"
                        chrf = (f"{s['chrf']:>7.3f}"
                                if is_translation and s.get("chrf") is not None
                                else f"{'—':>7}")
                        row += f"  {qa:>9} {chrf}"
                print(row)

    if per_language_detail:
        for lbl in labels:
            print()
            print_summary(evals[lbl], title=lbl)


# ---------------------------------------------------------------------------
# Display
# ---------------------------------------------------------------------------

def print_summary(evaluation: dict, title: str | None = None,
                  by_task_type: bool = True, by_eval_type: bool = True,
                  by_direction: bool = True, by_year: bool = False,
                  by_source_length: bool = False,
                  show_incorrect: bool = False) -> None:
    """Print an evaluation summary. The overall line is always shown; the
    per-breakdown sections are independently toggleable:

        by_task_type     — accuracy per task_type             (default True)
        by_eval_type     — accuracy per eval_type             (default True)
        by_direction     — accuracy per translation_direction (default True)
        by_year          — accuracy per IOL year              (default False)
        by_source_length — accuracy per source-length bucket  (default False;
                           needs evaluate(..., by_source_length=True))
        show_incorrect   — list every incorrect task          (default False)

    When show_incorrect is False the incorrect tasks are collapsed to a single
    count line instead of the full per-task listing.
    """
    def _fmt(agg: dict) -> str:
        if agg["n"] == 0:
            return "  no data"
        qa      = agg["question_accuracy"]
        chrf    = agg.get("chrf")
        score   = agg.get("score")
        qa_str  = f"{qa:.1%}" if qa is not None else "n/a"
        chrf_str  = f"  chrF(for transl.)={chrf:.3f}" if chrf is not None else ""
        score_str = f"  score(for transl.)={score:.3f}" if score is not None else ""
        return (f"  n={agg['n']}  question={qa_str}"
                f"  ({agg['n_problems']} tasks){chrf_str}{score_str}")

    overall    = evaluation["overall"]
    model      = evaluation["per_problem"][0]["model"] if evaluation["per_problem"] else "unknown"
    errored    = evaluation.get("errored", [])
    total_cost = evaluation.get("total_cost")
    if title:
        print(f"=== {title} ===")
    print(f"Model: {model}")
    if total_cost is not None:
        print(f"Total cost: ${total_cost:.5f} USD (original API cost)")
    if errored:
        print(f"Excluded {len(errored)} errored task(s) (request failures, e.g. timeouts -- "
              f"not counted toward accuracy/chrF): {[str(i) for i in errored]}")
    print(f"Overall ({overall['n']} questions across {overall['n_problems']} tasks):")
    print(_fmt(overall))

    if by_task_type:
        print("\nBy task type:")
        for task, agg in evaluation["by_task_type"].items():
            print(f"  {task:<15}", end="")
            print(_fmt(agg).strip())

    if by_eval_type:
        print("\nBy eval type:")
        for et, agg in evaluation["by_eval_type"].items():
            print(f"  {et:<15}", end="")
            print(_fmt(agg).strip())

    if by_direction and evaluation.get("by_direction"):
        print("\nBy translation direction:")
        for d, agg in evaluation["by_direction"].items():
            print(f"  {d:<20}", end="")
            print(_fmt(agg).strip())

    if by_year:
        print("\nBy year:")
        for yr, agg in evaluation["by_year"].items():
            print(f"  {yr:<15}", end="")
            print(_fmt(agg).strip())

    if by_source_length and evaluation.get("by_source_length"):
        print("\nBy source length (translation items, # words in source text):")
        for label, agg in evaluation["by_source_length"].items():
            acc  = f"{agg['accuracy']:.1%}" if agg["accuracy"] is not None else "n/a"
            chrf = f"  chrF={agg['chrf']:.3f}" if agg.get("chrf") is not None else ""
            print(f"  {label:<12}  question={acc}{chrf}  ({agg['n_correct']}/{agg['n']} items)")
        unaligned = evaluation.get("source_length_unaligned") or []
        if unaligned:
            print(f"  (skipped {len(unaligned)} base id(s) whose query couldn't be "
                  f"aligned to its answers: {unaligned})")

    wrong = [s for s in evaluation["per_problem"] if not s["problem_correct"]]
    if wrong:
        if show_incorrect:
            print(f"\nIncorrect tasks ({len(wrong)}):")
            for s in wrong:
                print(f"  {str(s['id']):<14}  "
                      f"task={s['task_type']:<15}  "
                      f"eval={s['eval_type']:<10}  "
                      f"questions={s['n_correct']}/{s['n_questions']:<5}  "
                      f"len_match={s['length_match']}")
        else:
            print(f"\nIncorrect tasks: {len(wrong)} "
                  f"\n(pass show_incorrect=True to list them)")


# ---------------------------------------------------------------------------
# Persistence helpers
# ---------------------------------------------------------------------------

def _to_serializable(obj):
    """Recursively convert non-JSON-native types (int64, Model enum, etc.)."""
    import numpy as np
    if isinstance(obj, dict):
        return {k: _to_serializable(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_to_serializable(v) for v in obj]
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, np.floating):
        return float(obj)
    return str(obj) if not isinstance(obj, (str, int, float, bool, type(None))) else obj


def save_results(results: dict, path: str | pathlib.Path) -> None:
    """Serialize pipeline results to JSON (converts Model enum, int64, etc.)."""
    serializable = {
        str(k): _to_serializable({**v, "model": str(v["model"])})
        for k, v in results.items()
    }
    pathlib.Path(path).write_text(
        json.dumps(serializable, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"Results saved to {path}")


def load_results(path: str | pathlib.Path) -> dict:
    """Load results previously saved with save_results."""
    raw = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    return {int(k): v for k, v in raw.items()}


# ---------------------------------------------------------------------------
# Tabular export (one row per task -- for CSV / pandas aggregation)
# ---------------------------------------------------------------------------

# Column order used by evaluation_to_rows / the CSV export. Any **extra_cols
# passed in (e.g. run, language) are prepended ahead of these, in the order given.
PER_TASK_FIELDS = [
    "id", "base_id", "year", "model", "task_type", "eval_type",
    "translation_direction", "n_questions", "n_correct", "question_accuracy",
    "problem_correct", "length_match", "chrf", "points", "score",
    "is_error", "cost",
]


def evaluation_to_rows(evaluation: dict, **extra_cols) -> list[dict]:
    """Flatten an ``evaluate()`` result into one row per task (problem), ready for
    CSV export / loading into pandas for re-aggregation.

    Each scorable task contributes its full per-problem scoring (question_accuracy,
    n_questions/n_correct so item-level accuracy can be re-weighted downstream,
    chrF, etc.) plus a derived ``year`` and language-independent ``base_id``.
    Errored tasks (request failures excluded from scoring -- see ``evaluate``) are
    appended with ``is_error=True`` and blank score fields, so the table is a
    complete record of the run rather than silently dropping them.

    Any ``extra_cols`` (e.g. ``run="GPT-4o (English)"``, ``language="English"``)
    are merged into every row, ahead of the standard fields -- use them to tag
    rows when concatenating several runs into one table.
    """
    rows = []
    for s in evaluation["per_problem"]:
        rows.append({
            **extra_cols,
            "id":                    s["id"],
            "base_id":               base_id(s["id"]),
            "year":                  year_of(s["id"]),
            "model":                 s["model"],
            "task_type":             s["task_type"],
            "eval_type":             s["eval_type"],
            "translation_direction": s["translation_direction"],
            "n_questions":           s["n_questions"],
            "n_correct":             s["n_correct"],
            "question_accuracy":     s["question_accuracy"],
            "problem_correct":       s["problem_correct"],
            "length_match":          s["length_match"],
            "chrf":                  s["chrf"],
            "points":                s["points"],
            "score":                 s["score"],
            "is_error":              False,
            "cost":                  s["cost"],
        })
    # Errored entries: evaluate() keeps only their id, so the rest stays blank
    # (including cost -- the authoritative per-run total lives in evaluate()'s
    # "total_cost", which does count errored entries).
    for eid in evaluation.get("errored", []):
        rows.append({
            **extra_cols,
            "id":                    eid,
            "base_id":               base_id(eid),
            "year":                  year_of(eid),
            "model":                 None,
            "task_type":             None,
            "eval_type":             None,
            "translation_direction": None,
            "n_questions":           None,
            "n_correct":             None,
            "question_accuracy":     None,
            "problem_correct":       None,
            "length_match":          None,
            "chrf":                  None,
            "points":                None,
            "score":                 None,
            "is_error":              True,
            "cost":                  None,
        })
    return rows


# ---------------------------------------------------------------------------
# Source-length bucketing (translation items by # words in the source text)
# ---------------------------------------------------------------------------

# Where to read the per-problem dataset JSON when source-length bucketing is
# requested. Only the *instructions* are localized across the EN/DE/ZH runs --
# the puzzle source data stays in its original language -- so word counts are
# taken from this one English source-of-truth split for every run.
DEFAULT_SPLIT_JSON_DIR = pathlib.Path(__file__).parent.parent / "dataset" / "split_json"

# Word-count buckets for the source text: (label, predicate on word count).
SOURCE_LENGTH_BUCKETS = [
    ("1 word",    lambda w: w == 1),
    ("2-3 words", lambda w: 2 <= w <= 3),
    ("4-6 words", lambda w: 4 <= w <= 6),
    ("7+ words",  lambda w: w >= 7),
]

_NUM_PREFIX_RE = re.compile(r"^\s*[\(\[]?\d+[\.\)\]]\s")


def _clean_source(line: str) -> str:
    """Reduce a raw query line to its bare source text: drop item numbering
    ("12. "), a trailing "| gloss" (transcription items) and wrapping brackets."""
    s = _NUM_PREFIX_RE.sub("", line)
    if "|" in s:
        s = s.split("|")[0]
    return s.strip().strip("[](){}").strip().strip(";,.").strip()


def source_word_count(line: str) -> int:
    """Whitespace word count of a query line's bare source text."""
    return len(_clean_source(line).split())


def source_length_bucket(word_count: int) -> str | None:
    """The SOURCE_LENGTH_BUCKETS label a word count falls into (None if none)."""
    for label, pred in SOURCE_LENGTH_BUCKETS:
        if pred(word_count):
            return label
    return None


def _source_items(query: str, n_answer: int) -> list[str] | None:
    """Per-item source lines from a translation *query*, aligned to its
    *n_answer* answers, or None when they can't be confidently aligned.

    Two passes: (1) drop header/instruction lines ending in ':' ("Translate into
    X:"); if the remaining lines number exactly n_answer, use them. (2) Else fall
    back to the lines carrying an item number ("1.", "12)"), dropping prose
    preamble and trailing instructions. If neither yields n_answer lines, give up
    (caller records the problem as unaligned)."""
    lines = [l for l in query.split("\n") if l.strip()]
    base = [l for l in lines if not l.rstrip().endswith(":")]
    if len(base) == n_answer:
        return base
    numbered = [l for l in lines if _NUM_PREFIX_RE.match(l)]
    if len(numbered) == n_answer:
        return numbered
    return None


def _load_split_by_base_id(split_json_dir) -> dict:
    out = {}
    for f in pathlib.Path(split_json_dir).glob("*.json"):
        d = json.loads(f.read_text(encoding="utf-8"))
        out[base_id(d["id"])] = d
    return out


def source_length_items(results: dict,
                        split_json_dir: str | pathlib.Path | None = None
                        ) -> tuple[list[dict], set]:
    """Score every *translation* item and tag it with its source word count.

    The result entries don't store the source text, so each translation problem
    is matched (by language-independent base id) to its dataset JSON and the
    per-item source lines are parsed out of that problem's ``query`` and aligned
    to the answer items. Each item is scored with the same ``_item_correct`` used
    everywhere else, so these per-item correct flags reproduce the per-problem
    n_correct exactly.

    Returns (records, unaligned) where each record is
    ``{id, base_id, translation_direction, word_count, correct}`` and *unaligned*
    is the set of base ids whose query couldn't be line-aligned to its answers
    (e.g. table/grid layouts) and were therefore skipped."""
    split = _load_split_by_base_id(split_json_dir or DEFAULT_SPLIT_JSON_DIR)
    records: list[dict] = []
    unaligned: set = set()
    for v in results.values():
        if v.get("task_type") != "translation" or v.get("is_error"):
            continue
        d = split.get(base_id(v["id"]))
        if d is None:
            continue
        true, llm, et = v["true_answer"], v["llm_answer"], v["eval_type"]
        items = _source_items(d["query"], len(true))
        if items is None:
            unaligned.add(base_id(v["id"]))
            continue
        direction = d.get("translation_direction",
                          v.get("translation_direction", "n/a"))
        for i in range(len(true)):
            wc = source_word_count(items[i])
            if wc == 0:                          # empty / placeholder line
                continue
            correct = (i < len(llm)) and _item_correct(llm[i], true[i], et)
            # Graded sentence-level chrF for this item: best match across the
            # flattened hyp/ref strings (mirrors _chrf_problem's per-position
            # scoring). Unanswered items score 0, same as in chrF aggregation.
            hyp_strings = _flatten_strings(llm[i]) if i < len(llm) else []
            ref_strings = _flatten_strings(true[i])
            if hyp_strings and ref_strings:
                chrf = max(_chrf_item(h, r) for h in hyp_strings for r in ref_strings)
            else:
                chrf = 0.0
            records.append({
                "id":                    v["id"],
                "base_id":               base_id(v["id"]),
                "translation_direction": direction,
                "word_count":            wc,
                "correct":               bool(correct),
                "chrf":                  chrf,
            })
    return records, unaligned


def _bucket_source_length(records: list[dict]) -> dict:
    """Aggregate per-item records into exact-match accuracy and mean chrF per
    SOURCE_LENGTH_BUCKETS label. chrF is a plain per-item mean (each record is one
    item, so items are equally weighted -- the same unit accuracy uses here)."""
    out = {}
    for label, pred in SOURCE_LENGTH_BUCKETS:
        sub = [r for r in records if pred(r["word_count"])]
        n   = len(sub)
        c   = sum(r["correct"] for r in sub)
        chrf_vals = [r["chrf"] for r in sub if r.get("chrf") is not None]
        out[label] = {"n": n, "n_correct": c,
                      "accuracy": (c / n if n else None),
                      "chrf": (sum(chrf_vals) / len(chrf_vals) if chrf_vals else None)}
    return out


# Column order for the per-item CSV / pandas export (analogous to PER_TASK_FIELDS).
PER_ITEM_FIELDS = [
    "id", "base_id", "translation_direction", "word_count",
    "source_length_bucket", "correct", "chrf",
]


def evaluation_to_item_rows(evaluation: dict, **extra_cols) -> list[dict]:
    """Flatten an ``evaluate(..., by_source_length=True)`` result into one row per
    translation *item* (with its source-length bucket), ready for CSV / pandas.
    Returns [] if the evaluation wasn't run with by_source_length=True. Any
    ``extra_cols`` (e.g. run/model/language tags) are merged ahead of each row."""
    rows = []
    for r in evaluation.get("source_length_items", []):
        rows.append({
            **extra_cols,
            "id":                    r["id"],
            "base_id":               r["base_id"],
            "translation_direction": r["translation_direction"],
            "word_count":            r["word_count"],
            "source_length_bucket":  source_length_bucket(r["word_count"]),
            "correct":               r["correct"],
            "chrf":                  r.get("chrf"),
        })
    return rows


# ---------------------------------------------------------------------------
# Standalone entrypoint
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    # ---------------------------------------------------------------------------
    # Config
    # ---------------------------------------------------------------------------
    RESULTS_PATH = pathlib.Path(__file__).parent / "results" / "results_gpt4o.json"
    BY_SOURCE_LENGTH = True   # bucket translation items by # words in the source text
    # ---------------------------------------------------------------------------

    results = load_results(RESULTS_PATH)
    evaluation = evaluate(results, by_source_length=BY_SOURCE_LENGTH)
    print_summary(evaluation, by_source_length=BY_SOURCE_LENGTH)

    # print(evaluate_problem(results[164], verbose=True))
