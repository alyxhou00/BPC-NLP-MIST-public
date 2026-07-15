from PyQt6.QtWidgets import QComboBox


def _norm_multi_all(answer: list) -> list[list[str]]:
    """Coerce answer into list[list[str]] for multi_all (each outer item = one group of alts)."""
    if not answer:
        return [[""]]
    result = []
    for item in answer:
        if isinstance(item, list):
            flat = []
            for alt in item:
                flat.extend(str(x) for x in alt) if isinstance(alt, list) else flat.append(str(alt))
            result.append(flat or [""])
        else:
            result.append([str(item)])
    return result


def _norm_multi_any(answer: list) -> list[list]:
    """Normalize multi_any answer into list[list[str|list[str]]].
    Outer list = OptionSets (all must be answered).
    Each OptionSet = list of alts (any one earns credit).
    Each alt = str (simple) or list[str] (group, all required).
    The raw JSON already has this shape; this just guards against malformed input."""
    if not answer:
        return [[""]]
    result = []
    for optset in answer:
        if not isinstance(optset, list):
            result.append([str(optset)])
            continue
        alts = []
        for alt in optset:
            if isinstance(alt, str):
                alts.append(alt)
            elif isinstance(alt, list):
                alts.append([str(x) for x in alt])
            else:
                alts.append(str(alt))
        result.append(alts or [""])
    return result


def _set_bold(widget):
    f = widget.font()
    f.setBold(True)
    widget.setFont(f)


def _set_combo(combo: QComboBox, value: str):
    idx = combo.findText(value)
    if idx >= 0:
        combo.setCurrentIndex(idx)
    else:
        # value not in the combo's list — silently falls back to index 0.
        # For eval_type this means an unrecognised value becomes "single",
        # which will corrupt the field on save.
        combo.setCurrentIndex(0)
