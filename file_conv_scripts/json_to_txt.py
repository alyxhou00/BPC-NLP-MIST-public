"""
Compile individual subtask JSON to "task" txt files.

Definition of Context Types:
- Tiny Edits: character-level/formatting-level difference, problems should be revised and edited to ensure consistency
- Continuation: Parts of context includes the context of previous subtasks
- New Material: Context does not include the context of previous subtasks
"""

import json
import re
from difflib import SequenceMatcher
from pathlib import Path
from typing import Dict, List, Tuple


SEPARATOR = "\n=========\n"
TINY_EDIT_THRESHOLD = 0.03
CONT_PREFIX_THRESHOLD = 0.10
CONT_MIN_EXTRA_CHARS = 40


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


def parse_task_parts_from_filename(filename: str) -> Tuple[int, int]:
    """
    Expected filename format: IOL-YYYYPP-NN-SS.json
    Returns (NN, SS) as integers.
    """
    match = re.fullmatch(r"IOL-\d{6}-(\d{2})-(\d{2})\.json", filename)
    if not match:
        raise ValueError(f"Unexpected filename format: {filename}")
    nn = int(match.group(1))
    ss = int(match.group(2))
    if nn <= 0:
        raise ValueError(f"Unexpected non-positive NN in filename: {filename}")
    return nn, ss


def extract_year_nn(group_key: str) -> str:
    # group_key format: 01YYYYNN
    return group_key[2:]


def build_labels_for_items(items: List[dict], group_key: str) -> Dict[str, str]:
    """
    Build query labels from subtask NN:
    - unique NN: a, b, c, ...
    - duplicate NN: b.1, b.2, ...
    """
    nn_to_entries: Dict[int, List[Tuple[int, str]]] = {}
    for item in items:
        source_name = str(item.get("_source_name", ""))
        nn, ss = parse_task_parts_from_filename(source_name)
        nn_to_entries.setdefault(nn, []).append((ss, source_name))

    label_by_source: Dict[str, str] = {}
    for nn, entries in nn_to_entries.items():
        base_label = alpha_index(nn - 1)
        if len(entries) == 1:
            _, only_source = entries[0]
            label_by_source[only_source] = base_label
            continue

        print(
            f"[WARN] Duplicate subtask NN in group {group_key} for NN={nn:02d}; "
            f"using dotted labels ({base_label}.1, {base_label}.2, ...)."
        )
        sorted_entries = sorted(entries, key=lambda x: (x[0], x[1]))
        suffixes = [ss for ss, _ in sorted_entries]
        use_ss_suffix = all(ss > 0 for ss in suffixes) and len(set(suffixes)) == len(suffixes)

        for ordinal, (ss, source_name) in enumerate(sorted_entries, start=1):
            suffix = ss if use_ss_suffix else ordinal
            label_by_source[source_name] = f"{base_label}.{suffix}"

    return label_by_source


def normalize_for_compare(text: str) -> str:
    # Keep this lightweight so punctuation/whitespace noise is discounted.
    return " ".join(text.split())


def levenshtein_distance(s1: str, s2: str) -> int:
    if s1 == s2:
        return 0
    if not s1:
        return len(s2)
    if not s2:
        return len(s1)

    if len(s1) < len(s2):
        s1, s2 = s2, s1

    previous_row = list(range(len(s2) + 1))
    for i, c1 in enumerate(s1, start=1):
        current_row = [i]
        for j, c2 in enumerate(s2, start=1):
            insertions = previous_row[j] + 1
            deletions = current_row[j - 1] + 1
            substitutions = previous_row[j - 1] + (c1 != c2)
            current_row.append(min(insertions, deletions, substitutions))
        previous_row = current_row
    return previous_row[-1]


def normalized_distance(s1: str, s2: str) -> float:
    n1 = normalize_for_compare(s1)
    n2 = normalize_for_compare(s2)
    denom = max(len(n1), len(n2), 1)
    return levenshtein_distance(n1, n2) / denom


def prefix_distance(shorter: str, longer: str) -> float:
    n_short = normalize_for_compare(shorter)
    n_long = normalize_for_compare(longer)
    prefix = n_long[: len(n_short)]
    denom = max(len(n_short), 1)
    return levenshtein_distance(n_short, prefix) / denom


def classify_context(base: str, other: str) -> Tuple[str, Dict[str, float]]:
    """
    Returns one of: tiny, cont_ext, cont_base, new
    - tiny: character-level/formatting-level difference
    - cont_ext: `other` extends `base`
    - cont_base: `other` is a shorter/base version of `base`
    - new: materially different
    """
    nd = normalized_distance(base, other)
    len_base = len(normalize_for_compare(base))
    len_other = len(normalize_for_compare(other))
    metrics: Dict[str, float] = {
        "norm_dist": nd,
        "len_base": float(len_base),
        "len_other": float(len_other),
    }

    if nd <= TINY_EDIT_THRESHOLD:
        return "tiny", metrics

    if len_other >= len_base:
        pd = prefix_distance(base, other)
        metrics["prefix_dist"] = pd
        if (len_other - len_base) >= CONT_MIN_EXTRA_CHARS and pd <= CONT_PREFIX_THRESHOLD:
            return "cont_ext", metrics
    else:
        pd = prefix_distance(other, base)
        metrics["prefix_dist"] = pd
        if (len_base - len_other) >= CONT_MIN_EXTRA_CHARS and pd <= CONT_PREFIX_THRESHOLD:
            return "cont_base", metrics

    return "new", metrics


def build_marked_line_diff(original: str, revised: str) -> str:
    original_lines = original.splitlines()
    revised_lines = revised.splitlines()
    matcher = SequenceMatcher(a=original_lines, b=revised_lines)

    diff_lines: List[str] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            diff_lines.extend(f"  {line}" for line in original_lines[i1:i2])
        elif tag == "delete":
            diff_lines.extend(f"*- {line}" for line in original_lines[i1:i2])
        elif tag == "insert":
            diff_lines.extend(f"*+ {line}" for line in revised_lines[j1:j2])
        else:  # replace
            diff_lines.extend(f"*- {line}" for line in original_lines[i1:i2])
            diff_lines.extend(f"*+ {line}" for line in revised_lines[j1:j2])

    return "\n".join(diff_lines)


def main() -> None:
    base_dir = Path(__file__).resolve().parent
    input_dir = base_dir / "dataset" / "split_json"
    output_dir = base_dir / "dataset" / "split_txt"
    output_dir.mkdir(parents=True, exist_ok=True)

    grouped: Dict[str, List[dict]] = {}
    tiny_edit_records: List[str] = []

    for json_path in sorted(input_dir.glob("*.json")):
        with json_path.open("r", encoding="utf-8") as f:
            data = json.load(f)
        data["_source_name"] = json_path.name

        problem_id = str(data.get("id", ""))
        group_key = extract_group_key(problem_id)
        grouped.setdefault(group_key, []).append(data)

    for group_key, items in sorted(grouped.items()):
        # Keep deterministic ordering by source filename inside each group.
        items = sorted(items, key=lambda x: str(x.get("_source_name", "")))

        footnote = items[0].get("footnote", "")
        label_by_source = build_labels_for_items(items, group_key)

        segments: List[dict] = []

        def add_segment(kind: str, context_text: str, source_id: str) -> dict:
            seg = {
                "kind": kind,  # base | cont | new
                "context": context_text,
                "queries": [],
                "source_ids": [source_id],
            }
            segments.append(seg)
            return seg

        first = items[0]
        base_segment = add_segment("base", first.get("context", ""), str(first.get("id", "")))
        first_source = str(first.get("_source_name", ""))
        base_segment["queries"].append((label_by_source[first_source], first.get("query", "")))

        for item in items[1:]:
            item_context = item.get("context", "")
            item_id = str(item.get("id", ""))
            item_source = str(item.get("_source_name", ""))
            matched_segment = None

            # Fast path: exact equality needs no distance computation and no warning.
            for seg in segments:
                if item_context == seg["context"]:
                    matched_segment = seg
                    seg["source_ids"].append(item_id)
                    break

            # First pass: tiny differences merge into existing segment,
            # choosing the longest representation.
            if matched_segment is None:
                for seg in segments:
                    cls, metrics = classify_context(seg["context"], item_context)
                    if cls == "tiny":
                        print(
                            f"[WARN] Context mismatch in group {group_key} "
                            f"({item_id} vs existing {seg['kind']}): "
                            f"norm_dist={metrics['norm_dist']:.4f}. "
                            "Treating as tiny edit; keeping longer context."
                        )
                        prev_context = seg["context"]
                        prev_ids = ", ".join(seg["source_ids"])
                        diff_text = build_marked_line_diff(prev_context, item_context)
                        if len(item_context) > len(seg["context"]):
                            seg["context"] = item_context
                        seg["source_ids"].append(item_id)
                        tiny_edit_records.append(
                            f"GROUP: {group_key}\n"
                            f"ITEM_ID: {item_id}\n"
                            f"MATCHED_SEGMENT_IDS: {prev_ids}\n\n"
                            "--- matched_context\n"
                            "+++ item_context\n"
                            f"{diff_text}\n\n"
                            "------------------------------------------------------------"
                        )
                        matched_segment = seg
                        break

            if matched_segment is None:
                # Second pass: continuation or new material.
                for seg in segments:
                    cls, metrics = classify_context(seg["context"], item_context)
                    if cls in {"cont_ext", "cont_base"}:
                        print(
                            f"[WARN] Context mismatch in group {group_key} "
                            f"({item_id} vs existing {seg['kind']}): "
                            f"norm_dist={metrics['norm_dist']:.4f}, "
                            f"prefix_dist={metrics.get('prefix_dist', 1.0):.4f}. "
                            "Treating as continuation."
                        )
                        # Use the longer variant for CONT blocks.
                        cont_context = (
                            item_context
                            if len(item_context) >= len(seg["context"])
                            else seg["context"]
                        )
                        matched_segment = add_segment("cont", cont_context, item_id)
                        break

            if matched_segment is None:
                # Materially different context.
                base_ctx = segments[0]["context"]
                cls, metrics = classify_context(base_ctx, item_context)
                print(
                    f"[WARN] Context mismatch in group {group_key} "
                    f"({item_id} vs base): "
                    f"norm_dist={metrics['norm_dist']:.4f}, "
                    f"prefix_dist={metrics.get('prefix_dist', 1.0):.4f}. "
                    "Treating as new context."
                )
                matched_segment = add_segment("new", item_context, item_id)

            matched_segment["queries"].append((label_by_source[item_source], item.get("query", "")))

            if item.get("footnote", "") != footnote:
                print(
                    f"[WARN] Footnote mismatch in group {group_key}: "
                    f"using footnote from {items[0].get('id')}, "
                    f"skipping footnote from {item.get('id')}"
                )

        block_parts: List[str] = []
        cont_idx = 2
        new_idx = 2

        for i, seg in enumerate(segments):
            if i == 0:
                context_label = "CONTEXT:"
            elif seg["kind"] == "cont":
                context_label = f"CONTEXT_CONT_{cont_idx}:"
                cont_idx += 1
            else:
                context_label = f"CONTEXT_NEW_{new_idx}:"
                new_idx += 1

            query_lines: List[str] = []
            for label, query in seg["queries"]:
                query_lines.append(f"({label}) {query}\n\n")
            queries_block = "".join(query_lines)

            block_parts.append(f"{context_label}\n{seg['context']}{SEPARATOR}QUERIES:\n{queries_block}")

        output_text = SEPARATOR.join(block_parts) + f"{SEPARATOR}NOTES:\n{footnote}"

        year_nn = extract_year_nn(group_key)
        output_name = f"IOL-{year_nn}.txt"
        output_path = output_dir / output_name
        output_path.write_text(output_text, encoding="utf-8")

    tiny_edit_output_path = output_dir / "tiny_edit_context_cases.txt"
    tiny_edit_output_path.write_text(
        "\n\n\n".join(tiny_edit_records) if tiny_edit_records else "No tiny edit cases found.",
        encoding="utf-8",
    )

    print(f"Wrote {len(grouped)} aggregated txt files to: {output_dir}")


if __name__ == "__main__":
    main()
