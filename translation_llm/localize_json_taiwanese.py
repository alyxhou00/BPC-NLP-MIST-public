"""
TAIWANESE LOCALIZE approach: translate the instruction text of an already-
localized Chinese JSON into four Taiwanese writing standards.

There is no Taiwanese IOL booklet, so the Chinese localized JSON
(localized_json/IOL-*_zh.json) is used as the source.

All four script variants (Taiwanese-全漢 / Taiwanese-漢羅 / Taiwanese-POJ /
Taiwanese-TL) are produced TOGETHER in a SINGLE LLM pass, so that lexical /
terminology choices stay consistent across variants (e.g. without this, 漢羅
might render a word as "kah" while POJ renders the very same word as "kap").
There is no external translation API any more — every translation is one LLM
call.

PER-FIELD DEDUP: several task JSONs belong to one "Problem" (filename
IOL-YYYYPP-NN-XX; tasks share NN) and frequently share an identical "context"
and/or "footnote" while differing only in "query". Each field's four-variant
translation is therefore cached keyed ONLY on that field's Chinese text, so a
shared field is translated once per problem and reused across its tasks; a
differing field (extension / mini-edit / brand-new context) simply gets its own
translation. A given task triggers at most ONE LLM call, covering only the
field(s) not already cached.

The workflow is split into TWO STAGES with a human-review checkpoint in
between -- set STAGE in the config block:

STAGE = "editing"  (run this first)
  Edit (LLM)   — ONE pass that, for each not-yet-cached field, extracts the
                 natural-language instruction text (separating it from the
                 corpus) and translates it into all four script variants at once,
                 keeping lexical choices consistent across variants.
  Draft (Python) — write out "<stem>_nan-editing.json": a small JSON containing
                 ONLY those translated fragments, grouped by field then by
                 variant, so a human can open it and directly compare/correct
                 the four variants' renderings before anything is assembled.

  >>> Open the saved "<stem>_nan-editing.json" file and review/edit it by hand. <<<

STAGE = "compose"  (run this after reviewing the draft)
  Compose (LLM) — for each not-yet-cached field, ONE call that slots the
                 (possibly human-edited) verbatim translated fragment into the
                 full field alongside the untouched corpus / English content, for
                 all four variants at once.
  Step 4 (Python) — assemble all four full JSONs deterministically and save them.
"""

import json
import os
import pathlib
import re
import sys

import requests
from dotenv import load_dotenv

SCRIPT_DIR = pathlib.Path(__file__).parent
PROJECT_DIR = SCRIPT_DIR.parent

sys.path.insert(0, str(PROJECT_DIR))
from llm_cache import LLMCache

load_dotenv()

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
EDIT_PROMPT_PATH    = SCRIPT_DIR / "localize_taiwanese_edit.txt"       # Editing stage: extract + translate instruction text -> 4 variants
COMPOSE_PROMPT_PATH = SCRIPT_DIR / "localize_taiwanese_compose.txt"    # Compose stage: slot reviewed fragments into full fields
METADATA_PATH     = SCRIPT_DIR / "instr_lang_metadata.json"
CHINESE_JSON_DIR  = SCRIPT_DIR / "localized_json"
OUTPUT_DIR        = SCRIPT_DIR / "localized_json"

# ---------------------------------------------------------------------------
# API config
# ---------------------------------------------------------------------------
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY")
OPENROUTER_URL     = "https://openrouter.ai/api/v1/chat/completions"
MODEL              = "openai/gpt-5-mini"

# Per-field caches: each entry is keyed ONLY on the relevant Chinese field text
# (plus model/fragments), so identical fields shared across a problem's tasks are
# translated/composed once and reused. We manage this caching ourselves rather
# than via _call_llm's prompt-level cache (see `_call_llm(..., use_cache=False)`).
_cache_edit    = LLMCache(SCRIPT_DIR / ".llm_cache_taiwanese_edit")
_cache_compose = LLMCache(SCRIPT_DIR / ".llm_cache_taiwanese_compose")

# Human-readable descriptions for each script, used in prompts
_SCRIPT_DESCRIPTIONS = {
    "Taiwanese-全漢":  ("全漢", "written entirely in Chinese characters"),
    "Taiwanese-漢羅":  ("漢羅", "mixed Chinese characters and Latin script"),
    "Taiwanese-POJ":   ("白話字 (POJ)", "romanised in Peh-oe-ji (POJ) Latin script"),
    "Taiwanese-TL":    ("臺羅 (TL)", "romanised in Tai-lo Latin script"),
}

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def load_metadata() -> dict:
    return json.loads(METADATA_PATH.read_text(encoding="utf-8"))


def _strip_fences(text: str) -> str:
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    return text


def _call_llm(prompt: str, cache: LLMCache, use_cache: bool) -> tuple[str, float, bool]:
    """Call OpenRouter LLM. Returns (content, cost_usd, from_cache)."""
    key = cache.key({"model": MODEL, "temperature": 0, "prompt": prompt})
    if use_cache:
        cached = cache.load(key)
        if cached is not None:
            return cached["content"], cached.get("cost", 0.0), True

    if not OPENROUTER_API_KEY:
        raise RuntimeError("OPENROUTER_API_KEY not set in .env")

    response = requests.post(
        url=OPENROUTER_URL,
        headers={"Authorization": f"Bearer {OPENROUTER_API_KEY}"},
        json={
            "model": MODEL,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0,
        },
    )
    response.raise_for_status()
    data = response.json()
    content = data["choices"][0]["message"]["content"].strip()
    cost = data.get("usage", {}).get("cost", 0.0)

    if use_cache:
        cache.save(key, {"content": content, "cost": cost, "raw": data})
    return content, cost, False


def _parse_llm_json(content: str) -> dict:
    return json.loads(_strip_fences(content))

# ---------------------------------------------------------------------------
# Editing translation — ONE LLM pass that extracts the instruction text and
# translates it into all four script variants, with PER-FIELD caching so a
# field shared across a problem's tasks is only translated once.
# ---------------------------------------------------------------------------

# Internal fragment key -> the source field in the Chinese JSON it is extracted
# from. (Fragment keys match what `build_editing_draft` / `compose_from_fragments`
# expect.)
_EDIT_FIELD_SOURCES = {
    "context_instruction": "context",
    "query_instruction":   "query",
    "footnote_part1":      "footnote",
}


def _edit_field_key(field: str, src_text: str) -> str:
    """Per-field cache key: depends ONLY on the model and that field's Chinese
    text, so the same Chinese field shared by sibling tasks hits the cache."""
    return _cache_edit.key({"model": MODEL, "field": field, "text": src_text})


def _edit_llm_translate(fields: list[str], chinese_data: dict,
                        reference: dict[str, str], use_cache: bool) -> dict:
    """ONE LLM call that extracts + translates the instruction text of the given
    `fields` into all four script variants at once. `reference` maps any
    already-finalised field -> its 全漢 fragment, passed read-only so the new
    field(s) stay lexically consistent with the rest of the problem.

    Returns {field: {lang_name: fragment}} for exactly the requested fields.
    """
    template = EDIT_PROMPT_PATH.read_text(encoding="utf-8")

    blocks = []
    for field in fields:
        src = _EDIT_FIELD_SOURCES[field]
        blocks.append(
            f'### Field "{field}" (extracted from the Chinese "{src}" field)\n'
            f"Chinese content:\n<<<\n{chinese_data.get(src, '') or ''}\n>>>"
        )
    fields_block = "\n\n".join(blocks)

    if reference:
        ref_lines = "\n".join(f"- {fld} (全漢): {txt}" for fld, txt in reference.items() if txt)
        ref_block = (
            "\nFor consistency, other fields of THIS SAME problem have already "
            "been finalised in 全漢. Match their lexical/terminology choices "
            "(same words, same 文音/白音 decisions); do not re-output them:\n"
            f"{ref_lines}\n"
        ) if ref_lines else ""
    else:
        ref_block = ""

    prompt = (template
              .replace("{fields_to_translate}", fields_block)
              .replace("{consistency_reference}", ref_block)
              .replace("{output_field_list}", ", ".join(f'"{f}"' for f in fields)))

    # use_cache=False: we do per-field caching ourselves, not prompt-level.
    content, cost, _ = _call_llm(prompt, _cache_edit, use_cache=False)
    print(f"  Edit LLM ${cost:.5f}  (fields: {', '.join(fields)})")
    result = _parse_llm_json(content)

    for field in fields:
        if field not in result:
            raise ValueError(f"Edit output is missing field {field!r}")
        missing = [ln for ln in _SCRIPT_DESCRIPTIONS if ln not in result[field]]
        if missing:
            raise ValueError(f"Edit output for {field!r} is missing variant(s): {missing}")
    return result


def translate_fragments_per_field(chinese_data: dict, use_cache: bool) -> dict:
    """Produce the per-variant instruction-text fragments for one Chinese source,
    translating each field at most once thanks to per-field caching.

    Returns the by-variant/internal-field shape `build_editing_draft` expects:
        {lang_name: {"context_instruction","query_instruction","footnote_part1"}}
    """
    results_by_field: dict[str, dict] = {}   # field -> {lang_name: fragment}
    missing: list[tuple[str, str, str]] = []  # (field, src_text, cache_key)

    for field, src in _EDIT_FIELD_SOURCES.items():
        src_text = chinese_data.get(src, "") or ""
        if not src_text.strip():
            # Nothing to translate -> empty fragment for every variant, no call.
            results_by_field[field] = {ln: "" for ln in _SCRIPT_DESCRIPTIONS}
            continue
        key = _edit_field_key(field, src_text)
        cached = _cache_edit.load(key) if use_cache else None
        if cached is not None:
            results_by_field[field] = cached["variants"]
            print(f"  Edit [{field}] [cache]")
        else:
            missing.append((field, src_text, key))

    if missing:
        # Already-resolved (cached/empty) fields' 全漢 fragment -> consistency ref.
        reference = {
            field: variants["Taiwanese-全漢"]
            for field, variants in results_by_field.items()
            if variants.get("Taiwanese-全漢")
        }
        out = _edit_llm_translate([m[0] for m in missing], chinese_data, reference, use_cache)
        for field, src_text, key in missing:
            variants = out[field]
            results_by_field[field] = variants
            if use_cache:
                _cache_edit.save(key, {"field": field, "text": src_text, "variants": variants})

    return {
        lang_name: {field: results_by_field[field][lang_name] for field in _EDIT_FIELD_SOURCES}
        for lang_name in _SCRIPT_DESCRIPTIONS
    }

# ---------------------------------------------------------------------------
# STAGE 1 — produce a small, human-editable "*_nan-editing.json" draft holding
# ONLY the translated Taiwanese instruction-text fragments (no corpus, no
# original English content), grouped by field then by variant for easy
# side-by-side comparison/correction.
# ---------------------------------------------------------------------------

# Maps the internal fragment keys (as produced by `translate_fragments_per_field`
# / consumed by `compose_from_fragments`) to the field names exposed
# in the "*_nan-editing.json" draft. The draft deliberately reuses the plain
# "context"/"query"/"footnote" names -- matching the existing dataset JSON
# schema -- so the draft opens and edits naturally in the LO-dataset-JSON-editor
# GUI tool (and any other tool already set up to recognise those field names),
# even though each value here is only the translated INSTRUCTION fragment of
# that field, not the full assembled text.
_EDITING_FIELD_MAP = {
    "context_instruction": "context",
    "query_instruction":   "query",
    "footnote_part1":      "footnote",
}


def build_editing_draft(chinese_data: dict, fragments_by_lang: dict) -> dict:
    """Reshape the per-variant translated fragments into a "*_nan-editing.json"
    draft grouped BY FIELD then BY VARIANT, e.g.:

        {
          "source_id": "...",
          "context":  {"全漢": "...", "漢羅": "...", "POJ": "...", "TL": "..."},
          "query":    {"全漢": "...", "漢羅": "...", "POJ": "...", "TL": "..."},
          "footnote": {"全漢": "...", "漢羅": "...", "POJ": "...", "TL": "..."}
        }

    The draft's field names are deliberately "context"/"query"/"footnote" --
    matching the regular dataset JSON schema -- so a human can open and edit
    the draft directly in the LO-dataset-JSON-editor GUI tool just like any
    other dataset JSON (each value here holds only the translated instruction
    fragment for that field, not the full assembled text -- see
    `_EDITING_FIELD_MAP`).

    Grouping by field first (rather than by variant) puts all four variants'
    renderings of the same sentence side by side -- exactly what makes it easy
    for a human to spot and fix cross-variant inconsistencies (e.g. "kap" vs.
    "kah") while editing. The corpus / original English content is deliberately
    excluded: it is untouched and gets re-slotted in later by `compose_final`.
    """
    draft: dict = {"source_id": chinese_data["id"]}
    for internal_field, draft_field in _EDITING_FIELD_MAP.items():
        draft[draft_field] = {
            lang_name.removeprefix("Taiwanese-"): fragments_by_lang[lang_name][internal_field]
            for lang_name in _SCRIPT_DESCRIPTIONS
        }
    return draft


def _editing_draft_path(chinese_json_path: pathlib.Path) -> pathlib.Path:
    stem = re.sub(r"_zh$", "", chinese_json_path.stem)
    return OUTPUT_DIR / f"{stem}_nan-editing.json"


def generate_editing_draft(chinese_json_path: pathlib.Path,
                           use_cache: bool = True, save_output: bool = True) -> dict:
    """STAGE 1 — produce the human-editable "*_nan-editing.json" draft for one
    Chinese source file:
      Edit  — ONE LLM pass (`translate_fragments_per_field`) that, for each
              not-yet-cached field, extracts the instruction text and translates
              it into all four variants together; shared fields are reused from
              the per-field cache rather than re-translated.
      Draft — reshape those fragments (by field, then by variant) into a small
              JSON containing ONLY the translated Taiwanese instruction text --
              no corpus, no original English content -- and save it so a human
              can open it and correct the translations directly.

    A later, separate `compose_final` run reads this (possibly human-edited)
    draft back and slots its text into the full context/query/footnote fields.
    """
    out_path = _editing_draft_path(chinese_json_path)
    if use_cache and out_path.exists():
        print(f"  [file exists] {out_path.name} — skipping")
        return json.loads(out_path.read_text(encoding="utf-8"))

    chinese_data = json.loads(chinese_json_path.read_text(encoding="utf-8"))

    print(f"  Variants : {', '.join(_SCRIPT_DESCRIPTIONS)}")
    print(f"  Model    : {MODEL}")

    fragments_by_lang = translate_fragments_per_field(chinese_data, use_cache)

    draft = build_editing_draft(chinese_data, fragments_by_lang)

    print("\n  Editing draft:")
    print(json.dumps(draft, ensure_ascii=False, indent=2))

    if save_output:
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(draft, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n  Saved to: {out_path}")
        print("  >>> Review/edit this file by hand, THEN run the 'compose' stage. <<<")

    return draft

# ---------------------------------------------------------------------------
# STAGE 2 — "compose": slot the (possibly human-edited) translated fragments
# back into the full context/query/footnote fields, alongside the untouched
# corpus / English content, producing the final per-variant JSONs.
# ---------------------------------------------------------------------------

# Output field -> the internal fragment key whose four-variant text gets slotted
# into it. (Inverse of the context/query/footnote relationship in
# `_EDIT_FIELD_SOURCES`.)
_COMPOSE_FIELDS = {
    "context":  "context_instruction",
    "query":    "query_instruction",
    "footnote": "footnote_part1",
}


def _compose_field_key(field: str, zh_text: str, frags: dict[str, str]) -> str:
    """Per-field cache key for compose: depends on the model, that field's Chinese
    text, and the four finalised fragments slotted into it — so a field shared
    (identically) across a problem's tasks is composed once and reused."""
    return _cache_compose.key({"model": MODEL, "field": field, "zh": zh_text, "fragments": frags})


def _compose_llm(fields: list[str], chinese_data: dict,
                 fragments_by_lang: dict, use_cache: bool) -> dict:
    """ONE LLM call that slots the finalised fragments into the full value of the
    given `fields`, for all four variants, leaving corpus / English content
    untouched. Returns {field: {lang_name: full_text}} for the requested fields.
    """
    template = COMPOSE_PROMPT_PATH.read_text(encoding="utf-8")

    blocks = []
    for field in fields:
        frag_key = _COMPOSE_FIELDS[field]
        lines = [f'### Field "{field}"',
                 "Full Chinese field:",
                 "<<<",
                 chinese_data.get(field, "") or "",
                 ">>>",
                 "Finalised Taiwanese fragments (copy verbatim into place):"]
        for lang_name in _SCRIPT_DESCRIPTIONS:
            suffix = lang_name.removeprefix("Taiwanese-")
            lines.append(f"  {suffix} fragment: {fragments_by_lang[lang_name][frag_key]}")
        blocks.append("\n".join(lines))
    fields_block = "\n\n".join(blocks)

    prompt = (template
              .replace("{compose_fields_block}", fields_block)
              .replace("{output_field_list}", ", ".join(f'"{f}"' for f in fields)))

    # use_cache=False: per-field caching is handled by `compose_from_fragments`.
    content, cost, _ = _call_llm(prompt, _cache_compose, use_cache=False)
    print(f"  Compose LLM ${cost:.5f}  (fields: {', '.join(fields)})")
    result = _parse_llm_json(content)

    for field in fields:
        if field not in result:
            raise ValueError(f"Compose output is missing field {field!r}")
        missing = [ln for ln in _SCRIPT_DESCRIPTIONS if ln not in result[field]]
        if missing:
            raise ValueError(f"Compose output for {field!r} is missing variant(s): {missing}")
    return result


def compose_from_fragments(chinese_data: dict, fragments_by_lang: dict, use_cache: bool) -> dict:
    """Reconstruct the full "context"/"query"/"footnote" fields for all four
    variants by slotting the given (final, human-reviewed) instruction-text
    fragments back into the structure of the Chinese JSON, leaving every corpus /
    English-content block untouched. Each field is composed at most once thanks
    to per-field caching; a given problem triggers ONE LLM call covering only its
    not-yet-cached fields.

    Returns a dict keyed by lang_name, each value {"context","query","footnote"}.
    """
    composed_by_field: dict[str, dict] = {}    # field -> {lang_name: full_text}
    missing: list[tuple[str, str, dict, str]] = []  # (field, zh_text, frags, key)

    for field, frag_key in _COMPOSE_FIELDS.items():
        zh_text = chinese_data.get(field, "") or ""
        frags = {ln: fragments_by_lang[ln][frag_key] for ln in _SCRIPT_DESCRIPTIONS}
        if not zh_text.strip():
            composed_by_field[field] = {ln: "" for ln in _SCRIPT_DESCRIPTIONS}
            continue
        key = _compose_field_key(field, zh_text, frags)
        cached = _cache_compose.load(key) if use_cache else None
        if cached is not None:
            composed_by_field[field] = cached["variants"]
            print(f"  Compose [{field}] [cache]")
        else:
            missing.append((field, zh_text, frags, key))

    if missing:
        out = _compose_llm([m[0] for m in missing], chinese_data, fragments_by_lang, use_cache)
        for field, zh_text, frags, key in missing:
            variants = out[field]
            composed_by_field[field] = variants
            if use_cache:
                _cache_compose.save(key, {"field": field, "zh": zh_text,
                                          "fragments": frags, "variants": variants})

    return {
        lang_name: {field: composed_by_field[field][lang_name] for field in _COMPOSE_FIELDS}
        for lang_name in _SCRIPT_DESCRIPTIONS
    }


def _fragments_from_editing_draft(draft: dict) -> dict:
    """Invert `build_editing_draft`'s by-field/by-variant grouping (with its
    editor-friendly "context"/"query"/"footnote" field names, per
    `_EDITING_FIELD_MAP`) back into the by-variant/internal-field shape that
    `compose_from_fragments` expects (keyed by "context_instruction"/
    "query_instruction"/"footnote_part1")."""
    fragments_by_lang: dict[str, dict] = {}
    for lang_name in _SCRIPT_DESCRIPTIONS:
        suffix = lang_name.removeprefix("Taiwanese-")
        fragments_by_lang[lang_name] = {
            internal_field: draft[draft_field][suffix]
            for internal_field, draft_field in _EDITING_FIELD_MAP.items()
        }
    return fragments_by_lang


def compose_final(chinese_json_path: pathlib.Path,
                  use_cache: bool = True, save_output: bool = True) -> dict[str, dict]:
    """STAGE 2 — read back the (presumably human-reviewed/edited)
    "*_nan-editing.json" draft for one Chinese source file, slot its translated
    instruction text into the full context/query/footnote fields alongside the
    untouched corpus / English content (one combined LLM call), then assemble
    and save all four final per-variant JSONs.

    Raises if the editing draft doesn't exist yet -- run STAGE 1
    (`generate_editing_draft` / `run_editing_pipeline`) first.
    """
    metadata = load_metadata()
    draft_path = _editing_draft_path(chinese_json_path)
    if not draft_path.exists():
        raise FileNotFoundError(
            f"Editing draft not found: {draft_path.name}. "
            f"Run STAGE 1 (generate_editing_draft / run_editing_pipeline) first, "
            f"review/edit the draft, then re-run the 'compose' stage."
        )

    stem = re.sub(r"_zh$", "", chinese_json_path.stem)
    out_paths = {
        lang_name: OUTPUT_DIR / f"{stem}_{metadata[lang_name]['folder_code']}.json"
        for lang_name in _SCRIPT_DESCRIPTIONS
    }
    if use_cache and all(p.exists() for p in out_paths.values()):
        print(f"  [files exist] {', '.join(p.name for p in out_paths.values())} — skipping")
        return {lang_name: json.loads(p.read_text(encoding="utf-8"))
                for lang_name, p in out_paths.items()}

    chinese_data = json.loads(chinese_json_path.read_text(encoding="utf-8"))
    draft = json.loads(draft_path.read_text(encoding="utf-8"))
    fragments_by_lang = _fragments_from_editing_draft(draft)

    print(f"  Editing draft : {draft_path.name}")
    print(f"  Model         : {MODEL}")

    composed_by_lang = compose_from_fragments(chinese_data, fragments_by_lang, use_cache)

    results: dict[str, dict] = {}
    for lang_name in _SCRIPT_DESCRIPTIONS:
        lang_info   = metadata[lang_name]
        lang_code   = lang_info["lang_code"]
        script_code = lang_info["script_code"]
        composed    = composed_by_lang[lang_name]

        # Deterministic assembly
        result = dict(chinese_data)
        result["context"]   = composed["context"]
        result["query"]     = composed["query"]
        result["footnote"]  = composed["footnote"]
        result["id"]        = lang_info["id_prefix"] + chinese_data["id"][2:]
        # `work_lang` (the corpus's working language, always English) is carried
        # over unchanged from `chinese_data`; only `instr_lang` -- the language
        # the instructions are localized into -- changes here.
        result["instr_lang"] = f"{lang_code}_{script_code}"
        results[lang_name] = result

        print(f"\n  Generated JSON ({lang_name}, {lang_code}_{script_code}):")
        print(json.dumps(result, ensure_ascii=False, indent=2))

        if save_output:
            out_path = out_paths[lang_name]
            OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"  Saved to: {out_path}")

    return results

# ---------------------------------------------------------------------------
# Pipelines
# ---------------------------------------------------------------------------

def run_editing_pipeline(use_cache: bool = True, reverse: bool = False,
                          limit: int | None = None) -> None:
    """STAGE 1 for every Chinese localized JSON: produce a "*_nan-editing.json"
    draft (containing only the translated instruction-text fragments for all
    four variants) ready for human review/correction."""
    all_files = sorted(CHINESE_JSON_DIR.glob("IOL-*_zh.json"), reverse=reverse)
    if not all_files:
        print(f"No IOL-*_zh.json files found in {CHINESE_JSON_DIR}")
        return

    if limit is not None:
        all_files = all_files[:limit]

    print(f"Editing-draft pipeline (STAGE 1): {len(all_files)} files")
    print("=" * 60)

    failed = []
    for i, chinese_path in enumerate(all_files, 1):
        print(f"\n[{i}/{len(all_files)}] {chinese_path.name}")
        try:
            generate_editing_draft(chinese_json_path=chinese_path, use_cache=use_cache)
        except Exception as e:
            print(f"  ERROR: {e}")
            failed.append((chinese_path.name, str(e)))

    print("\n" + "=" * 60)
    print(f"Done. {len(all_files) - len(failed)}/{len(all_files)} succeeded.")
    if failed:
        print("Failed:")
        for name, err in failed:
            print(f"  {name}: {err}")
    print("\n>>> Now review/edit the saved *nan-editing.json drafts, then switch "
          "STAGE to 'compose' and run again. <<<")


def run_compose_pipeline(use_cache: bool = True, reverse: bool = False,
                          limit: int | None = None) -> None:
    """STAGE 2 for every Chinese localized JSON that already has a
    "*_nan-editing.json" draft: slot the (reviewed/edited) translated text back
    in and save the final four per-variant JSONs. As soon as a file without a
    draft is encountered, the loop stops (the remaining files presumably don't
    have a draft yet either, since drafts are produced in the same order)."""
    all_files = sorted(CHINESE_JSON_DIR.glob("IOL-*_zh.json"), reverse=reverse)
    if not all_files:
        print(f"No IOL-*_zh.json files found in {CHINESE_JSON_DIR}")
        return

    if limit is not None:
        all_files = all_files[:limit]

    print(f"Compose pipeline (STAGE 2): {len(all_files)} files")
    print("=" * 60)

    failed = []
    processed = 0
    for i, chinese_path in enumerate(all_files, 1):
        print(f"\n[{i}/{len(all_files)}] {chinese_path.name}")
        draft_path = _editing_draft_path(chinese_path)
        if not draft_path.exists():
            print(f"  [no editing draft] {draft_path.name} — run STAGE 1 first, stopping")
            break
        processed += 1
        try:
            compose_final(chinese_json_path=chinese_path, use_cache=use_cache)
        except Exception as e:
            print(f"  ERROR: {e}")
            failed.append((chinese_path.name, str(e)))

    print("\n" + "=" * 60)
    print(f"Done. {processed - len(failed)}/{processed} succeeded.")
    if failed:
        print("Failed:")
        for name, err in failed:
            print(f"  {name}: {err}")

# ---------------------------------------------------------------------------
# Config — edit these and run
# ---------------------------------------------------------------------------

STAGE     = "compose"                     # "editing" (produce *_nan-editing.json drafts
                                          #   for human review) or "compose" (slot the
                                          #   reviewed/edited text back in -> final JSONs)
MODE      = "pipeline"                    # "single" or "pipeline"
JSON_FILE = "IOL-202405-02-00_zh.json"    # single mode: filename in localized_json/
USE_CACHE = True
REVERSE   = True                       # pipeline mode: process files in reverse order
LIMIT     = 25                         # pipeline mode: max number of files to process (None = all)

# ---------------------------------------------------------------------------
# Run
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    if STAGE == "editing":
        single_fn, pipeline_fn = generate_editing_draft, run_editing_pipeline
    elif STAGE == "compose":
        single_fn, pipeline_fn = compose_final, run_compose_pipeline
    else:
        raise ValueError(f"Unknown STAGE {STAGE!r}; expected 'editing' or 'compose'")

    if MODE == "pipeline":
        pipeline_fn(use_cache=USE_CACHE, reverse=REVERSE, limit=LIMIT)
    else:
        p = pathlib.Path(JSON_FILE)
        chinese_path = p if p.is_absolute() else CHINESE_JSON_DIR / p.name
        single_fn(chinese_json_path=chinese_path, use_cache=USE_CACHE)
