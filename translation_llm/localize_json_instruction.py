"""
LOCALIZE/PATCH approach: start from an existing English JSON and translate only the
instruction (intro text in "context") and query header (directive in "query")
into the target working language, leaving all other content unchanged.
Contrast with translate_json_from_pdf.py (EXTRACT), which builds the full JSON
from scratch using the working-language exam PDFs.
Uses localize_json_instruction.txt prompt + OpenRouter API.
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
PROMPT_TEMPLATE_PATH = SCRIPT_DIR / "localize_json_instruction.txt"
METADATA_PATH = SCRIPT_DIR / "instr_lang_metadata.json"
PDF_EXTRACTED_DIR = PROJECT_DIR / "dataset" / "raw_pdf_extracted"
SPLIT_JSON_DIR = PROJECT_DIR / "dataset" / "split_json"
OUTPUT_DIR = SCRIPT_DIR / "localized_json"

# ---------------------------------------------------------------------------
# API config
# ---------------------------------------------------------------------------

API_KEY = os.getenv("OPENROUTER_API_KEY")
API_URL = "https://openrouter.ai/api/v1/chat/completions"
MODEL = "openai/gpt-5-mini"

_cache = LLMCache(SCRIPT_DIR / ".llm_cache_localize")

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def load_metadata() -> dict:
    return json.loads(METADATA_PATH.read_text(encoding="utf-8"))


def load_prompt_template() -> str:
    return PROMPT_TEMPLATE_PATH.read_text(encoding="utf-8")


def parse_year_folder(json_filename: str) -> str:
    """'IOL-200901-01-00.json' -> 'iol-2009'"""
    m = re.match(r"IOL-(\d{4})", pathlib.Path(json_filename).name, re.IGNORECASE)
    if not m:
        raise ValueError(f"Cannot parse year from filename: {json_filename!r}")
    return f"iol-{m.group(1)}"


def load_pdf_text(lang_folder: str, year_folder: str, kind: str) -> str:
    """Load full_text.txt from iol_{kind}_{lang_folder}/{year_folder}/."""
    path = PDF_EXTRACTED_DIR / f"iol_{kind}_{lang_folder}" / year_folder / "full_text.txt"
    if not path.exists():
        raise FileNotFoundError(
            f"PDF text not found for lang={lang_folder!r}, year={year_folder!r}, "
            f"kind={kind!r}.\nExpected: {path}"
        )
    return path.read_text(encoding="utf-8")


def build_prompt(template: str, json_data: dict, json_path: pathlib.Path,
                 lang_name: str, metadata: dict) -> str:
    lang_info = metadata[lang_name]
    folder_code = lang_info["folder_code"]

    year_folder = parse_year_folder(json_path.name)
    working_language_booklet = load_pdf_text(folder_code, year_folder, "booklets")

    replacements = {
        "{working_language}": lang_name,
        "{working_language_booklet}": working_language_booklet,
        "{json_object}": json.dumps(json_data, ensure_ascii=False, indent=2),
    }

    prompt = template
    for placeholder, value in replacements.items():
        prompt = prompt.replace(placeholder, value)
    return prompt

# ---------------------------------------------------------------------------
# API call
# ---------------------------------------------------------------------------

def call_api(prompt: str, use_cache: bool = True) -> tuple[str, float, bool]:
    """Returns (content, cost_usd, from_cache)."""
    key = _cache.key({"model": MODEL, "temperature": 0, "prompt": prompt})
    if use_cache:
        cached = _cache.load(key)
        if cached is not None:
            return cached["content"], cached.get("cost", 0.0), True

    if not API_KEY:
        raise RuntimeError("OPENROUTER_API_KEY not set. Add it to your .env file.")

    response = requests.post(
        url=API_URL,
        headers={"Authorization": f"Bearer {API_KEY}"},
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
        _cache.save(key, {"content": content, "cost": cost, "raw": data})

    return content, cost, False

# ---------------------------------------------------------------------------
# Main logic
# ---------------------------------------------------------------------------

def generate(json_path: pathlib.Path, lang_name: str,
             use_cache: bool = True, save_output: bool = True) -> dict | str:
    metadata = load_metadata()
    if lang_name not in metadata:
        raise ValueError(
            f"Language {lang_name!r} not found in metadata. "
            f"Available: {list(metadata.keys())}"
        )

    lang_info = metadata[lang_name]
    lang_code = lang_info["lang_code"]
    script_code = lang_info["script_code"]
    folder_code = lang_info["folder_code"]

    # Reuse existing output file if present (avoids re-calling the API)
    out_path = OUTPUT_DIR / f"{json_path.stem}_{folder_code}.json"
    if use_cache and out_path.exists():
        print(f"[file exists] {json_path.name} → skipping")
        return json.loads(out_path.read_text(encoding="utf-8"))

    english_data = json.loads(json_path.read_text(encoding="utf-8"))
    template = load_prompt_template()
    prompt = build_prompt(template, english_data, json_path, lang_name, metadata)

    print(f"Input JSON : {json_path.name}")
    print(f"Language   : {lang_name} ({lang_code}_{script_code})")
    print(f"Model      : {MODEL}")
    print()

    content, cost, from_cache = call_api(prompt, use_cache=use_cache)

    if from_cache:
        print(f"[cache hit] Original cost: ${cost:.5f} USD")
    else:
        print(f"Cost: ${cost:.5f} USD")

    # Strip ```json ... ``` fences if the model wraps the output
    stripped = content
    if stripped.startswith("```"):
        stripped = re.sub(r"^```(?:json)?\s*", "", stripped)
        stripped = re.sub(r"\s*```$", "", stripped)

    try:
        llm_out = json.loads(stripped)
    except json.JSONDecodeError as e:
        print(f"\nWarning: could not parse LLM output as JSON ({e})")
        print("Raw output:\n")
        print(content)
        return content

    # Assemble full JSON deterministically from the English source
    result = dict(english_data)
    result["context"] = llm_out["context"]
    result["query"] = llm_out["query"]
    result["footnote"] = llm_out.get("footnote", english_data.get("footnote", ""))
    result["id"] = lang_info["id_prefix"] + english_data["id"][2:]
    # `work_lang` (the corpus's working language, always English) is carried
    # over unchanged from `english_data`; only `instr_lang` -- the language
    # the instructions are localized into -- changes here.
    result["instr_lang"] = f"{lang_code}_{script_code}"

    print("\nGenerated JSON:")
    print(json.dumps(result, ensure_ascii=False, indent=2))

    if save_output:
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nSaved to: {out_path}")

    return result

# ---------------------------------------------------------------------------
# Pipeline
# ---------------------------------------------------------------------------

def run_pipeline(lang_name: str, use_cache: bool = True) -> None:
    """Translate all instances in SPLIT_JSON_DIR for the given language."""
    all_files = sorted(SPLIT_JSON_DIR.glob("IOL-*.json"))
    if not all_files:
        print(f"No IOL-*.json files found in {SPLIT_JSON_DIR}")
        return

    print(f"Pipeline: {len(all_files)} files, language={lang_name!r}")
    print("=" * 60)

    failed = []
    for i, json_path in enumerate(all_files, 1):
        print(f"\n[{i}/{len(all_files)}] {json_path.name}")
        try:
            generate(json_path=json_path, lang_name=lang_name, use_cache=use_cache)
        except Exception as e:
            print(f"  ERROR: {e}")
            failed.append((json_path.name, str(e)))

    print("\n" + "=" * 60)
    print(f"Done. {len(all_files) - len(failed)}/{len(all_files)} succeeded.")
    if failed:
        print("Failed:")
        for name, err in failed:
            print(f"  {name}: {err}")

# ---------------------------------------------------------------------------
# Config — edit these and run
# ---------------------------------------------------------------------------

MODE      = "pipeline"               # "single" or "pipeline"
JSON_FILE = "IOL-202401-01-00.json"  # used in single mode only; filename in split_json/ or absolute path
LANG      = "German"                 # must be a key in instr_lang_metadata.json
USE_CACHE = True

# ---------------------------------------------------------------------------
# Run
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    if MODE == "pipeline":
        run_pipeline(lang_name=LANG, use_cache=USE_CACHE)
    else:
        p = pathlib.Path(JSON_FILE)
        json_path = p if p.is_absolute() else SPLIT_JSON_DIR / p.name
        generate(json_path=json_path, lang_name=LANG, use_cache=USE_CACHE)
