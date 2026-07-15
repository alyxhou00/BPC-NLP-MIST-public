# LLM Experiments

Runs LLM linguistic-puzzle evaluations over the MIST dataset and scores them
(accuracy + chrF + a combined translation score), including cross-language
comparisons. Everything is driven
from [`main.py`](main.py); the pipeline underneath is split into a few clean
layers so each concern (selection / execution / caching / scoring) can change
independently.

For the short version and how this fits the wider repo, see the
[main README](../README.md#llm-experiments).

---

## Architecture: layers of abstraction

Data flows top-to-bottom. Each layer only knows about the one directly below
it, so e.g. adding a new way to *pick* problems never touches the API code, and
swapping the scoring never touches the runner.

```
┌────────────────────────────────────────────────────────────────────────┐
│  Shell runners        run_once.sh · run_all_presets.sh                 │  ← convenience
│    drive main.py via env vars, default to the project venv             │
├────────────────────────────────────────────────────────────────────────┤
│  Orchestration        main.py                                          │  ← config + wiring
│    PRESETS (instr_lang + model + effort → output file), env flags,     │
│    load dataset → select → run → save → summarize → compare            │
├───────────────────────────────┬────────────────────────────────────────┤
│  Selection                    │  Evaluation                            │
│    task_selector.py           │    evaluator.py                        │  ← "what to run" / "how good"
│    TaskSelector: which rows   │    evaluate(), print_summary(),        │
│    → positional indices;      │    print_language_comparison(),        │
│    composable with & / |      │    save_results() / load_results()     │
├───────────────────────────────┴────────────────────────────────────────┤
│  Execution            pipeline.py                                      │  ← "run one / run many"
│    do_task_pipeline()  loop over selected rows, aggregate results      │
│    do_task()           build prompt → call API → wrap → print          │
│    LLMResponse         normalize raw JSON (content/reasoning/cost),    │
│                        parse the final Python-list answer              │
│    chat_completion()   payload + cache check + OpenRouter POST         │
│                        (+ HTTP-402 retry with a max_tokens cap)        │
│    Model / Effort enums, SYSTEM_PROMPT, TASK_TYPE_SPECIFIC_PROMPTS     │
├────────────────────────────────────────────────────────────────────────┤
│  Caching              ../llm_cache.py  (LLMCache)                      │  ← makes re-runs free
│    content-addressed: key = sha256(JSON payload); one file per call    │
│    under .llm_cache/. Same payload => same key => cached hit           │
├────────────────────────────────────────────────────────────────────────┤
│  Data                 ../dataset/dataset_extended.jsonl                │  ← source of truth
│    one JSON row per task → pandas DataFrame                            │
└────────────────────────────────────────────────────────────────────────┘
```

### Layer by layer

1. **Data** — `../dataset/dataset_extended.jsonl`, one task per line, loaded into
   a pandas DataFrame in `main.py`. Each row carries `id`, `task_type`,
   `eval_type`, `instr_lang`, `task_lang`, `context`, `query`, `answer`, and
   `translation_direction`.

2. **Caching** ([`llm_cache.py`](../llm_cache.py)) — a content-addressed file
   cache. The key is `sha256` of the exact JSON request payload (model +
   messages + temperature + optional `reasoning`), so an identical request
   always resolves to the same `.llm_cache/<hash>.json`. This is what makes
   re-running a preset cheap: already-computed tasks are served from disk and
   cost `$0.00`.

3. **Execution** ([`pipeline.py`](pipeline.py)) — the API/runtime core:
   - `chat_completion()` — assembles the payload, checks the cache, POSTs to
     OpenRouter, and on an HTTP 402 (key can't afford the model's worst-case
     output) retries once with an explicit `max_tokens` cap, caching that result
     under its own key. Returns raw JSON.
   - `LLMResponse` — normalizes that raw JSON into `content`, `reasoning`,
     `cost`, and parses the model's final line into a Python list
     (`llm_parsed_answer`).
   - `do_task()` — runs **one** row: builds the messages (`SYSTEM_PROMPT` +
     per-`task_type` prompt + `context`/`query`), calls `chat_completion`, wraps
     the response, purges unparseable answers from the cache (so a garbage
     answer isn't frozen in), and prints the per-task result.
   - `do_task_pipeline()` — runs **many** rows chosen by a selector, aggregating
     a `results` dict keyed by index; records per-task hard failures as
     `is_error` stubs instead of dropping them, and tallies cost / cache hits.
   - `Model`, `Effort` enums + the prompt templates live here too.

4. **Selection** ([`task_selector.py`](task_selector.py)) — `TaskSelector`
   decouples *which* problems to run from *how* they run. Factory methods
   (`by_index`, `by_id`, `by_id_range`, `by_year`, `by_instr_lang`, `by_field`,
   `by_field_contains`, `all`, …) each resolve to positional indices, and
   selectors compose with `&` / `|` (`intersect` / `union`).

5. **Evaluation** ([`evaluator.py`](evaluator.py)) — scores a `results` dict:
   `evaluate()` (accuracy + chrF, optionally bucketed), the combined
   translation score `√(EMw · chrFw)` — the geometric mean of points-weighted
   exact match and points-weighted chrF (IOL points; a flat 20 per problem),
   so neither fuzzy overlap alone nor a few exact hits alone score well —
   `print_summary()`,
   `print_language_comparison()` (aligns languages by language-independent
   **base id** and can restrict to their intersection; its per-task breakdown is
   an exact-match accuracy table — task type × language — with translation chrF
   and combined-score rows underneath), and
   `save_results()` / `load_results()` for the JSON files under `results/`.

6. **Orchestration** ([`main.py`](main.py)) — the only file you normally edit:
   holds `PRESETS`, the config constants (`DATASET_PATH`, `IS_USING_CACHE`,
   `RETRY_MAX_TOKENS`), and the env-flag reads, then wires
   selection → pipeline → save → summary → cross-language comparison.

7. **Shell runners** (`run_once.sh`, `run_all_presets.sh`) — thin convenience
   wrappers over `main.py` (see below).

---

## Presets

A **preset** = an instruction language + a model (+ optional reasoning effort) →
an output file. They're defined in `PRESETS` in [`main.py`](main.py):

| Preset                 | instr_lang     | Model                           | Output file                          |
|------------------------|----------------|---------------------------------|--------------------------------------|
| `gpt4o_english`        | `eng_Latn`     | GPT-4o                          | `results/results_gpt4o.json`         |
| `gpt4o_german`         | `deu_Latn`     | GPT-4o                          | `results/results_gpt4o_de.json`      |
| `gpt4o_chinese`        | `cmn_Hans`     | GPT-4o                          | `results/results_gpt4o_zh.json`      |
| `gpt4o_taiwanese_han`  | `nan_Hant`     | GPT-4o                          | `results/results_gpt4o_nanhan.json`  |
| `gpt4o_taiwanese_hntl` | `nan_Hntl`     | GPT-4o                          | `results/results_gpt4o_nanhntl.json` |
| `gpt4o_taiwanese_poj`  | `nan_Latn_POJ` | GPT-4o                          | `results/results_gpt4o_nanpoj.json`  |
| `gpt4o_taiwanese_tl`   | `nan_Latn_TL`  | GPT-4o                          | `results/results_gpt4o_nantl.json`   |
| `gemini_english`       | `eng_Latn`     | Gemini 2.5 Pro (effort=MINIMAL) | `results/results_gemini25pro.json`   |

---

## Running

You can run `main.py` directly from your IDE (open + Run) — it uses its own
default preset (`ACTIVE_PRESET`) with no arguments. For batch/one-off runs from
a shell, use the two scripts below. Both live **next to `main.py`**, default the
interpreter to the project venv (`../.venv/Scripts/python.exe`, override with
`PYTHON=...`), and `cd` to their own directory so they work from anywhere.

> **Windows:** call these through **Git Bash**, not the WSL `bash` (e.g.
> `& "C:\Program Files\Git\bin\bash.exe" ./run_once.sh`, or add a `bash`
> function to your PowerShell `$PROFILE` that points at Git Bash).

### `run_once.sh` — run `main.py` once

```bash
bash run_once.sh                                # main.py's default preset
bash run_once.sh gpt4o_english                  # pick a preset (positional arg)
bash run_once.sh gpt4o_english SHOW_CONTENT=0   # preset + collapse per-task output
bash run_once.sh gpt4o_english RUN_COMPARISON=0 # preset + any other env flag
bash run_once.sh ACTIVE_PRESET=gemini_english   # flag form of the preset
```

A bare word is taken as the preset (→ `ACTIVE_PRESET`); any `KEY=VALUE` argument
is forwarded as an env flag for that run.

### `run_all_presets.sh` — run every active preset, then compare

```bash
bash run_all_presets.sh                 # every preset, then cross-language comparison
bash run_all_presets.sh SHOW_CONTENT=0  # same, collapsing each task's full output
PYTHON=python bash run_all_presets.sh   # use a different interpreter
```

It enumerates presets straight from `main.py` (so it never drifts), runs each
one with the comparison suppressed, then prints the cross-language comparison
once at the end (after every result file exists). Each comparison's per-task
breakdown is an exact-match accuracy table (task type × language) with
translation chrF and combined-score rows underneath. Any `KEY=VALUE` args are
forwarded to every run; the loop-control flags (`ACTIVE_PRESET`, `RUN_PRESET`,
`RUN_COMPARISON`) are set by the script and take precedence.

---

## Environment flags

`main.py` reads five environment variables; the scripts forward any `KEY=VALUE`
you pass. All have IDE-safe defaults (unset ⇒ behaves as before).

| Var | Default | Effect |
|---|---|---|
| `ACTIVE_PRESET` | `gpt4o_taiwanese_tl` | Which preset to run. |
| `SHOW_CONTENT` | `1` (shown) | `0` collapses each task's full model **CONTENT** to a one-line `[Content: N lines …]` summary — use for big runs. Parsed answer / actual answer / cost still print. |
| `RUN_PRESET` | `1` | `0` skips the pipeline (comparison-only pass; used internally by `run_all_presets.sh`). |
| `RUN_COMPARISON` | `1` | `0` suppresses the cross-language comparison. |
| `LIST_PRESETS` | unset | If set, print preset names and exit (used to enumerate presets). |

`OPENROUTER_API_KEY` (read by `pipeline.py`, normally via `.env`) can also be
forwarded the same way.

---

## Files

| Path | Role |
|---|---|
| `main.py` | Orchestration: config, presets, env flags, wiring. |
| `pipeline.py` | Execution: API calls, `LLMResponse`, `do_task` / `do_task_pipeline`. |
| `task_selector.py` | Selection: `TaskSelector`. |
| `evaluator.py` | Scoring, summaries, cross-language comparison, result I/O. |
| `../llm_cache.py` | Content-addressed response cache (`LLMCache`). |
| `run_once.sh` / `run_all_presets.sh` | Shell runners. |
| `results/` | Saved result JSON, one file per preset. |
| `.llm_cache/` | Cached API responses (one file per unique request). |
| `analysis.py`, `*.ipynb` | Post-hoc analysis / plotting and notebook experiments (separate from the run pipeline). |
