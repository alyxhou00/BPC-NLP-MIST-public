from collections.abc import Callable

import pandas as pd


class TaskSelector:
    """
    Encapsulates how problems are selected from the dataset DataFrame.

    Factory methods return positional (iloc) indices; extend by adding new
    classmethods without changing call sites.

    Examples:
        TaskSelector.by_index(52)
        TaskSelector.by_index(0, 1, 2, 3, 4)
        TaskSelector.by_index(*range(3))
        TaskSelector.by_id("012023010100")
        TaskSelector.by_id_range("012020010100", "012020999999")
        TaskSelector.by_year(2023)
        TaskSelector.by_year(2003, 2007)
        TaskSelector.by_year(2003, 2007, reverse=True)
        TaskSelector.by_year(2003, 2007, instr_lang="deu_Latn")     # German-instruction problems from 2003-2007
        TaskSelector.by_field("translation_ordering", "chaos-and-order")
        TaskSelector.by_field_contains("task_lang", "ady_Latn")
        TaskSelector.by_instr_lang("deu_Latn")                      # all problems with German instructions
        TaskSelector.by_instr_lang("eng_Latn", "cmn_Hans")          # English OR Chinese instructions
        TaskSelector.all()
        TaskSelector.all(reverse=True)
        TaskSelector.all(instr_lang="cmn_Hans")                     # all problems with Chinese instructions

    Note: every selector resolves against the same DataFrame loaded from
    dataset_extended.jsonl, so the rows it can possibly return are bounded by
    what's actually in that file (e.g. `by_instr_lang("deu_Latn")` only returns
    rows once German-instruction entries exist in the dataset). See the
    `instr_lang`/id_prefix mapping in translation_llm/instr_lang_metadata.json
    for the available language tags ('eng_Latn', 'deu_Latn', 'cmn_Hans', etc.).

    Selectors can be stacked/combined with `intersect`/`union` (or the `&`/`|`
    operators), e.g.:
        TaskSelector.by_year(2003, 2015) & TaskSelector.by_instr_lang("deu_Latn")
        TaskSelector.by_instr_lang("deu_Latn") | TaskSelector.by_instr_lang("cmn_Hans")
        TaskSelector.by_year(2003, 2024).intersect(
            TaskSelector.by_instr_lang("eng_Latn"),
            TaskSelector.by_field("task_type", "translation"),
        )
    """

    def __init__(self, resolve_fn: Callable[[pd.DataFrame], list[int]],
                 reverse: bool = False, description: str = "custom(...)") -> None:
        self._resolve_fn = resolve_fn
        self._reverse = reverse
        # Human-readable description of the selection criteria, e.g.
        # "by_year(2003, 2015)" — used to label which tasks were chosen
        # (see `describe` / `__repr__`, printed in run titles/summaries).
        self._description = description

    def resolve(self, df: pd.DataFrame) -> list[int]:
        """Return a list of positional (iloc) indices into *df*."""
        indices = self._resolve_fn(df)
        return indices[::-1] if self._reverse else indices

    def describe(self) -> str:
        """Human-readable description of how this selector picks tasks,
        e.g. "TaskSelector.by_year(2003, 2015)" or "TaskSelector.all()"."""
        return f"TaskSelector.{self._description}"

    def __repr__(self) -> str:
        return self.describe()

    # ------------------------------------------------------------------
    # Combinators
    # ------------------------------------------------------------------
    # Stack selectors together, e.g.:
    #     TaskSelector.by_year(2003, 2015).intersect(TaskSelector.by_instr_lang("deu_Latn"))
    #     TaskSelector.by_year(2003, 2015) & TaskSelector.by_instr_lang("deu_Latn")
    # Each combinator resolves every operand against the DataFrame and combines
    # the resulting index lists -- it does not require operands' resolve_fns to
    # know about each other, so any selectors (including further combinations)
    # can be mixed and matched.

    def intersect(self, *others: "TaskSelector", reverse: bool = False) -> "TaskSelector":
        """Keep only rows chosen by self AND every selector in *others*
        (logical AND / set intersection). Relative order follows self's
        resolution. Equivalent to `self & other1 & other2 & ...`.

            TaskSelector.by_year(2003, 2015).intersect(TaskSelector.by_instr_lang("deu_Latn"))
        """
        selectors = (self, *others)

        def resolve(df: pd.DataFrame) -> list[int]:
            resolved = [sel.resolve(df) for sel in selectors]
            common = set(resolved[0]).intersection(*resolved[1:])
            return [i for i in resolved[0] if i in common]

        return TaskSelector(resolve, reverse=reverse,
                            description=f"intersect({', '.join(s.describe() for s in selectors)})")

    def union(self, *others: "TaskSelector", reverse: bool = False) -> "TaskSelector":
        """Keep rows chosen by self OR any selector in *others* (logical OR /
        set union), deduplicated, in first-seen order across the selectors in
        the order given. Equivalent to `self | other1 | other2 | ...`.

            TaskSelector.by_instr_lang("deu_Latn").union(TaskSelector.by_instr_lang("cmn_Hans"))
        """
        selectors = (self, *others)

        def resolve(df: pd.DataFrame) -> list[int]:
            seen: set[int] = set()
            combined: list[int] = []
            for sel in selectors:
                for i in sel.resolve(df):
                    if i not in seen:
                        seen.add(i)
                        combined.append(i)
            return combined

        return TaskSelector(resolve, reverse=reverse,
                            description=f"union({', '.join(s.describe() for s in selectors)})")

    def __and__(self, other: "TaskSelector") -> "TaskSelector":
        """`self & other` -- shorthand for `self.intersect(other)`."""
        return self.intersect(other)

    def __or__(self, other: "TaskSelector") -> "TaskSelector":
        """`self | other` -- shorthand for `self.union(other)`."""
        return self.union(other)

    # ------------------------------------------------------------------
    # Description helper
    # ------------------------------------------------------------------

    @staticmethod
    def _describe_call(name: str, *args, reverse: bool = False, **kwargs) -> str:
        """Render a factory-method call as a readable string, e.g.
        _describe_call("by_index", 1, 2, reverse=True) -> "by_index(1, 2, reverse=True)"
        _describe_call("by_year", 2003, instr_lang="deu_Latn") -> "by_year(2003, instr_lang='deu_Latn')".

        Keyword arguments whose value is None are omitted (treated as "not specified")."""
        parts = [repr(a) for a in args]
        for key, value in kwargs.items():
            if value is not None:
                parts.append(f"{key}={value!r}")
        if reverse:
            parts.append("reverse=True")
        return f"{name}({', '.join(parts)})"

    # ------------------------------------------------------------------
    # Factory methods
    # ------------------------------------------------------------------

    @classmethod
    def by_index(cls, *indices: int, reverse: bool = False) -> "TaskSelector":
        """Select by explicit positional index (iloc)."""
        return cls(lambda df: list(indices), reverse=reverse,
                   description=cls._describe_call("by_index", *indices, reverse=reverse))

    @classmethod
    def by_id(cls, *ids, reverse: bool = False) -> "TaskSelector":
        """Select rows whose 'id' column matches any of the given values.

        IDs are coerced to match the column's dtype, so passing either
        "012003030200" or 12003030200 both work when the column is int64.
        """
        def resolve(df: pd.DataFrame) -> list[int]:
            col = df["id"]
            try:
                coerced = {col.dtype.type(i) for i in ids}
            except (ValueError, TypeError):
                coerced = set(ids)
            mask = col.isin(coerced)
            return df[mask].index.tolist()
        return cls(resolve, reverse=reverse,
                   description=cls._describe_call("by_id", *ids, reverse=reverse))

    @classmethod
    def by_field(cls, field: str, value, reverse: bool = False) -> "TaskSelector":
        """Select all rows where *field* equals *value* (scalar columns)."""
        def resolve(df: pd.DataFrame) -> list[int]:
            return df[df[field] == value].index.tolist()
        return cls(resolve, reverse=reverse,
                   description=cls._describe_call("by_field", field, value, reverse=reverse))

    @classmethod
    def by_field_contains(cls, field: str, value, reverse: bool = False) -> "TaskSelector":
        """Select all rows where *field* is a list that contains *value*."""
        def resolve(df: pd.DataFrame) -> list[int]:
            mask = df[field].apply(lambda cell: value in cell if isinstance(cell, list) else cell == value)
            return df[mask].index.tolist()
        return cls(resolve, reverse=reverse,
                   description=cls._describe_call("by_field_contains", field, value, reverse=reverse))

    @classmethod
    def by_instr_lang(cls, *langs: str, reverse: bool = False) -> "TaskSelector":
        """Select all rows whose 'instr_lang' matches any of the given language+script
        tags, e.g. by_instr_lang("deu_Latn") or by_instr_lang("eng_Latn", "cmn_Hans").

        See translation_llm/instr_lang_metadata.json for the available tags
        (id_prefix '01'=eng_Latn, '02'=deu_Latn, '03'=cmn_Hans, '04'-'08'=Taiwanese variants)."""
        def resolve(df: pd.DataFrame) -> list[int]:
            return df[df["instr_lang"].isin(langs)].index.tolist()
        return cls(resolve, reverse=reverse,
                   description=cls._describe_call("by_instr_lang", *langs, reverse=reverse))

    @classmethod
    def by_year(cls, year_start: int, year_end: int | None = None,
                instr_lang: str | None = None, reverse: bool = False) -> "TaskSelector":
        """Select problems by IOL year, optionally narrowed to a single instruction
        language. Pass one year for a single year, two for a range.

        The year occupies a fixed position in `id` (digits 3-6, e.g. "2003" in
        "012003030200") regardless of which language the instructions are in
        (digits 1-2 are the language's id_prefix -- '01'=English, '02'=German,
        etc., see instr_lang_metadata.json). Extracting it positionally -- rather
        than building a hardcoded "01..." id range like the old implementation did
        -- means this selects matching years across ALL instruction languages by
        default, not just English. Pass instr_lang="deu_Latn" (etc.) to restrict
        to one language specifically.

        Examples:
            TaskSelector.by_year(2023)                                  # any language, year 2023
            TaskSelector.by_year(2003, 2015)                            # any language, 2003-2015
            TaskSelector.by_year(2003, 2015, instr_lang="deu_Latn")     # German only, 2003-2015
        """
        resolved_end = year_start if year_end is None else year_end
        desc_args = (year_start,) if year_end is None else (year_start, year_end)

        def resolve(df: pd.DataFrame) -> list[int]:
            ids = df["id"].astype(str).str.zfill(12)
            years = ids.str[2:6].astype(int)
            mask = (years >= year_start) & (years <= resolved_end)
            if instr_lang is not None:
                mask &= (df["instr_lang"] == instr_lang)
            return df[mask].index.tolist()

        return cls(resolve, reverse=reverse,
                   description=cls._describe_call("by_year", *desc_args, instr_lang=instr_lang, reverse=reverse))

    @classmethod
    def by_id_range(cls, id_start, id_end, reverse: bool = False) -> "TaskSelector":
        """Select all rows whose 'id' falls within [id_start, id_end] (inclusive)."""
        def resolve(df: pd.DataFrame) -> list[int]:
            col = df["id"]
            try:
                lo = col.dtype.type(id_start)
                hi = col.dtype.type(id_end)
            except (ValueError, TypeError):
                lo, hi = id_start, id_end
            return df[(col >= lo) & (col <= hi)].index.tolist()
        return cls(resolve, reverse=reverse,
                   description=cls._describe_call("by_id_range", id_start, id_end, reverse=reverse))

    @classmethod
    def all(cls, instr_lang: str | None = None, reverse: bool = False) -> "TaskSelector":
        """Select every row in the dataset, optionally narrowed to a single
        instruction language (e.g. all(instr_lang="deu_Latn") for "all German
        problems"). Equivalent to by_instr_lang(instr_lang) when instr_lang is
        given, or to selecting every row when it's omitted."""
        def resolve(df: pd.DataFrame) -> list[int]:
            if instr_lang is None:
                return list(range(len(df)))
            return df[df["instr_lang"] == instr_lang].index.tolist()
        return cls(resolve, reverse=reverse,
                   description=cls._describe_call("all", instr_lang=instr_lang, reverse=reverse))
