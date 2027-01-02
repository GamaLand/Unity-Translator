import json
import os
import sys
from importlib.resources import files
from pathlib import Path
from time import monotonic
from typing import Any, cast
from uuid import uuid4

from PySide6.QtCore import QAbstractTableModel, Qt, QTimer, QUrl
from PySide6.QtGui import (
    QActionGroup,
    QDesktopServices,
    QFont,
    QFontDatabase,
    QKeySequence,
    QShortcut,
    QStandardItemModel,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QSpinBox,
    QSplitter,
    QStyle,
    QTableView,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from unitytranslator import __version__
from unitytranslator.application import LOCAL_REVIEW_IDENTITY, LOCAL_REVIEW_IDLE
from unitytranslator.diagnostics import Failure, describe
from unitytranslator.domain import DEFAULT_ADDRESS, DEFAULT_CONTEXT_TOKENS
from unitytranslator.jobs import MAX_PARALLEL_REQUESTS
from unitytranslator.language import DEFAULT_STYLE, LANGUAGE_NAMES
from unitytranslator.presentation_tags import MAX_TAGS as MAX_PRESENTATION_TAGS
from unitytranslator.providers import reasoning_supported
from unitytranslator.renpy_format import RENPY_SELF_CLOSING_FORMAT
from unitytranslator.repository import MAX_FILTER_TEXT, REVIEW_PAGE_SIZE
from unitytranslator.review_selection import canonical_all_confirmation
from unitytranslator.ui.bridge import BackendBridge
from unitytranslator.ui.components import (
    ActionMenu,
    Disclosure,
    ElidingButton,
    ReviewNotice,
    ReviewTable,
    Section,
    WorkflowTabs,
    editor_panel,
    scroll_page,
    table_item,
)
from unitytranslator.ui.components import (
    WrappingButton as QPushButton,
)
from unitytranslator.ui.components import (
    label as ui_label,
)
from unitytranslator.ui.drafts import DraftController
from unitytranslator.ui.i18n import (
    LANGUAGES,
    active_language,
    diagnostic,
    localize,
    preferred_language,
    save_language,
    tr,
)
from unitytranslator.ui.i18n import (
    localized_issue_label as issue_label,
)
from unitytranslator.ui.local_review import (
    code_labels,
    confirmation_text,
    nothing_to_review_text,
    progress_text,
    review_lines,
)
from unitytranslator.ui.pages import STOP, CompletionRegistry, Page
from unitytranslator.ui.policy_template import SCOPES as GLOSSARY_SCOPE_NAMES
from unitytranslator.ui.policy_template import (
    PolicyTemplateDialog,
    impact_text,
    restore_text,
    scope_label,
)
from unitytranslator.ui.text_editor import DataTextEdit
from unitytranslator.ui.theme import apply_theme
from unitytranslator.ui.translation_memory import (
    RepresentativeJobDialog,
    TranslationMemoryOptionsDialog,
    details_text,
    memory_note,
    memory_offer_text,
    memory_scope_note,
    revision_note,
    revision_origin,
    summary_text,
)
from unitytranslator.validation import (
    format_issues,
    join_plural_branches,
    plural_branches,
)

# Completed commands that change Ren'Py package route inputs other than the project,
# language and approval state: native editor drafts, extracted sources and the game build.
ROUTE_INPUT_COMMANDS = frozenset({
    "extract", "editor_draft_put", "editor_draft_commit", "editor_draft_discard",
    "import_apply", "import_restore",
})
# Completed commands that can change the target texts a font check read; they clear its
# result. Background job output changes the page totals, which also clear it.
FONT_TEXT_COMMANDS = ROUTE_INPUT_COMMANDS | frozenset({
    "edit", "approve", "select_candidate", "matching_review_apply",
    "translation_memory_apply", "approve_all", "approve_selection", "local_review_run",
    "create_job", "create_affected_job", "create_page_job", "run_job",
    "policy_template_apply", "policy_template_restore",
})

STATUS = {
    "pending": tr("Pending"),
    "processing": tr("Processing"),
    "translated": tr("Translated"),
    "validation_error": tr("Validation error"),
    "needs_review": tr("Needs review"),
    "approved": tr("Approved"),
}
# An unfinished-job question shows this many jobs at once and the full list as details.
MAX_NAMED_JOBS = 8
# A connection test that runs longer than this names the usual causes.
SLOW_TEST_SECONDS = 30
JOB_STATUS = {
    "queued": tr("Queued"),
    "running": tr("Running"),
    "pausing": tr("Pausing"),
    "paused": tr("Paused"),
    "completed": tr("Completed"),
    "completed_with_errors": tr("Completed with errors"),
    "cancelled": tr("Cancelled"),
    "failed": tr("Failed"),
}


def control_marker_evidence(value: dict[str, Any]) -> str:
    """One line of detector evidence; markers loaded from the project have none."""
    if "records" not in value:
        return tr("Saved marker")
    uses = ", ".join(f"{name} {count}" for name, count in value.get("uses", {}).items())
    return tr(
        '"{p0}" · {p1} records ({p2} at the end) · code: {p3}',
        p0=value["literal"], p1=f"{value['records']}", p2=f"{value['suffix_records']}",
        p3=uses,
    )


class ReviewModel(QAbstractTableModel):
    columns = [
        ("original_key", tr("Record")),
        ("source_text", tr("Source preview")),
        ("translation", tr("Translation preview")),
        ("category", tr("Category")),
        ("status", tr("Status")),
        ("issues_json", tr("Checks")),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.rows: list[dict[str, Any]] = []

    def set_rows(self, rows: list[dict[str, Any]]) -> None:
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def rowCount(self, parent=None):
        return 0 if parent is not None and parent.isValid() else len(self.rows)

    def columnCount(self, parent=None):
        return len(self.columns)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            key = self.columns[index.column()][0]
            value = self.rows[index.row()].get(key) or ""
            if key == "status":
                return STATUS.get(value, value)
            if key == "issues_json":
                # Local reviewer codes of the current revision follow the automated checks.
                row = self.rows[index.row()]
                return "; ".join(
                    [issue_label(code) for code in json.loads(value or "[]")]
                    + (
                        [issue_label("control_marker_mismatch")]
                        if row.get("control_marker_mismatch") else []
                    )
                    + code_labels(row.get("local_reviews") or [])
                )
            return str(value)[:180].replace("\n", " ↵ ")
        return None

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self.columns[section][1]
        return None


class PluralEditorDialog(QDialog):
    """Display one record's branches without database writes or approval."""

    labels = {"Plural": tr("Default (plural)"), "One": tr("Singular (1)"), "Zero": tr("Zero (0)")}

    def __init__(self, source, translated, parent=None, is_current=None):
        super().__init__(parent)
        self.original = source
        self.branches = plural_branches(source)
        if len(self.branches) < 2:
            raise ValueError(tr("This record has no supported plural branches."))
        targets = plural_branches(translated) if translated.strip() else {}
        if targets and list(targets) != list(self.branches):
            raise ValueError(
                tr("Draft plural branches do not match the source; fix the main draft first.")
            )
        self.value = None
        self.is_current = is_current
        self.sources: dict[str, QTextEdit] = {}
        self.edits: dict[str, DataTextEdit] = {}
        self.setWindowTitle(tr("Review and edit plural branches"))
        self.resize(1050, 600)
        layout = QVBoxLayout(self)
        note = QLabel(
            tr(
                "Preserve variables and formatting tags. Branch separators "
                "are preserved automatically. Save and review the transferred"
                " draft on the main screen. Check values 0/1/2 in the game "
                "separately."
            )
        )
        note.setTextFormat(Qt.TextFormat.PlainText)
        note.setWordWrap(True)
        layout.addWidget(note)
        self.tabs = QTabWidget()
        for form, text in self.branches.items():
            tab = QWidget()
            row = QHBoxLayout(tab)
            self.sources[form] = QTextEdit()
            self.edits[form] = DataTextEdit(reference=text)
            for heading, content, read_only, editor in (
                (tr("Source"), text, True, self.sources[form]),
                (tr("Translation"), targets.get(form, ""), False, self.edits[form]),
            ):
                column = QVBoxLayout()
                column.addWidget(QLabel(heading))
                editor.setReadOnly(read_only)
                editor.setPlainText(content)
                column.addWidget(editor)
                row.addLayout(column)
            self.tabs.addTab(tab, self.labels[form])
        layout.addWidget(self.tabs)
        self.feedback = QLabel()
        self.feedback.setTextFormat(Qt.TextFormat.PlainText)
        self.feedback.setWordWrap(True)
        layout.addWidget(self.feedback)
        buttons = QHBoxLayout()
        self.transfer = QPushButton(tr("Transfer branches to the main draft"))
        self.transfer.clicked.connect(self.apply_draft)
        cancel = QPushButton(tr("Cancel"))
        cancel.clicked.connect(self.reject)
        buttons.addWidget(self.transfer)
        buttons.addWidget(cancel)
        layout.addLayout(buttons)
        for field in self.edits.values():
            field.textChanged.connect(self.validate_draft)
        self.validate_draft()

    def candidate_text(self):
        return join_plural_branches({form: field.value() for form, field in self.edits.items()})

    def validate_draft(self):
        if any(not field.value().strip() for field in self.edits.values()):
            self.transfer.setEnabled(False)
            self.feedback.setText(tr("Enter a translation for every branch."))
            return
        errors = format_issues(self.original, self.candidate_text())
        self.transfer.setEnabled(not errors)
        self.feedback.setText(
            "; ".join(issue_label(code) for code in errors)
            if errors
            else tr("Format check passed. Review the meaning and each branch separately.")
        )

    def apply_draft(self):
        self.validate_draft()
        if not self.transfer.isEnabled():
            return
        if self.is_current is not None and not self.is_current():
            self.feedback.setText(
                tr(
                    "The record or draft changed. Copy your edits to preserve "
                    "them, then reopen the current record."
                )
            )
            return  # Keep the window open so the human edit is not lost.
        self.value = self.candidate_text()
        self.accept()


class CandidateHistoryDialog(QDialog):
    def __init__(self, history: dict[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.history = history
        self.chosen = None
        self.setWindowTitle(tr("Translation history and new candidates · Last 200 revisions"))
        self.resize(1000, 650)
        layout = QVBoxLayout(self)
        self.combo = QComboBox()
        for row in history["revisions"]:
            current_source = row["source_revision"] == history["current"]["source_revision"]
            label = revision_origin(row)
            self.combo.addItem(
                f"{row['created_at']} · {label} · "
                + (tr("Current source") if current_source else tr("Previous source"))
            )
        layout.addWidget(self.combo)
        split = QSplitter()
        self.source = QTextEdit()
        self.source.setReadOnly(True)
        self.translation = QTextEdit()
        self.translation.setReadOnly(True)
        split.addWidget(self.source)
        split.addWidget(self.translation)
        layout.addWidget(split)
        self.details = QTextEdit()
        self.details.setReadOnly(True)
        self.details.setMaximumHeight(120)
        layout.addWidget(self.details)
        candidate = history.get("template_candidate")
        if candidate:
            note = QLabel(tr(
                "Unreviewed template text: {language} · {file}:{line}. "
                "Its target language and approval are not verified.",
                language=candidate["template_language"], file=candidate["source_file"],
                line=str(candidate["line"]),
            ))
            note.setTextFormat(Qt.TextFormat.PlainText)
            note.setWordWrap(True)
            layout.addWidget(note)
            self.template_text = QTextEdit()
            self.template_text.setReadOnly(True)
            self.template_text.setPlainText(candidate["text"])
            self.template_text.setMaximumHeight(100)
            layout.addWidget(self.template_text)
        layout.addWidget(
            QLabel(
                tr(
                    "Candidates from older sources are read-only. The selected "
                    "current candidate becomes a draft and requires separate "
                    "human approval."
                )
            )
        )
        self.replace = QCheckBox(
            tr("I choose to revoke the existing approval for this candidate selection")
        )
        self.replace.setVisible(history["current"]["status"] == "approved")
        layout.addWidget(self.replace)
        self.use = QPushButton(tr("Use selected candidate as draft"))
        self.use.clicked.connect(self.pick)
        layout.addWidget(self.use)
        close = QPushButton(tr("Close"))
        close.clicked.connect(self.reject)
        layout.addWidget(close)
        self.combo.currentIndexChanged.connect(self.changed)
        self.replace.toggled.connect(self.changed)
        self.changed()

    def changed(self, *args):
        index = self.combo.currentIndex()
        if index < 0:
            self.use.setEnabled(False)
            return
        row = self.history["revisions"][index]
        self.source.setPlainText(row["source_text"])
        self.translation.setPlainText(row["text"])
        current = self.history["current"]
        # Only the revision a reviewer approved is described as approved.
        note = revision_note(
            row,
            current["translation_revision"] if current["status"] == "approved" else None,
        )
        local = review_lines(row.get("local_reviews") or [])
        self.details.setPlainText(
            (note + "\n" if note else "")
            + "; ".join(issue_label(code) for code in json.loads(row["issues_json"]))
            + "\n"
            + ("\n".join(local) + "\n" if local else "")
            + json.dumps(json.loads(row["metadata_json"]), ensure_ascii=False)
        )
        self.use.setEnabled(
            bool(
                current["active"]
                and row["source_revision"] == current["source_revision"]
                and row["id"] != current["translation_revision"]
                and (current["status"] != "approved" or self.replace.isChecked())
            )
        )

    def pick(self):
        if self.use.isEnabled():
            self.chosen = self.history["revisions"][self.combo.currentIndex()]["id"]
            self.accept()


class RuntimeSelectionDialog(QDialog):
    def __init__(self, rows, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Select records for a small translation trial"))
        self.resize(760, 440)
        self.rows = [row for row in rows if row["status"] == "approved"]
        layout = QVBoxLayout(self)
        note = QLabel(
            tr(
                "Select 1–10 approved records from the current review page. "
                "Only translation data is prepared; in-game application is "
                "not yet verified."
            )
        )
        note.setWordWrap(True)
        note.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(note)
        self.table = QTableWidget(len(self.rows), 3)
        self.table.setHorizontalHeaderLabels(
            [tr("Select"), tr("Record"), tr("Approved translation")]
        )
        for index, row in enumerate(self.rows):
            choice = QTableWidgetItem()
            choice.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
            choice.setCheckState(Qt.CheckState.Unchecked)
            self.table.setItem(index, 0, choice)
            for column, key in ((1, "original_key"), (2, "translation")):
                item = QTableWidgetItem(row[key] or "")
                item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                self.table.setItem(index, column, item)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.table)
        self.count = QLabel()
        layout.addWidget(self.count)
        self.prepare = QPushButton(tr("Prepare selected translation data"))
        self.prepare.clicked.connect(self.accept)
        layout.addWidget(self.prepare)
        cancel = QPushButton(tr("Cancel"))
        cancel.clicked.connect(self.reject)
        layout.addWidget(cancel)
        self.table.itemChanged.connect(self.update_selection)
        self.update_selection()

    def records(self):
        return [
            {
                key: row[key]
                for key in ("unit_id", "source_revision", "translation_revision", "version")
            }
            for index, row in enumerate(self.rows)
            if table_item(self.table, index, 0).checkState() == Qt.CheckState.Checked
        ]

    def update_selection(self):
        count = len(self.records())
        self.count.setText(tr("{p0} records selected · limit: 10", p0=f"{count}"))
        self.prepare.setEnabled(1 <= count <= 10)


class BatchReviewDialog(QDialog):
    def __init__(self, rows, parent=None):
        super().__init__(parent)
        self.rows = rows
        self.setWindowTitle(tr("Approve reviewed translations as a group"))
        self.resize(1100, 700)
        layout = QVBoxLayout(self)
        note = QLabel(
            tr(
                "Only eligible candidates on this review page are shown. "
                "Drafts and existing approvals are excluded. Select each "
                "record to review source, translation and warnings; check the"
                " records you want to approve."
            )
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        controls = QHBoxLayout()
        select = QPushButton(tr("Select all eligible records"))
        select.clicked.connect(lambda: self.select_records(True))
        clear = QPushButton(tr("Clear selection"))
        clear.clicked.connect(lambda: self.select_records(False))
        controls.addWidget(select)
        controls.addWidget(clear)
        layout.addLayout(controls)
        self.table = QTableWidget(len(rows), 3)
        self.table.setHorizontalHeaderLabels(
            [tr("Select"), tr("Record"), tr("Translation preview")]
        )
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.ResizeToContents
        )
        for column in (1, 2):
            self.table.horizontalHeader().setSectionResizeMode(
                column, QHeaderView.ResizeMode.Stretch
            )
        for index, row in enumerate(rows):
            check = QTableWidgetItem()
            check.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
            check.setCheckState(Qt.CheckState.Unchecked)
            self.table.setItem(index, 0, check)
            self.table.setItem(index, 1, QTableWidgetItem(row["original_key"]))
            self.table.setItem(
                index, 2, QTableWidgetItem(row["translation"][:180].replace("\n", " ↵ "))
            )
        layout.addWidget(self.table)
        split = QSplitter()
        self.source, self.target = QTextEdit(), QTextEdit()
        for editor in (self.source, self.target):
            editor.setReadOnly(True)
            split.addWidget(editor)
        layout.addWidget(split)
        self.issues = QLabel()
        self.issues.setTextFormat(Qt.TextFormat.PlainText)
        self.issues.setWordWrap(True)
        layout.addWidget(self.issues)
        self.reviewed = QCheckBox(tr("I reviewed the selected sources, translations and warnings."))
        layout.addWidget(self.reviewed)
        self.confirm = QPushButton(tr("Nothing selected"))
        self.confirm.setEnabled(False)
        self.confirm.clicked.connect(self.accept)
        layout.addWidget(self.confirm)
        cancel = QPushButton(tr("Cancel"))
        cancel.clicked.connect(self.reject)
        layout.addWidget(cancel)
        self.table.itemChanged.connect(self.selection_edited)
        self.table.itemSelectionChanged.connect(self.show_record)
        self.reviewed.toggled.connect(self.update_count)
        if rows:
            self.table.selectRow(0)

    def records(self):
        return [
            {
                key: row[key]
                for key in ("unit_id", "source_revision", "translation_revision", "version")
            }
            for index, row in enumerate(self.rows)
            if table_item(self.table, index, 0).checkState() == Qt.CheckState.Checked
        ]

    def select_records(self, selected):
        self.table.blockSignals(True)
        for index in range(len(self.rows)):
            table_item(self.table, index, 0).setCheckState(
                Qt.CheckState.Checked if selected else Qt.CheckState.Unchecked
            )
        self.table.blockSignals(False)
        self.selection_edited()

    def selection_edited(self, *args):
        self.reviewed.setChecked(False)
        self.update_count()

    def update_count(self):
        count = len(self.records())
        self.confirm.setText(tr("Approve my {p1} selected translations", p1=f"{count}"))
        self.confirm.setEnabled(count > 0 and self.reviewed.isChecked())

    def show_record(self):
        index = self.table.currentRow()
        if index >= 0:
            row = self.rows[index]
            self.source.setPlainText(row["source_text"])
            self.target.setPlainText(row["translation"])
            warnings = json.loads(row.get("issues_json") or "[]")
            self.issues.setText(
                tr("Warnings: ")
                + (
                    "; ".join(issue_label(code) for code in warnings)
                    or tr("Format check passed; review the meaning yourself.")
                )
            )


class AllApprovalDialog(QDialog):
    """Two-step approval: acknowledge, then type the localized count phrase."""

    def __init__(self, preview: dict[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.titles = self.stage_titles()
        self.setWindowTitle(self.titles[0])
        self.resize(600, 330)
        self.stage = 1
        self.phrase = tr("approve {p0} translations", p0=f"{preview['count']}")
        layout = QVBoxLayout(self)
        self.note = QLabel(self.summary(preview))
        self.note.setWordWrap(True)
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.note)
        details = self.details(preview)
        if details:
            self.samples = QTextEdit()
            self.samples.setReadOnly(True)
            self.samples.setPlainText(details)
            self.samples.setMaximumHeight(160)
            self.samples.setAccessibleName(tr("Examples"))
            layout.addWidget(self.samples)
        self.acknowledge = QCheckBox(self.acknowledgement())
        layout.addWidget(self.acknowledge)
        self.instruction = QLabel(tr("Step 1 does not approve any translations yet."))
        self.instruction.setWordWrap(True)
        self.instruction.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.instruction)
        self.confirmation = QLineEdit()
        self.confirmation.setAccessibleName(tr("Final approval verification text"))
        self.confirmation.hide()
        layout.addWidget(self.confirmation)
        self.confirm = QPushButton(tr("Continue · Go to step 2"))
        self.confirm.setAutoDefault(False)
        self.confirm.setEnabled(False)
        self.confirm.clicked.connect(self.advance)
        layout.addWidget(self.confirm)
        cancel = QPushButton(tr("Cancel"))
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        layout.addWidget(cancel)
        self.acknowledge.toggled.connect(self.update_confirmation)
        self.confirmation.textChanged.connect(self.update_confirmation)

    def stage_titles(self) -> tuple[str, str]:
        return tr("Approve all translations · 1 / 2"), tr("Approve all translations · 2 / 2")

    def acknowledgement(self) -> str:
        return tr("I evaluated the warnings and want to approve all these translations.")

    def final_button(self) -> str:
        return tr("Approve all translations now")

    def details(self, preview: dict[str, Any]) -> str:
        return ""

    def summary(self, preview: dict[str, Any]) -> str:
        return (
            tr(
                (
                    "Warning: {p1} translations across the entire project will be"
                    " approved. This ignores pages, search and filters. "
                    "Translations become human-approved and eligible for a "
                    "translation package. There is no bulk undo button. Records "
                    "with review warnings: {p3}. Excluded due to drafts or format"
                    " problems: {p5}. Existing approvals, untranslated records "
                    "and active requests are excluded."
                ),
                p1=f"{preview['count']}",
                p3=f"{preview['warnings']}",
                p5=f"{preview['excluded']}",
            )
        )

    def update_confirmation(self):
        self.confirm.setEnabled(
            self.acknowledge.isChecked()
            and (self.stage == 1 or self.confirmation.text() == self.phrase)
        )

    def advance(self):
        if not self.confirm.isEnabled():
            return
        if self.stage == 1:
            self.stage = 2
            self.setWindowTitle(self.titles[1])
            self.acknowledge.setEnabled(False)
            self.instruction.setText(
                tr("For final approval, enter this exact phrase:\n")
                + self.phrase
                + tr("\nCancelling leaves all records unchanged.")
            )
            self.confirmation.show()
            self.confirmation.setFocus()
            self.confirm.setText(self.final_button())
            self.update_confirmation()
        elif self.confirmation.text() == self.phrase:
            self.accept()


def filtered_exclusion_lines(result: dict[str, Any]) -> list[str]:
    """Localized approve_filtered exclusion counts (review_selection.FILTERED_EXCLUSIONS)."""
    labels = {
        "already_approved": lambda n: tr("Already approved: {p0}", p0=n),
        "untranslated": lambda n: tr("Without a translation: {p0}", p0=n),
        "queued": lambda n: tr("In an active translation job: {p0}", p0=n),
        "draft": lambda n: tr("With an editor draft: {p0}", p0=n),
        "other": lambda n: tr("Other status or outdated translation: {p0}", p0=n),
        "needs_review": lambda n: tr("Needs review (not included): {p0}", p0=n),
        "reviewer_flagged": lambda n: tr(
            "With local reviewer codes (not included): {p0}", p0=n,
        ),
        "format": lambda n: tr("Format or control marker problems: {p0}", p0=n),
    }
    return [
        labels[reason](str(count))
        for reason, count in result.get("exclusions", {}).items()
        if count and reason in labels
    ]


class FilteredApprovalOptionsDialog(QDialog):
    """Choose what an approve-by-filter preview may include; nothing is written."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Approve filtered translations"))
        layout = QVBoxLayout(self)
        note = QLabel(tr(
            "Approves the current translations of every record matching the current Review "
            "filters, on all pages. A preview with counts and examples follows; records with "
            "drafts, active jobs or format problems are always excluded."
        ))
        note.setTextFormat(Qt.TextFormat.PlainText)
        note.setWordWrap(True)
        layout.addWidget(note)
        self.include_needs_review = QCheckBox(tr("Include records marked Needs review"))
        layout.addWidget(self.include_needs_review)
        self.include_reviewer_flagged = QCheckBox(
            tr("Include records with local reviewer codes")
        )
        layout.addWidget(self.include_reviewer_flagged)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def options(self) -> dict[str, bool]:
        return {
            "include_needs_review": self.include_needs_review.isChecked(),
            "include_reviewer_flagged": self.include_reviewer_flagged.isChecked(),
        }


class FilteredApprovalDialog(AllApprovalDialog):
    """Approve-by-filter confirmation: scope, counts, exclusions, examples, typed phrase."""

    def __init__(
        self, preview: dict[str, Any], scope: str, parent: QWidget | None = None,
    ) -> None:
        self.scope = scope
        super().__init__(preview, parent)
        self.resize(680, 560)

    def stage_titles(self) -> tuple[str, str]:
        return (
            tr("Approve filtered translations · 1 / 2"),
            tr("Approve filtered translations · 2 / 2"),
        )

    def acknowledgement(self) -> str:
        return tr(
            "I checked the filters, counts and examples and want to approve these translations."
        )

    def final_button(self) -> str:
        return tr("Approve filtered translations now")

    def summary(self, preview: dict[str, Any]) -> str:
        lines = [
            tr(
                "{p0} of {p1} records matching the current filters will be approved on all "
                "pages. Translations become human-approved and eligible for export and "
                "installation. There is no bulk undo button.",
                p0=str(preview["count"]), p1=str(preview["total"]),
            ),
            tr("Filters:") + "\n" + (self.scope or tr("No filters")),
        ]
        options = preview.get("options", {})
        if options.get("include_needs_review"):
            lines.append(tr("Records marked Needs review are included."))
        if options.get("include_reviewer_flagged"):
            lines.append(tr("Records with local reviewer codes are included."))
        excluded = filtered_exclusion_lines(preview)
        lines.append(
            tr("Excluded: {p0}.", p0=str(preview["excluded"]))
            + ("\n" + "\n".join(excluded) if excluded else "")
        )
        return "\n\n".join(lines)

    def details(self, preview: dict[str, Any]) -> str:
        return "\n\n".join(
            f"{item['key']}\n{item['source']}\n→ {item.get('translation', '')}"
            for item in preview["samples"]
        )


class InstallationReviewDialog(QDialog):
    def __init__(self, review: dict[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Game installation plan"))
        self.resize(950, 440)
        layout = QVBoxLayout(self)
        summary = QLabel(
            tr(
                (
                    "{p0} human-approved translations will be applied. Game: "
                    "{p2}. {p4} original files will be protected. Existing files "
                    "are not overwritten. General game compatibility is "
                    "experimental. Start the game yourself with your usual "
                    "launcher after installation."
                ),
                p0=f"{review['records']}",
                p2=f"{review['game']}",
                p4=f"{review['original_files']}",
            )
        )
        summary.setTextFormat(Qt.TextFormat.PlainText)
        summary.setWordWrap(True)
        layout.addWidget(summary)
        table = QTableWidget(len(review["files"]), 2)
        table.setHorizontalHeaderLabels([tr("New file to add to game root"), "SHA-256"])
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        for index, item in enumerate(review["files"]):
            table.setItem(index, 0, QTableWidgetItem(item["target"]))
            table.setItem(index, 1, QTableWidgetItem(item["sha256"]))
        layout.addWidget(table)
        if review["exclusions"]:
            exclusions = QLabel(
                tr("Separately tracked variable files: ")
                + ", ".join(item["path"] for item in review["exclusions"])
            )
            exclusions.setTextFormat(Qt.TextFormat.PlainText)
            exclusions.setWordWrap(True)
            layout.addWidget(exclusions)
        self.reviewed = QCheckBox(
            tr("I reviewed the experimental scope and approve adding these two new files.")
        )
        layout.addWidget(self.reviewed)
        row = QHBoxLayout()
        self.install = QPushButton(tr("Apply approved translations to game"))
        self.install.setEnabled(False)
        self.reviewed.toggled.connect(self.install.setEnabled)
        self.install.clicked.connect(self.accept)
        cancel = QPushButton(tr("Cancel"))
        cancel.clicked.connect(self.reject)
        row.addWidget(self.install)
        row.addWidget(cancel)
        layout.addLayout(row)


class MainWindow(QMainWindow):
    def __init__(self, bridge=None):
        super().__init__()
        self.setWindowTitle(tr("UnityTranslator — Local translation project"))
        if not QFontDatabase.families():
            # Offscreen Qt font discovery may fail; read an installed Windows font only.
            fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
            for name in ("segoeui.ttf", "msyh.ttc"):
                font = fonts / name
                if font.is_file():
                    QFontDatabase.addApplicationFont(str(font))
        app = QApplication.instance()
        assert isinstance(app, QApplication)  # A main window exists only in a QApplication.
        app.setFont(QFont("Segoe UI", 10))
        apply_theme(app)
        self.resize(1360, 900)
        self.setMinimumSize(900, 740)
        self.bridge = bridge or BackendBridge()
        self.page_controllers = CompletionRegistry(self)
        self.bridge.completed.connect(self.completed)
        self.bridge.failed.connect(self.failed)
        self.bridge.progress.connect(self.on_progress)
        self.bridge.stopped.connect(self.backend_stopped)
        self.offset = 0
        self.review_count = 0
        self.page_pending = False
        self.current_item = None
        self.game_process_token = None
        self.runtime_export_token = None
        self.shareable_export_token = None
        self.current_project_id = None
        self.open_project_folder = None
        self.project_totals = None
        self.deployment = None
        self.deployment_token = None
        self.deployment_status_token = None
        self.installation_kit_available = False
        self.approve_selection_token = None
        self.approve_all_token = None
        self.matching_review_token = None
        self.translation_memory_token = None
        self.local_review_token = None
        self.local_review_running = False
        # A paused or stopped whole-scope review that Resume can continue:
        # {project_id, token, count}.
        self.local_review_resume: dict[str, Any] | None = None
        # A preview request is pending; its success replaces any resume plan.
        self.local_review_previewing = False
        # Cancel was pressed during the run: a resume token of that run was discarded.
        self.local_review_cancel_requested = False
        # The last run's summary, shown until the user selects another record.
        self.local_review_summary: str | None = None
        # True while a page refresh restores the selection, which is not a user choice.
        self.restoring_selection = False
        self.bulk_readiness_token = None
        self.reviewed_pilot_id = None
        self.pilot_profile_token = None
        # The prompt version of applied reviewed pilot settings; None selects the
        # current bundled prompt. Reset when a project opens.
        self.prompt_version: str | None = None
        self.bulk_plan_token: str | None = None
        self.page_token = None
        self.editor_loading = False
        self.draft_deferred = None
        self.draft_refresh_pending = False
        self.drafts = DraftController(self.bridge, self)
        self.drafts.changed.connect(self.draft_state_changed)
        self.drafts.action_finished.connect(self.draft_action_finished)
        self.drafts.failure.connect(self.draft_failed)
        self.current_job = None
        self.job_preparing = False
        self.job_summaries = {}
        # Warnings of each job's latest run in this session, by job ID.
        self.job_warnings: dict[str, list[dict[str, Any]]] = {}
        self.project_open = False
        self.closing = False
        self.backend_closed = False
        self.import_path = None
        self.styles = {}
        # The style map exactly as stored, so stored empty category texts are kept.
        self.stored_styles: dict[str, str] = {}
        self.style_key = "default"
        # The glossary rows and style map of the last policies result (unsaved-change test).
        self.loaded_policy: dict[str, Any] = {"glossary": [], "styles": {}}
        self.policy_templates: list[dict[str, Any]] = []
        self.policy_template_token: str | None = None
        body = QWidget()
        shell = QHBoxLayout(body)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)
        self.tabs = WorkflowTabs({
            Page.PROJECT: tr("Preparation"),
            Page.TRANSLATION: tr("Translation workspace"),
            Page.EXPORT: tr("Delivery"),
        })
        shell.addWidget(self.tabs.sidebar)
        workspace = QWidget()
        layout = QVBoxLayout(workspace)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        header = QFrame()
        header.setObjectName("workspaceHeader")
        header_layout = QVBoxLayout(header)
        header_layout.setContentsMargins(24, 18, 24, 18)
        header_layout.setSpacing(10)
        self.summary = ui_label(
            tr("Select a game folder and a separate project folder. Game files are read-only.")
        )
        header_layout.addWidget(self.summary)
        heading_row = QHBoxLayout()
        self.page_heading = ui_label(tr("Project"), "heading")
        heading_row.addWidget(self.page_heading, 1)
        self.next_step = ElidingButton()
        self.next_step.setFixedWidth(270)
        self.next_step.setText(tr("Create or open a project first"))
        self.next_step.setEnabled(False)
        self.next_step.clicked.connect(self.go_next_step)
        heading_row.addWidget(self.next_step)
        header_layout.addLayout(heading_row)
        layout.addWidget(header)
        layout.addWidget(self.tabs, 1)
        shell.addWidget(workspace, 1)
        self.tabs.currentChanged.connect(self.page_changed)
        self.project_tab()
        self.sources_tab()
        self.model_tab()
        self.policy_tab()
        self.translation_tab()
        self.review_tab()
        self.export_tab()
        self.installation_tab()
        self.tabs.finish(tr("Local processing • Telemetry off"))
        self.page_changed(Page.PROJECT)
        for text_label in body.findChildren(QLabel):
            text_label.setTextFormat(Qt.TextFormat.PlainText)
            text_label.setWordWrap(True)
        for index in range(Page.SOURCES, self.tabs.count()):
            self.tabs.setTabEnabled(index, False)
        self.setCentralWidget(body)
        help_menu = self.menuBar().addMenu(tr("Help"))
        for label, name in (
            (tr("User guide"), "README-WINDOWS.md"),
            (tr("Licenses and source code"), "SOURCE-ACCESS.md"),
        ):
            action = help_menu.addAction(label)
            action.triggered.connect(lambda _, value=name: self.open_help_document(value))
        about = help_menu.addAction(tr("About UnityTranslator"))
        about.triggered.connect(
            lambda: QMessageBox.about(
                self,
                "UnityTranslator",
                tr(
                    (
                        "UnityTranslator {p1} · Local AI translation and review. "
                        "Project code is MIT licensed. Uses Qt for Python / PySide6. "
                        "In-game application is experimental. License and source "
                        "information is in Help."
                    ),
                    p1=f"{__version__}",
                ),
            )
        )
        self.language_menu = self.menuBar().addMenu(tr("Language"))
        self.language_actions = QActionGroup(self)
        self.language_actions.setExclusive(True)
        for code, name in LANGUAGES.items():
            action = self.language_menu.addAction(name)
            action.setCheckable(True)
            action.setData(code)
            action.setChecked(code == preferred_language())
            self.language_actions.addAction(action)
            action.triggered.connect(lambda _, selected=code: self.select_ui_language(selected))
        self.statusBar().showMessage(
            tr("Local processing • Telemetry off • Game application: experimental")
        )
        self.search_timer = QTimer(self)
        self.search_timer.setSingleShot(True)
        self.search_timer.setInterval(250)
        self.search_timer.timeout.connect(self.refresh)
        self.bulk_timer = QTimer(self)
        self.bulk_timer.setSingleShot(True)
        self.bulk_timer.setInterval(300)
        self.bulk_timer.timeout.connect(self.refresh_bulk_readiness)
        for signal in (
            self.model.editTextChanged,
            self.provider.currentIndexChanged,
            self.address.textChanged,
            self.context_tokens.valueChanged,
            self.output_tokens.valueChanged,
            self.temperature.valueChanged,
            self.structured.toggled,
            self.reasoning.currentIndexChanged,
            self.dialogue_context.toggled,
        ):
            signal.connect(self.schedule_bulk_readiness)
        self.dialogue_context.toggled.connect(self.refresh)
        for key, slot in (
            (QKeySequence.StandardKey.Open, self.open_existing_project),
            (QKeySequence.StandardKey.Save, self.save_edit),
            (QKeySequence.StandardKey.Find, self.focus_search),
        ):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.activated.connect(slot)

    def page_changed(self, index):
        self.page_heading.setText(self.tabs.tabText(index).split(" · ", 1)[-1])

    def tab(self, name, *, scroll=True):
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)
        self.tabs.addTab(scroll_page(widget) if scroll else widget, name)
        return layout

    @staticmethod
    def section(layout, title):
        section = Section(title)
        layout.addWidget(section)
        return section.content

    def project_tab(self):
        layout = self.tab(tr("1 · Project"))
        page_layout = layout
        layout = self.section(layout, tr("Project folders and languages"))
        form = QFormLayout()
        self.game_path = QLineEdit()
        self.project_path = QLineEdit()
        for label, field in (
            (tr("Game folder"), self.game_path),
            (tr("Project folder"), self.project_path),
        ):
            row = QWidget()
            horizontal = QHBoxLayout(row)
            horizontal.setContentsMargins(0, 0, 0, 0)
            horizontal.addWidget(field)
            browse = QPushButton(tr("Select…"))
            browse.clicked.connect(lambda _, f=field: self.choose_directory(f))
            horizontal.addWidget(browse)
            form.addRow(label, row)
        self.source_language = QComboBox()
        self.target_language = QComboBox()
        for combo in (self.source_language, self.target_language):
            combo.setEditable(True)
            combo.addItems(list(LANGUAGE_NAMES))
            for index, name in enumerate(LANGUAGE_NAMES.values()):
                combo.setItemData(index, name, Qt.ItemDataRole.ToolTipRole)
            combo.setToolTip(tr("Enter a language code, for example ja, it or pt-BR."))
        self.target_language.setCurrentText(
            active_language() if active_language() != "en" else "tr"
        )
        form.addRow(tr("Source language"), self.source_language)
        form.addRow(tr("Target language"), self.target_language)
        layout.addLayout(form)
        language_note = QLabel(
            tr(
                "The source language must exist in the game. Fonts and right-to-left layout "
                "depend on the game; check them before distributing a patch."
            )
        )
        language_note.setWordWrap(True)
        layout.addWidget(language_note)
        open_button = QPushButton(tr("Create / open project"))
        open_button.setProperty("role", "primary")
        open_button.clicked.connect(self.open_project)
        layout.addWidget(open_button)
        existing = QPushButton(tr("Open existing project…"))
        existing.setToolTip(
            tr("Select only the project folder; the saved game and language settings are used.")
        )
        existing.clicked.connect(self.open_existing_project)
        layout.addWidget(existing)
        note = QLabel(
            tr(
                "First use: select a game folder and a separate project "
                "folder, then Create / open project. Continue through Texts →"
                " Model → Translate. Glossary is optional. Use Open existing "
                "project to resume; translations and the saved language pair "
                "are preserved."
            )
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        self.project_folder_button = QPushButton(tr("Open project folder"))
        self.project_folder_button.setEnabled(False)
        self.project_folder_button.clicked.connect(self.show_project_folder)
        layout.addWidget(self.project_folder_button)
        page_layout.addStretch()

    def sources_tab(self):
        layout = self.tab(tr("2 · Texts"))
        layout = self.section(layout, tr("Source inspection"))
        self.inspection_engine = QComboBox()
        self.inspection_engine.addItem(tr("Automatic detection"), "auto")
        self.inspection_engine.addItem("Unity", "unity")
        self.inspection_engine.addItem("Ren'Py", "renpy")
        layout.addWidget(QLabel(tr("Inspection engine")))
        layout.addWidget(self.inspection_engine)
        scan_button = QPushButton(tr("Read-only compatibility scan"))
        scan_button.clicked.connect(lambda: self.bridge.submit(
            "scan", {"engine": self.inspection_engine.currentData()}
        ))
        layout.addWidget(scan_button)
        game_check = QPushButton(tr("Check whether the game is running"))
        game_check.clicked.connect(self.check_game_process)
        layout.addWidget(game_check)
        self.game_process_status = QLabel(tr("Game process state has not been checked."))
        self.game_process_status.setWordWrap(True)
        self.game_process_status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.game_process_status)
        self.source_file = QComboBox()
        self.source_file.setEditable(True)
        layout.addWidget(QLabel(tr("After scanning, select the source file to inspect:")))
        layout.addWidget(self.source_file)
        # Existing Ren'Py projects keep their text rule; the newest rule is only an
        # explicit choice for one extraction, as --format-rules is on the command line.
        self.upgrade_text_rules = QCheckBox(
            tr("Upgrade Ren'Py text rules to renpy-text-v4 on this extraction")
        )
        self.upgrade_text_rules.setToolTip(tr(
            "Existing projects keep their text rule; new projects already use the newest "
            "one. When checked, the extraction also reads self-closing custom tags that "
            "the game registers statically and checks every translation against the new "
            "rule: only failing translations return to review. If jobs are unfinished, the "
            "program lists them and asks before it cancels them. Text rules are never "
            "downgraded."
        ))
        layout.addWidget(self.upgrade_text_rules)
        # Engine evidence of the last scan in this session; None until a scan completes.
        self.scanned_engine: str | None = None
        self.extract_button = QPushButton(tr("Read the source and extract text"))
        self.extract_button.clicked.connect(self.submit_extract)
        layout.addWidget(self.extract_button)
        self.cancel_extract_button = QPushButton(tr("Cancel text extraction"))
        self.cancel_extract_button.clicked.connect(self.cancel_extract)
        layout.addWidget(self.cancel_extract_button)
        self.extract_status = QLabel()
        self.extract_status.setWordWrap(True)
        self.extract_status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.extract_status)
        self.extract_progress = QProgressBar()
        self.extract_progress.setTextVisible(False)
        layout.addWidget(self.extract_progress)
        self.set_extracting(False)
        self.discovery = QTextEdit()
        self.discovery.setReadOnly(True)
        layout.addWidget(self.discovery)

    def submit_extract(self) -> None:
        engine = self.inspection_engine.currentData()
        # The text rule choice belongs to Ren'Py sources only: an explicit Ren'Py engine,
        # or automatic detection with an open Ren'Py project or a scan that found Ren'Py.
        renpy = engine == "renpy" or (engine == "auto" and (
            self.renpy_available or self.scanned_engine == "renpy"
        ))
        self.start_extract({
            "source": self.source_file.currentText(),
            "engine": engine,
            **({"format_rules": RENPY_SELF_CLOSING_FORMAT}
               if renpy and self.upgrade_text_rules.isChecked() else {}),
        })

    def start_extract(self, request: dict[str, Any]) -> None:
        self.set_extracting(True)
        self.bridge.submit("extract", request)

    def set_extracting(self, active: bool) -> None:
        """Show the extraction's progress area; one extraction runs at a time."""
        self.extracting, self.extract_cancelling = active, False
        self.extract_button.setEnabled(not active)
        self.cancel_extract_button.setEnabled(active)
        self.extract_status.setVisible(active)
        self.extract_status.setText(tr("Starting to read the source…"))
        self.extract_progress.setVisible(active)
        self.extract_progress.setRange(0, 0)

    def cancel_extract(self) -> None:
        # Later reading steps must not replace this note; a storing step means it came late.
        self.extract_cancelling = True
        self.cancel_extract_button.setEnabled(False)
        self.extract_status.setText(tr("Cancelling the extraction…"))
        self.bridge.submit("cancel_extract")

    def show_extraction_progress(self, result: dict[str, Any]) -> None:
        if result["project_id"] != self.current_project_id or not self.extracting:
            return
        step, done, total = result["step"], result["done"], result["total"]
        reading = step in ("read", "verify")
        if reading and self.extract_cancelling:
            return
        # Storing is one transaction on the backend thread, so it cannot be interrupted.
        self.cancel_extract_button.setEnabled(reading)
        titles = {
            "read": tr("Reading the game files. Nothing is written yet."),
            "verify": tr("Reading the game files a second time to verify the result."),
            "compare": tr("Comparing the texts with the records in the project."),
            "save": tr("Writing the records to the project. This step cannot be cancelled."),
        }
        title = titles[step]
        if result["numbered"]:
            title = tr(
                "Step {p0} of {p1}: {p2}",
                p0=str(list(titles).index(step) + 1), p1=str(len(titles)), p2=title,
            )
        counts = {"done": f"{done:,}", "total": f"{total:,}"}
        detail = {
            "files": tr("Collecting the script files…"),
            "tags": tr("Looking for text tag registrations: {done} / {total} files", **counts),
            "scripts": tr("Reading texts: {done} / {total} files", **counts),
            "hashes": tr(
                "Checking that no file changed meanwhile: {done} / {total} files", **counts
            ),
            "result": tr("Putting the result together…"),
            "records": tr("{done} / {total} records written", **counts),
            "finish": tr("Checking the stored records and finishing…"),
        }.get(result["activity"])
        self.extract_status.setText("\n".join(filter(None, (title, detail))))
        # Without a total the bar only shows that work goes on.
        self.extract_progress.setRange(0, total)
        self.extract_progress.setValue(min(done, total))

    def confirm_job_cancellation(self, result: dict[str, Any]) -> None:
        """Ask before a text rule upgrade ends unfinished jobs; nothing was read yet.

        ``result`` carries its own request and project, as for changed source files.
        """
        jobs, project_id = result["unfinished_jobs"], result["project_id"]
        if self.closing or project_id != self.current_project_id:
            return
        kinds = {
            "pilot": tr("Pilot"), "bulk": tr("Bulk translation"),
            "prototype": tr("Small selection"),
        }
        lines = [
            tr(
                "• {kind} · {status} · {waiting} records waiting · {date} · {job}",
                kind=kinds.get(job["kind"], job["kind"]),
                status=JOB_STATUS.get(job["status"], job["status"]),
                waiting=f"{job['waiting']:,}", date=job["created_at"][:10],
                job=job["job_id"][:8],
            ) for job in sorted(jobs, key=lambda job: -job["waiting"])
        ]
        named = lines[:MAX_NAMED_JOBS]
        if len(jobs) > MAX_NAMED_JOBS:
            named.append(tr("and {count} more", count=str(len(jobs) - MAX_NAMED_JOBS)))
        dialog = QMessageBox(self)
        dialog.setIcon(QMessageBox.Icon.Question)
        dialog.setWindowTitle(tr("Unfinished translation jobs"))
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setText(tr(
            "The text rules can only be upgraded when no translation job is unfinished. "
            "Unfinished jobs in this project: {count}", count=str(len(jobs)),
        ))
        dialog.setInformativeText("\n".join(named) + "\n\n" + tr(
            "Cancel all of these jobs and extract the text? Finished translations are kept. "
            "After the upgrade, a new bulk job for the waiting records needs a new reviewed "
            "pilot first. The jobs are cancelled only when the extraction is stored."
        ))
        if len(jobs) > MAX_NAMED_JOBS:
            # Every job that the answer cancels is listed.
            dialog.setDetailedText("\n".join(lines))
        yes, no = QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No
        dialog.setStandardButtons(yes | no)
        dialog.button(yes).setText(tr("Cancel the jobs and extract"))
        dialog.button(no).setText(tr("Keep the jobs"))
        dialog.setDefaultButton(no)
        accepted = dialog.exec() == yes
        if self.closing or project_id != self.current_project_id:
            return
        if accepted:
            self.start_extract({
                **result["request"], "project_id": project_id,
                "cancel_jobs": [job["job_id"] for job in jobs],
            })
            return
        self.discovery.append(tr(
            "Extraction not started: the unfinished jobs were kept. Existing records are "
            "unchanged."
        ))

    def confirm_source_changes(self, result: dict[str, Any]) -> None:
        """Ask before an extraction leaves script files out; nothing is stored until then.

        ``result`` carries its own request and project: another extraction or project may
        have been submitted or opened since, also while the question is shown.
        """
        changes, project_id = result["source_changes"], result["project_id"]
        if self.closing or project_id != self.current_project_id:
            return
        dialog = QMessageBox(self)
        dialog.setIcon(QMessageBox.Icon.Warning)
        dialog.setWindowTitle(tr("Game script files changed"))
        # File names and reasons come from the game: plain text only.
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setText(tr(
            "{missing} script files read before are gone and {unreadable} cannot be read. "
            "The extraction was not saved.",
            missing=str(len(changes["missing"])), unreadable=str(len(changes["unreadable"])),
        ))
        dialog.setInformativeText(tr(
            "Continue without these files? In total {records} records leave the active list "
            "({translated} translated, {approved} approved), including lines in other files "
            "that can no longer be identified safely. Their translations stay in the project "
            "and return when the text can be read again. Text from unreadable files stays in "
            "the original language in the game.",
            records=str(changes["records"]), translated=str(changes["translated"]),
            approved=str(changes["approved"]),
        ))
        dialog.setDetailedText("\n".join([
            *(tr("{file}: missing", file=name) for name in changes["missing"]),
            *(f"{item['name']}: {localize(item['reason'])}" for item in changes["unreadable"]),
            tr("Report: {path}", path=result["report"]),
        ]))
        dialog.setStandardButtons(
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        dialog.setDefaultButton(QMessageBox.StandardButton.No)
        accepted = dialog.exec() == QMessageBox.StandardButton.Yes
        if self.closing or project_id != self.current_project_id:
            return
        if accepted:
            self.discovery.append(tr("Reading the source again without the listed files…"))
            self.start_extract({
                **result["request"], "project_id": project_id,
                "confirm_source_changes": changes["token"],
            })
            return
        self.discovery.append(tr(
            "Extraction not saved: script files are missing or cannot be read. Existing "
            "records are unchanged."
        ))

    def check_game_process(self):
        if not self.project_open:
            return
        self.game_process_token = uuid4().hex
        self.game_process_status.setText(tr("Checking game process state…"))
        self.bridge.submit("game_process", {"request_token": self.game_process_token})

    def model_tab(self):
        layout = self.tab(tr("3 · Model"))
        connection = self.section(layout, tr("Local model connection"))
        form = QFormLayout()
        self.provider = QComboBox()
        self.provider.addItem("LM Studio", "lm-studio")
        self.provider.addItem("llama.cpp", "llama-cpp")
        self.address = QLineEdit(DEFAULT_ADDRESS)
        self.model = QComboBox()
        self.model.setEditable(True)
        form.addRow(tr("Provider"), self.provider)
        form.addRow(tr("Local server"), self.address)
        form.addRow(tr("Model"), self.model)
        connection.addLayout(form)
        controls = QHBoxLayout()
        listing = QPushButton(tr("List models"))
        listing.clicked.connect(lambda: self.bridge.submit("models", self.model_data()))
        self.test_button = QPushButton(tr("Synthetic connection / format test"))
        self.test_button.clicked.connect(self.start_connection_test)
        self.cancel_test_button = QPushButton(tr("Cancel test"))
        self.cancel_test_button.clicked.connect(
            lambda: self.bridge.submit("cancel_connection_test")
        )
        controls.addWidget(listing)
        controls.addWidget(self.test_button)
        controls.addWidget(self.cancel_test_button)
        connection.addLayout(controls)
        self.model_status = QLabel(
            tr(
                "The server/model is not started automatically. A generation "
                "test may trigger the server's own automatic loading "
                "settings."
            )
        )
        self.model_status.setWordWrap(True)
        # It shows model output and server-supplied names, never markup.
        self.model_status.setTextFormat(Qt.TextFormat.PlainText)
        connection.addWidget(self.model_status)
        self.test_status = QLabel()
        self.test_status.setWordWrap(True)
        self.test_status.setTextFormat(Qt.TextFormat.PlainText)
        connection.addWidget(self.test_status)
        self.test_timer = QTimer(self)
        self.test_timer.setInterval(1000)
        self.test_timer.timeout.connect(self.show_connection_test)
        self.set_testing(False)
        advanced = QGroupBox(tr("Advanced generation settings"))
        advanced.setCheckable(True)
        advanced.setChecked(False)
        advanced.setToolTip(
            tr("Start with defaults; check this to show additional settings if needed.")
        )
        advanced_content = QWidget()
        settings = QFormLayout(advanced_content)
        advanced_layout = QVBoxLayout(advanced)
        advanced_layout.addWidget(advanced_content)
        advanced_content.setVisible(False)
        advanced.toggled.connect(advanced_content.setVisible)
        self.context_tokens = QSpinBox()
        self.context_tokens.setRange(512, 1_048_576)
        self.context_tokens.setValue(DEFAULT_CONTEXT_TOKENS)
        self.output_tokens = QSpinBox()
        self.output_tokens.setRange(128, 8192)
        self.output_tokens.setValue(2048)
        self.temperature = QDoubleSpinBox()
        self.temperature.setRange(0, 2)
        self.temperature.setSingleStep(0.1)
        self.temperature.setValue(0.2)
        self.structured = QCheckBox(tr("Constrain output with JSON Schema"))
        self.structured.setChecked(True)
        self.reasoning = QComboBox()
        for label, mode in (
            (tr("Server default"), "default"),
            (tr("Adaptive budget (llama.cpp)"), "adaptive"),
            (tr("Off"), "none"),
        ):
            self.reasoning.addItem(label, mode)
        self.reasoning.setToolTip(tr(
            "Adaptive budget lets the model reason in proportion to each record: short "
            "interface text gets little, long text and verified neighbouring dialogue get "
            "more. Off may lower quality for context-dependent text. Changing this setting "
            "requires a matching reviewed pilot."
        ))
        self.dialogue_context = QCheckBox(tr("Use verified neighbouring dialogue"))
        self.dialogue_context.setToolTip(tr(
            "Use up to two source utterances on each side within a verified Ren'Py segment. "
            "Uncertain order and Unity term tables use isolated translation. "
            "Changing this setting requires a matching reviewed pilot."
        ))
        settings.addRow(tr("Context token limit"), self.context_tokens)
        settings.addRow(tr("Output token budget"), self.output_tokens)
        settings.addRow(tr("Generation diversity"), self.temperature)
        settings.addRow(self.structured)
        settings.addRow(tr("Model reasoning"), self.reasoning)
        self.sync_reasoning_options()
        settings.addRow(self.dialogue_context)
        layout.addWidget(advanced)
        layout.addStretch()
        self.model.currentIndexChanged.connect(self.model_selected)
        self.model.editTextChanged.connect(self.update_next_step)
        self.provider.currentIndexChanged.connect(self.provider_selected)

    def policy_tab(self):
        layout = self.tab(tr("4 · Glossary"))
        layout.addWidget(
            QLabel(
                tr(
                    "Terms are user preferences, not official translations. "
                    "Changes do not automatically retranslate records."
                )
            )
        )
        terms = self.section(layout, tr("Terminology"))
        self.glossary = QTableWidget(0, 5)
        self.glossary.setHorizontalHeaderLabels(
            [
                tr("Source term"),
                tr("Translation / preserved name"),
                tr("Rule"),
                tr("Applies to"),
                tr("Category (empty: all)"),
            ]
        )
        self.glossary.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.glossary.setMinimumHeight(180)
        terms.addWidget(self.glossary)
        add = QPushButton(tr("Add term"))
        add.clicked.connect(lambda: self.add_rule())
        remove = QPushButton(tr("Remove selected term"))
        remove.clicked.connect(
            lambda: (
                self.glossary.removeRow(self.glossary.currentRow())
                if self.glossary.currentRow() >= 0
                else None
            )
        )
        self.template_button = QPushButton(tr("Apply template…"))
        self.template_button.setEnabled(False)
        self.template_button.clicked.connect(self.preview_policy_template)
        row = QHBoxLayout()
        row.addWidget(add)
        row.addWidget(remove)
        row.addWidget(self.template_button)
        terms.addLayout(row)
        page_layout = layout
        layout = self.section(layout, tr("Style and policy"))
        layout.addWidget(
            QLabel(tr("Category style (the default rule applies to other categories)"))
        )
        self.style_category = QComboBox()
        self.style_category.addItem(tr("Default"), "default")
        self.style_category.currentIndexChanged.connect(self.style_selected)
        layout.addWidget(self.style_category)
        # Not named "style": that would shadow QWidget.style().
        self.style_editor = QTextEdit(DEFAULT_STYLE)
        self.style_editor.setMaximumHeight(120)
        layout.addWidget(self.style_editor)
        save = QPushButton(tr("Save glossary / style version"))
        save.clicked.connect(self.save_policy)
        layout.addWidget(save)
        self.template_origin = QLabel("")
        self.template_origin.setWordWrap(True)
        self.template_origin.setVisible(False)
        layout.addWidget(self.template_origin)
        self.template_restore_button = QPushButton(tr("Restore previous glossary/style"))
        self.template_restore_button.setVisible(False)
        self.template_restore_button.clicked.connect(self.preview_template_restore)
        layout.addWidget(self.template_restore_button)
        policy_note = QLabel(tr(
            "Save glossary/style changes to apply them to new requests without another pilot. "
            "Active requests keep their settings; existing translations are unchanged."
        ))
        policy_note.setWordWrap(True)
        layout.addWidget(policy_note)
        self.impact_note = QLabel(
            tr("Policy changes do not automatically translate or change approvals.")
        )
        self.impact_note.setWordWrap(True)
        layout.addWidget(self.impact_note)
        affected = QPushButton(tr("Show only affected records in Review"))
        affected.clicked.connect(self.show_affected)
        layout.addWidget(affected)
        self.affected_job_button = QPushButton(
            tr("Generate candidates for first 10 affected records")
        )
        self.affected_job_button.setEnabled(False)
        self.affected_job_button.setToolTip(
            tr(
                "Approved text is preserved; review new candidates in the job"
                " report or record history."
            )
        )
        self.affected_job_button.clicked.connect(
            lambda: self.submit_translation("create_affected_job", {"profile": self.profile()})
        )
        layout.addWidget(self.affected_job_button)
        self.control_marker_section(page_layout)
        self.presentation_tag_section(page_layout)

    def control_marker_section(self, page_layout):
        layout = self.section(page_layout, tr("Fixed control markers"))
        note = QLabel(tr(
            "Some games test displayed text for a fixed literal, for example a menu choice "
            "that ends with ' (disabled)'. Listed markers are kept exactly: the model sees "
            "them as protected tokens, translations that change, move, remove or add one are "
            "refused, and the text around a separator stays translatable. Applies to Ren'Py "
            "records. Saving changes the pilot identity: a new reviewed pilot is needed."
        ))
        note.setWordWrap(True)
        layout.addWidget(note)
        self.control_marker_table = QTableWidget(0, 3)
        self.control_marker_table.setHorizontalHeaderLabels(
            [tr("Exact marker text"), tr("Role"), tr("Static evidence")]
        )
        self.control_marker_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch
        )
        self.control_marker_table.setMinimumHeight(120)
        layout.addWidget(self.control_marker_table)
        row = QHBoxLayout()
        detect = QPushButton(tr("Find candidates in verified sources"))
        detect.setToolTip(tr(
            "Reads the stored, hash-verified script snapshot without running it and lists "
            "literals the game's code tests with in, split, replace and similar methods "
            "that also occur in translatable records. Nothing is saved until you save."
        ))
        detect.clicked.connect(lambda: self.bridge.submit("control_marker_candidates", {}))
        add = QPushButton(tr("Add marker"))
        add.clicked.connect(lambda: self.add_control_marker())
        remove = QPushButton(tr("Remove selected marker"))
        remove.clicked.connect(
            lambda: (
                self.control_marker_table.removeRow(self.control_marker_table.currentRow())
                if self.control_marker_table.currentRow() >= 0
                else None
            )
        )
        save = QPushButton(tr("Save control markers"))
        save.clicked.connect(self.save_control_markers)
        for button in (detect, add, remove, save):
            row.addWidget(button)
        layout.addLayout(row)
        self.control_marker_state = QLabel(tr("No control markers are active."))
        self.control_marker_state.setWordWrap(True)
        layout.addWidget(self.control_marker_state)

    def add_control_marker(self, value: dict[str, Any] | None = None) -> None:
        value = value or {}
        row = self.control_marker_table.rowCount()
        self.control_marker_table.insertRow(row)
        self.control_marker_table.setItem(row, 0, QTableWidgetItem(value.get("literal") or ""))
        combo = QComboBox()
        combo.addItem(tr("Suffix: kept at the end where the source ends with it"), "suffix")
        combo.addItem(tr("Separator: text on both sides stays translatable"), "separator")
        combo.setCurrentIndex(1 if value.get("role") == "separator" else 0)
        self.control_marker_table.setCellWidget(row, 1, combo)
        evidence = QTableWidgetItem(control_marker_evidence(value))
        evidence.setFlags(evidence.flags() & ~Qt.ItemFlag.ItemIsEditable)
        evidence.setToolTip("\n".join(
            f"{item['file']}:{item['line']} ({item['use']})"
            for item in value.get("evidence") or []
        ))
        self.control_marker_table.setItem(row, 2, evidence)

    def control_marker_rows(self) -> list[dict[str, Any]]:
        markers = []
        for row in range(self.control_marker_table.rowCount()):
            role = cast(QComboBox, self.control_marker_table.cellWidget(row, 1))
            literal = table_item(self.control_marker_table, row, 0).text()
            if literal:
                markers.append({"literal": literal, "role": role.currentData()})
        return markers

    def save_control_markers(self) -> None:
        self.bridge.submit("set_control_markers", {"markers": self.control_marker_rows()})

    def show_control_marker_candidates(self, result: dict[str, Any]) -> None:
        present = {item["literal"] for item in self.control_marker_rows()}
        added = 0
        for candidate in result["candidates"]:
            if candidate["literal"] not in present:
                self.add_control_marker(candidate)
                added += 1
        QMessageBox.information(
            self,
            tr("Fixed control markers"),
            tr(
                "{p0} candidates found in {p1} verified script files; {p2} were added to the "
                "table. Check the evidence and records of each row, remove rows that are not "
                "control markers, then save. Nothing has been saved yet.",
                p0=f"{len(result['candidates'])}", p1=f"{result['members']}", p2=f"{added}",
            ),
        )

    def presentation_tag_section(self, page_layout):
        layout = self.section(page_layout, tr("Presentation-only tags"))
        note = QLabel(tr(
            "A game's custom Ren'Py text tag may change the text it encloses, so each one "
            "raises a review hint. List here the custom tags that only colour or size text, "
            "for example a requirement line of a menu choice; they no longer raise that hint. "
            "Tags stay protected and checked as before. Only names you save are used."
        ))
        note.setWordWrap(True)
        layout.addWidget(note)
        self.presentation_tag_table = QTableWidget(0, 2)
        self.presentation_tag_table.setHorizontalHeaderLabels(
            [tr("Custom tag name"), tr("Records")]
        )
        self.presentation_tag_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch
        )
        self.presentation_tag_table.setMinimumHeight(100)
        layout.addWidget(self.presentation_tag_table)
        row = QHBoxLayout()
        detect = QPushButton(tr("Find custom tags in sources"))
        detect.setToolTip(tr(
            "Counts the custom tags of the project's Ren'Py records without running any "
            "game code. Whether a tag is presentation-only is your decision; nothing is "
            "saved until you save."
        ))
        detect.clicked.connect(lambda: self.bridge.submit("presentation_tag_candidates", {}))
        add = QPushButton(tr("Add tag"))
        add.clicked.connect(lambda: self.add_presentation_tag())
        remove = QPushButton(tr("Remove selected tag"))
        remove.clicked.connect(
            lambda: (
                self.presentation_tag_table.removeRow(self.presentation_tag_table.currentRow())
                if self.presentation_tag_table.currentRow() >= 0
                else None
            )
        )
        save = QPushButton(tr("Save presentation tags"))
        save.clicked.connect(self.save_presentation_tags)
        for button in (detect, add, remove, save):
            row.addWidget(button)
        layout.addLayout(row)
        self.presentation_tag_state = QLabel(tr("No presentation-only tags are active."))
        self.presentation_tag_state.setWordWrap(True)
        layout.addWidget(self.presentation_tag_state)

    def add_presentation_tag(self, value: dict[str, Any] | None = None) -> None:
        value = value or {}
        row = self.presentation_tag_table.rowCount()
        self.presentation_tag_table.insertRow(row)
        self.presentation_tag_table.setItem(row, 0, QTableWidgetItem(value.get("name") or ""))
        evidence = QTableWidgetItem(
            tr("{p0} records ({p1} tags)", p0=f"{value['records']}",
               p1=f"{value['occurrences']}")
            if "records" in value else tr("Saved tag")
        )
        evidence.setFlags(evidence.flags() & ~Qt.ItemFlag.ItemIsEditable)
        self.presentation_tag_table.setItem(row, 1, evidence)

    def presentation_tag_rows(self) -> list[str]:
        names = []
        for row in range(self.presentation_tag_table.rowCount()):
            name = table_item(self.presentation_tag_table, row, 0).text().strip()
            if name:
                names.append(name)
        return names

    def save_presentation_tags(self) -> None:
        self.bridge.submit("set_presentation_tags", {"tags": self.presentation_tag_rows()})

    def show_presentation_tag_candidates(self, result: dict[str, Any]) -> None:
        present = set(self.presentation_tag_rows())
        added = skipped = 0
        for candidate in result["candidates"]:
            if candidate["name"] in present:
                continue
            # The table never offers more tags than one policy can save.
            if self.presentation_tag_table.rowCount() >= MAX_PRESENTATION_TAGS:
                skipped += 1
                continue
            self.add_presentation_tag(candidate)
            added += 1
        message = tr(
            "{p0} custom tags found in {p1} Ren'Py records; {p2} were added to the table. "
            "Keep only tags that change appearance and never the words, remove the "
            "others, then save. Nothing has been saved yet.",
            p0=f"{len(result['candidates'])}", p1=f"{result['records']}", p2=f"{added}",
        )
        if skipped:
            message += " " + tr(
                "A policy holds at most {p0} tags, so {p1} less frequent candidates were "
                "not added; remove rows to add others.",
                p0=f"{MAX_PRESENTATION_TAGS}", p1=f"{skipped}",
            )
        QMessageBox.information(self, tr("Presentation-only tags"), message)

    def translation_tab(self):
        layout = self.tab(tr("5 · Translate"))
        page_layout = layout
        layout = self.section(page_layout, tr("Representative pilot"))
        parallel_row = QFormLayout()
        self.parallel_requests = QSpinBox()
        self.parallel_requests.setRange(1, MAX_PARALLEL_REQUESTS)
        self.parallel_requests.setValue(1)
        self.parallel_requests.setToolTip(
            tr(
                "Concurrent requests supported by the server. Each queued "
                "generation request waits up to 30 minutes. Translation "
                "continues when minimized. Memory errors pause the job."
            )
        )
        parallel_row.addRow(tr("Parallel requests"), self.parallel_requests)
        layout.addLayout(parallel_row)
        layout.addWidget(
            QLabel(
                tr(
                    "First prepare a representative pilot of up to 200 records "
                    "from different categories and lengths. Full-game jobs "
                    "require pilot review. Automated checks do not replace human "
                    "quality review."
                )
            )
        )
        self.pilot_button = QPushButton(tr("Prepare and start representative pilot"))
        self.pilot_button.setProperty("role", "primary")
        self.pilot_button.setEnabled(False)
        self.pilot_button.clicked.connect(self.start_pilot)
        layout.addWidget(self.pilot_button)
        layout = self.section(page_layout, tr("Job activity"))
        row = QHBoxLayout()
        self.pause_button = QPushButton(tr("Pause"))
        self.pause_button.clicked.connect(lambda: self.bridge.submit("pause"))
        self.resume_button = QPushButton(tr("Resume"))
        self.resume_button.clicked.connect(
            lambda: (
                self.bridge.submit(
                    "run_job",
                    {
                        "job_id": self.current_job,
                        "parallel_requests": self.parallel_requests.value(),
                        "model_selection": self.model_data(),
                    },
                )
                if self.current_job
                else None
            )
        )
        self.cancel_button = QPushButton(tr("Cancel job"))
        self.cancel_button.clicked.connect(
            lambda: self.bridge.submit("cancel", {"job_id": self.current_job})
        )
        for button in (self.pause_button, self.resume_button, self.cancel_button):
            button.setEnabled(False)
            row.addWidget(button)
        layout.addLayout(row)
        self.job_combo = QComboBox()
        self.job_combo.currentIndexChanged.connect(self.job_selected)
        layout.addWidget(self.job_combo)
        self.job_status = QLabel(tr("No job has started yet."))
        self.job_status.setWordWrap(True)
        layout.addWidget(self.job_status)
        self.job_progress = QProgressBar()
        self.job_progress.setRange(0, 1)
        self.job_progress.setValue(0)
        self.job_progress.setFormat(tr("No jobs yet"))
        layout.addWidget(self.job_progress)
        layout = self.section(page_layout, tr("Full translation"))
        self.bulk_note = QLabel(
            tr("Bulk job unavailable: representative pilot and human review are incomplete.")
        )
        self.bulk_note.setWordWrap(True)
        layout.addWidget(self.bulk_note)
        self.pilot_profile_button = QPushButton(tr("Use reviewed pilot settings"))
        self.pilot_profile_button.setVisible(False)
        self.pilot_profile_button.clicked.connect(self.use_pilot_profile)
        layout.addWidget(self.pilot_profile_button)
        report = QPushButton(tr("Selected job measurements / review report"))
        report.clicked.connect(
            lambda: (
                self.bridge.submit("job_report", {"job_id": self.current_job})
                if self.current_job
                else None
            )
        )
        layout.addWidget(report)
        self.bulk_button = QPushButton(tr("Start bulk translation of pending records"))
        self.bulk_button.setEnabled(False)
        self.bulk_button.clicked.connect(self.preview_bulk_job)
        layout.addWidget(self.bulk_button)
        layout.addStretch()

    def review_tab(self):
        layout = self.tab(tr("6 · Review"), scroll=False)
        layout.setSpacing(10)
        layout.setContentsMargins(24, 16, 24, 16)
        row = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("Search source, translation or record key…"))
        self.search.textChanged.connect(self.search_changed)
        self.status_filter = QComboBox()
        self.status_filter.addItem(tr("All statuses"), None)
        for key, label in STATUS.items():
            self.status_filter.addItem(label, key)
        self.status_filter.currentIndexChanged.connect(self.filter_changed)
        self.category_filter = QComboBox()
        self.category_filter.addItem(tr("All categories"), None)
        self.category_filter.currentIndexChanged.connect(self.filter_changed)
        row.addWidget(self.search, 1)
        row.addWidget(self.status_filter)
        row.addWidget(self.category_filter)
        layout.addLayout(row)
        filters = QHBoxLayout()
        self.affected_filter = QCheckBox(tr("Affected by glossary / style"))
        self.affected_filter.toggled.connect(self.filter_changed)
        filters.addWidget(self.affected_filter)
        # Narrowing filters shared by the listing, bulk actions and the local reviewer.
        self.file_prefix_filter = QLineEdit()
        self.file_prefix_filter.setPlaceholderText(tr("File path prefix"))
        self.file_prefix_filter.setToolTip(tr(
            "Case-sensitive start of the source file path, for example game/script. "
            "Backslashes are read as /."
        ))
        self.key_prefix_filter = QLineEdit()
        self.key_prefix_filter.setPlaceholderText(tr("Record key prefix"))
        self.key_prefix_filter.setToolTip(tr(
            "Case-sensitive start of the record key, for example dialogue/start."
        ))
        self.speaker_filter = QLineEdit()
        self.speaker_filter.setPlaceholderText(tr("Speaker (exact)"))
        self.speaker_filter.setToolTip(tr(
            "Exact Ren'Py speaker as shown in the record context; narrator selects narration."
        ))
        for edit in (self.file_prefix_filter, self.key_prefix_filter, self.speaker_filter):
            edit.setMaxLength(MAX_FILTER_TEXT)
            edit.setMaximumWidth(170)
            edit.textChanged.connect(self.search_changed)
            filters.addWidget(edit)
        self.origin_filter = QComboBox()
        self.origin_filter.addItem(tr("All origins"), None)
        self.origin_filter.addItem(tr("Model"), "model")
        self.origin_filter.addItem(tr("Translation memory"), "translation_memory")
        self.origin_filter.addItem(tr("Manual edit"), "manual")
        self.origin_filter.addItem(tr("Import"), "import")
        self.origin_filter.setAccessibleName(tr("Translation origin"))
        self.origin_filter.currentIndexChanged.connect(self.filter_changed)
        filters.addWidget(self.origin_filter)
        self.local_review_filter = QComboBox()
        self.local_review_filter.addItem(tr("Any local review"), None)
        self.local_review_filter.addItem(tr("No local reviewer codes"), "clean")
        self.local_review_filter.addItem(tr("With local reviewer codes"), "flagged")
        self.local_review_filter.addItem(tr("Not locally reviewed"), "unreviewed")
        self.local_review_filter.setAccessibleName(tr("Local reviewer"))
        self.local_review_filter.currentIndexChanged.connect(self.filter_changed)
        filters.addWidget(self.local_review_filter)
        filters.addStretch()
        self.bulk_review_button = ActionMenu(tr("Bulk actions"))
        self.bulk_review_menu = self.bulk_review_button.actions_menu
        self.bulk_review_menu.addAction(
            tr("Approve translations identical to source…"),
            lambda: self.preview_matching_review("approve_identical"),
        )
        self.bulk_review_menu.addAction(
            tr("Return empty translations to pending…"),
            lambda: self.preview_matching_review("reset_empty"),
        )
        self.filtered_approval_action = self.bulk_review_menu.addAction(
            tr("Approve filtered translations…"), self.preview_filtered_approval,
        )
        for action in self.bulk_review_menu.actions():
            action.setToolTip(tr(
                "Applies to all pages matching the current filters. Preview before applying."
            ))
        # Translation memory ignores the review filters and covers every active record.
        self.translation_memory_action = self.bulk_review_menu.addAction(
            tr("Reuse translation memory…"), self.preview_translation_memory,
        )
        self.translation_memory_action.setToolTip(memory_scope_note())
        # Explicit only: sends the filtered records to the already running model server.
        self.local_review_action = self.bulk_review_menu.addAction(
            tr("Run local reviewer…"), self.preview_local_review,
        )
        self.local_review_action.setToolTip(tr(
            "Asks the selected local model to add issue codes to current translations in the "
            "current filters. It never starts a server, edits text or approves."
        ))
        self.local_review_pause_action = self.bulk_review_menu.addAction(
            tr("Pause local review"), self.pause_local_review,
        )
        self.local_review_pause_action.setToolTip(tr(
            "Stops sending after the active requests finish. Completed reviews are kept."
        ))
        self.local_review_resume_action = self.bulk_review_menu.addAction(
            tr("Resume local review"), self.resume_local_review,
        )
        self.local_review_resume_action.setToolTip(tr(
            "Continues the paused or stopped local review with the same model and records, "
            "without a new preview."
        ))
        self.local_review_cancel_action = self.bulk_review_menu.addAction(
            tr("Cancel local review"), self.cancel_local_review,
        )
        self.update_local_review_actions()
        self.bulk_review_button.setMenu(self.bulk_review_menu)
        self.bulk_review_menu.setToolTipsVisible(True)
        filters.addWidget(self.bulk_review_button)
        layout.addLayout(filters)
        self.review_splitter = QSplitter(Qt.Orientation.Vertical)
        self.review_splitter.setChildrenCollapsible(False)
        records = QWidget()
        records.setMinimumHeight(150)
        records_layout = QVBoxLayout(records)
        records_layout.setContentsMargins(0, 0, 0, 0)
        self.review_model = ReviewModel()
        self.table = ReviewTable()
        self.table.setModel(self.review_model)
        self.table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableView.SelectionMode.SingleSelection)
        self.table.setWordWrap(False)
        self.table.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.setShowGrid(False)
        self.table.setMinimumHeight(100)
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.table.selectionModel().selectionChanged.connect(self.selection_changed)
        records_layout.addWidget(self.table, 1)
        pagination = QHBoxLayout()
        self.previous_page = QPushButton(tr("Previous 200"))
        self.previous_page.clicked.connect(lambda: self.change_page(-REVIEW_PAGE_SIZE))
        self.next_page = QPushButton(tr("Next 200"))
        self.next_page.clicked.connect(lambda: self.change_page(REVIEW_PAGE_SIZE))
        self.previous_page.setEnabled(False)
        self.next_page.setEnabled(False)
        self.page_label = QLabel(tr("0 records"))
        pagination.addWidget(self.previous_page)
        pagination.addStretch()
        pagination.addWidget(self.page_label)
        pagination.addStretch()
        pagination.addWidget(self.next_page)
        records_layout.addLayout(pagination)
        self.review_splitter.addWidget(records)
        editor_workspace = QWidget()
        editor_workspace.setMinimumHeight(200)
        editor_layout = QVBoxLayout(editor_workspace)
        editor_layout.setContentsMargins(0, 8, 0, 0)
        editor_layout.setSpacing(10)
        self.record_identity = ui_label(tr("Select a record to review"))
        self.record_identity.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        editor_layout.addWidget(self.record_identity)
        self.review_panels = QTabWidget()
        editor_layout.addWidget(self.review_panels, 1)
        comparison = QWidget()
        comparison_layout = QVBoxLayout(comparison)
        comparison_layout.setContentsMargins(0, 8, 0, 0)
        self.review_panels.addTab(comparison, tr("Text comparison"))
        self.editor_splitter = QSplitter()
        self.editor_splitter.setChildrenCollapsible(False)
        self.source_editor = QTextEdit()
        self.source_editor.setReadOnly(True)
        self.translation_editor = DataTextEdit()
        self.source_editor.setMinimumHeight(90)
        self.translation_editor.setMinimumHeight(90)
        self.translation_editor.textChanged.connect(self.editor_changed)
        self.source_editor.setPlaceholderText(tr("Source text appears here"))
        self.translation_editor.setPlaceholderText(tr("Select a record to edit its translation"))
        self.editor_splitter.addWidget(editor_panel(tr("Source"), self.source_editor))
        self.editor_splitter.addWidget(editor_panel(tr("Translation"), self.translation_editor))
        self.editor_splitter.setSizes([500, 500])
        comparison_layout.addWidget(self.editor_splitter, 1)
        self.review_splitter.addWidget(editor_workspace)
        self.review_splitter.setSizes([290, 260])
        self.review_splitter.setStretchFactor(0, 1)
        self.review_splitter.setStretchFactor(1, 1)
        layout.addWidget(self.review_splitter, 1)
        self.review_inspector = QWidget()
        inspector_layout = QVBoxLayout(self.review_inspector)
        inspector_layout.setContentsMargins(0, 8, 0, 0)
        self.review_panels.addTab(scroll_page(self.review_inspector), tr("Reference and checks"))
        self.dialogue_references = QTextEdit()
        self.dialogue_references.setReadOnly(True)
        self.dialogue_references.hide()
        inspector_layout.addWidget(self.dialogue_references)
        self.inspector_details = ui_label("")
        self.inspector_details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.review_details = ReviewNotice(
            tr("Select a record. Automated checks do not guarantee meaning."),
            self.inspector_details,
        )
        self.review_details.setTextFormat(Qt.TextFormat.PlainText)
        self.review_details.setWordWrap(True)
        inspector_layout.addWidget(self.inspector_details)
        inspector_layout.addStretch()
        layout.addWidget(self.review_details)
        self.draft_status = ui_label(tr("No draft."))
        layout.addWidget(self.draft_status)
        self.record_actions = ActionMenu(tr("Record tools"))
        self.discard_draft = QPushButton(tr("Remove draft and open current translation"))
        self.discard_draft.clicked.connect(self.discard_current_draft)
        self.discard_draft.setEnabled(False)
        editing = QHBoxLayout()
        save = self.save_translation = QPushButton(tr("Save edits"))
        save.setEnabled(False)
        save.clicked.connect(self.save_edit)
        approve = self.approve_translation = QPushButton(tr("Approve translation"))
        approve.setEnabled(False)
        approve.setToolTip(tr("Approve this translation manually"))
        approve.setProperty("role", "primary")
        approve.clicked.connect(self.approve)
        editing.addWidget(save)
        editing.addWidget(approve)
        retranslate = QPushButton(tr("Generate a new candidate for the selected record"))
        retranslate.clicked.connect(self.retranslate_selected)
        self.record_actions.add_control(retranslate)
        history = QPushButton(tr("History / new translation candidates"))
        history.clicked.connect(
            lambda: (
                self.bridge.submit("history", {"unit_id": self.current_item["unit_id"]})
                if self.current_item
                else None
            )
        )
        self.record_actions.add_control(history)
        editing.addStretch()
        editing.addWidget(self.record_actions)
        layout.addLayout(editing)
        self.retranslate_page_button = QPushButton(tr("Retranslate records on this page"))
        self.retranslate_page_button.setEnabled(False)
        self.retranslate_page_button.setToolTip(tr(
            "Send this filtered page (up to 200 records) through the translation queue. "
            "Drafts and active records are excluded; approved translations keep their current "
            "text and receive history candidates. A matching reviewed pilot is required."
        ))
        self.retranslate_page_button.clicked.connect(self.retranslate_page)
        self.bulk_review_menu.addSeparator()
        self.bulk_review_button.add_control(self.retranslate_page_button)
        batch = QPushButton(tr("Approve reviewed translations on this page…"))
        batch.clicked.connect(self.approve_page)
        self.bulk_review_button.add_control(batch)
        self.plural_button = QPushButton(tr("Edit plural branches"))
        self.plural_button.setEnabled(False)
        self.plural_button.setToolTip(
            tr("Select a record with multiple supported plural branches.")
        )
        self.plural_button.clicked.connect(self.edit_plural_branches)
        self.record_actions.add_control(self.plural_button)
        self.record_actions.actions_menu.addSeparator()
        self.record_actions.add_control(self.discard_draft)
        quality_audit = QPushButton(tr("Recheck quality of existing translations"))
        quality_audit.clicked.connect(lambda: self.bridge.submit("quality_audit"))
        self.bulk_review_button.add_control(quality_audit)
        self.approve_all_button = QPushButton(tr("Approve all translations…"))
        self.approve_all_button.setIcon(
            QApplication.style().standardIcon(QStyle.StandardPixmap.SP_MessageBoxWarning)
        )
        self.approve_all_button.setToolTip(
            tr("Pending translations across the whole project. Two-step verification is required.")
        )
        self.approve_all_button.clicked.connect(self.approve_all_translations)
        self.bulk_review_menu.addSeparator()
        self.bulk_review_button.add_control(self.approve_all_button)

    def export_tab(self):
        layout = self.tab(tr("7 · Export"))
        note = QLabel(
            tr(
                "Existing game files are not modified. Use Apply to game to "
                "install. A JSON translation project is not an installable "
                "game patch."
            )
        )
        note.setWordWrap(True)
        self.export_note = note
        layout.addWidget(note)
        export = QPushButton(tr("Export translation project as JSON"))
        export.clicked.connect(lambda: self.bridge.submit("export"))
        preview = QPushButton(tr("Preview JSON import…"))
        preview.clicked.connect(self.preview_import)
        self.import_button = QPushButton(tr("Import eligible translations from preview"))
        self.import_button.setEnabled(False)
        self.import_button.clicked.connect(
            lambda: self.bridge.submit("import_apply", {"path": self.import_path})
        )
        self.restore_button = QPushButton(tr("Restore selected JSON into an empty project"))
        self.restore_button.setEnabled(False)
        self.restore_button.clicked.connect(
            lambda: self.bridge.submit("import_restore", {"path": self.import_path})
        )
        project_export = self.section(layout, tr("Project exchange and backup"))
        project_export.addWidget(export)
        delivery = self.section(layout, tr("Approved translation delivery"))
        self.textasset_export_button = QPushButton(tr("Export approved game-text payloads"))
        self.textasset_export_button.setToolTip(tr(
            "Creates staged text files in the project. This does not install a game translation."
        ))
        self.textasset_export_button.clicked.connect(lambda: self.bridge.submit(
            "textasset_export", {"project_id": self.current_project_id}
        ))
        delivery.addWidget(self.textasset_export_button)
        self.renpy_available = False
        # The route check parses engine files; it reruns only when its inputs change.
        self.renpy_route_key: tuple[Any, ...] | None = None
        self.renpy_export_group = QGroupBox(tr("Ren'Py native-file export"))
        native_layout = QVBoxLayout(self.renpy_export_group)
        native_layout.addWidget(QLabel(tr("Ren'Py target language identifier")))
        self.renpy_language = QLineEdit()
        native_layout.addWidget(self.renpy_language)
        native_note = QLabel(tr(
            "Enter the Ren'Py identifier for the project's target language, for example turkish. "
            "A language code is not mapped automatically. Native files stay in the project. "
            "The installation ZIP adds approved translation files and fixed helpers to the "
            "selected game; format-4 ZIPs can also add an Alt+L language selector."
        ))
        native_note.setWordWrap(True)
        native_layout.addWidget(native_note)
        self.renpy_route_label = QLabel()
        self.renpy_route_label.setWordWrap(True)
        native_layout.addWidget(self.renpy_route_label)
        self.renpy_route_timer = QTimer(self)
        self.renpy_route_timer.setSingleShot(True)
        self.renpy_route_timer.setInterval(400)
        self.renpy_route_timer.timeout.connect(self.request_renpy_route)
        self.renpy_export_button = QPushButton(tr("Export approved Ren'Py files"))
        self.renpy_export_button.setEnabled(False)
        self.renpy_export_button.clicked.connect(self.prepare_renpy_export)
        self.renpy_language.textChanged.connect(self.update_renpy_actions)
        native_layout.addWidget(self.renpy_export_button)
        self.renpy_package_button = QPushButton(tr("Create a Ren'Py installation ZIP"))
        self.renpy_package_button.setEnabled(False)
        self.renpy_package_button.setToolTip(tr(
            "Adds approved translations to the selected game; no full game copy "
            "or original-file replacement."
        ))
        self.renpy_package_button.clicked.connect(lambda: self.prepare_renpy_export(package=True))
        native_layout.addWidget(self.renpy_package_button)
        self.font_check_token: str | None = None
        self.font_check_totals: dict[str, Any] | None = None
        self.font_check_button = QPushButton(tr("Check game fonts"))
        self.font_check_button.setToolTip(tr(
            "Lists characters of the translations and the usual letters of the target language "
            "that game font files lack, and the script lines that name those files. It cannot "
            "tell which fonts the game uses."
        ))
        self.font_check_button.clicked.connect(self.request_font_check)
        native_layout.addWidget(self.font_check_button)
        # Font and script names are untrusted; the result is always plain text.
        self.font_check_label = QLabel()
        self.font_check_label.setTextFormat(Qt.TextFormat.PlainText)
        self.font_check_label.setWordWrap(True)
        self.font_check_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        native_layout.addWidget(self.font_check_label)
        self.renpy_export_group.setVisible(False)
        delivery.addWidget(self.renpy_export_group)
        self.shareable_export_button = QPushButton(tr("Create a shareable translation ZIP"))
        self.shareable_available = False
        self.shareable_export_button.setEnabled(False)
        self.shareable_export_button.setToolTip(
            tr(
                "Only approved text and required loader files. The recipient "
                "does not need this program or a model."
            )
        )
        self.shareable_export_button.clicked.connect(self.prepare_shareable_export)
        delivery.addWidget(self.shareable_export_button)
        self.shareable_note = QLabel(tr(
            "Shareable installation ZIPs are unavailable for this source adapter. "
            "Use approved game-text export; it is not an installation package."
        ))
        self.shareable_note.setWordWrap(True)
        self.shareable_note.setVisible(False)
        delivery.addWidget(self.shareable_note)
        backup = QPushButton(tr("Back up data, drafts and job history"))
        backup.setToolTip(
            tr(
                "The SQLite backup includes sources, translations, approvals,"
                " drafts and job history. Game, model and installation files "
                "are not copied."
            )
        )
        backup.clicked.connect(self.backup_project)
        project_export.addWidget(backup)
        self.runtime_export_button = QPushButton(
            tr("Select approved translations for a small trial…")
        )
        self.runtime_export_button.clicked.connect(self.prepare_runtime_export)
        delivery.addWidget(self.runtime_export_button)
        import_tools = Disclosure(tr("Preview JSON import…"))
        import_tools.content.addWidget(preview)
        import_tools.content.addWidget(self.import_button)
        import_tools.content.addWidget(self.restore_button)
        project_export.addWidget(import_tools)
        layout = self.section(layout, tr("Export results"))
        self.export_status = QTextEdit()
        self.export_status.setReadOnly(True)
        layout.addWidget(self.export_status)

    def choose_directory(self, field):
        value = QFileDialog.getExistingDirectory(self, tr("Select folder"), field.text())
        if value:
            field.setText(value)

    def select_ui_language(self, code):
        try:
            save_language(code)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(
                self, tr("Could not complete the operation"), localize(describe(exc)),
            )
            for action in self.language_actions.actions():
                action.setChecked(action.data() == preferred_language())
            return
        QMessageBox.information(
            self,
            tr("Language saved"),
            tr(
                "The interface language will change the next time you open UnityTranslator. "
                "Your project and active translation job are unchanged."
            ),
        )

    def open_help_document(self, name):
        if name not in ("README-WINDOWS.md", "SOURCE-ACCESS.md"):
            return
        folder = (
            Path(sys.executable).parent
            if getattr(sys, "frozen", False)
            else Path(__file__).resolve().parents[3] / "docs"
        )
        document = folder / name
        if name == "README-WINDOWS.md":
            guides = folder / "guide" if getattr(sys, "frozen", False) else folder.parent / "guide"
            document = guides / (active_language() + ".md")
        if not document.is_file() and not getattr(sys, "frozen", False):
            resource = (
                files("unitytranslator.resources").joinpath("guides", active_language() + ".md")
                if name == "README-WINDOWS.md"
                else files("unitytranslator.resources").joinpath("SOURCE-ACCESS.md")
            )
            document = Path(str(resource))
        if not document.is_file() or not QDesktopServices.openUrl(
            QUrl.fromLocalFile(str(document))
        ):
            QMessageBox.information(
                self,
                tr("Guide"),
                tr("You can open the document from the application folder:\n") + str(document),
            )

    def installation_tab(self):
        layout = self.tab(tr("8 · Apply to game"))
        note = QLabel(
            tr(
                "Only current human-approved translations are applied. "
                "General game compatibility is experimental; this does not "
                "launch the game. The game must be closed. Preparation shows "
                "a file plan; no game files are written before you approve "
                "it."
            )
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        self.installation_state = QLabel(tr("Open a project first."))
        self.installation_state.setWordWrap(True)
        layout.addWidget(self.installation_state)
        advanced = QGroupBox(tr("Optional: variable log file"))
        form = QFormLayout(advanced)
        self.installation_log = QLineEdit()
        self.installation_log.setPlaceholderText(
            tr("Full path relative to game root; e.g. Logs/game.log")
        )
        self.installation_log_reviewed = QCheckBox(
            tr("I choose to track only this log file separately")
        )
        form.addRow(tr("Exact file path"), self.installation_log)
        form.addRow(self.installation_log_reviewed)
        layout.addWidget(advanced)
        self.prepare_installation = QPushButton(
            tr("Prepare installation plan for approved translations")
        )
        self.prepare_installation.setEnabled(False)
        self.prepare_installation.clicked.connect(self.prepare_installation_plan)
        layout.addWidget(self.prepare_installation)
        self.remove_installation = QPushButton(tr("Disable translation and remove added files"))
        self.remove_installation.setEnabled(False)
        self.remove_installation.clicked.connect(self.remove_installation_plan)
        layout.addWidget(self.remove_installation)
        refresh = QPushButton(tr("Refresh installation status"))
        refresh.clicked.connect(self.refresh_installation)
        layout.addWidget(refresh)
        self.installation_details = QTextEdit()
        self.installation_details.setReadOnly(True)
        layout.addWidget(self.installation_details)

    def refresh_installation(self) -> None:
        if self.project_open:
            self.deployment_status_token = uuid4().hex
            self.bridge.submit(
                "deployment_status",
                {
                    "project_id": self.current_project_id,
                    "request_token": self.deployment_status_token,
                },
            )

    def prepare_installation_plan(self):
        if not self.project_open:
            return
        self.deployment_token = uuid4().hex
        self.setEnabled(False)
        self.installation_state.setText(tr("Preparing installation plan…"))
        self.bridge.submit(
            "deployment_prepare",
            {
                "project_id": self.current_project_id,
                "request_token": self.deployment_token,
                "log_file": self.installation_log.text().strip()
                if self.installation_log.isEnabled()
                else "",
                "log_reviewed": self.installation_log_reviewed.isChecked(),
            },
        )

    def remove_installation_plan(self):
        if not self.deployment:
            return
        names = "\n".join(item["target"] for item in self.deployment["files"])
        if (
            QMessageBox.question(
                self,
                tr("Remove added files"),
                tr(
                    "Only added files with matching ownership and hashes will be "
                    "removed. Modified files are preserved:\n"
                )
                + names,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            != QMessageBox.StandardButton.Yes
        ):
            return
        self.deployment_token = uuid4().hex
        self.setEnabled(False)
        self.installation_state.setText(tr("Checking added files and original file hashes…"))
        self.bridge.submit(
            "deployment_remove",
            {
                "project_id": self.current_project_id,
                "request_token": self.deployment_token,
                "plan_id": self.deployment["plan_id"],
                "user_action": True,
            },
        )

    def open_project(self):
        self.draft_deferred = (
            "open",
            {
                "game": self.game_path.text(),
                "project": self.project_path.text(),
                "source_language": self.source_language.currentText(),
                "target_language": self.target_language.currentText(),
            },
        )
        self.setEnabled(False)
        self.drafts.flush()
        self.draft_state_changed()

    def open_existing_project(self):
        value = QFileDialog.getExistingDirectory(
            self, tr("Select an existing project folder"), self.project_path.text()
        )
        if value:
            self.draft_deferred = ("open", {"project": value, "existing_only": True})
            self.setEnabled(False)
            self.drafts.flush()
            self.draft_state_changed()

    def show_project_folder(self):
        if self.open_project_folder:
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.open_project_folder))

    def backup_project(self):
        if self.project_open and not self.draft_deferred:
            self.draft_deferred = ("backup", None)
            self.setEnabled(False)
            self.drafts.flush()
            self.draft_state_changed()

    def submit_open_project(self, data):
        # A preview or run result of the previous project must not reach the next one.
        # A resume plan stays until the open replaces the project (see opened): a failed
        # open or the same project keeps it in the backend.
        self.local_review_token = None
        self.local_review_summary = None
        self.bridge.submit(
            "open",
            data,
        )
        self.statusBar().showMessage(tr("Opening project…"))

    def start_connection_test(self) -> None:
        profile = self.profile()
        self.model_status.clear()  # An earlier result must not read as this test's.
        self.set_testing(True, profile)
        self.bridge.submit("connection_test", profile)

    def set_testing(self, active: bool, profile: dict[str, Any] | None = None) -> None:
        """Show that a connection test runs; the server itself reports no progress."""
        self.test_profile, self.test_started = profile or {}, monotonic()
        used, offered = self.test_button, self.cancel_test_button
        if not active:
            used, offered = offered, used
        focused = used.hasFocus()
        self.cancel_test_button.setVisible(active or focused)
        offered.setEnabled(True)
        if focused:
            # Keyboard users stay on the button that replaces the one they pressed.
            offered.setFocus()
        self.test_button.setEnabled(not active)
        self.cancel_test_button.setVisible(active)
        self.test_status.setVisible(active)
        if active:
            self.show_connection_test()
            self.test_timer.start()
        else:
            self.test_timer.stop()

    def show_connection_test(self) -> None:
        elapsed = int(monotonic() - self.test_started)
        lines = [tr(
            "The connection test is running; the model has not finished its answer yet. "
            "{p0} s elapsed.", p0=f"{elapsed:,}",
        )]
        if elapsed >= SLOW_TEST_SECONDS:
            lines.append(tr(
                "This is slow for one short text. Another program that uses the graphics "
                "card, such as a game or a render, can cause this. You can wait or cancel."
            ))
            if (
                self.test_profile.get("provider") == "llama-cpp"
                and "reasoning_effort" not in self.test_profile
            ):
                lines.append(tr(
                    "This test uses the server's default model reasoning, which may be "
                    "unlimited. The adaptive budget in the advanced settings limits it."
                ))
        self.test_status.setText("\n".join(lines))

    def model_data(self) -> dict[str, Any]:
        return {
            "provider": self.provider.currentData(),
            "address": self.address.text(),
            "model": self.model.currentText(),
            "structured_output": self.structured.isChecked(),
            **({"reasoning_effort": self.reasoning_mode()}
               if self.reasoning_mode() != "default" else {}),
        }

    def profile(self):
        return {
            **self.model_data(),
            "context_tokens": self.context_tokens.value(),
            "output_tokens": self.output_tokens.value(),
            "temperature": self.temperature.value(),
            **({"dialogue_context": "source-window-v1"}
               if self.dialogue_context.isChecked() else {}),
            **({"prompt_version": self.prompt_version} if self.prompt_version else {}),
        }

    def apply_profile(self, profile: dict[str, Any], *, prompt: bool = False) -> None:
        """Show a stored profile's settings; ``prompt`` also keeps its prompt version.

        Only applied reviewed pilot settings keep an older prompt version, so a bulk job
        can match its pilot; any other profile selects the current bundled prompt.
        """
        self.prompt_version = profile.get("prompt_version") if prompt else None
        self.provider.setCurrentIndex(max(0, self.provider.findData(profile["provider"])))
        self.address.setText(profile["address"])
        self.model.setCurrentText(profile["model"])
        self.context_tokens.setValue(profile["context_tokens"])
        self.output_tokens.setValue(profile["output_tokens"])
        self.temperature.setValue(profile["temperature"])
        self.structured.setChecked(profile["structured_output"])
        self.reasoning.setCurrentIndex(
            max(0, self.reasoning.findData(profile.get("reasoning_effort", "default")))
        )
        self.sync_reasoning_options()
        self.dialogue_context.setChecked(profile.get("dialogue_context") == "source-window-v1")

    def use_pilot_profile(self):
        if not self.reviewed_pilot_id or not self.current_project_id:
            return
        if QMessageBox.question(
            self, tr("Use reviewed pilot settings"),
            tr("Use the reviewed pilot's model and generation settings? "
               "Current glossary/style settings and existing translations are kept."),
        ) != QMessageBox.StandardButton.Yes:
            return
        self.pilot_profile_token = uuid4().hex
        self.pilot_profile_button.setEnabled(False)
        self.bridge.submit("use_pilot_profile", {
            "project_id": self.current_project_id, "job_id": self.reviewed_pilot_id,
            "request_token": self.pilot_profile_token, "user_action": True,
        })

    def model_selected(self):
        value = self.model.currentData()
        if isinstance(value, dict) and value.get("context_tokens"):
            self.context_tokens.setValue(value["context_tokens"])

    def reasoning_mode(self):
        """The selected reasoning mode, or the server default where it is unsupported."""
        mode = self.reasoning.currentData()
        return mode if reasoning_supported(self.provider.currentData(), mode) else "default"

    def sync_reasoning_options(self):
        """Offer only modes the selected provider supports; never show an unsent mode."""
        # QComboBox always creates a QStandardItemModel; the stub returns the base model.
        reasoning_items = cast(QStandardItemModel, self.reasoning.model())
        for index in range(self.reasoning.count()):
            reasoning_items.item(index).setEnabled(
                reasoning_supported(self.provider.currentData(), self.reasoning.itemData(index))
            )
        if self.reasoning_mode() != self.reasoning.currentData():
            self.reasoning.setCurrentIndex(self.reasoning.findData("default"))

    def provider_selected(self):
        self.sync_reasoning_options()
        if self.address.text().strip() in ("http://127.0.0.1:1234", "http://127.0.0.1:8080"):
            self.address.setText(
                "http://127.0.0.1:1234"
                if self.provider.currentData() == "lm-studio"
                else "http://127.0.0.1:8080"
            )
        self.model.clear()
        self.model_status.setText(tr("Provider changed. List models or enter a model ID."))

    def focus_search(self):
        if self.project_open:
            self.tabs.setCurrentIndex(Page.REVIEW)
            self.search.setFocus()
            self.search.selectAll()

    def go_next_step(self):
        if self.project_open:
            self.tabs.setCurrentIndex(self.next_step.property("target_tab") or Page.SOURCES)

    def update_next_step(self) -> None:
        counts = self.project_totals
        if not counts or not self.project_open:
            return
        self.summary.setText(
            tr(
                "{p0} records · {p2} translations · {p4} approved · {p6} → {p8}",
                p0=f"{counts['total']:,}",
                p2=f"{counts['translated']:,}",
                p4=f"{counts['approved']:,}",
                p6=f"{self.source_language.currentText()}",
                p8=f"{self.target_language.currentText()}",
            )
        )
        if not counts["total"]:
            text, tab = tr("Next: extract game text"), Page.SOURCES
        elif counts["translated"] > counts["approved"]:
            text, tab = tr("Next: review translations"), Page.REVIEW
        elif counts["approved"] == counts["total"]:
            if self.installation_kit_available and not (
                self.deployment and self.deployment["status"] != "removed"
            ):
                text, tab = (
                    tr("Next: prepare installation plan for approved translations"),
                    Page.INSTALLATION,
                )
            else:
                text, tab = tr("Next: export the translation project"), Page.EXPORT
        elif not self.model.currentText().strip():
            text, tab = tr("Next: select your local model"), Page.MODEL
        else:
            text, tab = tr("Next: continue translating"), Page.TRANSLATION
        self.next_step.setText(text)
        self.next_step.setProperty("target_tab", int(tab))
        self.next_step.setEnabled(True)

    def add_rule(self, value: dict[str, Any] | None = None) -> None:
        value = value or {}
        row = self.glossary.rowCount()
        self.glossary.insertRow(row)
        for column, key in ((0, "source"), (1, "target"), (4, "category")):
            self.glossary.setItem(row, column, QTableWidgetItem(value.get(key) or ""))
        # The loaded rule keeps fields the table does not show (case_sensitive,
        # word_boundary), so saving never silently changes them.
        table_item(self.glossary, row, 0).setData(Qt.ItemDataRole.UserRole, dict(value))
        combo = QComboBox()
        combo.addItem(tr("Preferred translation"), "preferred_translation")
        combo.addItem(tr("Keep the name unchanged"), "preserve_name")
        combo.setCurrentIndex(1 if value.get("kind") == "preserve_name" else 0)
        self.glossary.setCellWidget(row, 2, combo)
        scope = QComboBox()
        for name in GLOSSARY_SCOPE_NAMES:
            scope.addItem(scope_label(name), name)
        scope.setCurrentIndex(max(0, scope.findData(value.get("scope") or "all")))
        self.glossary.setCellWidget(row, 3, scope)

    def policy_rows(self) -> list[dict[str, Any]]:
        """The glossary table as rule dicts, keeping hidden fields of loaded rules."""
        rules = []
        for row in range(self.glossary.rowCount()):
            # add_rule places QComboBoxes in columns 2 and 3; cellWidget() is a QWidget.
            kind = cast(QComboBox, self.glossary.cellWidget(row, 2))
            scope = cast(QComboBox, self.glossary.cellWidget(row, 3))
            loaded = table_item(self.glossary, row, 0).data(Qt.ItemDataRole.UserRole)
            rule: dict[str, Any] = {"case_sensitive": False, "word_boundary": True}
            if isinstance(loaded, dict):
                rule |= loaded
            rule |= {
                "source": table_item(self.glossary, row, 0).text(),
                "target": table_item(self.glossary, row, 1).text(),
                "kind": kind.currentData(),
                "category": table_item(self.glossary, row, 4).text() or None,
                "scope": scope.currentData(),
            }
            rules.append(rule)
        return rules

    def current_styles(self) -> dict[str, str]:
        """The style map with the editor's text.

        Browsing an empty category creates no key, and a category text the user clears
        falls back to the default. A stored empty category text is an effective empty
        style (``PolicyStore.style``), so it is kept unchanged unless the user edits it.
        """
        styles = self.styles | {self.style_key: self.style_editor.toPlainText()}
        return {
            key: value for key, value in styles.items()
            if key == "default" or value.strip() or self.stored_styles.get(key) == value
        }

    def policy_dirty(self) -> bool:
        return bool(self.policy_rows() != self.loaded_policy["glossary"] or (
            self.current_styles() != self.loaded_policy["styles"]
        ))

    def save_policy(self):
        self.styles = self.current_styles()
        self.bridge.submit(
            "set_policies", {"glossary": self.policy_rows(), "styles": self.styles.copy()}
        )

    def style_selected(self):
        self.styles = self.current_styles()
        self.style_key = self.style_category.currentData() or "default"
        self.style_editor.setPlainText(self.styles.get(self.style_key, ""))

    def set_policy_template_request(self, token: str | None) -> None:
        """Track the one template request in flight; both template buttons wait for it."""
        self.policy_template_token = token
        self.template_button.setEnabled(token is None and bool(self.policy_templates))
        self.template_restore_button.setEnabled(token is None)

    def preview_policy_template(self) -> None:
        if not self.project_open or not self.policy_templates or (
            self.policy_template_token is not None
        ):
            return
        if self.policy_dirty():
            QMessageBox.information(
                self, tr("Apply template…"),
                tr("Save or discard the glossary and style changes before applying a template."),
            )
            return
        self.set_policy_template_request(uuid4().hex)
        self.bridge.submit("policy_template_preview", {
            "project_id": self.current_project_id,
            "request_token": self.policy_template_token,
            "template": self.policy_templates[0]["id"],
        })

    def confirm_policy_template(self, result: dict[str, Any]) -> None:
        dialog = PolicyTemplateDialog(result, self)
        if dialog.exec() and dialog.changes and (
            result["project_id"] == self.current_project_id and not self.policy_dirty()
        ):
            self.bridge.submit("policy_template_apply", {
                "project_id": self.current_project_id,
                "request_token": self.policy_template_token,
                "token": result["token"], "user_action": True,
            })
        else:
            self.set_policy_template_request(None)

    def preview_template_restore(self) -> None:
        if not self.project_open or self.policy_template_token is not None:
            return
        if self.policy_dirty():
            QMessageBox.information(
                self, tr("Restore previous glossary/style"),
                tr(
                    "Save or discard the glossary and style changes before restoring the "
                    "previous versions."
                ),
            )
            return
        self.set_policy_template_request(uuid4().hex)
        self.bridge.submit("policy_template_restore_preview", {
            "project_id": self.current_project_id,
            "request_token": self.policy_template_token,
        })

    def confirm_template_restore(self, result: dict[str, Any]) -> None:
        parts = [
            tr(
                "Select the versions that were active before the latest template apply "
                "again? The template versions stay stored; translations and approvals are "
                "kept."
            ),
            restore_text(result["versions"]),
            impact_text(result["impacts"]),
        ]
        if result.get("job_running"):
            parts.append(tr(
                "A translation job is running; its next requests will use the restored "
                "versions."
            ))
        text = "\n\n".join(parts)
        if QMessageBox.question(
            self, tr("Restore previous glossary/style"), text,
        ) == QMessageBox.StandardButton.Yes and (
            result["project_id"] == self.current_project_id and not self.policy_dirty()
        ):
            self.bridge.submit("policy_template_restore", {
                "project_id": self.current_project_id,
                "request_token": self.policy_template_token,
                "token": result["token"], "user_action": True,
            })
        else:
            self.set_policy_template_request(None)

    def retranslate_selected(self):
        if self.current_item:
            self.submit_translation(
                "create_job",
                {
                    "kind": "prototype",
                    "profile": self.profile(),
                    "units": [self.current_item["unit_id"]],
                    "retranslate": True,
                    "approved_candidates": self.current_item["status"] == "approved",
                },
            )

    def start_pilot(self):
        self.submit_translation("create_job", {"kind": "pilot", "profile": self.profile()})

    def set_job_preparing(self, active: bool) -> None:
        self.job_preparing = active
        self.pilot_button.setEnabled(
            not active and (self.project_totals or {}).get("pilot_eligible", 0) > 0
        )
        self.job_combo.setEnabled(not active)
        self.parallel_requests.setEnabled(not active)
        self.pause_button.setEnabled(False)
        self.resume_button.setEnabled(False)
        self.cancel_button.setEnabled(active)
        self.retranslate_page_button.setEnabled(not active and bool(self.review_model.rows))
        if active:
            self.bulk_button.setEnabled(False)
            self.job_progress.setRange(0, 0)
            self.job_progress.setFormat(tr(
                "Preparing representative records; no model request yet."
            ))
            self.job_status.setText(tr("Preparing representative records; no model request yet."))

    def preview_bulk_job(self) -> None:
        """Count repeated pending records before a bulk job; nothing is written."""
        if self.job_preparing or self.closing or not self.project_open:
            return
        self.bulk_button.setEnabled(False)
        self.bulk_plan_token = uuid4().hex
        self.bridge.submit("bulk_job_preview", {
            "project_id": self.current_project_id, "request_token": self.bulk_plan_token,
        })

    def confirm_bulk_job(self, plan: dict[str, Any]) -> None:
        """Create the bulk job, sending repeated records only if the user chooses so."""
        self.bulk_plan_token = None
        data: dict[str, Any] = {"kind": "bulk", "profile": self.profile()}
        if plan["deferred"]:
            dialog = RepresentativeJobDialog(plan, self)
            if not dialog.exec():
                self.schedule_bulk_readiness()
                return
            if dialog.representatives.isChecked():
                data |= {"memory_representatives": True, "plan_token": plan["token"]}
        self.submit_translation("create_job", data)

    def submit_translation(self, command, data):
        if self.job_preparing or self.closing:
            return
        self.set_job_preparing(True)
        self.bridge.submit(command, data)

    def retranslate_page(self):
        if not self.project_open or self.drafts.action or self.draft_refresh_pending:
            return
        records = []
        for row in self.review_model.rows:
            draft = self.drafts.entries.get(row["unit_id"])
            if (
                row["status"] == "processing" or row.get("editor_draft")
                or (draft and (draft["revision"] or self.drafts.dirty(draft)))
            ):
                continue
            records.append({key: row[key] for key in (
                "unit_id", "source_revision", "version", "translation_revision",
            )})
        if not records:
            QMessageBox.information(self, tr("Retranslate records on this page"), tr(
                "No eligible records on this page. Save or remove drafts first."
            ))
            return
        self.retranslate_page_button.setEnabled(False)
        self.submit_translation("create_page_job", {
            "project_id": self.current_project_id, "records": records, "profile": self.profile(),
        })

    def show_affected(self):
        self.search.clear()
        for edit in (self.file_prefix_filter, self.key_prefix_filter, self.speaker_filter):
            edit.clear()
        for combo in (
            self.status_filter, self.category_filter, self.origin_filter,
            self.local_review_filter,
        ):
            combo.setCurrentIndex(0)
        self.affected_filter.setChecked(True)
        self.tabs.setCurrentIndex(Page.REVIEW)
        self.filter_changed()

    def job_selected(self):
        self.current_job = self.job_combo.currentData()
        if self.current_job in self.job_summaries:
            self.on_progress(self.job_summaries[self.current_job])

    def refresh(self) -> None:
        if self.project_open:
            self.page_pending = True
            self.previous_page.setEnabled(False)
            self.next_page.setEnabled(False)
            self.page_token = uuid4().hex
            self.bridge.submit(
                "page",
                {
                    "request_token": self.page_token,
                    "offset": self.offset,
                    **self.matching_review_filters(),
                    "dialogue_context": (
                        "source-window-v1" if self.dialogue_context.isChecked() else "none"
                    ),
                },
            )

    def search_changed(self):
        self.offset = 0
        self.search_timer.start()

    def filter_changed(self):
        self.offset = 0
        self.refresh()

    def change_page(self, change):
        if self.page_pending or not self.review_count:
            return
        last_offset = ((self.review_count - 1) // REVIEW_PAGE_SIZE) * REVIEW_PAGE_SIZE
        target = min(last_offset, max(0, self.offset + change))
        if target != self.offset:
            self.offset = target
            self.refresh()

    def selection_changed(self) -> None:
        if not self.restoring_selection:
            self.local_review_summary = None
        indexes = self.table.selectionModel().selectedRows()
        self.current_item = self.review_model.rows[indexes[0].row()] if indexes else None
        identity = (self.current_item or {}).get("original_key", "")
        self.record_identity.setText(
            self.fontMetrics().elidedText(identity, Qt.TextElideMode.ElideMiddle, 680)
            if identity else tr("Select a record to review")
        )
        self.record_identity.setToolTip(identity)
        entry = self.drafts.ensure(self.current_item) if self.current_item else None
        self.editor_loading = True
        try:
            self.source_editor.setPlainText(entry["source_text"] if entry else "")
            text = entry["text"] if entry else ""
            if self.translation_editor.value() != text:
                self.translation_editor.setPlainText(text)
            self.translation_editor.reference = entry["source_text"] if entry else ""
        finally:
            self.editor_loading = False
        try:
            supported_plural = (
                entry is not None
                and entry.get("format_rules", "protected-i2-v4") == "protected-i2-v4"
                and len(plural_branches(entry["source_text"])) > 1
            )
        except ValueError:
            supported_plural = False
        self.plural_button.setEnabled(supported_plural)
        issues = json.loads(self.current_item["issues_json"] or "[]") if self.current_item else []
        self.review_details.setText(
            (
                "; ".join(issue_label(code) for code in issues)
                if issues
                else tr("No automated warnings.")
            )
            + tr("Automated checks do not guarantee meaning; human review is required.")
        )
        local = review_lines((self.current_item or {}).get("local_reviews") or [])
        if local:
            # Model suggestions of the current revision, kept apart from automated checks.
            self.review_details.setText(self.review_details.text() + "\n" + "\n".join(local))
        if self.current_item and self.current_item.get("translation_origin") == (
            "translation_memory"
        ):
            # A reviewer may approve a reused candidate; the origin note then says so.
            self.review_details.setText(self.review_details.text() + "\n" + memory_note(
                str(self.current_item.get("memory_donor_key", "")),
                self.current_item.get("status") == "approved",
            ))
        if self.current_item and (context := self.current_item.get("native_context")):
            self.review_details.setText(self.review_details.text() + "\n" + tr(
                "Ren'Py source: {file}:{line} · block {block} · speaker {speaker}", **context
            ))
        self.dialogue_references.setVisible(self.dialogue_context.isChecked())
        references = (self.current_item or {}).get("dialogue_context", {}).get("references", [])
        self.dialogue_references.setPlainText(
            tr("Source references only; the request budget may reduce this window.") + "\n"
            + ("\n".join(
                f"{ref['offset']:+d} · {ref['speaker']}: {ref['source']}" for ref in references
            ) if references else tr("No verified neighbouring dialogue for this record."))
        )
        if self.local_review_summary:
            self.review_details.setText(
                self.review_details.text() + "\n\n" + self.local_review_summary
            )
        self.draft_state_changed()

    def editor_changed(self):
        if self.current_item and not self.editor_loading:
            self.drafts.update(self.current_item, self.translation_editor.value())

    def draft_state_changed(self):
        item = self.current_item
        entry = self.drafts.entries.get(item["unit_id"]) if item else None
        stale = bool(entry and item and (
            entry["source_revision"] != item["source_revision"]
            or entry["base_version"] != item["version"]
        ))
        if entry and entry.get("error"):
            note = (
                tr("Could not save the draft; the text remains on screen. Retry or copy it.")
                if self.drafts.dirty(entry)
                else tr("Could not save as translation; the local draft is preserved.")
            )
        elif entry and stale:
            note = tr(
                "The source/translation changed. The old source and draft are"
                " preserved but cannot be saved to the current record."
            )
        elif entry and (self.drafts.dirty(entry) or self.drafts.pending):
            note = tr("Saving draft locally…")
        elif entry and entry["revision"]:
            note = tr(
                "Draft saved locally. Saving as a translation and human "
                "approval are separate steps."
            )
        else:
            note = tr("No draft.")
        self.draft_status.setText(note)
        busy = self.drafts.action is not None or self.draft_refresh_pending
        self.translation_editor.setReadOnly(busy or not self.current_item)
        self.save_translation.setEnabled(bool(self.current_item) and not busy and not stale)
        self.approve_translation.setEnabled(bool(self.current_item) and not busy and not stale)
        self.table.setEnabled(not busy)
        self.discard_draft.setEnabled(
            bool(entry and (entry["revision"] or self.drafts.dirty(entry))) and not busy
        )
        if self.draft_deferred:
            if self.drafts.has_error:
                self.draft_deferred = None
                self.setEnabled(True)
            elif self.drafts.settled:
                action, data = self.draft_deferred
                self.draft_deferred = None
                if action == "open":
                    self.submit_open_project(data)
                elif action == "backup":
                    self.bridge.submit("backup")
                elif action in ("renpy_export", "renpy_package"):
                    self.setEnabled(True)
                    self.bridge.submit(action, data)
                else:
                    self.closing = True
                    self.statusBar().showMessage(tr("Finishing the active job safely…"))
                    self.bridge.shutdown()

    def draft_action_finished(self, action, unit):
        self.draft_refresh_pending = True
        self.refresh()

    def draft_failed(self, command, message):
        self.draft_deferred = None
        self.setEnabled(True)
        self.failed("draft", message)

    def discard_current_draft(self):
        if not self.current_item or self.drafts.action:
            return
        answer = QMessageBox.question(
            self,
            tr("Remove draft"),
            tr("This record's draft will be removed. Continue?"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.drafts.request_action("discard", self.current_item["unit_id"])

    def edit_plural_branches(self):
        if not self.current_item or self.drafts.action or self.draft_refresh_pending:
            return
        identity = tuple(
            self.current_item[key] for key in ("unit_id", "source_revision", "version")
        )
        draft = self.translation_editor.value()

        def is_current():
            return (
                self.current_item is not None
                and tuple(
                    self.current_item[key] for key in ("unit_id", "source_revision", "version")
                )
                == identity
                and self.translation_editor.value() == draft
            )

        try:
            source = self.drafts.entries[self.current_item["unit_id"]]["source_text"]
            dialog = PluralEditorDialog(source, draft, self, is_current)
        except ValueError as error:
            self.failed("plural_edit", describe(error, command="plural_edit"))
            return
        if dialog.exec() and dialog.value is not None:
            self.translation_editor.setPlainText(dialog.value)

    def save_edit(self):
        if self.current_item:
            if self.drafts.action or self.draft_refresh_pending:
                return
            entry = self.drafts.ensure(self.current_item)
            if entry["revision"] or self.drafts.dirty(entry):
                self.drafts.request_action("commit", self.current_item["unit_id"])
                return
            self.bridge.submit(
                "edit",
                {
                    "unit_id": self.current_item["unit_id"],
                    "version": self.current_item["version"],
                    "text": self.translation_editor.value(),
                },
            )

    def approve(self):
        if self.current_item:
            entry = self.drafts.ensure(self.current_item)
            if (
                self.drafts.action
                or self.draft_refresh_pending
                or entry["revision"]
                or self.drafts.dirty(entry)
            ):
                self.failed("approve", tr("Save the draft as a translation before approving it."))
                return
            if self.translation_editor.value() != (self.current_item["translation"] or ""):
                self.failed(
                    "approve", tr("Save your edits before approving the current translation.")
                )
                return
            self.bridge.submit(
                "approve",
                {"unit_id": self.current_item["unit_id"], "version": self.current_item["version"]},
            )

    def matching_review_filters(self):
        """The Review filters; the listing, bulk actions and local reviewer share them."""
        return {
            "search": self.search.text(), "status": self.status_filter.currentData(),
            "category": self.category_filter.currentData(),
            "affected": self.affected_filter.isChecked(),
            "file_prefix": self.file_prefix_filter.text().strip().replace("\\", "/"),
            "key_prefix": self.key_prefix_filter.text().strip(),
            "speaker": self.speaker_filter.text().strip(),
            "origin": self.origin_filter.currentData(),
            "local_review": self.local_review_filter.currentData(),
        }

    def filter_summary(self) -> str:
        """The active Review filters as plain lines for confirmation dialogs."""
        filters = self.matching_review_filters()
        lines = [
            tr("Search: {p0}", p0=filters["search"]) if filters["search"] else "",
            self.status_filter.currentText() if filters["status"] is not None else "",
            self.category_filter.currentText() if filters["category"] is not None else "",
            tr("Affected by glossary / style") if filters["affected"] else "",
            tr("File path prefix: {p0}", p0=filters["file_prefix"])
            if filters["file_prefix"] else "",
            tr("Record key prefix: {p0}", p0=filters["key_prefix"])
            if filters["key_prefix"] else "",
            tr("Speaker: {p0}", p0=filters["speaker"]) if filters["speaker"] else "",
            self.origin_filter.currentText() if filters["origin"] is not None else "",
            self.local_review_filter.currentText()
            if filters["local_review"] is not None else "",
        ]
        return "\n".join(line for line in lines if line)

    def preview_matching_review(self, action):
        if not self.project_open or self.drafts.action or self.draft_refresh_pending:
            return
        if any(self.drafts.dirty(entry) for entry in self.drafts.entries.values()):
            QMessageBox.information(
                self, tr("Unsaved edits"), tr("Wait for edits to be saved first.")
            )
            return
        self.matching_review_token = uuid4().hex
        self.bulk_review_button.setEnabled(False)
        self.bridge.submit("matching_review_preview", {
            "project_id": self.current_project_id, "request_token": self.matching_review_token,
            "action": action, "filters": self.matching_review_filters(),
        })

    def preview_filtered_approval(self) -> None:
        """Approve by filter: options, then a frozen preview, then a typed confirmation."""
        if not self.project_open or self.drafts.action or self.draft_refresh_pending:
            return
        if any(self.drafts.dirty(entry) for entry in self.drafts.entries.values()):
            QMessageBox.information(
                self, tr("Unsaved edits"), tr("Wait for edits to be saved first.")
            )
            return
        dialog = FilteredApprovalOptionsDialog(self)
        if not dialog.exec():
            return
        self.matching_review_token = uuid4().hex
        self.bulk_review_button.setEnabled(False)
        self.bridge.submit("matching_review_preview", {
            "project_id": self.current_project_id, "request_token": self.matching_review_token,
            "action": "approve_filtered", "filters": self.matching_review_filters(),
            "options": dialog.options(),
        })

    def confirm_filtered_approval(self, result: dict[str, Any]) -> None:
        if not result["count"]:
            message = tr("No translations matching the current filters can be approved.")
            excluded = filtered_exclusion_lines(result)
            if excluded:
                message += "\n\n" + "\n".join(excluded)
            QMessageBox.information(self, tr("Approve filtered translations"), message)
            self.matching_review_token = None
            return
        dialog = FilteredApprovalDialog(result, self.filter_summary(), self)
        if (
            dialog.exec()
            and dialog.stage == 2
            and dialog.confirmation.text() == dialog.phrase
            and result["project_id"] == self.current_project_id
            and result["filters"] == self.matching_review_filters()
            and not any(self.drafts.dirty(entry) for entry in self.drafts.entries.values())
        ):
            self.bulk_review_button.setEnabled(False)
            self.bridge.submit("matching_review_apply", {
                "project_id": self.current_project_id, "request_token": self.matching_review_token,
                "token": result["token"], "user_action": True,
                # The internal protocol; the dialog asked for the localized phrase.
                "confirmation": canonical_all_confirmation(result["count"]),
            })
        else:
            self.matching_review_token = None

    def confirm_matching_review(self, result: dict[str, Any]) -> None:
        self.bulk_review_button.setEnabled(True)
        if result["filters"] != self.matching_review_filters():
            self.matching_review_token = None
            return
        if result["action"] == "approve_filtered":
            self.confirm_filtered_approval(result)
            return
        if not result["count"]:
            message = tr("No eligible matching records.")
            if result["excluded"]:
                message += "\n\n" + tr(
                    "Excluded matching records: {p0}. Their status, draft, approval or queue "
                    "prevents this action.", p0=str(result["excluded"]),
                )
            QMessageBox.information(self, tr("Bulk actions"), message)
            self.matching_review_token = None
            return
        text = tr(
            "All pages matching the current filters: {p0} records. Excluded: {p1}.",
            p0=str(result["count"]), p1=str(result["excluded"]),
        )
        if result["action"] == "approve_identical":
            text += "\n\n" + tr(
                "Approve these exact source copies as intentional unchanged text? "
                "Untranslated sentences will also be approved. "
                "Check the examples before confirming."
            )
        else:
            text += "\n\n" + tr(
                "Return these empty translations to Pending? History is preserved. "
                "Then use Translate to start a bulk job; this action sends no model requests."
            )
            if result.get("paused_queued", 0):
                text += "\n\n" + tr(
                    "{p0} records also await translation in paused jobs. Their old queue entries "
                    "will be skipped when those jobs resume. Job and attempt history is preserved.",
                    p0=str(result["paused_queued"]),
                )
        dialog = QMessageBox(self)
        dialog.setWindowTitle(tr("Bulk actions"))
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setText(text)
        dialog.setInformativeText(self.filter_summary())
        dialog.setDetailedText("\n\n".join(
            f"{item['key']}\n{item['source']}" for item in result["samples"]
        ))
        dialog.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        dialog.setDefaultButton(QMessageBox.StandardButton.No)
        if dialog.exec() == QMessageBox.StandardButton.Yes and (
            result["project_id"] == self.current_project_id
            and result["filters"] == self.matching_review_filters()
            and not any(self.drafts.dirty(entry) for entry in self.drafts.entries.values())
        ):
            self.bulk_review_button.setEnabled(False)
            self.bridge.submit("matching_review_apply", {
                "project_id": self.current_project_id, "request_token": self.matching_review_token,
                "token": result["token"], "user_action": True,
            })
        else:
            self.matching_review_token = None

    def preview_translation_memory(self) -> None:
        if not self.project_open or self.drafts.action or self.draft_refresh_pending:
            return
        if any(self.drafts.dirty(entry) for entry in self.drafts.entries.values()):
            QMessageBox.information(
                self, tr("Unsaved edits"), tr("Wait for edits to be saved first.")
            )
            return
        dialog = TranslationMemoryOptionsDialog(self)
        if not dialog.exec():
            return
        self.translation_memory_token = uuid4().hex
        self.bulk_review_button.setEnabled(False)
        self.bridge.submit("translation_memory_preview", {
            "project_id": self.current_project_id,
            "request_token": self.translation_memory_token,
            "include_translated": dialog.include_translated.isChecked(),
            "profile": self.profile() if dialog.model_donors.isChecked() else None,
            "statement_keys": dialog.statement_keys.isChecked(),
        })

    def confirm_translation_memory(self, result: dict[str, Any]) -> None:
        self.bulk_review_button.setEnabled(True)
        dialog = QMessageBox(self)
        dialog.setWindowTitle(tr("Reuse translation memory"))
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setText(summary_text(result))
        details = details_text(result)
        if details:
            dialog.setDetailedText(details)
        if not result["candidates"]:
            dialog.setInformativeText(tr("No records can receive a translation memory candidate."))
            dialog.setStandardButtons(QMessageBox.StandardButton.Ok)
            dialog.exec()
            self.translation_memory_token = None
            return
        dialog.setInformativeText(tr(
            "Add these unapproved candidates? Nothing is approved; review each candidate "
            "and its origin before approval."
        ))
        dialog.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        dialog.setDefaultButton(QMessageBox.StandardButton.No)
        if dialog.exec() == QMessageBox.StandardButton.Yes and (
            result["project_id"] == self.current_project_id
            and not any(self.drafts.dirty(entry) for entry in self.drafts.entries.values())
        ):
            self.bulk_review_button.setEnabled(False)
            self.bridge.submit("translation_memory_apply", {
                "project_id": self.current_project_id,
                "request_token": self.translation_memory_token,
                "token": result["token"], "user_action": True,
            })
        else:
            self.translation_memory_token = None

    def preview_local_review(self) -> None:
        if not self.project_open or self.local_review_running or self.drafts.action or (
            self.draft_refresh_pending
        ):
            return
        if any(self.drafts.dirty(entry) for entry in self.drafts.entries.values()):
            QMessageBox.information(
                self, tr("Unsaved edits"), tr("Wait for edits to be saved first.")
            )
            return
        self.local_review_token = uuid4().hex
        self.local_review_summary = None
        # A successful preview replaces any paused review (its completed reviews are
        # skipped); a refused one keeps it, so Resume is only held while it is pending.
        self.local_review_previewing = True
        self.update_local_review_actions()
        self.bridge.submit("local_review_preview", {
            "project_id": self.current_project_id, "request_token": self.local_review_token,
            "profile": self.profile(), "filters": self.matching_review_filters(),
            "scope": "all",
        })

    def confirm_local_review(self, result: dict[str, Any]) -> None:
        self.local_review_action.setEnabled(True)
        if result["filters"] != self.matching_review_filters():
            self.local_review_token = None
            return
        dialog = QMessageBox(self)
        dialog.setWindowTitle(tr("Local reviewer"))
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        if not result["selected"]:
            # Nothing to send: inform only, without a send question or a run choice.
            dialog.setIcon(QMessageBox.Icon.Information)
            dialog.setText(nothing_to_review_text(result))
            dialog.setStandardButtons(QMessageBox.StandardButton.Ok)
            dialog.exec()
            self.local_review_token = None
            return
        dialog.setText(confirmation_text(result))
        if result["samples"]:
            dialog.setDetailedText("\n".join(result["samples"]))
        dialog.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        dialog.setDefaultButton(QMessageBox.StandardButton.No)
        if dialog.exec() == QMessageBox.StandardButton.Yes and (
            result["project_id"] == self.current_project_id
        ):
            self.local_review_cancel_requested = False
            self.set_local_review_running(True)
            self.bridge.submit("local_review_run", {
                "project_id": self.current_project_id,
                "request_token": self.local_review_token,
                "token": result["token"], "user_action": True,
                "parallel_requests": self.parallel_requests.value(),
                **({"scope": "all", "scope_count": result["eligible"]}
                   if result.get("scope") == "all" else {}),
            })
        else:
            self.local_review_token = None

    def set_local_review_running(self, running: bool) -> None:
        self.local_review_running = running
        self.update_local_review_actions()

    def update_local_review_actions(self) -> None:
        running = self.local_review_running
        previewing = self.local_review_previewing
        resumable = self.local_review_resume is not None and not previewing
        self.local_review_action.setEnabled(not running and not previewing)
        self.local_review_pause_action.setEnabled(running)
        self.local_review_resume_action.setEnabled(not running and resumable)
        self.local_review_cancel_action.setEnabled(running or resumable)

    def pause_local_review(self) -> None:
        if self.local_review_running:
            self.bridge.submit("local_review_pause")
            self.local_review_pause_action.setEnabled(False)

    def resume_local_review(self) -> None:
        # The menu action is the explicit user action; the records and model were confirmed.
        resume = self.local_review_resume
        if resume is None or not self.project_open or self.local_review_running or (
            self.drafts.action or self.draft_refresh_pending
        ):
            return
        if any(self.drafts.dirty(entry) for entry in self.drafts.entries.values()):
            QMessageBox.information(
                self, tr("Unsaved edits"), tr("Wait for edits to be saved first.")
            )
            return
        if resume["project_id"] != self.current_project_id:
            # Defensive: opening another project already drops the resume (see opened).
            self.local_review_resume = None
            self.update_local_review_actions()
            return
        self.local_review_token = uuid4().hex
        self.local_review_summary = None
        self.local_review_cancel_requested = False
        self.set_local_review_running(True)
        self.bridge.submit("local_review_run", {
            "project_id": self.current_project_id, "request_token": self.local_review_token,
            "token": resume["token"], "user_action": True,
            "parallel_requests": self.parallel_requests.value(),
            "scope": "all", "scope_count": resume["count"],
        })

    def cancel_local_review(self) -> None:
        if self.local_review_running:
            # If the run has already ended paused, this cancel discards its resume plan.
            self.local_review_cancel_requested = True
            self.bridge.submit("local_review_cancel")
        elif self.local_review_resume is not None:
            # Discards the paused review; its completed reviews stay.
            self.bridge.submit("local_review_cancel")
            self.local_review_resume = None
            self.update_local_review_actions()

    def approve_page(self):
        if not self.project_open or self.drafts.action or self.draft_refresh_pending:
            return
        rows = []
        for row in self.review_model.rows:
            draft = self.drafts.entries.get(row["unit_id"])
            if (
                row["status"] not in ("translated", "needs_review")
                or not row["translation"]
                or row.get("editor_draft")
                or row.get("control_marker_mismatch")
                or (draft and (draft["revision"] or self.drafts.dirty(draft)))
                or format_issues(
                    row["source_text"], row["translation"],
                    rules=row.get("format_rules", "protected-i2-v4"),
                )
            ):
                continue
            rows.append(dict(row))
        if not rows:
            QMessageBox.information(
                self,
                tr("Group review"),
                tr(
                    "No eligible candidates on this page. Create translations and"
                    " save any drafts first."
                ),
            )
            return
        project_id = self.current_project_id
        dialog = BatchReviewDialog(rows, self)
        if dialog.exec() and dialog.reviewed.isChecked() and project_id == self.current_project_id:
            self.approve_selection_token = uuid4().hex
            self.bridge.submit(
                "approve_selection",
                {
                    "project_id": project_id,
                    "request_token": self.approve_selection_token,
                    "records": dialog.records(),
                    "user_action": True,
                    "reviewed": True,
                },
            )

    def approve_all_translations(self):
        if not self.project_open or self.drafts.action or self.draft_refresh_pending:
            return
        if any(self.drafts.dirty(entry) for entry in self.drafts.entries.values()):
            QMessageBox.information(
                self, tr("Unsaved edits"), tr("Wait for edits to be saved first.")
            )
            return
        self.approve_all_token = uuid4().hex
        self.approve_all_button.setEnabled(False)
        self.bridge.submit(
            "approve_all_preview",
            {
                "project_id": self.current_project_id,
                "request_token": self.approve_all_token,
            },
        )

    def schedule_bulk_readiness(self) -> None:
        self.bulk_readiness_token = None
        self.reviewed_pilot_id = None
        self.pilot_profile_button.setVisible(False)
        self.bulk_button.setEnabled(False)
        if self.project_open and not self.closing:
            self.bulk_timer.start()

    def refresh_bulk_readiness(self):
        if self.project_open and not self.closing:
            self.bulk_readiness_token = uuid4().hex
            self.bridge.submit(
                "bulk_readiness",
                {
                    "project_id": self.current_project_id,
                    "request_token": self.bulk_readiness_token,
                    "profile": self.profile(),
                },
            )

    def preview_import(self):
        path, _ = QFileDialog.getOpenFileName(
            self, tr("Select translation project"), "", "JSON (*.json)"
        )
        if path:
            self.import_path = path
            self.bridge.submit("import_preview", {"path": path})

    def prepare_shareable_export(self):
        if not self.project_open or not self.current_project_id:
            return
        self.shareable_export_token = uuid4().hex
        self.shareable_export_button.setEnabled(False)
        self.bridge.submit(
            "shareable_export",
            {"project_id": self.current_project_id, "request_token": self.shareable_export_token},
        )

    def update_renpy_actions(self) -> None:
        language = self.renpy_language.text().strip()
        enabled = self.renpy_available and bool(language)
        self.renpy_export_button.setEnabled(enabled)
        self.renpy_package_button.setEnabled(enabled)
        # Page loads call this after every edit or approval; the route depends on the
        # project, the language and whether any approval exists, so repeat loads keep it.
        # Commands that change other route inputs, and a failed check, clear the key.
        key = (self.current_project_id, language,
               (self.project_totals or {}).get("approved", 0) > 0) if enabled else None
        if key == self.renpy_route_key:
            return
        self.renpy_route_key = key
        self.renpy_route_label.clear()
        if enabled:
            self.renpy_route_timer.start()
        else:
            self.renpy_route_timer.stop()

    def request_renpy_route(self) -> None:
        """Ask which package format, runtime family and evidence status the ZIP would use."""
        language = self.renpy_language.text().strip()
        if not self.project_open or not self.renpy_available or not language:
            return
        self.renpy_route_label.setText(tr("Checking the Ren'Py runtime family…"))
        self.bridge.submit("renpy_package_route", {
            "project_id": self.current_project_id, "language": language,
        })

    def request_font_check(self) -> None:
        """Read the game's font files against the current target texts, on request only."""
        if not self.project_open or not self.renpy_available:
            return
        self.font_check_token = uuid4().hex
        self.font_check_totals = self.project_totals
        self.font_check_label.setText(tr("Checking game fonts…"))
        self.bridge.submit("font_coverage", {
            "project_id": self.current_project_id, "request_token": self.font_check_token,
        })

    def clear_font_check(self) -> None:
        """Drop a font check result, and any check in flight, whose inputs may have changed."""
        self.font_check_token = None
        self.font_check_totals = None
        self.font_check_label.clear()

    def prepare_renpy_export(self, checked=False, *, package=False):
        if not self.project_open or self.draft_deferred or not self.renpy_available:
            return
        self.draft_deferred = ("renpy_package" if package else "renpy_export", {
            "project_id": self.current_project_id, "language": self.renpy_language.text().strip(),
        })
        self.setEnabled(False)
        self.drafts.flush()
        self.draft_state_changed()

    def prepare_runtime_export(self):
        project_id = self.current_project_id
        dialog = RuntimeSelectionDialog(self.review_model.rows, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        if project_id != self.current_project_id:
            self.failed("runtime_export", tr("The project changed; select the records again."))
            return
        self.runtime_export_token = uuid4().hex
        self.bridge.submit(
            "runtime_export",
            {
                "project_id": project_id,
                "request_token": self.runtime_export_token,
                "records": dialog.records(),
            },
        )

    def show_capabilities(self, report: dict[str, Any] | None) -> None:
        if not report:
            return
        labels = {
            "supported": tr("Supported"),
            "unsupported": tr("Unsupported"),
            "unknown": tr("Unknown"),
        }
        self.discovery.append(
            tr(
                "Extraction: {extraction} · Translation: {translation} · "
                "Export: {export} · Installation: {installation}",
                **{key: labels.get(report[key]["status"], tr("Unknown"))
                   for key in ("extraction", "translation", "export", "installation")},
            )
        )

    def completed(self, command, result):
        if command in ROUTE_INPUT_COMMANDS:
            # These change route inputs outside the route key (drafts, extracted sources,
            # game build); the next page load checks the route again.
            self.renpy_route_key = None
        if command in FONT_TEXT_COMMANDS:
            self.clear_font_check()
        handler = self.page_controllers.handler(command)
        if handler is not None and handler(command, result) is STOP:
            return
        actions = {
            "open": tr("Project opened. Continue in Texts."),
            "scan": tr("Scan complete. Select the source and extract text."),
            "extract": tr("Text is ready. Connect to your local server in Model."),
            "models": tr("Model list received. Select the model to use."),
            "export": tr("Translation project exported."),
            "backup": tr("Data backup created."),
            "edit": tr("Translation saved."),
            "approve": tr("Translation approved."),
        }
        if command not in ("page", "policies", "jobs", "bulk_readiness", "deployment_status"):
            self.statusBar().showMessage(actions.get(command, tr("Operation completed.")), 8000)

    def on_progress(self, result: dict[str, Any]) -> None:
        if result.get("kind") == "preparation":
            if not self.closing:
                self.set_job_preparing(True)
                if result["stage"] == "context":
                    note = tr("Preparing source context and queue; no model request yet.")
                    self.job_status.setText(note)
                    self.job_progress.setFormat(note)
            return
        if result.get("kind") == "extraction":
            self.show_extraction_progress(result)
            return
        if self.job_preparing:
            return
        if result.get("kind") == "deployment":
            if result["project_id"] == self.current_project_id:
                self.installation_state.setText(diagnostic(result["message"]))
            return
        if result.get("kind") == "renpy_package":
            if result["project_id"] == self.current_project_id:
                stages = {
                    "approvals": tr("Checking approvals…"),
                    "engine": tr("Checking the Ren'Py runtime family…"),
                    "namespace": tr("Checking game scripts and the target language namespace…"),
                    "native": tr("Preparing approved translation files…"),
                    "inputs": tr("Binding game scripts and engine files…"),
                    "zip": tr("Writing the installation ZIP…"),
                    "verify": tr("Verifying the installation ZIP…"),
                }
                self.export_status.setPlainText(stages.get(result["stage"], ""))
            return
        if result.get("kind") == "local_review":
            if result["project_id"] == self.current_project_id:
                text = progress_text(result).split("\n")[0]
                if result.get("pausing") and result["status"] == "running":
                    # Active requests still finish after Pause; keep saying so.
                    text = tr("Pausing the local review after the active requests…") + " " + text
                self.statusBar().showMessage(text, 8000)
            return
        counts = result["counts"]
        self.job_combo.setEnabled(result["status"] not in ("running", "pausing"))
        self.retranslate_page_button.setEnabled(
            bool(self.review_model.rows) and self.job_combo.isEnabled()
        )
        self.parallel_requests.setEnabled(result["status"] not in ("running", "pausing"))
        self.pause_button.setEnabled(result["status"] == "running")
        self.resume_button.setEnabled(result["status"] in ("queued", "paused"))
        self.cancel_button.setEnabled(
            result["status"] in ("queued", "running", "pausing", "paused")
        )
        finished = sum(
            counts.get(status, 0) for status in ("completed", "failed", "skipped", "cancelled")
        )
        self.job_progress.setRange(0, max(1, result["total"]))
        self.job_progress.setValue(finished)
        self.job_progress.setFormat(tr("%p% · %v / %m records finished"))
        rate = result.get("records_per_minute")
        eta = result.get("active_generation_eta_seconds")
        speed = (
            tr("{p0} records/min", p0=f"{rate:.1f}")
            if rate is not None
            else tr("No speed measurement")
            if result["status"] in ("completed", "completed_with_errors", "cancelled", "failed")
            else tr("Waiting for the first speed measurement")
        )
        if eta is None:
            remaining = tr("Remaining generation time: waiting for first measurement")
        elif eta >= 3600:
            remaining = tr(
                "Remaining generation: approximately {p1} hr {p3} min",
                p1=f"{int(eta // 3600)}",
                p3=f"{int(eta % 3600 // 60)}",
            )
        elif eta >= 60:
            remaining = tr(
                "Remaining generation: approximately {p1} min {p3} sec",
                p1=f"{int(eta // 60)}",
                p3=f"{int(eta % 60)}",
            )
        else:
            remaining = tr("Remaining generation: approximately {p1} sec", p1=f"{int(eta)}")
        self.job_status.setText(
            tr(
                "{p0} · {p2}/{p4} completed · {p6} errors · {p8} sec total request time\n",
                p0=f"{JOB_STATUS.get(result['status'], result['status'])}",
                p2=f"{counts.get('completed', 0)}",
                p4=f"{result['total']}",
                p6=f"{counts.get('failed', 0)}",
                p8=f"{result['generation_seconds']}",
            )
            + speed
            + " · "
            + remaining
            + tr(
                "\nSpeed and remaining time use wall-clock time while requests ran; "
                "parallel requests count once and paused time is not counted."
            )
            + memory_offer_text(result.get("memory_offer"), result.get("status"))
        )
        reason = result.get("pause_reason")
        if reason and reason != "user":
            descriptions = {
                "timeout": tr("The model response exceeded the timeout. Reduce parallel requests."),
                "connection": tr("Could not connect to the local model server."),
                "server_unavailable": tr(
                    "The local model server stayed unavailable. Resume when it is ready."
                ),
                "shutdown": tr("The job was paused when the project closed. Resume to continue."),
                "out_of_memory": tr("Model server out of memory."),
                "not_found": tr("The selected model or endpoint was not found."),
                "unauthorized": tr("The model server denied access."),
                "unsupported_option": tr("The model server does not support a generation option."),
                "context_sources_changed": tr(
                    "The sources changed after this job was prepared. Cancel it and start a "
                    "new one; finished translations are kept."
                ),
            }
            self.job_status.setText(
                self.job_status.text()
                + tr("\nAutomatically paused: ")
                + descriptions.get(reason, tr("Model server error."))
            )
        self.show_job_warnings(result)

    def show_job_warnings(self, result: dict[str, Any]) -> None:
        """Append the warnings of the job's latest run; job lists carry none of their own."""
        warnings = result.get("warnings")
        if isinstance(warnings, list):
            self.job_warnings[result["job_id"]] = warnings
        else:
            warnings = self.job_warnings.get(result["job_id"], [])
        if warnings:
            self.job_status.setText(self.job_status.text() + "".join(
                "\n" + localize(Failure(
                    warning["message"], code=warning["code"], params=warning["params"],
                ))
                for warning in warnings
            ))

    def failed(self, command, message):
        if command == "extract":
            # The upgrade is a choice for one extraction; it is never carried over.
            self.upgrade_text_rules.setChecked(False)
            self.set_extracting(False)
        if command == "connection_test":
            self.set_testing(False)
        if command in ("create_job", "create_affected_job", "create_page_job"):
            self.set_job_preparing(False)
            self.job_progress.setRange(0, 1)
            self.schedule_bulk_readiness()
        if command in ("matching_review_preview", "matching_review_apply"):
            self.bulk_review_button.setEnabled(True)
            self.matching_review_token = None
        if command in ("translation_memory_preview", "translation_memory_apply"):
            self.bulk_review_button.setEnabled(True)
            self.translation_memory_token = None
        if command == "bulk_job_preview":
            self.bulk_plan_token = None
            self.schedule_bulk_readiness()
        if command.startswith("policy_template_"):
            self.set_policy_template_request(None)
            if command in ("policy_template_apply", "policy_template_restore"):
                self.bridge.submit("policies")
        if command in ("local_review_preview", "local_review_run"):
            # A request refused by its guard (a job or extraction runs, or another project
            # is open) never reached the handler, so the backend keeps its resume plan.
            if str(message) not in (LOCAL_REVIEW_IDLE[1], LOCAL_REVIEW_IDENTITY):
                self.local_review_resume = None
            if command == "local_review_preview":
                self.local_review_previewing = False
            self.set_local_review_running(False)
            self.local_review_token = None
        if command == "create_page_job":
            self.retranslate_page_button.setEnabled(bool(self.review_model.rows))
        if command == "use_pilot_profile":
            self.pilot_profile_token = None
            self.schedule_bulk_readiness()
        message = localize(message)
        if command == "connection_test":
            self.model_status.setText(message)
        if command == "font_coverage" and self.font_check_token is not None:
            # A check dropped by a project or text change leaves the cleared label alone.
            self.font_check_token = None
            self.font_check_label.setText(message)
        if command == "renpy_package_route":
            # Background check started by page loads, never by the user: no dialog. A
            # failed check (for example during extraction) runs again on the next load.
            self.renpy_route_key = None
            self.renpy_route_label.setText(
                tr("Installation ZIP unavailable: {p0}", p0=message)
            )
            return
        if command == "renpy_package":
            # Replace the last progress stage, which would otherwise read as still running.
            self.export_status.setPlainText(tr("Installation ZIP unavailable: {p0}", p0=message))
        if command in ("approve_all_preview", "approve_all"):
            self.approve_all_button.setEnabled(True)
            self.approve_all_token = None
        if command == "shareable_export":
            self.shareable_export_button.setEnabled(self.shareable_available)
        if command == "page":
            self.page_pending = False
        if command == "run_job":
            self.job_combo.setEnabled(True)
            self.retranslate_page_button.setEnabled(bool(self.review_model.rows))
            self.parallel_requests.setEnabled(True)
            self.job_progress.setRange(0, 1)
            self.job_progress.setValue(0)
            self.job_progress.setFormat(tr("Job stopped"))
        if command.startswith("deployment_"):
            self.setEnabled(True)
            self.installation_state.setText(message)
        if command.startswith("editor_draft_"):
            return  # The draft controller handles its single in-flight request failure.
        if command == "open":
            self.setEnabled(True)
            if not self.project_open:
                self.current_item = None
                self.review_model.set_rows([])
                for index in range(Page.SOURCES, self.tabs.count()):
                    self.tabs.setTabEnabled(index, False)
        if command == "backup":
            self.setEnabled(True)
        self.statusBar().showMessage(message)
        if self.closing:
            return
        QMessageBox.warning(self, tr("Could not complete the operation"), message)

    def closeEvent(self, event):
        self.bulk_timer.stop()
        if self.backend_closed:
            event.accept()
        else:
            event.ignore()
            if not self.closing and not self.draft_deferred:
                if self.job_preparing:
                    self.bridge.submit("cancel", {"job_id": None})
                self.setEnabled(False)
                self.draft_deferred = ("close", None)
                self.drafts.flush()
                self.draft_state_changed()

    def backend_stopped(self):
        self.backend_closed = True
        self.close()


class PilotReportDialog(QDialog):
    def __init__(
        self, report: dict[str, Any], path: str, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Pilot measurements and source / translation review"))
        self.resize(1100, 750)
        self.acknowledged = False
        layout = QVBoxLayout(self)
        counts = report["progress"]["counts"]
        summary = QLabel(
            tr(
                (
                    "{p0} records · {p2} successful · {p4} errors · {p6} retries."
                    " Generation requests: {p8} sec · median {p10} sec · p95 "
                    "{p12} sec. Human approved: {p14} · edited after generation: "
                    "{p16}. These measurements do not guarantee linguistic "
                    "accuracy."
                ),
                p0=f"{report['record_count']}",
                p2=f"{counts.get('completed', 0)}",
                p4=f"{counts.get('failed', 0)}",
                p6=f"{report['retry_count']}",
                p8=f"{report['progress']['generation_seconds']}",
                p10=f"{report['median_request_seconds']}",
                p12=f"{report['p95_request_seconds']}",
                p14=f"{report['human_approved_records']}",
                p16=f"{report['changed_after_generation']}",
            )
        )
        summary.setWordWrap(True)
        summary.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(summary)
        status = report["progress"]["status"]
        state = QLabel(tr(
            "Job status: {status}. Pending: {pending}; cancelled: {cancelled}; skipped: {skipped}.",
            status=JOB_STATUS.get(status, status),
            pending=counts.get("queued", 0) + counts.get("processing", 0),
            cancelled=counts.get("cancelled", 0), skipped=counts.get("skipped", 0),
        ))
        state.setWordWrap(True)
        state.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(state)
        for warning in report.get("warnings", []):
            notice = QLabel(localize(Failure(
                warning["message"], code=warning["code"], params=warning["params"],
            )))
            notice.setWordWrap(True)
            notice.setTextFormat(Qt.TextFormat.PlainText)
            layout.addWidget(notice)
        if report["record_count"] > 200:
            layout.addWidget(
                QLabel(tr("Showing the first 200 records; filter the rest in Review."))
            )
        model = ReviewModel()
        model.set_rows([{**row, "status": row["review_status"]} for row in report["records"][:200]])
        table = QTableView()
        table.setModel(model)
        table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        table.setAlternatingRowColors(True)
        layout.addWidget(table, 2)
        pair = QSplitter()
        source = QTextEdit()
        source.setReadOnly(True)
        target = QTextEdit()
        target.setReadOnly(True)
        pair.addWidget(source)
        pair.addWidget(target)
        layout.addWidget(pair, 1)

        def selected():
            indexes = table.selectionModel().selectedRows()
            if indexes:
                row = model.rows[indexes[0].row()]
                source.setPlainText(row["source_text"])
                target.setPlainText(
                    row["translation"]
                    or tr("Translation rejected: ") + (row["error_code"] or "bilinmiyor")
                )

        table.selectionModel().selectionChanged.connect(selected)
        label = QLabel(tr("Local report: ") + path)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        layout.addWidget(label)
        self.reviewed = QCheckBox(
            tr(
                "I reviewed the pilot results and linguistic quality. "
                "Problematic records remain separate."
            )
        )
        layout.addWidget(self.reviewed)
        acknowledge = QPushButton(tr("Save pilot review"))
        acknowledge.setEnabled(False)
        eligible = report.get("pilot_review_eligible", report["kind"] == "pilot" and status in (
            "completed", "completed_with_errors",
        ))
        if not eligible or status == "cancelled":
            note = QLabel(
                tr("Cancelled pilot: all required samples were attempted. Saving this review "
                   "does not approve translations.")
                if eligible else tr(
                    "Pilot review is unavailable until a representative sample has stopped "
                    "and sources still match. Refresh this report for current results."
                )
            )
            note.setWordWrap(True)
            note.setTextFormat(Qt.TextFormat.PlainText)
            layout.addWidget(note)
        self.reviewed.toggled.connect(lambda checked: acknowledge.setEnabled(checked and eligible))
        acknowledge.clicked.connect(self.acknowledge)
        layout.addWidget(acknowledge)
        refresh = QPushButton(tr("Refresh pilot report"))
        refresh.clicked.connect(lambda: self.done(2))
        layout.addWidget(refresh)
        close = QPushButton(tr("Close"))
        close.clicked.connect(self.reject)
        layout.addWidget(close)

    def acknowledge(self):
        self.acknowledged = True
        self.accept()


def launch() -> int:
    import sys

    from PySide6.QtWidgets import QApplication

    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    return app.exec()
