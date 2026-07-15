from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea,
    QVBoxLayout, QWidget,
)

from lo_editor.utils import _norm_multi_all, _norm_multi_any


class AnswerGroupWidget(QWidget):
    """One answer group — sub-question for multi_all, answer option for multi_any."""

    def __init__(self, group_index: int, alternatives: list[str], on_change,
                 label_prefix: str = "Group for Item", parent=None):
        super().__init__(parent)
        self._on_change = on_change
        self._label_prefix = label_prefix
        self._lines: list[QLineEdit] = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(4, 4, 4, 4)
        outer.setSpacing(2)

        header = QHBoxLayout()
        self._label = QLabel(f"{label_prefix} {group_index + 1}:")
        _lbl_font = self._label.font(); _lbl_font.setBold(True); self._label.setFont(_lbl_font)
        header.addWidget(self._label)
        header.addStretch()

        add_btn = QPushButton("+ row")
        add_btn.setFixedWidth(50)
        add_btn.clicked.connect(lambda: self._add_line())
        header.addWidget(add_btn)

        rem_btn = QPushButton("- row")
        rem_btn.setFixedWidth(50)
        rem_btn.clicked.connect(self._remove_last_line)
        header.addWidget(rem_btn)

        outer.addLayout(header)

        self._lines_layout = QVBoxLayout()
        self._lines_layout.setSpacing(2)
        outer.addLayout(self._lines_layout)

        for alt in alternatives:
            self._add_line(alt)

        self.setObjectName("answerGroup")
        self.setStyleSheet("QWidget#answerGroup { border: 1px solid #ccc; border-radius: 4px; }")

    def set_index(self, idx: int, prefix: str = None):
        pfx = prefix if prefix is not None else self._label_prefix
        self._label_prefix = pfx
        self._label.setText(f"{pfx} {idx + 1}:")

    def apply_theme(self, dark: bool):
        border = "#555" if dark else "#ccc"
        self.setStyleSheet(f"QWidget#answerGroup {{ border: 1px solid {border}; border-radius: 4px; }}")

    def _add_line(self, text: str = ""):
        edit = QLineEdit(text)
        edit.textChanged.connect(self._on_change)
        self._lines.append(edit)
        self._lines_layout.addWidget(edit)
        self._on_change()

    def _remove_last_line(self):
        if self._lines:
            w = self._lines.pop()
            self._lines_layout.removeWidget(w)
            w.deleteLater()
            self._on_change()

    def get_alternatives(self) -> list[str]:
        return [e.text() for e in self._lines]


class AnswerAltWidget(QWidget):
    """One alternative within an OptionSet.
    Single line → bare string. Multiple lines → group (all must be provided together)."""

    def __init__(self, lines: list[str], on_change, parent=None):
        super().__init__(parent)
        self._on_change = on_change
        self._lines: list[QLineEdit] = []

        # [Group label (hidden)] | [lines VBox, stretch] | [+ −  horizontal, top-aligned]
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(4)

        self._group_label = QLabel("Group")
        lf = self._group_label.font(); lf.setItalic(True); self._group_label.setFont(lf)
        self._group_label.setVisible(False)
        outer.addWidget(self._group_label, 0, Qt.AlignmentFlag.AlignTop)

        self._lines_col = QVBoxLayout()
        self._lines_col.setSpacing(2)
        outer.addLayout(self._lines_col, 1)

        # Buttons side-by-side, pinned to top so they don't stretch with multi-line alts
        btn_row = QHBoxLayout()
        btn_row.setSpacing(2)
        btn_row.setContentsMargins(0, 0, 0, 0)
        add_btn = QPushButton("+")
        add_btn.setFixedSize(24, 24)
        add_btn.setToolTip("Add line to group")
        add_btn.clicked.connect(lambda: self._add_line())
        self._rem_btn = QPushButton("−")
        self._rem_btn.setFixedSize(24, 24)
        self._rem_btn.setToolTip("Remove last line from group")
        self._rem_btn.clicked.connect(self._remove_last_line)
        btn_row.addWidget(add_btn)
        btn_row.addWidget(self._rem_btn)
        outer.addLayout(btn_row, 0)  # no stretch; Qt aligns it to the top of the row

        for line in lines:
            self._add_line(line)

    def _update_state(self):
        n = len(self._lines)
        self._rem_btn.setEnabled(n > 1)
        self._group_label.setVisible(n > 1)

    def _add_line(self, text: str = ""):
        edit = QLineEdit(text)
        edit.textChanged.connect(self._on_change)
        self._lines.append(edit)
        self._lines_col.addWidget(edit)
        self._update_state()
        self._on_change()

    def _remove_last_line(self):
        if len(self._lines) > 1:
            w = self._lines.pop()
            self._lines_col.removeWidget(w)
            w.deleteLater()
            self._update_state()
            self._on_change()

    def get_value(self):
        """str if single line; list[str] if group."""
        texts = [e.text() for e in self._lines]
        return texts[0] if len(texts) == 1 else texts


class AnswerOptionSetWidget(QWidget):
    """One OptionSet in multi_any.
    ALL OptionSets must be answered; within each, ANY one alt earns credit.
    Each alt is an AnswerAltWidget — single string or a group of required strings."""

    def __init__(self, idx: int, alts: list, on_change, parent=None):
        super().__init__(parent)
        self._on_change = on_change
        self._alt_widgets: list[AnswerAltWidget] = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)
        outer.setSpacing(4)

        header = QHBoxLayout()
        self._label = QLabel(f"OptionSet for Item {idx + 1}:")
        f = self._label.font(); f.setBold(True); self._label.setFont(f)
        header.addWidget(self._label)
        header.addStretch()
        add_alt = QPushButton("+ alt")
        add_alt.setFixedWidth(50)
        add_alt.clicked.connect(lambda: self._add_alt())
        rem_alt = QPushButton("- alt")
        rem_alt.setFixedWidth(50)
        rem_alt.clicked.connect(self._remove_last_alt)
        header.addWidget(add_alt)
        header.addWidget(rem_alt)
        outer.addLayout(header)

        self._alts_layout = QVBoxLayout()
        self._alts_layout.setSpacing(4)
        self._alts_layout.setContentsMargins(16, 0, 0, 0)
        outer.addLayout(self._alts_layout)

        for alt in alts:
            lines = [alt] if isinstance(alt, str) else list(alt)
            self._add_alt(lines)

        self.setObjectName("answerOptionSet")
        self.setStyleSheet("QWidget#answerOptionSet { border: 1px solid #aaa; border-radius: 4px; }")

    def set_index(self, idx: int):
        self._label.setText(f"OptionSet {idx + 1}:")

    def apply_theme(self, dark: bool):
        border = "#666" if dark else "#aaa"
        self.setStyleSheet(f"QWidget#answerOptionSet {{ border: 1px solid {border}; border-radius: 4px; }}")

    def _add_alt(self, lines: list[str] = None):
        aw = AnswerAltWidget(lines or [""], self._on_change)
        self._alt_widgets.append(aw)
        self._alts_layout.addWidget(aw)
        self._on_change()

    def _remove_last_alt(self):
        if len(self._alt_widgets) > 1:
            w = self._alt_widgets.pop()
            self._alts_layout.removeWidget(w)
            w.deleteLater()
            self._on_change()

    def get_alts(self) -> list:
        return [aw.get_value() for aw in self._alt_widgets]


class AnswerEditor(QWidget):
    """Handles flat (single), grouped (multi_all), and optionset (multi_any) structures."""

    def __init__(self, on_change, parent=None):
        super().__init__(parent)
        self._on_change = on_change
        self._mode = "single"  # "single" | "multi_any" | "multi_all"
        self._dark = False
        self._flat_lines: list[QLineEdit] = []
        self._group_widgets: list[AnswerGroupWidget] = []
        self._optionset_widgets: list[AnswerOptionSetWidget] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)

        self._mode_label = QLabel()
        self._mode_label.setStyleSheet("color: #555; font-style: italic;")
        self._mode_label.setWordWrap(True)
        root.addWidget(self._mode_label)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._container = QWidget()
        self._content_layout = QVBoxLayout(self._container)
        self._content_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self._content_layout.setSpacing(4)
        self._scroll.setWidget(self._container)
        root.addWidget(self._scroll)

        toolbar = QHBoxLayout()
        self._add_btn = QPushButton("+ Add Row")
        self._add_btn.clicked.connect(self._add_item)
        toolbar.addWidget(self._add_btn)
        self._rem_btn = QPushButton("- Remove Last")
        self._rem_btn.clicked.connect(self._remove_last)
        toolbar.addWidget(self._rem_btn)
        toolbar.addStretch()
        root.addLayout(toolbar)

    # ── public API ────────────────────────────────────────────────────────────

    def set_answer(self, answer: list, eval_type: str):
        self._mode = eval_type
        self._update_mode_label(eval_type)
        self._clear_content()
        if self._mode == "single":
            self._build_flat([str(a) for a in answer])
        elif self._mode == "multi_all":
            self._build_groups(_norm_multi_all(answer))
        else:
            self._build_optionsets(_norm_multi_any(answer))
        self._update_toolbar()

    def get_answer(self) -> list:
        if self._mode == "single":
            return [e.text() for e in self._flat_lines]
        elif self._mode == "multi_all":
            return [g.get_alternatives() for g in self._group_widgets]
        else:  # multi_any: list of OptionSet; each OptionSet is list of (str | list[str])
            return [osw.get_alts() for osw in self._optionset_widgets]

    def apply_theme(self, dark: bool):
        self._dark = dark
        color = "#aaa" if dark else "#555"
        self._mode_label.setStyleSheet(f"color: {color}; font-style: italic;")
        for gw in self._group_widgets:
            gw.apply_theme(dark)
        for osw in self._optionset_widgets:
            osw.apply_theme(dark)

    def _has_lossy_content(self, new_mode: str) -> bool:
        """Return True if switching to new_mode would silently drop non-empty answer content."""
        if self._mode == new_mode:
            return False

        if self._mode == "multi_all" and new_mode == "single":
            # only the first alternative per group is kept
            return any(
                any(e.text().strip() for e in gw._lines[1:])
                for gw in self._group_widgets
            )

        if self._mode == "multi_any":
            if new_mode == "single":
                # only first alt's first line per optionset is kept
                for osw in self._optionset_widgets:
                    for aw in osw._alt_widgets[1:]:
                        if any(e.text().strip() for e in aw._lines):
                            return True
                    if osw._alt_widgets:
                        if any(e.text().strip() for e in osw._alt_widgets[0]._lines[1:]):
                            return True
                return False
            if new_mode == "multi_all":
                # grouped alts (multi-line) lose lines beyond the first
                for osw in self._optionset_widgets:
                    for aw in osw._alt_widgets:
                        if any(e.text().strip() for e in aw._lines[1:]):
                            return True
                return False

        return False

    def on_eval_type_changed(self, eval_type: str):
        if eval_type == self._mode:
            return

        # snapshot before clearing
        if self._mode == "single":
            snap_flat = [e.text() for e in self._flat_lines]
        elif self._mode == "multi_all":
            snap_groups = [g.get_alternatives() for g in self._group_widgets]
        else:
            snap_optionsets = [osw.get_alts() for osw in self._optionset_widgets]

        self._clear_content()

        if eval_type == "single":
            if self._mode == "multi_all":
                items = [g[0] if g else "" for g in snap_groups]
            else:  # multi_any: each optionset's first alt's first line → one flat row
                items = []
                for alts in snap_optionsets:
                    first = alts[0] if alts else ""
                    items.append(first if isinstance(first, str) else first[0] if first else "")
            self._build_flat(items or [""])
        elif eval_type == "multi_all":
            if self._mode == "single":
                groups = [[s] for s in snap_flat] or [[""]]
            else:  # multi_any: each optionset's simple alts become alternatives in one group
                groups = []
                for alts in snap_optionsets:
                    flat_alts = []
                    for a in alts:
                        if isinstance(a, str):
                            flat_alts.append(a)
                        else:
                            flat_alts.append(a[0] if a else "")
                    groups.append(flat_alts or [""])
            self._build_groups(groups or [[""]])
        else:  # multi_any
            if self._mode == "single":
                optionsets = [[s] for s in snap_flat] or [[""]]
            else:  # multi_all: each group's alts → one optionset's alts
                optionsets = [list(alts) for alts in snap_groups] or [[""]]
            self._build_optionsets(optionsets)

        self._mode = eval_type
        self._update_mode_label(eval_type)
        self._update_toolbar()
        self._on_change()

    # ── private helpers ───────────────────────────────────────────────────────

    def _update_mode_label(self, eval_type: str):
        if eval_type == "multi_all":
            self._mode_label.setText(
                "multi_all — each group is one item in the query; "
                "within a group all rows must be answered."
            )
        elif eval_type == "multi_any":
            self._mode_label.setText(
                "multi_any — an OptionSet corresponds to an item in the query; within each OptionSet any one alt earns credit. "
                "An alt with multiple lines (use + on the right) means all those lines must be provided together."
            )
        else:
            self._mode_label.setText("single — one answer string per row; each row is one item in the query.")

    def _update_toolbar(self):
        labels = {"single": "+ Add Row", "multi_any": "+ Add OptionSet", "multi_all": "+ Add Group"}
        self._add_btn.setText(labels[self._mode])

    def _clear_content(self):
        for w in self._flat_lines + self._group_widgets + self._optionset_widgets:
            self._content_layout.removeWidget(w)
            w.deleteLater()
        self._flat_lines.clear()
        self._group_widgets.clear()
        self._optionset_widgets.clear()

    def _build_flat(self, items: list[str]):
        for text in items:
            edit = QLineEdit(text)
            edit.textChanged.connect(self._on_change)
            self._flat_lines.append(edit)
            self._content_layout.addWidget(edit)

    def _build_groups(self, groups: list[list[str]]):
        for alts in groups:
            self._add_group(alts)

    def _build_optionsets(self, optionsets: list[list]):
        for alts in optionsets:
            self._add_optionset(alts)

    def _add_group(self, alternatives: list[str] = None):
        idx = len(self._group_widgets)
        gw = AnswerGroupWidget(idx, alternatives or [""], self._on_change, label_prefix="Group")
        gw.apply_theme(self._dark)
        self._group_widgets.append(gw)
        self._content_layout.addWidget(gw)

    def _add_optionset(self, alts: list = None):
        idx = len(self._optionset_widgets)
        osw = AnswerOptionSetWidget(idx, alts or [""], self._on_change)
        osw.apply_theme(self._dark)
        self._optionset_widgets.append(osw)
        self._content_layout.addWidget(osw)

    def _add_item(self):
        if self._mode == "single":
            edit = QLineEdit()
            edit.textChanged.connect(self._on_change)
            self._flat_lines.append(edit)
            self._content_layout.addWidget(edit)
        elif self._mode == "multi_all":
            self._add_group()
        else:
            self._add_optionset()
        self._on_change()

    def _remove_last(self):
        if self._mode == "single" and self._flat_lines:
            w = self._flat_lines.pop()
        elif self._mode == "multi_all" and self._group_widgets:
            w = self._group_widgets.pop()
        elif self._mode == "multi_any" and self._optionset_widgets:
            w = self._optionset_widgets.pop()
        else:
            return
        self._content_layout.removeWidget(w)
        w.deleteLater()
        self._on_change()
