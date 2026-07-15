# BPC-NLP-MIST

A dataset of IOL (International Linguistics Olympiad) problems extended with additional attributes and problems, built on top of the [Linguini](https://github.com/facebookresearch/linguini) dataset.

## Initial Setup

First, extract the data files from the provided `datasets.zip` using the setup script:

```bash
python setup_datasets.py
```

Clone all three repos under the same parent directory:

```bash
git clone https://github.com/alyxhou00/BPC-NLP-MIST-public.git
git clone https://github.com/alyxhou00/linguini.git
git clone https://github.com/alyxhou00/wmt-mist.git
```

Then extract `dataset.zip` from the linguini repo so it sits at:
```
linguini/dataset/dataset.jsonl
```

Create and activate a virtual environment, then install dependencies:

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

## Repository structure

```
dataset/
  split_json/                 individual per-task JSON files (IOL-YYYYPP-NN-SS.json)
  split_txt/                  per-task TXT files (legacy; see file_conv_scripts below)
  raw_pdf_extracted/          raw text extracted from IOL PDF booklets
  dataset_extended.jsonl      full dataset (all instruction languages)
  dataset_extended_en.jsonl   English-only subset (instr_lang = eng_Latn)

LO-dataset-JSON-editor/       PyQt6 GUI for editing the split_json/ files  ← primary editing tool
  editor.py                   entry point — open and run directly in IDE
  lo_editor/                  application package
  README.md                   setup and feature docs

file_conv_scripts/            [DEPRECATED] scripts to convert between file formats
  jsonl_to_indiv_json.py      split linguini dataset.jsonl → split_json/
  json_to_txt.py              compile split_json/ → split_txt/ for human editing
  txt_to_subtask_json.py      write edited split_txt/ back into split_json/
  indiv_json_to_jsonl.py      aggregate split_json/ + localized_json/ → dataset_extended.jsonl (NOT deprecated — current SoT aggregation step)
  mist25_to_linguini-json.py  one-time rough conversion of IOL'24 MIST25 data to JSON
  extract_iol_pdf.py          extract raw text to TXT files from IOL PDF booklets (still in use)

translation_llm/                scripts for generating localized/translated dataset variants
  localize_json_instruction.py  localize instructions to German / Chinese (localization means to translate instructions only)
  localize_json_taiwanese.py    localize to four Taiwanese script variants (see TAIWANESE_WORKFLOW.md)
  translate_json_from_pdf.py    translate problem context (incl. corpus) from raw PDF-extracted text [NOT IN USE]
  localized_json/               output: per-problem JSON files in each target language
  translated_json/              output: translated context JSON files [NOT IN USE]
  TAIWANESE_WORKFLOW.md         detailed doc on the two-stage Taiwanese localization pipeline

llm_experiments/              LLM experiment/evaluation pipeline
  main.py                     entry point — configure and run directly in IDE
  run_once.sh                 shell runner: run main.py once (optionally pick a preset)
  run_all_presets.sh          shell runner: run every active preset, then compare
  pipeline.py                 task execution and model calling
  evaluator.py                scoring and result aggregation
  task_selector.py            filtering/selection of dataset entries
  results/                    saved evaluation results per model/language (results_*.json)
  .llm_cache/                 cached API responses (one file per unique request)

raw_pdf/
  iol_booklets_en/            English IOL problem booklets (PDF)

llm_cache.py                  shared LLM response caching utility
requirements.txt
```

## Dataset fields

Fields marked `*` originate from the Linguini dataset. (while the content may have changed)

| Field / Attribute       | Description                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
|-------------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| `id`*                   | Example ID: `012022050200`. First two digits = instruction language (`01`=English · `02`=German · `03`=Chinese · `04`~`07`=Taiwanese) · `2022`=year · `05`=problem # · `02`=task # · `00`=subdivisions of a task. Currently all datasets are from IOL but this is subject to change and the first digit is reserved for this.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| `context`*              | Problem context/corpus. This includes "introduction" and "dataset" using Vlad's terminologies.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| `query`*                | Called "tasks" in Vlad's Yellow Book                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          |
| `footnote`              | Additional "notes" appended to the problem                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| `answer`*               | Ground-truth answer. To accomodate with tasks with multiple questions/items (which is mostly the case), the value is a JSON array (one entry per sub-subtask); entries may themselves be arrays or even an inner array in an array when multiple valid answers (either `all` or `any`; explained below) exist for that item.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| `explanation`*          | (Currently empty for all instances)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           |
| `work_lang`*            | "working language" of the underlying linguistic corpus, defined by the IOL, usually a common language. Constant `eng_Latn` for every record in this dataset (since we're not using the translation) — the corpus itself is always in English, regardless of which language the instructions/UI are presented in (see `instr_lang`)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| `instr_lang`            | language (and script) the problem's instructions (`context`/`query`/`footnote`) are written in. English originals use `eng_Latn`; localized/translated versions use the corresponding language+script tag, e.g. `deu_Latn` (German), `cmn_Hans` (Chinese, Simplified), `nan_Hant`/`nan_Hntl`/`nan_Latn_POJ`/`nan_Latn_TL` (Taiwanese Hokkien in different writing systems).                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| `task_lang`*            | an unknown language the task is trying to solve, usually a very, very low resource langauge                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| `task_type`*            | • `translation` (Linguini + WMT25)<br>• `match_letter` (Linguini `match_letter` / WMT25 `mapping`)<br>• `fill_blanks` (merged with WMT25 `fill-in-blanks`)<br>• `text_to_num`<br>• `num_to_text`<br>• `other` (e.g. classification: IOL'24 P5 Yanyuwa task b `[♀/♂/?]`; editing: IOL'24 P3 Komnzo kinship task c)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| `translation_ordering`  | `rosetta-stone` (usually the classic translation) vs `chaos-and-order` (in arbitrary order and determine the correspondences). `n/a` if neither applies.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| `translation_direction` | Direction of a `translation` task.:<br>• `to_eng` — translate **into English** (the working language)<br>• `to_unknown` — translate **into the unknown / task language** (`task_lang`)<br>• `unknown_to_unknown` — both source and target are unknown languages (e.g. Ogbakiri→Agbirigba, Proto-Chamic→Tsat reconstruction)<br>• `transcription` — script/orthography conversion with no language pair (e.g. English→Braille, IPA→orthography)<br>• `n/a` — non-`translation` tasks (They are "instr-language-independent", that is, all localized versions with the same base id shares one direction across all instruction-language variants, so it's decided once per base id)                                                                                                                                                                                                                                                                                                                                                                                            |
| `problem_category`      | Array of linguistic category labels (category based on the LO community / Vlad). A problem may carry multiple labels. **Order is significant: the first element is the primary category.** Possible values:<br>• `writing_systems` — scripts, orthography, decipherment<br>• `phonetics` — sounds, pronunciation, phonetic transcription<br>• `phonology` — phonological rules, sound changes, syllable structure, tones<br>• `morphology` — word forms, inflection, derivation, paradigms (may co-occur with `phonology` or `syntax`)<br>• `syntax` — sentence structure, word order, grammatical constructions<br>• `semantics` — word/phrase meanings and semantic relationships<br>• `number_systems` — numeral systems and counting<br>• `metrics_and_prosody` — poetic meter, rhythm, verse (no occurences in the selected subset) <br>• `time_problems` — calendars, dates, time expressions<br>• `orientation` — spatial reference frames, directional systems  (no occurences in the selected subset) <br>• `kinship` — kinship terminology and family relationships |
| `eval_type`*            | How the answer is evaluated. Linguini's `multi` is split into two values. All possible values now:<br>• `single` — one correct answer<br>• `multi_any` — answer array; correct if any element matches (used for tolerance)<br>• `multi_all` — answer array; all elements must be correct; a nested array within an entry means that item is itself `multi_all`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |

## Task Languages

All task languages in the dataset — both those originally in Linguini and those added in this extension — are listed in [TASK_LANGUAGES.md](TASK_LANGUAGES.md).

## Editing the dataset

### LO Dataset JSON Editor (current workflow)

The primary tool for editing dataset entries is the **LO Dataset JSON Editor** — a PyQt6 GUI that works directly with the `split_json/` files. See [LO-dataset-JSON-editor/README.md](LO-dataset-JSON-editor/README.md) for setup and feature details.

Open `LO-dataset-JSON-editor/editor.py` in your IDE and run it directly (no CLI arguments).

After editing, merge the individual JSON files back into the full dataset:

```bash
python file_conv_scripts/indiv_json_to_jsonl.py
```

### File conversion scripts (mostly deprecated)

The original text-based workflow (steps 1–4 below) is **deprecated** — the LO JSON editor has replaced it as the editing interface. However, step 5 is **not deprecated** and remains the current canonical aggregation step (see above).

The old workflow was:

1. `jsonl_to_indiv_json.py` — split `linguini/dataset/dataset.jsonl` → `split_json/` **(deprecated)**
2. `json_to_txt.py` — compile `split_json/` → human-readable `split_txt/` TXT files **(deprecated)**
3. Curators edit the TXT files directly **(deprecated)**
4. `txt_to_subtask_json.py` — write edits back into `split_json/` **(deprecated)**
5. `indiv_json_to_jsonl.py` — merge `split_json/` + `localized_json/` → `dataset_extended.jsonl` **(current)**

(the "subtask" in the file name here corresponds to a JSON file, which is called a "task" elsewhere in this doc)
## Dataset variants

`dataset_extended.jsonl` contains all entries across all instruction languages. `dataset_extended_en.jsonl` is a subset containing only the English-instruction entries (`instr_lang = eng_Latn`), mirroring the original Linguini dataset.

Localized variants (German, Chinese, and four Taiwanese script variants) live as individual per-problem JSON files in `translation_llm/localized_json/` and are generated by the scripts in `translation_llm/`. JSONL files also exist for each language, and they can be produced with the export functionality of the JSON editor. The Taiwanese localization follows a two-stage human-in-the-loop pipeline; see [translation_llm/TAIWANESE_WORKFLOW.md](translation_llm/TAIWANESE_WORKFLOW.md) for details.

"Localization" vs "Translation": "localization" only translates the instructions, while the corpus/translations remains in English, so we can test out LLMs' instruction following. While "translation" is not being used now, it basically means to translate the entire problem to our language, with the reference of the IOL problem of that working language.

## LLM experiments

`llm_experiments/` contains the evaluation pipeline for running LLM models
against the dataset and scoring them (accuracy + chrF), including cross-language
comparisons. Configure and run [`main.py`](llm_experiments/main.py) directly
from your IDE, or use the shell runners.

Layers of abstraction (full details in **[llm_experiments/README.md](llm_experiments/README.md)**):

```
Shell runners (run_once.sh / run_all_presets.sh)
  └─ main.py            orchestration: presets, config, env flags
       └─ pipeline.py   do_task_pipeline() → do_task() → LLM API + cache
```

### Workflow

The experiments run in two phases. **First**, generate the raw results: use the shell runners — [`run_once.sh`](llm_experiments/run_once.sh) to execute a single preset (one model × instruction language) or [`run_all_presets.sh`](llm_experiments/run_all_presets.sh) to sweep every active preset and then print the cross-language comparison — each driving `main.py`, which calls the pipeline and writes a scored `results/results_*.json` per run (API calls are cached, so re-runs are cheap and idempotent) alongside a printed per-run summary. **Then**, once all the result files exist, run [`analysis.py`](llm_experiments/analysis.py) (open and Run from the IDE — no API calls, it reads only the saved `results/*.json`) to aggregate everything into `analysis_output/`: a per-task CSV, the poster figures (PNG/PDF), and a `results_analysis.xlsx` workbook that bundles the raw data, the per-run and cross-language summary tables, and the charts. The runners handle acquiring the data; `analysis.py` turns it into the reportable numbers and visuals.

### Inputs and Outputs

| Type | Location | Contents |
|------|----------|----------|
| **Inputs** (English) | `dataset/split_json/` or `dataset/dataset_extended_en.jsonl` | Individual IOL problems with English instructions |
| **Inputs** (Other languages) | `translation_llm/localized_json/` | Localized problem variants (German, Chinese, Taiwanese) |
| **Results** | `llm_experiments/results/results_*.json` | Evaluation scores and summary metrics per model/language |
| **LLM Cache** | `llm_experiments/.llm_cache/` | Cached API responses (auto-managed by `llm_cache.py`) |

LLM API calls are cached via `llm_cache.py` (shared with `translation_llm/`) so
re-runs are cheap.

**Open-weight models** are run on Google Colab (GPU is required, so run with a Colab Pro subscription and connect to a good GPU): [BPC-NLP-MIST Colab notebook](https://colab.research.google.com/drive/1VPzNHVHgZfPIB7tWYERUSkm5mJvSJK7H?authuser=4#scrollTo=SVSgubHBDv4d)

**Before running the Colab notebook:**

1. Set runtime to **GPU** (Runtime → Change runtime type → A100 or better).
2. Upload the following files to `/content/` via the Files panel on the left:

   | Local path | Upload as |
   |---|---|
   | `dataset/dataset_extended_en.jsonl` | `dataset_extended_en.jsonl` |
   | `llm_cache.py` | `llm_cache.py` |
   | `llm_experiments/results_llama70b.json` *(if resuming)* | `results_llama70b.json` |
   | `llm_cache.zip` *(if resuming — see below)* | `llm_cache.zip` |

3. Fill in your Hugging Face token in cell 2.

**After the run — saving results back locally:**

- Download `results_llama70b.json` from `/content/` and overwrite `llm_experiments/results_llama70b.json`.
- Run the "Zip all cache files" cell at the bottom of the notebook, then download `llm_cache.zip` from `/content/`.  
  To restore the cache locally, extract the zip into `llm_experiments/.llm_cache/`:
  ```bash
  unzip -o llm_cache.zip -d llm_experiments/.llm_cache/
  ```
  (On Windows: right-click → Extract All → choose `llm_experiments/.llm_cache/` as the destination.)

## References

- [Linguini dataset](https://github.com/facebookresearch/linguini/tree/main)
- [WMT25](https://github.com/wmt-conference/wmt-mist/tree/main)
- [Vlad's Yellow Book](https://books.google.de/books?hl=en&lr=&id=QxgMEQAAQBAJ&oi=fnd&pg=PR9&ots=qncpu_IwxH&sig=-a1pf-JHlSddzeNxE5WOk3-YW4E&redir_esc=y#v=onepage&q&f=false)
- All IOL past problems
- [ISO 639-3](https://iso639-3.sil.org/) — language codes (e.g. `nan`, `deu`, `cmn`)
- [ISO 15924](https://www.unicode.org/iso15924/) — script codes (e.g. `Hant`, `Hntl`, `Latn`)
- [ISO 15924/RA Notice of Changes](https://www.unicode.org/iso15924/codechanges.html).