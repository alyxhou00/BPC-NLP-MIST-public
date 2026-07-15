import sys
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

import os
import pandas as pd
from pathlib import Path

from evaluator import (evaluate, print_summary, save_results, load_results,
                       print_language_comparison)
from pipeline import do_task, do_task_pipeline, Model, Effort
from task_selector import TaskSelector

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

DATASET_PATH = Path(__file__).parent.parent / "dataset" / "dataset_extended.jsonl"
IS_USING_CACHE = True

# Fallback output cap (in tokens) used ONLY to recover from an HTTP 402.
# Normal requests send no max_tokens, so this leaves every already-cached task
# untouched; it only kicks in when OpenRouter rejects a long-prompt task because
# it can't afford the model's default 65536-token worst case. On a 402, the task
# is retried once with this explicit cap (and the capped result is cached).
#   - None  -> disabled (old behaviour: long-prompt tasks just error out).
#   - 8192  -> recommended: well above the actual output these tasks produce,
#              well under what the key can afford (~50k), so it fixes the 402
#              without truncating answers.
# NOTE: the supervisor suggested 512, but the cap counts reasoning + content
# together and Gemini 2.5 Pro always reasons; 512 can truncate before the answer
# line is written, and a truncated response is scored as WRONG (not excluded).
# Prefer a larger value unless you specifically need to bound cost.
RETRY_MAX_TOKENS = 8192

# ---------------------------------------------------------------------------
# Run
# ---------------------------------------------------------------------------


# Experiment presets: instr_lang + model (+ optional reasoning effort) -> output file.
PRESETS = {
    "gpt4o_english": dict(instr_lang="eng_Latn", model=Model.GPT_4O, effort=None,
                           output_filename="results/results_gpt4o.json"),
    "gpt4o_german": dict(instr_lang="deu_Latn", model=Model.GPT_4O, effort=None,
                          output_filename="results/results_gpt4o_de.json"),
    "gpt4o_chinese": dict(instr_lang="cmn_Hans", model=Model.GPT_4O, effort=None,
                           output_filename="results/results_gpt4o_zh.json"),
    # Taiwanese (Southern Min) script variants. NOTE: Taiwanese only covers IOL
    # 2023-2024 problems (25 tasks each), so these presets run over fewer rows
    # than the English/German/Chinese ones -- TaskSelector.all(instr_lang=...)
    # already returns just those rows since no other years exist for "nan_*".
    "gpt4o_taiwanese_han": dict(instr_lang="nan_Hant", model=Model.GPT_4O, effort=None,
                                 output_filename="results/results_gpt4o_nanhan.json"),
    "gpt4o_taiwanese_hntl": dict(instr_lang="nan_Hntl", model=Model.GPT_4O, effort=None,
                                  output_filename="results/results_gpt4o_nanhntl.json"),
    "gpt4o_taiwanese_poj": dict(instr_lang="nan_Latn_POJ", model=Model.GPT_4O, effort=None,
                                 output_filename="results/results_gpt4o_nanpoj.json"),
    "gpt4o_taiwanese_tl": dict(instr_lang="nan_Latn_TL", model=Model.GPT_4O, effort=None,
                                output_filename="results/results_gpt4o_nantl.json"),
    "gemini_english": dict(instr_lang="eng_Latn", model=Model.GEMINI_25_PRO, effort=Effort.MINIMAL,
                            output_filename="results/results_gemini25pro.json"),
}

# If LIST_PRESETS is set, just print the preset names (one per line) and exit.
# Used by the batch runner (.claude_scripts/run_all_presets.sh) to enumerate
# every active preset without running any of them.
if os.environ.get("LIST_PRESETS"):
    print("\n".join(PRESETS))
    sys.exit(0)

# ---------------------------------------------------------------------------
# Load data
# ---------------------------------------------------------------------------

df = pd.read_json(DATASET_PATH, lines=True)
print(f"Loaded {len(df)} rows.\n")

# Pick which preset to run (see PRESETS above). Defaults to the literal below so
# the file still runs as-is from the IDE; the batch runner overrides it via the
# ACTIVE_PRESET env var. `effort=None` omits the reasoning field entirely
# (historical default, same cache key as before); Gemini without an explicit
# effort falls back to its own dynamic thinking, which can get large/costly --
# use Effort.MINIMAL to use less tokens.
ACTIVE_PRESET = os.environ.get("ACTIVE_PRESET", "gpt4o_taiwanese_tl")

# SHOW_CONTENT=0 collapses each task's full model CONTENT to a one-line
# "[Content: N lines ...]" summary -- useful when re-running hundreds/thousands
# of tasks where the per-task output would otherwise flood the terminal. Default
# shows the content in full (unchanged behaviour).
SHOW_CONTENT = os.environ.get("SHOW_CONTENT", "1") != "0"

# All problems. RUN_PRESET=0 skips the pipeline (used by the batch runner for a
# final comparison-only pass once every preset's result file exists).
if os.environ.get("RUN_PRESET", "1") != "0":
    preset = PRESETS[ACTIVE_PRESET]
    model = preset["model"]; assert model is not None
    selector = TaskSelector.all(instr_lang=preset["instr_lang"])
    results = do_task_pipeline(df, selector,
                               model=model,
                               use_cache=IS_USING_CACHE,
                               show_content=SHOW_CONTENT,
                               effort=preset["effort"],
                               max_tokens=RETRY_MAX_TOKENS)

    save_results(results, Path(__file__).parent / preset["output_filename"])
    print_summary(evaluate(results),
                  title=f"Selection: {selector.describe()}",
                  by_year=False)





# ---------------------------------------------------------------------------
# Cross-language comparison (optional — reads saved result files, no API calls)
# ---------------------------------------------------------------------------
# Compare several languages' saved result files side by side. Set
# INTERSECTION_ONLY=True to restrict every language to the problems present in
# ALL of them (matched by language-independent base id, i.e. the problem id with
# its 2-digit language prefix removed) — an apples-to-apples comparison over an
# identical problem set even though German/Chinese/Taiwanese don't cover all
# instances. False scores each language over its own (differing) coverage.
#
# Three separate comparisons are printed:
#   1. English vs. German vs. Chinese — the original tri-language comparison.
#   2. Chinese vs. the four Taiwanese script variants — Taiwanese is localized
#      FROM the Chinese source (see translation_llm/TAIWANESE_WORKFLOW.md) and
#      only covers IOL 2023-2024, so under INTERSECTION_ONLY this comparison is
#      restricted to that shared 2023-2024 subset with Chinese as the baseline.
#   3. Cross-model comparison — every model that was run in English (the one
#      language every model shares), so accuracy differences are between models
#      rather than confounded by translation quality/coverage.

# RUN_COMPARISON=0 (set by the batch runner during the per-preset loop)
# suppresses this, since the comparison reads every language's result file and
# they don't all exist until the whole loop has finished.
PRINT_LANGUAGE_COMPARISON = os.environ.get("RUN_COMPARISON", "1") != "0"
INTERSECTION_ONLY = True

# Part 1: English / German / Chinese.
LANGUAGE_RESULT_FILES = {
    "English": "results/results_gpt4o.json",
    "German":  "results/results_gpt4o_de.json",
    "Chinese": "results/results_gpt4o_zh.json",
}

# Part 2: Chinese baseline vs. the four Taiwanese script variants.
TAIWANESE_RESULT_FILES = {
    "Chinese":       "results/results_gpt4o_zh.json",
    "Taiwanese-allHan": "results/results_gpt4o_nanhan.json",
    "Taiwanese-HanLo": "results/results_gpt4o_nanhntl.json",
    "Taiwanese-POJ": "results/results_gpt4o_nanpoj.json",
    "Taiwanese-TL":  "results/results_gpt4o_nantl.json",
}

# Part 3: cross-model comparison -- every model run in English (the Colab-only
# Qwen/Llama result files are copied into results/ alongside the local ones, see
# analysis.py's RUNS comment).
MODEL_RESULT_FILES = {
    "GPT-4o":         "results/results_gpt4o.json",
    "Gemini 2.5 Pro": "results/results_gemini25pro.json",
    "Qwen3 32B":      "results/results_qwen32b.json",
    "Llama 3 70B":    "results/results_llama70b.json",
}


if PRINT_LANGUAGE_COMPARISON:
    for group in (LANGUAGE_RESULT_FILES, TAIWANESE_RESULT_FILES):
        results_by_lang = {
            lbl: load_results(Path(__file__).parent / fname)
            for lbl, fname in group.items()
        }
        print()
        print_language_comparison(
            results_by_lang,
            intersection_only=INTERSECTION_ONLY
        )

    results_by_model = {
        lbl: load_results(Path(__file__).parent / fname)
        for lbl, fname in MODEL_RESULT_FILES.items()
    }
    print()
    print_language_comparison(
        results_by_model,
        intersection_only=INTERSECTION_ONLY,
        axis_label="model",
        fixed_label="Language",
        fixed_value="English",
    )
