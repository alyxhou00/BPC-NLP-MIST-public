"""
Reverse of json_to_txt.py:
Read aggregated task TXT files and write context/query/footnote
back into per-subtask JSON files.
"""

import json
import re
from pathlib import Path
from typing import Dict, List, Tuple


SEPARATOR = "\n=========\n"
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
    "problem_category",
    "eval_type",
]


def extract_group_key(problem_id: str) -> str:
    """
    Expected ID format: 01YYYYNN0A0B (12 digits).
    Group key: 01YYYYNN.
    """
    match = re.fullmatch(r"01(\d{4})(\d{2})\d{4}", problem_id)
    if not match:
        raise ValueError(f"Unexpected id format: {problem_id}")
    year, nn = match.groups()
    return f"01{year}{nn}"


def extract_subtask_number(problem_id: str) -> int:
    """
    Expected ID format: 01YYYYNNSSSS (12 digits), where
    - positions 8-9 (NN) are the subtask number, 01-based.
    """
    match = re.fullmatch(r"01\d{4}\d{2}(\d{2})\d{2}", problem_id)
    if not match:
        raise ValueError(f"Unexpected id format: {problem_id}")
    subtask_num = int(match.group(1))
    if subtask_num <= 0:
        raise ValueError(f"Unexpected non-positive subtask number in id: {problem_id}")
    return subtask_num


def alpha_index(index: int) -> str:
    """Convert 0-based index to a, b, ..., z, aa, ab, ..."""
    chars: List[str] = []
    n = index
    while True:
        n, rem = divmod(n, 26)
        chars.append(chr(ord("a") + rem))
        if n == 0:
            break
        n -= 1
    return "".join(reversed(chars))


def label_to_index(label: str) -> int:
    """Convert base alpha label (no dotted suffix) to 0-based index."""
    if not re.fullmatch(r"[a-z]+", label):
        raise ValueError(f"Unexpected query label: {label}")

    value = 0
    for ch in label:
        value = value * 26 + (ord(ch) - ord("a") + 1)
    return value - 1


def parse_queries_block(block: str) -> List[Tuple[str, str]]:
    if not block.startswith("QUERIES:\n"):
        raise ValueError("Expected QUERIES block.")

    content = block[len("QUERIES:\n") :]
    matches = list(re.finditer(r"(?m)^\(([a-z]+(?:\.\d+)?)\) ", content))
    if not matches:
        return []

    parsed: List[Tuple[str, str]] = []
    for i, match in enumerate(matches):
        label = match.group(1)
        start = match.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(content)
        chunk = content[start:end]

        # json_to_txt.py writes each query as: f"({label}) {query}\\n\\n"
        if not chunk.endswith("\n\n"):
            raise ValueError(
                f"Query block for label '{label}' does not end with expected blank line."
            )
        query_text = chunk[:-2]
        parsed.append((label, query_text))

    return parsed


def parse_task_txt(text: str) -> Tuple[Dict[str, List[Tuple[str, str]]], str]:
    parts = text.split(SEPARATOR)
    if len(parts) < 3 or len(parts) % 2 == 0:
        raise ValueError("Unexpected TXT structure: malformed separator layout.")

    notes_block = parts[-1]
    if not notes_block.startswith("NOTES:\n"):
        raise ValueError("Expected trailing NOTES block.")
    footnote = notes_block[len("NOTES:\n") :]

    mapping: Dict[str, List[Tuple[str, str]]] = {}
    context_header_re = re.compile(r"CONTEXT(?:(?:_CONT|_NEW)_\d+)?:")

    for i in range(0, len(parts) - 1, 2):
        context_block = parts[i]
        queries_block = parts[i + 1]

        header, sep, context_text = context_block.partition("\n")
        if not sep:
            raise ValueError("Malformed context block: missing newline after header.")
        if not context_header_re.fullmatch(header):
            raise ValueError(f"Unexpected context header: {header}")

        for query_label, query_text in parse_queries_block(queries_block):
            mapping.setdefault(query_label, []).append((context_text, query_text))

    return mapping, footnote


def format_record(rec: dict) -> str:
    keys = ORDER + [k for k in rec.keys() if k not in ORDER]

    lines = ["{"]
    for i, key in enumerate(keys):
        val = rec.get(key, "")
        if key == "answer" and isinstance(val, list):
            if val:
                items = ",\n".join(f"    {json.dumps(x, ensure_ascii=False)}" for x in val)
                val_str = "[\n" + items + "\n  ]"
            else:
                val_str = "[]"
        else:
            val_str = json.dumps(val, ensure_ascii=False)

        comma = "," if i < len(keys) - 1 else ""
        lines.append(f'  "{key}": {val_str}{comma}')
    lines.append("}")
    return "\n".join(lines) + "\n"


def assign_labels(records: List[Tuple[Path, dict]], group_key: str) -> Dict[Path, str]:
    """
    Assign labels from subtask NN:
    - unique NN: a, b, c, ...
    - duplicate NN: b.1, b.2, ...

    Keyed by file Path (not rec_id) so that two files with the same id value
    (e.g. manually created JSON files where the id was not updated) still each
    receive a distinct dotted label.
    """
    # nn (subtask number) is the numeric suffix of the record id, e.g. "03" in IOL-202405-03.
    # Each unique nn corresponds to one subtask; duplicate nn values mean multiple JSON files
    # share the same subtask slot (e.g. manually created variants).
    nn_to_paths: Dict[int, List[Path]] = {}
    for json_path, rec in records:
        rec_id = str(rec.get("id", ""))
        nn = extract_subtask_number(rec_id)  # nn = subtask number
        nn_to_paths.setdefault(nn, []).append(json_path)

    assigned: Dict[Path, str] = {}
    for nn, paths in nn_to_paths.items():
        base_label = alpha_index(nn - 1)  # subtask nn=1 -> 'a', nn=2 -> 'b', etc.
        if len(paths) == 1:
            assigned[paths[0]] = base_label
            continue
        print(
            f"[WARN] Duplicate subtask NN in group {group_key} for NN={nn:02d}; "
            f"expecting dotted labels ({base_label}.1, {base_label}.2, ...)."
        )
        for idx, path in enumerate(paths, start=1):
            assigned[path] = f"{base_label}.{idx}"

    return assigned


def legacy_sequential_labels(count: int) -> List[str]:
    return [alpha_index(i) for i in range(count)]


def parse_label_sort_key(label: str) -> Tuple[int, int]:
    match = re.fullmatch(r"([a-z]+)(?:\.(\d+))?", label)
    if not match:
        raise ValueError(f"Unexpected label format: {label}")
    base, suffix = match.groups()
    base_index = label_to_index(base)
    suffix_num = int(suffix) if suffix is not None else 0
    return (base_index, suffix_num)


def legacy_label_for_record_position(
    rec_pos: int, records: List[Tuple[Path, dict]], parsed_map: Dict[str, List[Tuple[str, str]]]
) -> str:
    # Old format was sequential a,b,c... based on ID sort position.
    expected_legacy = legacy_sequential_labels(len(records))
    found_sorted = sorted(parsed_map.keys(), key=parse_label_sort_key)
    if found_sorted != expected_legacy:
        missing = sorted(set(expected_legacy) - set(parsed_map.keys()), key=parse_label_sort_key)
        extra = sorted(set(parsed_map.keys()) - set(expected_legacy), key=parse_label_sort_key)
        raise ValueError(
            "Legacy label mapping failed: "
            f"expected {expected_legacy}, found {found_sorted}, missing={missing}, extra={extra}"
        )
    return expected_legacy[rec_pos]


def pop_query_entry(
    parsed_map: Dict[str, List[Tuple[str, str]]],
    label: str,
    txt_name: str,
    rec_id: str,
) -> Tuple[str, str]:
    entries = parsed_map.get(label, [])
    if not entries:
        raise ValueError(
            f"Missing query label '{label}' in {txt_name} for record id {rec_id}."
        )
    if len(entries) > 1:
        print(
            f"[WARN] Duplicate query label '{label}' in {txt_name}; "
            f"record {rec_id} will use the first remaining occurrence."
        )
    return entries.pop(0)


def main() -> None:
    base_dir = Path(__file__).resolve().parent
    txt_dir = base_dir / "dataset" / "split_txt"
    json_dir = base_dir / "dataset" / "split_json"

    updated_files = 0
    updated_tasks = 0

    for txt_path in sorted(txt_dir.glob("IOL-*.txt")):
        match = re.fullmatch(r"IOL-(\d{6})\.txt", txt_path.name)
        if not match:
            continue

        year_nn = match.group(1)
        group_key = f"01{year_nn}"
        txt_text = txt_path.read_text(encoding="utf-8")
        parsed_map, footnote = parse_task_txt(txt_text)

        json_paths = sorted(json_dir.glob(f"IOL-{year_nn}-*.json"))
        if not json_paths:
            print(f"[WARN] No JSON files found for {txt_path.name}; skipping.")
            continue

        records: List[Tuple[Path, dict]] = []
        for json_path in json_paths:
            rec = json.loads(json_path.read_text(encoding="utf-8"))
            rec_id = str(rec.get("id", ""))
            if extract_group_key(rec_id) != group_key:
                raise ValueError(
                    f"Group mismatch: {json_path.name} has id {rec_id}, expected group {group_key}."
                )
            records.append((json_path, rec))

        records.sort(key=lambda x: str(x[1].get("id", "")))
        assigned_labels = assign_labels(records, group_key)
        expected_labels = set(assigned_labels.values())
        found_labels = set(parsed_map.keys())
        use_legacy_mapping = False
        if expected_labels != found_labels:
            legacy_labels = set(legacy_sequential_labels(len(records)))
            if legacy_labels == found_labels:
                use_legacy_mapping = True
                print(
                    f"[WARN] Legacy sequential labels detected in {txt_path.name}; "
                    "using old a,b,c... mapping for compatibility."
                )
            else:
                missing = sorted(expected_labels - found_labels, key=parse_label_sort_key)
                extra = sorted(found_labels - expected_labels, key=parse_label_sort_key)
                raise ValueError(
                    f"Label count mismatch for {txt_path.name}: "
                    f"expected labels {sorted(expected_labels, key=parse_label_sort_key)}, "
                    f"found {sorted(found_labels, key=parse_label_sort_key)}. "
                    f"missing={missing}, extra={extra}"
                )

        for rec_pos, (json_path, rec) in enumerate(records):
            rec_id = str(rec.get("id", ""))
            if use_legacy_mapping:
                query_label = legacy_label_for_record_position(rec_pos, records, parsed_map)
            else:
                query_label = assigned_labels[json_path]
            context_text, query_text = pop_query_entry(parsed_map, query_label, txt_path.name, rec_id)
            rec["context"] = context_text
            rec["query"] = query_text
            rec["footnote"] = footnote
            json_path.write_text(format_record(rec), encoding="utf-8")
            updated_files += 1

        updated_tasks += 1
        print(f"Updated {len(records)} subtasks from {txt_path.name}")

    print(
        f"Done. Updated {updated_files} JSON files across {updated_tasks} task TXT files."
    )


if __name__ == "__main__":
    main()
