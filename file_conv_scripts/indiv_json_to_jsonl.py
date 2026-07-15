"""
Aggregate every language's per-problem JSON files into one big multilingual
dataset/dataset_extended.jsonl.

Single-JSON source of truth (one JSON file per problem per language):
  - English problems:   dataset/split_json/IOL-*.json
  - Localized variants: translation_llm/localized_json/IOL-*_<suffix>.json

The full dataset = English problems + every included localized variant, all
concatenated into a single JSONL -- every language in one file.

Status / history:
  The main README still lists this under the [DEPRECATED] `file_conv_scripts/`
  text-based workflow (formerly its step 5: jsonl -> split_json -> split_txt ->
  hand-edits -> split_json -> jsonl). Editing has since moved to the LO Dataset
  JSON Editor, but THIS script is NOT deprecated: it is the current, canonical
  step that rebuilds dataset_extended.jsonl from the per-problem JSON source of
  truth after editing/localization.

  (An earlier version emitted ONLY the English split_json files, silently
  dropping every localized row and shrinking dataset_extended.jsonl from 358 to
  176 rows. It now merges the localized variants back in, so the aggregation is
  lossless.)

INCLUDED_LANG_SUFFIXES selects which localized languages are merged, in output
order: German (de), Chinese (zh), and the four Taiwanese script variants
(nanhan / nanhntl / nanpoj / nantl). The four "nan*" variants only cover
2023-2024 problems, so fewer rows are merged for them than for de/zh. The
"nan-editing" drafts in localized_json/ are intermediate review fragments
(no id / task_type) and are never included.

Open + Run (paths resolve relative to this file, no CLI args needed).
"""

import json
from pathlib import Path

_PROJECT = Path(__file__).resolve().parent.parent
ENGLISH_DIR   = _PROJECT / "dataset" / "split_json"
LOCALIZED_DIR = _PROJECT / "translation_llm" / "localized_json"
OUTPUT_JSONL  = _PROJECT / "dataset" / "dataset_extended.jsonl"

# Localized language suffixes to merge in, in output order. Each must match the
# suffix in the localized filename (IOL-<...>_<suffix>.json). The four "nan*"
# suffixes are the Taiwanese script variants (全漢 / 漢羅 / POJ / TL); they only
# cover 2023-2024 problems, so fewer rows are merged for them than for de/zh.
INCLUDED_LANG_SUFFIXES = ["de", "zh", "nanhan", "nanhntl", "nanpoj", "nantl"]


def _rows(dir_: Path, pattern: str) -> list[dict]:
    """Load every JSON file matching *pattern* under *dir_*, sorted by filename
    (== id ascending), as a list of dicts."""
    return [json.loads(p.read_text(encoding="utf-8"))
            for p in sorted(dir_.glob(pattern))]


def main() -> None:
    english = _rows(ENGLISH_DIR, "IOL-*.json")
    rows = list(english)
    per_lang: dict[str, int] = {}
    for suffix in INCLUDED_LANG_SUFFIXES:
        loc = _rows(LOCALIZED_DIR, f"IOL-*_{suffix}.json")
        per_lang[suffix] = len(loc)
        rows.extend(loc)

    with OUTPUT_JSONL.open("w", encoding="utf-8") as out:
        for obj in rows:
            out.write(json.dumps(obj, ensure_ascii=False) + "\n")

    print(f"Wrote {len(rows)} rows to {OUTPUT_JSONL}")
    print(f"  English (split_json): {len(english)}")
    for suffix in INCLUDED_LANG_SUFFIXES:
        print(f"  localized _{suffix}: {per_lang[suffix]}")


if __name__ == "__main__":
    main()
