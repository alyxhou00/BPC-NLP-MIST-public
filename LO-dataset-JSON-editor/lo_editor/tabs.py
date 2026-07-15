from PyQt6.QtCore import QPointF, Qt
from PyQt6.QtGui import QColor, QPainter
from PyQt6.QtWidgets import (
    QCheckBox, QComboBox, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMessageBox, QPushButton, QTextEdit, QVBoxLayout, QWidget,
)

from lo_editor import resources
from lo_editor.answer_widgets import AnswerEditor
from lo_editor.constants import (
    EVAL_TYPES, PROBLEM_CATEGORIES, TASK_TYPES, TRANSLATION_DIRECTIONS,
    TRANSLATION_ORDERINGS,
)
from lo_editor.utils import _set_combo


class StringListEditor(QWidget):
    """Compact editable list of strings — add/remove rows, at least one kept."""

    def __init__(self, on_change, parent=None):
        super().__init__(parent)
        self._on_change = on_change
        self._lines: list[QLineEdit] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(2)

        self._lines_layout = QVBoxLayout()
        self._lines_layout.setSpacing(2)
        root.addLayout(self._lines_layout)

        btn_row = QHBoxLayout()
        add_btn = QPushButton("+")
        add_btn.setFixedWidth(28)
        add_btn.clicked.connect(lambda: self._add_line())
        self._rem_btn = QPushButton("−")
        self._rem_btn.setFixedWidth(28)
        self._rem_btn.clicked.connect(self._remove_last)
        btn_row.addWidget(add_btn)
        btn_row.addWidget(self._rem_btn)
        btn_row.addStretch()
        root.addLayout(btn_row)

    def set_items(self, items: list[str]):
        for w in self._lines:
            self._lines_layout.removeWidget(w)
            w.deleteLater()
        self._lines.clear()
        for item in (items or [""]):
            self._add_line(item)
        self._update_rem_btn()

    def get_items(self) -> list[str]:
        return [e.text().strip() for e in self._lines if e.text().strip()]

    def _update_rem_btn(self):
        self._rem_btn.setEnabled(len(self._lines) > 1)

    def _add_line(self, text: str = ""):
        edit = QLineEdit(text)
        edit.textChanged.connect(self._on_change)
        self._lines.append(edit)
        self._lines_layout.addWidget(edit)
        self._update_rem_btn()

    def _remove_last(self):
        if len(self._lines) > 1:
            w = self._lines.pop()
            self._lines_layout.removeWidget(w)
            w.deleteLater()
            self._update_rem_btn()
            self._on_change()


class OrderedCategoryList(QListWidget):
    """Checkable list for problem_category that preserves check order.

    Items are checked in any order; rank numbers reflect the sequence they were
    checked. Unchecking an item removes it from the order and renumbers the rest.
    Loading a saved list restores the stored order.
    """

    def __init__(self, categories: list[str], on_change, parent=None):
        super().__init__(parent)
        self._on_change = on_change
        self._categories = categories
        self._order: list[str] = []

        for cat in categories:
            item = QListWidgetItem(cat)
            item.setData(Qt.ItemDataRole.UserRole, cat)
            item.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            item.setCheckState(Qt.CheckState.Unchecked)
            self.addItem(item)

        self.itemChanged.connect(self._on_item_changed)

    def _on_item_changed(self, item: QListWidgetItem):
        cat = item.data(Qt.ItemDataRole.UserRole)
        if item.checkState() == Qt.CheckState.Checked:
            if cat not in self._order:
                self._order.append(cat)
        else:
            if cat in self._order:
                self._order.remove(cat)
        self._refresh_labels()
        self._on_change()

    def _refresh_labels(self):
        self.blockSignals(True)
        rank_map = {cat: i + 1 for i, cat in enumerate(self._order)}
        for i in range(self.count()):
            it = self.item(i)
            cat = it.data(Qt.ItemDataRole.UserRole)
            rank = rank_map.get(cat)
            it.setText(f"{rank}. {cat}" if rank else cat)
        self.blockSignals(False)

    def load(self, ordered_cats: list[str]):
        self.blockSignals(True)
        self._order = list(ordered_cats)
        checked = set(ordered_cats)
        for i in range(self.count()):
            it = self.item(i)
            cat = it.data(Qt.ItemDataRole.UserRole)
            it.setCheckState(Qt.CheckState.Checked if cat in checked else Qt.CheckState.Unchecked)
        self.blockSignals(False)
        self._refresh_labels()

    def get_ordered(self) -> list[str]:
        return list(self._order)


class OverviewTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        layout.setSpacing(8)

        def row(label, widget, label_align=Qt.AlignmentFlag.AlignVCenter):
            h = QHBoxLayout()
            lbl = QLabel(label)
            lbl.setFixedWidth(160)
            h.addWidget(lbl, 0, label_align)
            h.addWidget(widget)
            layout.addLayout(h)

        self._dark = False
        self._dirty_cb = lambda: None

        self.id_edit = QLineEdit()
        row("id", self.id_edit)

        self.work_lang_edit = QLineEdit()
        row("work_lang", self.work_lang_edit)

        self.instr_lang_edit = QLineEdit()
        row("instr_lang", self.instr_lang_edit)

        self.task_lang_editor = StringListEditor(lambda: self._dirty_cb())
        row("task_lang", self.task_lang_editor, Qt.AlignmentFlag.AlignTop)

        self.task_type_combo = QComboBox()
        self.task_type_combo.addItems(TASK_TYPES)
        row("task_type", self.task_type_combo)

        self.eval_type_combo = QComboBox()
        self.eval_type_combo.addItems(EVAL_TYPES)
        row("eval_type", self.eval_type_combo)

        self.translation_ordering_combo = QComboBox()
        self.translation_ordering_combo.addItems(TRANSLATION_ORDERINGS)
        row("translation_ordering", self.translation_ordering_combo)

        self.translation_direction_combo = QComboBox()
        self.translation_direction_combo.addItems(TRANSLATION_DIRECTIONS)
        row("translation_direction", self.translation_direction_combo)

        self.category_list = OrderedCategoryList(PROBLEM_CATEGORIES, lambda: self._dirty_cb())
        self.category_list.setFixedHeight(
            self.category_list.sizeHintForRow(0) * self.category_list.count()
            + 2 * self.category_list.frameWidth()
        )
        row("problem_category:", self.category_list)

        layout.addStretch()
        lock_row = QHBoxLayout()
        lock_row.addStretch()
        self._lock_cb = QCheckBox("Lock id / work_lang / instr_lang")
        self._lock_cb.setChecked(True)
        self._lock_cb.stateChanged.connect(lambda _: self._apply_lock_style())
        lock_row.addWidget(self._lock_cb)
        layout.addLayout(lock_row)

        self._apply_lock_style()

    def set_locked(self, locked: bool):
        self._lock_cb.setChecked(locked)

    def apply_theme(self, dark: bool):
        self._dark = dark
        self._apply_lock_style()

    def _apply_lock_style(self):
        locked = self._lock_cb.isChecked()
        self.id_edit.setReadOnly(locked)
        self.work_lang_edit.setReadOnly(locked)
        self.instr_lang_edit.setReadOnly(locked)
        if locked:
            style = "background: #3a3a3a; color: #aaa;" if self._dark else "background: #f0f0f0;"
        else:
            style = ""
        self.id_edit.setStyleSheet(style)
        self.work_lang_edit.setStyleSheet(style)
        self.instr_lang_edit.setStyleSheet(style)

    def load(self, data: dict):
        self.id_edit.setText(data.get("id", ""))
        self.work_lang_edit.setText(data.get("work_lang", ""))
        self.instr_lang_edit.setText(data.get("instr_lang", ""))
        self.task_lang_editor.set_items(data.get("task_lang", [""]))
        _set_combo(self.task_type_combo, data.get("task_type", ""))
        _set_combo(self.eval_type_combo, data.get("eval_type", "single"))
        _set_combo(self.translation_ordering_combo, data.get("translation_ordering", ""))
        _set_combo(self.translation_direction_combo, data.get("translation_direction", "n/a"))
        self.category_list.load(data.get("problem_category", []))

    def save_into(self, data: dict):
        data["task_lang"] = self.task_lang_editor.get_items() or [""]
        data["task_type"] = self.task_type_combo.currentText()
        data["eval_type"] = self.eval_type_combo.currentText()
        data["translation_ordering"] = self.translation_ordering_combo.currentText()
        data["translation_direction"] = self.translation_direction_combo.currentText()
        data["problem_category"] = self.category_list.get_ordered()

    def connect_dirty(self, slot):
        self._dirty_cb = slot
        self.task_type_combo.currentIndexChanged.connect(slot)
        self.eval_type_combo.currentIndexChanged.connect(slot)
        self.translation_ordering_combo.currentIndexChanged.connect(slot)
        self.translation_direction_combo.currentIndexChanged.connect(slot)


# Separates per-variant sections when a context/query/footnote field is shown
# as a dict (see `_load_text_or_dict`). A horizontal rule on its own line --
# extremely unlikely to ever occur inside translated text -- so splitting back
# apart on save is unambiguous even if a fragment itself contains blank lines.
_DICT_FIELD_SEPARATOR = "\n\n" + "─" * 40 + "\n\n"


def _load_text_or_dict(editor: "QTextEdit", value):
    """Load a context/query/footnote-style field into a plain-text editor.

    Normally these fields hold a plain string. Some files -- e.g. the
    "*_nan-editing.json" drafts produced by the Taiwanese localization
    pipeline's editing stage -- instead store an OBJECT keyed by script
    variant for these fields, e.g.:

        {"全漢": "...", "漢羅": "...", "POJ": "...", "TL": "..."}

    (holding only the translated instruction-text fragment for that field, to
    be reviewed/corrected by hand before the pipeline composes the full JSON).
    There's no dedicated widget for that shape, so show/edit it here as plain,
    human-readable text -- one section per variant, formatted as

        <variant>:
        <fragment text, with embedded "\\n" shown as REAL line breaks>

    (note the line break right after the colon, so the fragment starts on its
    own line rather than running on after the key) and separated by a
    horizontal-rule line for clarity. `_save_text_or_dict` reverses this back
    into an object on save.

    Returns the dict's keys in their original order (so the caller can pass
    them back to `_save_text_or_dict` to losslessly reconstruct the object),
    or None if `value` was a plain string.
    """
    if isinstance(value, dict):
        keys = list(value.keys())
        editor.setPlainText(_DICT_FIELD_SEPARATOR.join(f"{k}:\n{value[k]}" for k in keys))
        return keys
    editor.setPlainText(value or "")
    return None


def _save_text_or_dict(editor: "QTextEdit", data: dict, field: str, dict_keys):
    """Inverse of `_load_text_or_dict`: write the editor's text back into
    `data[field]`.

    If the field was loaded as a plain string (`dict_keys is None`), it's
    saved back as plain text, same as always. If it was loaded as an object
    (`dict_keys` holds its original key order), the per-variant sections are
    split back apart on the horizontal-rule separators and each section's
    "<variant>:\\n" header is stripped back off, reconstructing the object with
    real newlines restored as "\\n" escapes (handled automatically by
    `json.dump` later -- the in-memory string itself just contains "\\n"
    characters either way).

    Shows a warning and leaves the field untouched -- rather than silently
    corrupting the file -- if the edited text no longer splits into exactly
    the expected variant sections (e.g. a separator line or a "<variant>:"
    header was accidentally edited or removed).
    """
    text = editor.toPlainText()
    if dict_keys is None:
        data[field] = text
        return

    sections = text.split(_DICT_FIELD_SEPARATOR)
    if len(sections) != len(dict_keys):
        QMessageBox.warning(
            editor.window(), "Could not parse variant sections",
            f'The "{field}" field was loaded as {len(dict_keys)} variant '
            f"sections separated by a horizontal-rule line, but {len(sections)} "
            "section(s) were found while saving.\n\n"
            "Please don't add, remove, or edit the horizontal-rule separator "
            "lines -- only the translated text underneath each \"<variant>:\" "
            "header. The previous value has been kept for now."
        )
        return

    result = {}
    for key, section in zip(dict_keys, sections):
        prefix = f"{key}:\n"
        if not section.startswith(prefix):
            QMessageBox.warning(
                editor.window(), "Could not parse variant sections",
                f'Expected this section of the "{field}" field to start with '
                f'"{key}:" on its own line, followed by the translated text on '
                f"the next line, but found:\n\n{section[:80]!r}…\n\n"
                "Please don't rename or remove the \"<variant>:\" header lines "
                "-- only edit the translated text beneath each one. The "
                "previous value has been kept for now."
            )
            return
        result[key] = section[len(prefix):]
    data[field] = result


class PilcrowTextEdit(QTextEdit):
    """QTextEdit that draws muted-grey ¶ marks at each paragraph end."""

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self.viewport())
        painter.setPen(QColor(160, 160, 160))
        painter.setFont(self.font())
        doc = self.document()
        doc_layout = doc.documentLayout()
        ox = -self.horizontalScrollBar().value()
        oy = -self.verticalScrollBar().value()
        block = doc.begin()
        while block.isValid():
            bgeom = doc_layout.blockBoundingRect(block)
            blayout = block.layout()
            if blayout is not None and blayout.lineCount() > 0:
                line = blayout.lineAt(blayout.lineCount() - 1)
                x = bgeom.x() + line.x() + line.naturalTextWidth() + ox + 2
                y = bgeom.y() + line.y() + line.ascent() + oy
                painter.drawText(QPointF(x, y), "↵")
            block = block.next()
        painter.end()


class ContextTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        self.editor = PilcrowTextEdit()
        self.editor.setFont(resources._EDIT_FONT)
        layout.addWidget(self.editor)
        self._is_dict = False

    def load(self, data: dict):
        self._is_dict = _load_text_or_dict(self.editor, data.get("context", ""))

    def save_into(self, data: dict):
        _save_text_or_dict(self.editor, data, "context", self._is_dict)

    def connect_dirty(self, slot):
        self.editor.textChanged.connect(slot)


class QueryTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        self.editor = PilcrowTextEdit()
        self.editor.setFont(resources._EDIT_FONT)
        layout.addWidget(self.editor)
        self._is_dict = False

    def load(self, data: dict):
        self._is_dict = _load_text_or_dict(self.editor, data.get("query", ""))

    def save_into(self, data: dict):
        _save_text_or_dict(self.editor, data, "query", self._is_dict)

    def connect_dirty(self, slot):
        self.editor.textChanged.connect(slot)


class FootnoteTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        self.editor = PilcrowTextEdit()
        self.editor.setFont(resources._EDIT_FONT)
        layout.addWidget(self.editor)
        self._is_dict = False

    def load(self, data: dict):
        self._is_dict = _load_text_or_dict(self.editor, data.get("footnote", ""))

    def save_into(self, data: dict):
        _save_text_or_dict(self.editor, data, "footnote", self._is_dict)

    def connect_dirty(self, slot):
        self.editor.textChanged.connect(slot)


class AnswerTab(QWidget):
    def __init__(self, eval_type_combo: QComboBox, on_change, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        self.answer_editor = AnswerEditor(on_change)
        layout.addWidget(self.answer_editor)
        self._eval_type_combo = eval_type_combo
        eval_type_combo.currentTextChanged.connect(self._on_eval_type_changed)

    def _on_eval_type_changed(self, new_eval_type: str):
        if self.answer_editor._has_lossy_content(new_eval_type):
            reply = QMessageBox.warning(
                self,
                "Answer data may be lost",
                "Switching eval_type will discard answer fields beyond the first in each "
                "Group/OptionSet.\n\nProceed anyway?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply == QMessageBox.StandardButton.No:
                self._eval_type_combo.blockSignals(True)
                self._eval_type_combo.setCurrentText(self.answer_editor._mode)
                self._eval_type_combo.blockSignals(False)
                return
        self.answer_editor.on_eval_type_changed(new_eval_type)

    def load(self, data: dict, eval_type: str):
        self.answer_editor.set_answer(data.get("answer", [""]), eval_type)

    def save_into(self, data: dict):
        data["answer"] = self.answer_editor.get_answer()


class ExplanationTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        self.editor = PilcrowTextEdit()
        self.editor.setFont(resources._EDIT_FONT)
        layout.addWidget(self.editor)

    def load(self, data: dict):
        self.editor.setPlainText(data.get("explanation", ""))

    def save_into(self, data: dict):
        data["explanation"] = self.editor.toPlainText()

    def connect_dirty(self, slot):
        self.editor.textChanged.connect(slot)
