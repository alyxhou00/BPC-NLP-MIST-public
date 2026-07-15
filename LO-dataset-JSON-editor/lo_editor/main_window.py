import copy
import difflib
import json
from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtGui import (
    QBrush, QColor, QKeySequence, QShortcut, QTextBlockFormat, QTextCharFormat, QTextCursor,
)
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QPushButton,
    QSizePolicy, QSplitter, QStackedWidget, QStatusBar, QTabWidget, QVBoxLayout, QWidget,
)

from lo_editor import resources
from lo_editor.constants import ENGLISH_DIR, discover_datasets
from lo_editor.tabs import AnswerTab, ContextTab, ExplanationTab, FootnoteTab, OverviewTab, QueryTab
from lo_editor.theme import build_dark_palette, dark_stylesheet, light_stylesheet
from lo_editor.utils import _set_bold


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self._current_path: Path | None = None
        self._current_data: dict | None = None
        self._dirty = False
        self._all_files: list[Path] = []
        self._eng_data: dict | None = None
        self._saved_localized: dict | None = None
        # Index of the currently-selected dataset combo entry; used to revert
        # the combo selection if the user cancels an unsaved-changes prompt
        # when switching datasets.
        self._current_dataset_index = 0

        self.setWindowTitle("IOL Dataset Editor")
        self.resize(1200, 800)

        self._build_ui()
        self._load_file_list()

        QShortcut(QKeySequence("Ctrl+S"), self).activated.connect(self._save_current)

    def _build_ui(self):
        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.setCentralWidget(splitter)

        # ── Left panel ──────────────────────────────────────────────────────
        left = QWidget()
        left.setMinimumWidth(200)
        left.setMaximumWidth(280)
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(4, 4, 4, 4)

        self._count_label = QLabel("IOL Problems")
        _set_bold(self._count_label)
        left_layout.addWidget(self._count_label)

        self._dataset_combo = QComboBox()
        self._dataset_combo.currentIndexChanged.connect(self._on_dataset_changed)
        left_layout.addWidget(self._dataset_combo)

        self._filter_edit = QLineEdit()
        self._filter_edit.setPlaceholderText("Filter files...")
        self._filter_edit.textChanged.connect(self._apply_filter)
        left_layout.addWidget(self._filter_edit)

        self._file_list = QListWidget()
        self._file_list.currentItemChanged.connect(self._on_file_selected)
        left_layout.addWidget(self._file_list)

        refresh_btn = QPushButton("Refresh file list")
        refresh_btn.clicked.connect(self._refresh_files)
        left_layout.addWidget(refresh_btn)

        save_btn = QPushButton("Save  (Ctrl+S)")
        save_btn.clicked.connect(self._save_current)
        left_layout.addWidget(save_btn)

        export_btn = QPushButton("Export dataset → JSONL")
        export_btn.clicked.connect(self._export_jsonl)
        left_layout.addWidget(export_btn)

        self._dark_mode = False
        self._light_palette = QApplication.instance().palette()
        self._dark_btn = QPushButton("Toggle to Dark mode")
        self._dark_btn.clicked.connect(self._toggle_dark_mode)
        left_layout.addWidget(self._dark_btn)

        splitter.addWidget(left)

        # ── Right panel (tabs) ──────────────────────────────────────────────
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 4, 0, 0)
        right_layout.setSpacing(2)

        self._file_label = QLabel("No file open")
        self._file_label.setContentsMargins(6, 0, 0, 0)
        f = self._file_label.font(); f.setBold(True); self._file_label.setFont(f)
        right_layout.addWidget(self._file_label)

        self._stack = QStackedWidget()

        self._placeholder = QLabel("Select a file from the left panel to begin editing.")
        self._placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._placeholder.setStyleSheet("color: #888; font-style: italic;")
        self._stack.addWidget(self._placeholder)   # index 0 — no file open

        self._tabs = QTabWidget()
        self._eng_toggle = QCheckBox("Diff vs English")
        self._eng_toggle.setVisible(False)
        self._eng_toggle.stateChanged.connect(self._on_eng_toggle)
        self._tabs.setCornerWidget(self._eng_toggle, Qt.Corner.TopRightCorner)
        self._stack.addWidget(self._tabs)    # index 1 — file loaded

        right_layout.addWidget(self._stack)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)

        self._overview_tab = OverviewTab()
        self._context_tab = ContextTab()
        self._query_tab = QueryTab()
        self._footnote_tab = FootnoteTab()
        self._answer_tab = AnswerTab(
            self._overview_tab.eval_type_combo, self._mark_dirty
        )
        self._explanation_tab = ExplanationTab()

        self._tabs.addTab(self._overview_tab, "Overview")
        self._tabs.addTab(self._context_tab, "Context")
        self._tabs.addTab(self._query_tab, "Query")
        self._tabs.addTab(self._footnote_tab, "Footnote")
        self._tabs.addTab(self._answer_tab, "Answer")
        self._tabs.addTab(self._explanation_tab, "Explanation")

        self._overview_tab.connect_dirty(self._mark_dirty)
        self._context_tab.connect_dirty(self._mark_dirty)
        self._query_tab.connect_dirty(self._mark_dirty)
        self._footnote_tab.connect_dirty(self._mark_dirty)
        self._explanation_tab.connect_dirty(self._mark_dirty)

        self.setStatusBar(QStatusBar())

    # ── File list ───────────────────────────────────────────────────────────

    def _load_file_list(self):
        self._datasets = discover_datasets()
        self._dataset_combo.blockSignals(True)
        self._dataset_combo.clear()
        for label, _ in self._datasets:
            self._dataset_combo.addItem(label)
        self._dataset_combo.blockSignals(False)
        self._on_dataset_changed(0)

    def _refresh_files(self):
        """Re-scan the dataset folders on disk and refresh the dataset combo
        and file list, preserving the current dataset/file/filter selection
        where possible. Does not touch the currently-open file's content, so
        unsaved edits are left untouched."""
        current_label = self._dataset_combo.currentText()
        current_file = self._current_path

        self._datasets = discover_datasets()
        labels = [label for label, _ in self._datasets]
        new_index = labels.index(current_label) if current_label in labels else 0

        self._dataset_combo.blockSignals(True)
        self._dataset_combo.clear()
        for label in labels:
            self._dataset_combo.addItem(label)
        if self._datasets:
            self._dataset_combo.setCurrentIndex(new_index)
        self._dataset_combo.blockSignals(False)

        self._current_dataset_index = new_index
        _, files = self._datasets[new_index] if self._datasets else ("", [])
        self._all_files = files
        self._count_label.setText(f"IOL Problems ({len(files)} files)")
        self._apply_filter(self._filter_edit.text())

        if current_file is not None:
            for i in range(self._file_list.count()):
                item = self._file_list.item(i)
                if item.data(Qt.ItemDataRole.UserRole) == current_file:
                    self._file_list.setCurrentItem(item)
                    break

        self.statusBar().showMessage("File list refreshed")

    def _on_dataset_changed(self, index: int):
        if not self._datasets:
            return

        if self._dirty:
            reply = QMessageBox.question(
                self, "Unsaved changes",
                f"Save changes to {self._current_path.name if self._current_path else ''}?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No | QMessageBox.StandardButton.Cancel,
            )
            if reply == QMessageBox.StandardButton.Cancel:
                self._dataset_combo.blockSignals(True)
                self._dataset_combo.setCurrentIndex(self._current_dataset_index)
                self._dataset_combo.blockSignals(False)
                return
            if reply == QMessageBox.StandardButton.Yes:
                self._save_current()

        self._current_dataset_index = index
        _, files = self._datasets[index]
        self._all_files = files
        self._filter_edit.clear()
        self._count_label.setText(f"IOL Problems ({len(files)} files)")
        # Switching datasets can change the content language (e.g. "Localized:
        # zh" -> "Localized: de"); close the currently-open file so its content
        # *and* its script-specific font (see resources.font_for_lang) don't
        # linger in the editor tabs until the user picks a new file.
        self._close_current_file()
        self._populate_list(files)

    def _close_current_file(self):
        """Reset the editor pane to its empty/placeholder state."""
        if self._eng_toggle.isChecked():
            self._eng_toggle.setChecked(False)
        self._eng_toggle.setVisible(False)
        self._eng_data = None
        self._saved_localized = None

        self._current_path = None
        self._current_data = None
        self._dirty = False
        self._stack.setCurrentIndex(0)
        self._file_label.setText("No file open")
        self.setWindowTitle("IOL Dataset Editor")

        # Reset the script-specific font (see resources.font_for_lang) so a `zh`
        # file's Simplified-Chinese font doesn't linger in the now-empty editor tabs.
        default_font = resources.font_for_lang(None)
        for tab in (self._context_tab, self._query_tab, self._footnote_tab, self._explanation_tab):
            tab.editor.setFont(default_font)

    def _populate_list(self, files: list[Path]):
        self._file_list.blockSignals(True)
        self._file_list.clear()
        for f in files:
            item = QListWidgetItem(f.name)
            item.setData(Qt.ItemDataRole.UserRole, f)
            self._file_list.addItem(item)
        self._file_list.blockSignals(False)

    def _apply_filter(self, text: str):
        text = text.lower()
        filtered = [f for f in self._all_files if text in f.name.lower()]
        self._populate_list(filtered)

    # ── File selection / loading ────────────────────────────────────────────

    def _on_file_selected(self, current, previous):
        if current is None:
            return
        path: Path = current.data(Qt.ItemDataRole.UserRole)
        if path == self._current_path:
            return

        if self._dirty:
            reply = QMessageBox.question(
                self, "Unsaved changes",
                f"Save changes to {self._current_path.name if self._current_path else ''}?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No | QMessageBox.StandardButton.Cancel,
            )
            if reply == QMessageBox.StandardButton.Cancel:
                self._file_list.blockSignals(True)
                self._file_list.setCurrentItem(previous)
                self._file_list.blockSignals(False)
                return
            if reply == QMessageBox.StandardButton.Yes:
                self._save_current()

        self._load_data(path)

    def _load_data(self, path: Path):
        # Reset English preview before loading a new file.
        # Let the signal fire so _on_eng_toggle clears diff formatting via cursor.
        if self._eng_toggle.isChecked():
            self._eng_toggle.setChecked(False)
        self._eng_toggle.setVisible(False)
        self._eng_data = None
        self._saved_localized = None

        with open(path, encoding="utf-8") as f:
            data = json.load(f)

        self._current_path = path
        self._current_data = copy.deepcopy(data)

        # Files are named "<id>_<lang>.json" for translated/localized datasets;
        # use the language suffix to pick a script-appropriate font for the
        # text-edit tabs (e.g. render `zh` content with a Simplified-Chinese font).
        parts = path.stem.rsplit("_", 1)
        lang_code = parts[1] if len(parts) == 2 else None
        content_font = resources.font_for_lang(lang_code)
        for tab in (self._context_tab, self._query_tab, self._footnote_tab, self._explanation_tab):
            tab.editor.setFont(content_font)

        # Load overview first so eval_type combo is set before answer tab reads it.
        # Block signals on the combo so the answer-tab loss warning doesn't fire
        # for a programmatic file switch (only user-initiated combo changes should warn).
        self._overview_tab.eval_type_combo.blockSignals(True)
        self._overview_tab.load(data)
        self._overview_tab.eval_type_combo.blockSignals(False)
        self._context_tab.load(data)
        self._query_tab.load(data)
        self._footnote_tab.load(data)
        eval_type = self._overview_tab.eval_type_combo.currentText()
        self._answer_tab.load(data, eval_type)
        self._explanation_tab.load(data)

        self._dirty = False
        self._stack.setCurrentIndex(1)
        self._file_label.setText(path.name)
        self.setWindowTitle(f"IOL Dataset Editor — {path.name}")

        # Show toggle only for localized/translated files that have an English counterpart
        if len(parts) == 2:
            eng_path = ENGLISH_DIR / f"{parts[0]}.json"
            if eng_path.exists():
                try:
                    with open(eng_path, encoding="utf-8") as ef:
                        self._eng_data = json.load(ef)
                    self._eng_toggle.setVisible(True)
                except Exception:
                    pass

        self.statusBar().showMessage(f"Loaded {path.name}")

    # ── English preview toggle ───────────────────────────────────────────────

    def _on_eng_toggle(self, state: int):
        _TEXT_TABS = [
            (self._context_tab, "context"),
            (self._query_tab, "query"),
            (self._footnote_tab, "footnote"),
            (self._explanation_tab, "explanation"),
        ]
        if state:  # checked → show diff
            self._saved_localized = {field: tab.editor.toPlainText() for tab, field in _TEXT_TABS}
            for tab, field in _TEXT_TABS:
                tab.editor.blockSignals(True)
                self._apply_diff_to_editor(
                    tab.editor,
                    self._eng_data.get(field, ""),
                    self._saved_localized[field],
                )
                tab.editor.blockSignals(False)
        else:       # unchecked → restore localized content
            restore = self._saved_localized or {}
            for tab, field in _TEXT_TABS:
                tab.editor.blockSignals(True)
                tab.editor.setReadOnly(False)
                # setPlainText alone doesn't clear QTextBlockFormat backgrounds set by the
                # diff cursor; select the whole doc and wipe all formatting first.
                cursor = QTextCursor(tab.editor.document())
                cursor.select(QTextCursor.SelectionType.Document)
                cursor.setBlockFormat(QTextBlockFormat())
                cursor.setCharFormat(QTextCharFormat())
                cursor.removeSelectedText()
                char_fmt = QTextCharFormat()
                char_fmt.setFont(tab.editor.font())
                cursor.insertText(restore.get(field, self._current_data.get(field, "")), char_fmt)
                tab.editor.blockSignals(False)
            self._saved_localized = None

    def _apply_diff_to_editor(self, editor, eng_text: str, loc_text: str):
        """Git-style diff with per-line and intra-line character highlights."""
        dark = self._dark_mode
        add_line = QColor("#143d25") if dark else QColor("#d4ffd4")
        rem_line = QColor("#4a1420") if dark else QColor("#ffd4d4")
        add_char = QColor("#1f6b3a") if dark else QColor("#b0ecb0")
        rem_char = QColor("#7a2030") if dark else QColor("#ffb0b0")

        raw = [l for l in difflib.ndiff(eng_text.splitlines(), loc_text.splitlines())
               if l[:2] != "? "]

        editor.clear()
        cursor = QTextCursor(editor.document())
        font = editor.font()
        first = [True]

        def begin_block(bg):
            bfmt = QTextBlockFormat()
            if bg:
                bfmt.setBackground(QBrush(bg))
            if first[0]:
                cursor.setBlockFormat(bfmt)
                first[0] = False
            else:
                cursor.insertBlock(bfmt)

        def span(text, bg):
            cfmt = QTextCharFormat()
            cfmt.setFont(font)
            if bg:
                cfmt.setBackground(QBrush(bg))
            cursor.insertText(text, cfmt)

        def intraline(text, line_bg, char_bg, partner, marker):
            begin_block(line_bg)
            if not partner:
                span(text + " " + marker, line_bg)
                return
            # a=partner/b=text for "+" (highlight new chars); swap for "-"
            a, b = (partner, text) if marker == "+" else (text, partner)
            for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
                if marker == "+":
                    if op == "equal":
                        span(b[j1:j2], line_bg)
                    elif op in ("insert", "replace"):
                        span(b[j1:j2], char_bg)
                else:
                    if op == "equal":
                        span(a[i1:i2], line_bg)
                    elif op in ("delete", "replace"):
                        span(a[i1:i2], char_bg)
            span(" " + marker, line_bg)

        i = 0
        while i < len(raw):
            tag, text = raw[i][:2], raw[i][2:]
            if tag == "- ":
                rem, add = [], []
                while i < len(raw) and raw[i][:2] == "- ":
                    rem.append(raw[i][2:]); i += 1
                while i < len(raw) and raw[i][:2] == "+ ":
                    add.append(raw[i][2:]); i += 1
                for j, r in enumerate(rem):
                    intraline(r, rem_line, rem_char, add[j] if j < len(add) else None, "-")
                for j, a in enumerate(add):
                    intraline(a, add_line, add_char, rem[j] if j < len(rem) else None, "+")
            elif tag == "+ ":
                intraline(text, add_line, add_char, None, "+")
                i += 1
            else:
                begin_block(None)
                span(text, None)
                i += 1

        editor.setReadOnly(True)

    # ── Saving ──────────────────────────────────────────────────────────────

    def _save_current(self):
        if self._current_path is None:
            return
        if self._eng_toggle.isChecked():
            self.statusBar().showMessage("Uncheck 'Show English' before saving.")
            return
        data = copy.deepcopy(self._current_data)
        self._overview_tab.save_into(data)
        self._context_tab.save_into(data)
        self._query_tab.save_into(data)
        self._footnote_tab.save_into(data)
        self._answer_tab.save_into(data)
        self._explanation_tab.save_into(data)

        with open(self._current_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

        self._current_data = copy.deepcopy(data)
        self._dirty = False
        self.setWindowTitle(f"IOL Dataset Editor — {self._current_path.name}")
        self.statusBar().showMessage(f"Saved {self._current_path.name}")

    # ── JSONL export ─────────────────────────────────────────────────────────

    def _export_jsonl(self):
        if not self._datasets:
            return
        label, files = self._datasets[self._dataset_combo.currentIndex()]
        if not files:
            QMessageBox.warning(self, "Export", "No files in the current dataset.")
            return

        safe_label = label.replace(":", "").replace(" ", "_").replace("(", "").replace(")", "").lower()
        default_path = files[0].parent.parent / f"dataset_extended_{safe_label}.jsonl"

        dest, _ = QFileDialog.getSaveFileName(
            self, "Export JSONL", str(default_path), "JSONL files (*.jsonl);;All files (*)"
        )
        if not dest:
            return
        out_path = Path(dest)

        written = 0
        with out_path.open("w", encoding="utf-8") as out:
            for p in sorted(files):
                obj = json.loads(p.read_text(encoding="utf-8"))
                out.write(json.dumps(obj, ensure_ascii=False) + "\n")
                written += 1

        self.statusBar().showMessage(f"Exported {written} records → {out_path.name}")
        QMessageBox.information(
            self, "Export complete",
            f"Wrote {written} records to:\n{out_path}",
        )

    # ── Dark mode ────────────────────────────────────────────────────────────

    def _toggle_dark_mode(self):
        self._dark_mode = not self._dark_mode
        app = QApplication.instance()
        if self._dark_mode:
            app.setPalette(build_dark_palette())
            app.setStyleSheet(dark_stylesheet())
            self._placeholder.setStyleSheet("color: #666; font-style: italic;")
            self._dark_btn.setText("Toggle to Light mode")
        else:
            app.setPalette(self._light_palette)
            app.setStyleSheet(light_stylesheet())
            self._placeholder.setStyleSheet("color: #888; font-style: italic;")
            self._dark_btn.setText("Toggle to Dark mode")
        self._overview_tab.apply_theme(self._dark_mode)
        self._answer_tab.answer_editor.apply_theme(self._dark_mode)

    # ── Dirty tracking ──────────────────────────────────────────────────────

    def _mark_dirty(self, *_):
        if not self._dirty and self._current_path is not None:
            self._dirty = True
            self.setWindowTitle(f"IOL Dataset Editor — *{self._current_path.name}")
