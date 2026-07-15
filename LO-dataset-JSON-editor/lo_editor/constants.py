from pathlib import Path

_PROJECT_DIR = Path(__file__).parent.parent.parent

ENGLISH_DIR           = _PROJECT_DIR / "dataset" / "split_json"
GENERATED_DIR         = _PROJECT_DIR / "translation_llm" / "translated_json"
GENERATED_PATCHED_DIR = _PROJECT_DIR / "translation_llm" / "localized_json"

TASK_TYPES = ["other", "translation", "match_letters", "fill_blanks", "text_to_num",
              "num_to_text"]
EVAL_TYPES = ["single", "multi_any", "multi_all"]
TRANSLATION_ORDERINGS = ["n/a", "rosetta-stone", "chaos-and-order"]
TRANSLATION_DIRECTIONS = [
    "n/a", "to_eng", "to_unknown", "unknown_to_unknown", "transcription",
]
PROBLEM_CATEGORIES = [
    "writing_systems", "phonetics", "phonology", "morphology", "syntax",
    "semantics", "number_systems", "metrics_and_prosody", "time_problems",
    "orientation", "kinship",
]


def discover_datasets() -> list[tuple[str, list[Path]]]:
    """Return (label, sorted file list) for each available dataset."""
    result = []
    eng = sorted(ENGLISH_DIR.glob("IOL-*.json"))
    if eng:
        result.append(("English (original)", eng))
    for dir_, label_prefix in [(GENERATED_DIR, "Translated"), (GENERATED_PATCHED_DIR, "Localized")]:
        if dir_.exists():
            by_lang: dict[str, list[Path]] = {}
            for f in sorted(dir_.glob("IOL-*.json")):
                code = f.stem.rsplit("_", 1)[-1]
                by_lang.setdefault(code, []).append(f)
            for code, files in sorted(by_lang.items()):
                result.append((f"{label_prefix}: {code}", files))
    return result
