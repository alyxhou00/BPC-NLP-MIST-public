"""
This shouldn't be run again. Some texts need to be fixed manually after executing.
This is the conversion for IOL'24 problems only, converting from MIST25 to Linguini-compatible JSON
"""

import json
import re
from collections import OrderedDict
from pathlib import Path

INPUT_JSON = Path("../../wmt-mist/data/mist_25.json")
LR_META_JSON = Path("../../wmt-mist/data/humeval/lr.json")
OUTPUT_DIR = Path("../dataset/split_json")
TOTAL_RECORDS = 90
TASK_TYPE_MAP = {
    "fill-in-blanks": "fill_blanks",
    "mapping": "match_letters",
    "translation": "translation",
    "editing": "editing",
    "classification": "classification",
}
EVAL_TYPE_MAP = {
    "exact match": "single",
    "chrF": "single",
}


def split_prompt(prompt: str) -> tuple[str, str, str]:
    sections = re.split(
        r"(Task:|Context:|Hint:|Language Meta-Information:)",
        prompt,
    )

    parsed: dict[str, str] = {}
    current_key = None

    for part in sections:
        if part in {"Task:", "Context:", "Hint:", "Language Meta-Information:"}:
            current_key = part[:-1]
            continue
        if current_key is not None:
            parsed[current_key] = parsed.get(current_key, "") + part

    query = parsed.get("Task", "").strip()
    context = parsed.get("Context", "").strip()
    footnote = parsed.get("Language Meta-Information", "").strip()
    return query, context, footnote


def extract_short_id(taskid: str) -> str:
    match = re.search(r"linguistic_reasoning_(.+?)_", taskid)
    if not match:
        raise ValueError(f"Unexpected taskid format: {taskid}")
    return match.group(1)


def load_lr_map() -> dict[str, dict]:
    lr_map: dict[str, dict] = {}
    current_id = None
    object_count = 0
    in_object = False
    line_re = re.compile(
        r'^\s*"(?P<key>id|meta|answer|type|eval_type)"\s*:\s*(?P<val>.+?)(?:,\s*)?$'
    )

    for line in LR_META_JSON.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()

        if stripped == "{":
            if object_count >= TOTAL_RECORDS:
                break
            in_object = True
            current_id = None
            continue

        if stripped in {"}", "},"} and in_object:
            object_count += 1
            in_object = False
            if object_count >= TOTAL_RECORDS:
                break
            continue

        if not in_object:
            continue

        match = line_re.match(line)
        if not match:
            continue

        key = match.group("key")
        val_raw = match.group("val").strip()
        value = json.loads(val_raw)

        if key == "id":
            current_id = value
            lr_map.setdefault(current_id, {})
            lr_map[current_id]["id"] = value
            continue

        if current_id is not None:
            lr_map.setdefault(current_id, {})
            lr_map[current_id][key] = value

    if not lr_map:
        raise ValueError("Failed to parse the first 90 id/meta entries from lr.json")
    return lr_map


def parse_year_number(meta: str) -> tuple[str, int]:
    match = re.search(r"Year:\s*(\d{4}),\s*Number:\s*(\d+)", meta)
    if not match:
        raise ValueError(f"Could not parse Year/Number from meta: {meta}")
    year = match.group(1)
    number = int(match.group(2))
    return year, number


def map_char_to_dd(char: str) -> str:
    if len(char) != 1 or not char.isalpha():
        raise ValueError(f"Unexpected char for DD mapping: {char}")
    return f"{ord(char.lower()) - ord('a') + 1:02d}"


def build_output_name(year: str, number: int, dd: str) -> str:
    return f"IOL-{year}{number:02d}-{dd}-00.json"


def build_record_id(year: str, number: int, dd: str) -> str:
    return f"01{year}{number:02d}{dd}00"


def split_short_id(short_id: str) -> tuple[str, str, int]:
    group, tail = short_id.split(":", 1)
    match = re.match(r"^([a-zA-Z])(.*)$", tail)
    if not match:
        raise ValueError(f"Unexpected short id tail: {short_id}")

    char = match.group(1).lower()
    remainder = match.group(2)
    n_match = re.search(r"\d+", remainder)
    n = int(n_match.group(0)) if n_match else 0
    return group, char, n


def split_query_instruction_payload(query: str) -> tuple[str, str]:
    text = query.strip()

    colon_idx = text.rfind(":")
    if colon_idx != -1:
        return text[: colon_idx + 1].strip(), text[colon_idx + 1 :].strip()

    no_terminal_dot = text[:-1].rstrip() if text.endswith(".") else text
    dot_idx = no_terminal_dot.rfind(".")
    if dot_idx != -1:
        return (
            no_terminal_dot[: dot_idx + 1].strip(),
            no_terminal_dot[dot_idx + 1 :].strip(),
        )

    for prefix in ("Fill in the name for ", "Fill in the gap ", "Fill in the gaps "):
        if text.startswith(prefix):
            return prefix.strip(), text[len(prefix) :].strip().rstrip(".")

    return "", text


def build_record(
    context: str,
    query: str,
    footnote: str,
    record_id: str,
    answer: list,
    task_type: str,
    eval_type: str,
) -> OrderedDict:
    return OrderedDict(
        [
            ("id", record_id),
            ("context", context),
            ("query", query),
            ("footnote", footnote),
            ("answer", answer),
            ("explanation", ""),
            # `work_lang` = the corpus's working language (English, always);
            # `instr_lang` = the language the instructions are written in
            # (also English for these IOL'24 originals).
            ("work_lang", "eng_Latn"),
            ("instr_lang", "eng_Latn"),
            ("task_lang", []),
            ("task_type", task_type),
            ("translation_ordering", ""),
            ("problem_category", ""),
            ("eval_type", eval_type),
        ]
    )


def main() -> None:
    data = json.loads(INPUT_JSON.read_text(encoding="utf-8"))
    if len(data) < TOTAL_RECORDS:
        raise ValueError(f"Expected at least {TOTAL_RECORDS} elements, got {len(data)}")
    lr_map = load_lr_map()

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    groups: dict[tuple[str, int, str], dict] = {}

    for item in data[:TOTAL_RECORDS]:
        taskid = item.get("taskid", "")
        prompt = item.get("prompt", "")
        short_id = extract_short_id(taskid)
        lr_entry = lr_map.get(short_id)
        if lr_entry is None:
            raise KeyError(f"Missing lr entry for short id: {short_id}")
        meta = lr_entry.get("meta", "")
        if not meta:
            raise KeyError(f"Missing meta for short id: {short_id}")

        year, number = parse_year_number(meta)
        _, char, n = split_short_id(short_id)
        dd = map_char_to_dd(char)
        raw_query, context, footnote = split_prompt(prompt)
        instruction, payload = split_query_instruction_payload(raw_query)

        key = (year, number, char)
        if key not in groups:
            groups[key] = {
                "context": context,
                "footnote": footnote,
                "instruction": instruction,
                "payloads": [],
                "types": [],
                "eval_types": [],
            }

        group = groups[key]
        if not group["instruction"] and instruction:
            group["instruction"] = instruction
        group["payloads"].append((n, payload if payload else raw_query, lr_entry.get("answer", "")))
        group["types"].append(lr_entry.get("type", ""))
        group["eval_types"].append(lr_entry.get("eval_type", ""))

    for (year, number, char), group in sorted(groups.items()):
        dd = map_char_to_dd(char)
        output_name = build_output_name(year, number, dd)
        record_id = build_record_id(year, number, dd)

        ordered_rows = sorted(group["payloads"], key=lambda x: x[0])
        ordered_payloads = [p for _, p, _ in ordered_rows]
        ordered_answers = [a for _, _, a in ordered_rows]

        unique_types = set(group["types"])
        unique_eval_types = set(group["eval_types"])
        raw_task_type = next(iter(unique_types)) if len(unique_types) == 1 else ""
        raw_eval_type = next(iter(unique_eval_types)) if len(unique_eval_types) == 1 else ""
        task_type = TASK_TYPE_MAP.get(raw_task_type, "")
        eval_type = EVAL_TYPE_MAP.get(raw_eval_type, "")

        if group["instruction"]:
            merged_query = group["instruction"]
            if ordered_payloads:
                merged_query += "\n" + "\n".join(ordered_payloads)
        else:
            merged_query = "\n".join(ordered_payloads)

        record = build_record(
            context=group["context"],
            query=merged_query,
            footnote=group["footnote"],
            record_id=record_id,
            answer=ordered_answers,
            task_type=task_type,
            eval_type=eval_type,
        )
        output_path = OUTPUT_DIR / output_name
        output_path.write_text(
            json.dumps(record, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )


if __name__ == "__main__":
    main()
