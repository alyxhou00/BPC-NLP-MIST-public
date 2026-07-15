import json
from pathlib import Path

INPUT_JSONL = Path("../../linguini/dataset/dataset.jsonl")
OUTPUT_DIR = Path("../dataset/split_json")
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

ORDER = [
    "id",
    "context",
    "query",
    "footnote",
    "answer",
    "explanation",
    "work_lang",
    "instr_lang",
    "task_lang",
    "task_type",
    "translation_ordering",
    "translation_direction",
    "problem_category",
    "eval_type",
]


def build_filename(record_id: str) -> str:
    # Expected format: 012023010100 -> 01-202301-01-00 -> IOL-202301-01-00.json
    if len(record_id) != 12 or not record_id.isdigit():
        raise ValueError(f"Unexpected id format: {record_id}")

    contest = record_id[0:2]
    year_task = record_id[2:8]
    subtask = record_id[8:10]
    subsubtask = record_id[10:12]

    # Replace first chunk with IOL
    return f"IOL-{year_task}-{subtask}-{subsubtask}.json"


def reorder_fields(obj: dict) -> dict:
    return {
        "id": obj.get("id", ""),
        "context": obj.get("context", ""),
        "query": obj.get("query", ""),
        "footnote": "",
        "answer": obj.get("answer", []),
        "explanation": obj.get("explanation", ""),
        # `work_lang` = the corpus's working language (always English here);
        # `instr_lang` = the language the instructions are written in. The
        # source linguini-format `work_lang` actually records the latter.
        "work_lang": "eng_Latn",
        "instr_lang": obj.get("work_lang", ""),
        "task_lang": obj.get("task_lang", []),
        "task_type": obj.get("task_type", ""),
        "translation_ordering": "",
        # Curated downstream (see .claude_scripts/label_translation_direction.py);
        # left blank on first import like translation_ordering / problem_category.
        "translation_direction": "",
        "problem_category": "",
        "eval_type": obj.get("eval_type", ""),
    }

def format_record(rec: dict) -> str:
    lines = ["{"]
    for i, key in enumerate(ORDER):
        val = rec.get(key, "")
        if key == "answer" and isinstance(val, list):
            if val:
                items = ",\n".join(f"    {json.dumps(x, ensure_ascii=False)}" for x in val)
                val_str = "[\n" + items + "\n  ]"
            else:
                val_str = "[]"
        else:
            # no pretty indent => arrays like task_lang stay one-line
            val_str = json.dumps(val, ensure_ascii=False)

        comma = "," if i < len(ORDER) - 1 else ""
        lines.append(f'  "{key}": {val_str}{comma}')
    lines.append("}")
    return "\n".join(lines) + "\n"

with INPUT_JSONL.open("r", encoding="utf-8") as f:
    for line in f:
        line = line.strip()
        if not line:
            continue
        obj = json.loads(line)
        rec = reorder_fields(obj)
        out_path = OUTPUT_DIR / build_filename(str(rec["id"]))
        out_path.write_text(format_record(rec), encoding="utf-8")