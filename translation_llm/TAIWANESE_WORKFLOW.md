# Taiwanese Localization Workflow

This document describes how `localize_json_taiwanese.py` turns an
already-localized Chinese problem JSON (`localized_json/IOL-*_zh.json`) into
four Taiwanese script-variant JSONs:

- **Taiwanese-全漢** (Hanji — written entirely in Chinese characters)
- **Taiwanese-漢羅** (Hntl — mixed Chinese characters + Latin script; ISO 15924 `Hntl`).
  In this variant there is always a single space at every boundary between a
  Latin-script run and a Chinese-character run, in both directions (e.g.
  "kap 描述", "下底 ē-té").
- **Taiwanese-POJ** (白話字, Peh-ōe-jī romanisation)
- **Taiwanese-TL** (臺羅, Tâi-lô romanisation)

There is no Taiwanese IOL booklet, so the Chinese localized JSON is used as
the source. All four variants are produced **together in a single LLM pass**
so that lexical/terminology choices stay consistent across variants (e.g. so
漢羅 doesn't render a word as "kah" while POJ renders the very same word as
"kap"). There is **no external translation API** — every translation is one LLM
call.

## Per-field dedup (shared context across a problem's tasks)

Several task JSONs belong to one *Problem* (filename `IOL-YYYYPP-NN-XX`; tasks
share `NN`) and frequently share an identical `context` and/or `footnote` while
differing only in `query` (e.g. `IOL-202405-03-01` and `-03-02` share a 1086-char
context + footnote but have different queries). Re-sending the same field to the
LLM for the same result is wasteful, so **each field's four-variant translation
is cached keyed only on that field's Chinese text**. A shared field is therefore
translated once per problem and reused across its tasks; a differing field
(extension / mini-edit / brand-new context) simply gets its own translation. A
given task triggers **at most one LLM call per stage**, covering only the
field(s) not already cached. Both stages (editing and compose) work this way.

## Why two stages?

Cross-variant lexical consistency is hard — 文音 vs. 白音 choices like
"kap"/"kah", or pronunciation slips like "話" being romanised as "hōa"/"huā"
instead of "-ōe"/"-uē". Editing those mistakes after assembly would mean
hunting for a few sentences of instruction text buried inside large
`context`/`query`/`footnote` fields full of corpus data.

The pipeline is therefore split into **two stages with a human-review
checkpoint in between**:

1. **`editing`** — produces a small, easy-to-scan draft containing *only* the
   translated Taiwanese instruction text (no corpus, no English content), so
   a human can directly compare all four variants side-by-side and fix any
   inconsistencies.
2. **`compose`** — takes the (possibly hand-edited) draft and slots its text
   verbatim back into the full JSONs alongside the untouched corpus/English
   content.

You select the stage via the `STAGE` variable in the config block at the
bottom of `localize_json_taiwanese.py`.

---

## Stage 1 — `STAGE = "editing"` (run this first)

Goal: produce `<stem>_nan-editing.json`, a compact, human-editable draft.

| Step | Type | What happens | Prompt / function |
|------|------|--------------|-------------------|
| Edit | LLM | **One pass.** For each field not already in the per-field cache, extracts the instruction text — setup/query-header text plus Chinese **bridging/transitional sentences** between corpus blocks (these must be pulled out, not left merged into corpus), and footnote Part 1 — separating it from the corpus, and translates it into all four variants (`context_instruction` / `query_instruction` / `footnote_part1`, NOT corpus or English content) at once, keeping lexical choices consistent across variants (文音 "kap" not 白音 "kah"; "-ōe"/"-uē" not "hōa"/"huā"). Each field is cached keyed only on its Chinese text, so a field shared across the problem's tasks is reused, not re-translated. | `localize_taiwanese_edit.txt` → `translate_fragments_per_field` / `_edit_llm_translate` |
| Draft | Python | Writes `<stem>_nan-editing.json`: a small JSON containing *only* those translated fragments, grouped **by field, then by variant** — i.e. all four variants' renderings of the same sentence sit side by side, making it easy to spot and fix cross-variant slips. | `build_editing_draft` / `generate_editing_draft` |

**Draft JSON shape** (`<stem>_nan-editing.json`):

```json
{
  "source_id": "...",
  "context":  {"全漢": "...", "漢羅": "...", "POJ": "...", "TL": "..."},
  "query":    {"全漢": "...", "漢羅": "...", "POJ": "...", "TL": "..."},
  "footnote": {"全漢": "...", "漢羅": "...", "POJ": "...", "TL": "..."}
}
```

The draft deliberately reuses the plain `context`/`query`/`footnote` field
names from the regular dataset JSON schema (rather than internal names like
`context_instruction`/`footnote_part1`) so it opens and edits naturally in
the LO-dataset-JSON-editor GUI tool, just like any other dataset JSON. Each
value here holds only the translated *instruction* fragment for that field
(not the full assembled text) — see `_EDITING_FIELD_MAP` in the script for
the internal⇄draft name mapping.

> **>>> Open the saved `<stem>_nan-editing.json` file and review/edit it by
> hand (e.g. in the LO-dataset-JSON-editor GUI tool) before continuing. <<<**

This is the human checkpoint the whole redesign exists for: fix any
remaining lexical inconsistencies (e.g. "kah" that should be "kap", "hōa"
that should be "ōe"/"uē") directly in this small file, where all four
variants are visible side by side — instead of hunting for them inside the
full assembled JSONs later.

---

## Stage 2 — `STAGE = "compose"` (run this after reviewing the draft)

Goal: assemble and save the four final per-variant JSONs.

| Step | Type | What happens | Prompt / function |
|------|------|--------------|-------------------|
| Compose | LLM | Reads the (possibly human-edited) `<stem>_nan-editing.json` draft back and slots its fragments **verbatim** into the full `context` / `query` / `footnote` fields alongside the untouched corpus / English content, for all four variants. The LLM is explicitly told *not* to retranslate, "improve", or otherwise alter the human-approved text — only to place it correctly. Composed per field with the same per-field caching as the editing stage (a shared field is composed once and reused), so a problem triggers **one call** covering only its not-yet-cached fields. | `localize_taiwanese_compose.txt` → `compose_from_fragments` / `_compose_llm` |
| Step 4 | Python | Deterministically assembles all four full per-variant JSONs (sets `id`, `instr_lang`, etc. from `instr_lang_metadata.json`) and saves them to `localized_json/`. | `compose_final` |

If `<stem>_nan-editing.json` doesn't exist yet, `compose_final` raises a
`FileNotFoundError` telling you to run Stage 1 first; `run_compose_pipeline`
skips and reports any files in the batch that are missing a draft.

---

## Files involved

```
translation_llm/
├── localize_json_taiwanese.py       ← main pipeline script (run this)
├── localize_taiwanese_edit.txt      ← Editing-stage prompt (extract instruction
│                                        text + translate to all 4 variants)
├── localize_taiwanese_compose.txt   ← Compose-stage prompt (slot fragments into
│                                        full context/query/footnote fields)
├── instr_lang_metadata.json         ← per-variant metadata (lang_code, script_code,
│                                        folder_code, id_prefix)
├── .llm_cache_taiwanese_edit/       ← cache: editing LLM calls, keyed per field
├── .llm_cache_taiwanese_compose/    ← cache: compose LLM calls, keyed per field
└── localized_json/
    ├── IOL-*_zh.json                ← source (Chinese localized JSON)
    ├── IOL-*_nan-editing.json       ← Stage 1 output (human-editable draft)
    ├── IOL-*_nanhan.json            ← Stage 2 output: Taiwanese-全漢
    ├── IOL-*_nanhntl.json           ← Stage 2 output: Taiwanese-漢羅
    ├── IOL-*_nanpoj.json            ← Stage 2 output: Taiwanese-POJ
    └── IOL-*_nantl.json             ← Stage 2 output: Taiwanese-TL
```

## Running it

Configuration lives in the config block near the bottom of
`localize_json_taiwanese.py`:

```python
STAGE     = "editing"                     # "editing" (produce *_nan-editing.json
                                          #   drafts for human review) or "compose"
                                          #   (slot the reviewed/edited text back in
                                          #   -> final JSONs)
MODE      = "pipeline"                    # "single" or "pipeline"
JSON_FILE = "IOL-202405-01-00_zh.json"    # single mode: filename in localized_json/
USE_CACHE = True
```

Typical end-to-end usage:

1. Set `STAGE = "editing"`, `MODE = "pipeline"` (or `"single"` + `JSON_FILE`
   for one problem), and run the script. This produces
   `<stem>_nan-editing.json` draft(s) in `localized_json/`.
2. Open each `<stem>_nan-editing.json` (e.g. in the LO-dataset-JSON-editor
   GUI) and review/correct the four variants' instruction text — looking
   especially for cross-variant lexical/pronunciation inconsistencies (e.g.
   "kap" vs. "kah", "-ōe"/"-uē" vs. "hōa"/"huā").
3. Set `STAGE = "compose"` and re-run. This reads back the (edited) drafts
   and produces the final `*_nanhan.json` / `*_nanhntl.json` /
   `*_nanpoj.json` / `*_nantl.json` files.

`USE_CACHE = True` makes every step (and the final per-stage outputs)
file/cache-backed, so re-running is cheap and idempotent — already-produced
drafts and final JSONs are skipped/reused rather than regenerated.

---

<details>
<summary><b>Historical: the previous (superseded) workflow</b></summary>

For context, the editing stage used to be a **three-step** process per task that
relied on an external translation API. It was replaced because the API calls
risked getting our IP rate-limited/banned, and because the same instruction text
was re-translated for every task of a problem instead of being deduped.

The old editing stage (`STAGE = "editing"`) ran, for **each** task:

1. **Step 1 — LLM.** Read the whole Chinese JSON, extract the instruction text,
   and translate it once into 全漢 Taiwanese as a shared meaning-reference.
2. **Step 2 — API (×4).** Call `translate.lohankha.tw` four times — once per
   script variant (全漢 from the Chinese; 漢羅/POJ/TL by converting the Step-1
   全漢 output) — to produce four candidate translations.
3. **Step 3 — LLM.** One combined call that compared the four API candidates,
   decided on a single canonical lexical rendering wherever they disagreed (e.g.
   文音 "kap" vs. 白音 "kah"), and finalised the instruction-text fragments for
   all four variants.

The compose stage was essentially the same as today, but composed all fields in
one call with no per-field caching.

Cost/efficiency profile per task: **2 LLM calls + 4 API calls** (editing) + 1 LLM
call (compose). Caches were keyed on the full prompt, so two tasks of one problem
that shared an identical `context` still missed the cache and re-translated it.

**What replaced it:** the editing stage is now a single LLM pass that extracts and
translates straight into all four variants (no external API), and both stages
cache **per field** keyed only on that field's Chinese text — so a field shared
across a problem's tasks is translated/composed once and reused, and each task
makes at most one LLM call per stage. The old prompts
(`localize_taiwanese_step1.txt`, `localize_taiwanese_step2.txt`) and caches
(`.llm_cache_taiwanese_s1/`, `_api/`, `_s3/`) no longer exist.

**Source snapshot.** The last commit using this old workflow is
[`b6ce227`](https://github.com/alyxhou00/BPC-NLP-MIST/commit/b6ce2276d72ed9bd22c0f25ed3da2aba1731cd0d)
(view the whole [`translation_llm/` tree at that commit](https://github.com/alyxhou00/BPC-NLP-MIST/tree/b6ce2276d72ed9bd22c0f25ed3da2aba1731cd0d/translation_llm)).
The retired files as they were then:

- [`localize_json_taiwanese.py`](https://github.com/alyxhou00/BPC-NLP-MIST/blob/b6ce2276d72ed9bd22c0f25ed3da2aba1731cd0d/translation_llm/localize_json_taiwanese.py)
  (Step 1/2/3 + lohankha API code)
- [`localize_taiwanese_step1.txt`](https://github.com/alyxhou00/BPC-NLP-MIST/blob/b6ce2276d72ed9bd22c0f25ed3da2aba1731cd0d/translation_llm/localize_taiwanese_step1.txt)
  (Step 1 prompt: extract + translate to 全漢)
- [`localize_taiwanese_step2.txt`](https://github.com/alyxhou00/BPC-NLP-MIST/blob/b6ce2276d72ed9bd22c0f25ed3da2aba1731cd0d/translation_llm/localize_taiwanese_step2.txt)
  (Step 3 prompt: decide canonical rendering + finalise fragments)

</details>
