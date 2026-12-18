"""Glossary page: glossary scope labels and the policy template preview dialog."""

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from unitytranslator.policy_templates import STYLE_CHANGES, style_reaches_records
from unitytranslator.ui.i18n import tr

SCOPES = ("all", "interface", "interface_label", "dialogue")


def scope_label(scope: str) -> str:
    """The interface label of a glossary rule scope."""
    return {
        "all": tr("All text"),
        "interface": tr("Interface and menus"),
        "interface_label": tr("Interface labels (whole text)"),
        "dialogue": tr("Dialogue and narration"),
    }.get(scope, scope)


def template_title(template: dict[str, Any]) -> str:
    """Bundled template titles are catalogued; others are shown as stored."""
    return {
        "tr-adult-visual-novel": tr("Turkish adult visual novel"),
    }.get(str(template.get("id")), str(template.get("title", "")))


def template_description(template: dict[str, Any]) -> str:
    return {
        "tr-adult-visual-novel": tr(
            "Starter style and glossary for English to Turkish adult visual novels: address "
            "form, narration tense, short menu choices, faithful explicit vocabulary and "
            "common Ren'Py interface terms."
        ),
    }.get(str(template.get("id")), str(template.get("description", "")))


def style_status(status: str) -> str:
    return {
        "added": tr("Added"),
        "present": tr("Already present"),
        "replaces_default": tr("Replaces the app's default text"),
        "replaces_empty": tr("Replaces an empty saved style"),
        "conflict": tr("Kept: your text differs"),
        "precedence_conflict": tr("Not added: it would take precedence over your default style"),
        "no_records": tr("Not added: no records in this category"),
        "unused": tr("Not added: no record would use it"),
    }.get(status, status)


def style_key_label(key: str) -> str:
    return tr("Default") if key == "default" else key


def budget_notes(budget: dict[str, Any] | None) -> list[str]:
    """The request budget the preview used and a warning per style key short of room."""
    if not budget or not budget["styles"]:
        return []
    profile = budget["profile"]
    values = {
        "p0": str(profile["context_tokens"]), "p1": str(profile["output_tokens"]),
    }
    notes = [
        tr(
            "Request budget of the latest job's settings: {p0} context tokens, {p1} output "
            "tokens.", **values,
        ) if profile["saved"] else tr(
            "Request budget of the default settings (no job yet): {p0} context tokens, {p1} "
            "output tokens.", **values,
        )
    ]
    notes.extend(
        tr(
            "Warning: with the {p0} style text a request has only {p1} bytes left for the "
            "record's text, glossary terms and dialogue references ({p2} recommended). Long "
            "records can fail with a context error and dialogue references are dropped "
            "first. Raise the context token limit, lower the output token budget or "
            "shorten the style text.",
            p0=style_key_label(entry["key"]), p1=str(entry["headroom"]),
            p2=str(entry["margin"]),
        )
        for entry in budget["styles"] if entry["low"]
    )
    return notes


def rule_text(rule: dict[str, Any]) -> str:
    """One rule as ``source → target (scope)`` for conflict tables."""
    return f"{rule['source']} → {rule['target']} ({scope_label(str(rule.get('scope', 'all')))})"


def narrower(conflict: dict[str, Any]) -> bool:
    """Only the scope differs, and the user's entries apply to all text."""
    template = conflict["template"]
    return all(
        entry["target"] == template["target"] and entry["kind"] == template["kind"]
        and entry.get("scope", "all") == "all" and template["scope"] != "all"
        for entry in conflict["existing"]
    )


def impact_text(impacts: dict[str, int]) -> str:
    return tr(
        "{p0} records will be marked as affected ({p1} approved; {p2} by glossary terms, "
        "{p3} by style texts). Marked approvals stay approved but are not reused as "
        "translation memory until you approve them again.",
        p0=str(impacts["records"]), p1=str(impacts["approved"]),
        p2=str(impacts["glossary"]), p3=str(impacts["style"]),
    )


def origin_text(origins: dict[str, Any]) -> str:
    """Which active versions the latest restorable template apply created."""
    origin = origins.get("glossary") or origins["style"]
    values = {
        "p0": template_title({"id": origin["template"], "title": origin["template"]}),
        "p1": str(origin["template_version"]), "p2": str(origin["template_digest"])[:12],
    }
    if origins.get("glossary") and origins.get("style"):
        return tr(
            "The active glossary and style were created from the template {p0} (version "
            "{p1}, {p2}).", **values,
        )
    if origins.get("glossary"):
        return tr(
            "The active glossary was created from the template {p0} (version {p1}, {p2}).",
            **values,
        )
    return tr(
        "The active style was created from the template {p0} (version {p1}, {p2}).",
        **values,
    )


def restore_text(versions: dict[str, str | None]) -> str:
    """One line per policy kind: the version a restore selects, or unchanged."""
    lines = []
    if "glossary" not in versions:
        lines.append(tr("Glossary: unchanged"))
    elif versions["glossary"] is None:
        lines.append(tr("Glossary: back to no glossary"))
    else:
        lines.append(tr("Glossary: back to version {p0}", p0=str(versions["glossary"])[:12]))
    if "style" not in versions:
        lines.append(tr("Style: unchanged"))
    elif versions["style"] is None:
        lines.append(tr("Style: back to no saved style (the default text)"))
    else:
        lines.append(tr("Style: back to version {p0}", p0=str(versions["style"])[:12]))
    return "\n".join(lines)


def table(headers: list[str], rows: list[list[str]], parent: QWidget) -> QTableWidget:
    widget = QTableWidget(len(rows), len(headers), parent)
    widget.setHorizontalHeaderLabels(headers)
    widget.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    widget.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    for row, values in enumerate(rows):
        for column, value in enumerate(values):
            widget.setItem(row, column, QTableWidgetItem(value))
    widget.setMinimumHeight(min(220, 40 + 28 * max(1, len(rows))))
    return widget


def plain_label(text: str, parent: QWidget) -> QLabel:
    label = QLabel(text, parent)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


class PolicyTemplateDialog(QDialog):
    """Preview of a bundled template: additions, kept conflicts and style texts."""

    def __init__(self, result: dict[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        template = result["template"]
        plan = result["plan"]
        self.setWindowTitle(tr("Apply template…"))
        self.resize(820, 680)
        layout = QVBoxLayout(self)
        layout.addWidget(plain_label(
            tr(
                "{p0} (version {p1}, {p2})",
                p0=template_title(template), p1=str(template["version"]),
                p2=str(template["digest"])[:12],
            ), self,
        ))
        layout.addWidget(plain_label(template_description(template), self))
        self.summary = plain_label(
            tr(
                "{p0} terms to add, {p1} already present, {p2} conflicts (your entries are "
                "kept)",
                p0=str(len(plan["added"])), p1=str(len(plan["present"])),
                p2=str(len(plan["conflicts"])),
            ), self,
        )
        layout.addWidget(self.summary)
        layout.addWidget(plain_label(tr("Terms to add"), self))
        self.added = table(
            [tr("Source term"), tr("Translation / preserved name"), tr("Applies to")],
            [[r["source"], r["target"], scope_label(r["scope"])] for r in plan["added"]],
            self,
        )
        layout.addWidget(self.added)
        layout.addWidget(plain_label(tr("Conflicts (your entry is kept)"), self))
        self.conflicts = table(
            [tr("Your entry"), tr("Template entry"), tr("Note")],
            [
                [
                    "\n".join(rule_text(e) for e in c["existing"]), rule_text(c["template"]),
                    tr("The template uses a narrower scope.") if narrower(c) else "",
                ]
                for c in plan["conflicts"]
            ],
            self,
        )
        layout.addWidget(self.conflicts)
        layout.addWidget(plain_label(tr("Style texts"), self))
        budget = result.get("budget")
        headroom = {
            entry["key"]: entry["headroom"] for entry in (budget or {}).get("styles", ())
        }
        self.styles = table(
            [tr("Category"), tr("Result"), tr("Records"), tr("Request room")],
            [
                [
                    style_key_label(e["key"]),
                    style_status(e["status"]),
                    tr("{p0} records without their own category style", p0=str(e["records"]))
                    if e["key"] == "default"
                    else tr("{p0} records in this category", p0=str(e["records"])),
                    tr("{p0} bytes", p0=str(headroom[e["key"]]))
                    if e["key"] in headroom else "",
                ]
                for e in plan["styles"]
            ],
            self,
        )
        layout.addWidget(self.styles)
        self.style_text = QPlainTextEdit(self)
        self.style_text.setReadOnly(True)
        self.style_text.setPlainText("\n\n".join(
            f"[{style_key_label(e['key'])}]\n{e['text']}"
            for e in plan["styles"]
        ))
        self.style_text.setMaximumHeight(140)
        layout.addWidget(self.style_text)
        notes = [impact_text(result["impacts"]), tr(
            "Applying creates new glossary and style versions. Existing translations and "
            "approvals are kept; matching records are marked as affected. Use Restore "
            "previous glossary/style to go back."
        )]
        if result.get("job_running"):
            notes.append(tr(
                "A translation job is running; its next requests will use the new versions."
            ))
        self.style_unused = not style_reaches_records(plan)
        if self.style_unused:
            notes.append(tr(
                "No record will use the template's style texts (see Style texts); only "
                "glossary terms are added."
            ))
        notes.extend(budget_notes(budget))
        self.changes = bool(plan["added"]) or any(
            e["status"] in STYLE_CHANGES for e in plan["styles"]
        )
        kept_styles = sum(
            e["status"] in ("conflict", "precedence_conflict") for e in plan["styles"]
        )
        if plan["limit_exceeded"]:
            notes = [tr("The glossary size limit was exceeded.")]
            self.changes = False
        elif not self.changes and (plan["conflicts"] or kept_styles):
            notes = [tr(
                "Nothing can be added: your entries are kept ({p0} conflicting terms, {p1} "
                "style texts).",
                p0=str(len(plan["conflicts"])), p1=str(kept_styles),
            )]
        elif not self.changes:
            notes = [tr("Nothing to add: the template's entries are already present.")]
        self.note = plain_label("\n".join(notes), self)
        layout.addWidget(self.note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel, self)
        self.create_button = QPushButton(tr("Create new versions"), self)
        self.create_button.setEnabled(self.changes)
        buttons.addButton(self.create_button, QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
