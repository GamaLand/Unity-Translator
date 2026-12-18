"""Glossary page: the Applies to column, template preview/apply and restore."""

import os
from collections.abc import Callable
from pathlib import Path

import pytest
from test_presentation_tags import tag_project
from test_ui import wait_for

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
from PySide6.QtWidgets import QApplication, QComboBox, QMessageBox  # noqa: E402

from unitytranslator.filesystem import ProjectPaths  # noqa: E402
from unitytranslator.language import DEFAULT_STYLE  # noqa: E402
from unitytranslator.policy import GlossaryRule, PolicyStore  # noqa: E402
from unitytranslator.policy_templates import (  # noqa: E402
    compose_styles,
    load_template,
    plan_template,
    template_digest,
)
from unitytranslator.repository import ProjectRepository  # noqa: E402
from unitytranslator.ui.i18n import tr  # noqa: E402
from unitytranslator.ui.policy_template import PolicyTemplateDialog  # noqa: E402
from unitytranslator.ui.window import MainWindow  # noqa: E402


def opened(tmp_path: Path, prepare: Callable[[ProjectPaths], None] | None = None):
    app = QApplication.instance() or QApplication([])
    paths = tag_project(tmp_path)
    if prepare is not None:
        prepare(paths)
    window = MainWindow()
    errors: list = []
    window.bridge.failed.disconnect(window.failed)
    window.bridge.failed.connect(lambda command, error: errors.append((command, error)))
    window.game_path.setText(str(paths.game))
    window.project_path.setText(str(paths.project))
    window.show()
    window.open_project()
    wait_for(app, lambda: window.project_open and window.template_button.isEnabled())
    return app, paths, window, errors


def close(app, window) -> None:
    window.close()
    wait_for(app, lambda: window.backend_closed)


def test_scope_column_round_trips_and_keeps_hidden_rule_fields(tmp_path: Path) -> None:
    app, paths, window, errors = opened(tmp_path)
    try:
        window.add_rule({
            "source": "Save", "target": "Kaydet", "kind": "preferred_translation",
            "category": None, "case_sensitive": True, "word_boundary": False,
            "scope": "interface_label",
        })
        scope = window.glossary.cellWidget(0, 3)
        assert isinstance(scope, QComboBox)
        assert scope.currentText() == tr("Interface labels (whole text)")
        assert [scope.itemText(i) for i in range(scope.count())] == [
            tr("All text"), tr("Interface and menus"), tr("Interface labels (whole text)"),
            tr("Dialogue and narration"),
        ]
        window.add_rule({"source": "date", "target": "randevu", "kind": "preferred_translation"})
        window.save_policy()
        wait_for(app, lambda: not window.policy_dirty() and window.glossary.rowCount() == 2
                 and window.loaded_policy["glossary"][1]["scope"] == "all")
        assert errors == []
        # Reloaded rows keep the hidden fields, so the next save does not change them.
        assert window.policy_rows()[0]["case_sensitive"] is True
        assert window.policy_rows()[0]["word_boundary"] is False
    finally:
        close(app, window)
    with ProjectRepository(paths) as repo:
        policy = PolicyStore(repo)
        rules = policy.rules(policy.active_version("glossary"))
        assert [(r.source, r.scope, r.case_sensitive, r.word_boundary) for r in rules] == [
            ("Save", "interface_label", True, False), ("date", "all", False, True),
        ]


def test_unsaved_changes_block_the_template_preview(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    shown: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "information", lambda parent, title, text: shown.append(text),
    )
    app, paths, window, errors = opened(tmp_path)
    try:
        window.add_rule({"source": "x", "target": "y", "kind": "preferred_translation"})
        window.template_button.click()
        assert shown == [
            tr("Save or discard the glossary and style changes before applying a template."),
        ]
        assert window.policy_template_token is None
    finally:
        close(app, window)


def test_preview_apply_origin_and_restore(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    dialogs: list[PolicyTemplateDialog] = []

    def accept(dialog: PolicyTemplateDialog) -> int:
        dialogs.append(dialog)
        return 1

    monkeypatch.setattr(PolicyTemplateDialog, "exec", accept)
    questions: list[str] = []

    def question(parent, title, text, *args, **kwargs):
        questions.append(text)
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", question)
    shown: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox, "information", lambda parent, title, text: shown.append((title, text)),
    )
    app, paths, window, errors = opened(tmp_path)
    try:
        window.add_rule({"source": "Save", "target": "Kaydet", "kind": "preferred_translation"})
        window.save_policy()
        wait_for(app, lambda: not window.policy_dirty() and window.glossary.rowCount() == 1)
        assert window.template_origin.isHidden()
        window.template_button.click()
        wait_for(app, lambda: len(dialogs) == 1)
        dialog = dialogs[0]
        assert dialog.conflicts.rowCount() == 1
        # No job yet: the request room is estimated with the Model page defaults.
        assert tr(
            "Request budget of the default settings (no job yet): {p0} context tokens, {p1} "
            "output tokens.", p0="8192", p1="2048",
        ) in dialog.note.text().split("\n")
        assert dialog.styles.item(1, 3).text() != ""  # dialogue: its request room
        assert dialog.conflicts.item(0, 2).text() == tr("The template uses a narrower scope.")
        assert dialog.added.rowCount() > 10 and dialog.create_button.isEnabled()
        wait_for(app, lambda: not window.template_origin.isHidden())
        assert window.glossary.rowCount() == 1 + dialog.added.rowCount()
        assert not window.template_restore_button.isHidden()
        assert window.style_category.findData("interface") >= 0
        digest = template_digest(load_template("tr-adult-visual-novel"))
        assert window.template_origin.text() == tr(
            "The active glossary and style were created from the template {p0} (version "
            "{p1}, {p2}).",
            p0=tr("Turkish adult visual novel"), p1="1", p2=digest[:12],
        )
        # Unsaved edits block the restore with a restore-specific message.
        window.add_rule({"source": "x", "target": "y", "kind": "preferred_translation"})
        window.template_restore_button.click()
        assert shown == [(tr("Restore previous glossary/style"), tr(
            "Save or discard the glossary and style changes before restoring the previous "
            "versions."
        ))]
        window.glossary.removeRow(window.glossary.rowCount() - 1)
        assert not window.policy_dirty()
        previews: list[dict] = []
        window.bridge.completed.connect(
            lambda command, result: previews.append(result)
            if command == "policy_template_restore_preview" else None
        )
        window.template_restore_button.click()
        wait_for(app, lambda: window.template_origin.isHidden())
        assert window.glossary.rowCount() == 1
        assert errors == []
        # The confirmation names each kind and the version it goes back to.
        assert len(questions) == 1
        assert questions[0].startswith(tr(
            "Select the versions that were active before the latest template apply again? "
            "The template versions stay stored; translations and approvals are kept."
        ))
        base = previews[0]["versions"]
        assert set(base) == {"glossary", "style"} and all(base.values())
        assert tr("Glossary: back to version {p0}", p0=base["glossary"][:12]) in questions[0]
        assert tr("Style: back to version {p0}", p0=base["style"][:12]) in questions[0]
        job_note = tr(
            "A translation job is running; its next requests will use the restored versions."
        )
        assert job_note not in questions[0]
        # A running job is named in the restore confirmation, as in the apply preview.
        window.set_policy_template_request("pending")
        window.confirm_template_restore({
            "project_id": "another", "token": "t", "versions": {"style": None},
            "impacts": {"records": 0, "approved": 0, "glossary": 0, "style": 0},
            "job_running": True,
        })
        assert job_note in questions[1]
        assert tr("Glossary: unchanged") in questions[1]
        assert tr("Style: back to no saved style (the default text)") in questions[1]
        assert window.policy_template_token is None
    finally:
        close(app, window)


def test_template_requests_never_overlap_and_finished_changes_reload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(PolicyTemplateDialog, "exec", lambda dialog: 1)
    app, paths, window, errors = opened(tmp_path)
    try:
        window.template_button.click()
        wait_for(app, lambda: not window.template_restore_button.isHidden()
                 and window.policy_template_token is None)
        assert window.template_restore_button.isEnabled()
        submitted: list[str] = []
        monkeypatch.setattr(
            window.bridge, "submit", lambda command, data=None: submitted.append(command),
        )
        # An apply is in flight: neither template button starts another request.
        window.set_policy_template_request("pending")
        assert not window.template_button.isEnabled()
        assert not window.template_restore_button.isEnabled()
        window.template_restore_button.click()
        window.preview_template_restore()
        window.preview_policy_template()
        assert submitted == [] and window.policy_template_token == "pending"
        # A finished apply or restore reloads the page even with a replaced token, so the
        # table never keeps rules that a later save would silently remove.
        window.bridge.completed.emit("policy_template_apply", {
            "project_id": window.current_project_id, "request_token": "older",
        })
        assert submitted[0] == "policies" and window.policy_template_token == "pending"
        window.bridge.completed.emit("policy_template_apply", {
            "project_id": window.current_project_id, "request_token": "pending",
        })
        assert submitted.count("policies") == 2 and window.policy_template_token is None
        assert window.template_button.isEnabled() and window.template_restore_button.isEnabled()
        # A stale preview result is still ignored.
        window.bridge.completed.emit("policy_template_restore_preview", {
            "project_id": window.current_project_id, "request_token": "older",
        })
        assert window.policy_template_token is None
        assert errors == []
    finally:
        monkeypatch.undo()
        close(app, window)


def test_stored_empty_category_styles_survive_unrelated_saves(tmp_path: Path) -> None:
    stored = {"default": "Formal.", "dialogue": "Casual.", "interface": ""}
    legacy: dict[str, str] = {}

    def prepare(paths: ProjectPaths) -> None:
        with ProjectRepository(paths) as repo:
            # A map an older build saved after the user browsed the interface category.
            legacy["style"] = PolicyStore(repo).set_styles(stored)
            repo.db.execute("DELETE FROM policy_impacts")
            repo.db.commit()

    app, paths, window, errors = opened(tmp_path, prepare)
    try:
        assert window.styles == stored and not window.policy_dirty()
        # Browsing categories creates no key and keeps the stored empty one.
        for key in ("interface", "dialogue", "default"):
            window.style_category.setCurrentIndex(window.style_category.findData(key))
        assert window.current_styles() == stored and not window.policy_dirty()
        window.add_rule({"source": "zzqx", "target": "yy", "kind": "preferred_translation"})
        window.save_policy()
        wait_for(app, lambda: not window.policy_dirty() and window.glossary.rowCount() == 1)
        assert errors == []
        # A category text the user clears falls back to the default.
        window.style_category.setCurrentIndex(window.style_category.findData("dialogue"))
        window.style_editor.setPlainText("")
        assert window.current_styles() == {"default": "Formal.", "interface": ""}
        assert window.policy_dirty()
    finally:
        close(app, window)
    with ProjectRepository(paths) as repo:
        policy = PolicyStore(repo)
        assert policy.active_version("style") == legacy["style"]
        assert policy.style(legacy["style"], "interface") == ""
        assert repo.db.execute(
            "SELECT count(*) FROM policy_impacts WHERE reason='style_changed'"
        ).fetchone()[0] == 0


def dialog_for(
    rules: list[GlossaryRule], styles: dict[str, str], categories: dict[str, int],
    budget: dict | None = None,
):
    QApplication.instance() or QApplication([])
    template = load_template("tr-adult-visual-novel")
    plan = plan_template(template, rules, styles, "en", categories)
    return PolicyTemplateDialog({
        "template": {
            "id": template.id, "version": template.version, "title": template.title,
            "description": template.description, "digest": template_digest(template),
        },
        "plan": plan, "impacts": {"records": 0, "approved": 0, "glossary": 0, "style": 0},
        **({"budget": budget} if budget is not None else {}),
    })


UNUSED_NOTE = (
    "No record will use the template's style texts (see Style texts); only glossary terms "
    "are added."
)


def test_dialog_says_when_no_record_gets_a_template_style() -> None:
    # Kept user category styles: the template default would steer no record.
    kept = dialog_for([], {"dialogue": "Mine.", "interface": "Mine."}, {
        "dialogue": 5, "interface": 3,
    })
    assert kept.changes and kept.style_unused
    assert kept.styles.item(0, 1).text() == tr("Not added: no record would use it")
    assert tr(UNUSED_NOTE) in kept.note.text().split("\n")
    fresh = dialog_for([], {}, {"dialogue": 5, "interface": 3})
    assert not fresh.style_unused and tr(UNUSED_NOTE) not in fresh.note.text()


def test_dialog_shows_request_room_and_warns_when_it_is_short() -> None:
    budget = {
        "profile": {
            "saved": True, "provider": "llama-cpp", "context_tokens": 4096,
            "output_tokens": 2048, "reasoning_effort": "adaptive",
        },
        "styles": [
            {"key": "dialogue", "fixed_bytes": 2900, "headroom": -1672, "margin": 1564,
             "low": True},
            {"key": "interface", "fixed_bytes": 2700, "headroom": 1800, "margin": 1564,
             "low": False},
        ],
    }
    dialog = dialog_for([], {}, {"dialogue": 5, "interface": 3}, budget)
    assert dialog.styles.horizontalHeaderItem(3).text() == tr("Request room")
    assert dialog.styles.item(0, 3).text() == ""
    assert dialog.styles.item(1, 3).text() == tr("{p0} bytes", p0="-1672")
    lines = dialog.note.text().split("\n")
    assert tr(
        "Request budget of the latest job's settings: {p0} context tokens, {p1} output "
        "tokens.", p0="4096", p1="2048",
    ) in lines
    warning = (
        "Warning: with the {p0} style text a request has only {p1} bytes left for the "
        "record's text, glossary terms and dialogue references ({p2} recommended). Long "
        "records can fail with a context error and dialogue references are dropped first. "
        "Raise the context token limit, lower the output token budget or shorten the style "
        "text."
    )
    assert tr(warning, p0="dialogue", p1="-1672", p2="1564") in lines
    assert tr(warning, p0="interface", p1="1800", p2="1564") not in lines
    # A warning never blocks the apply; nothing is truncated.
    assert dialog.create_button.isEnabled()


def test_dialog_notes_say_why_nothing_is_added_and_count_default_records() -> None:
    template = load_template("tr-adult-visual-novel")
    own = [
        GlossaryRule(source=r.source, target=f"Zzz{i}", kind="preferred_translation")
        for i, r in enumerate(template.glossary)
    ]
    mine = {"default": "Mine.", "dialogue": "Mine.", "interface": "Mine."}
    blocked = dialog_for(own, mine, {"dialogue": 5, "interface": 3})
    assert not blocked.changes and not blocked.create_button.isEnabled()
    assert blocked.note.text() == tr(
        "Nothing can be added: your entries are kept ({p0} conflicting terms, {p1} style "
        "texts).",
        p0=str(len(template.glossary)), p1="3",
    )
    present = dialog_for(
        [*template.glossary], compose_styles(template), {"dialogue": 5, "interface": 3},
    )
    assert present.note.text() == tr(
        "Nothing to add: the template's entries are already present."
    )
    fresh = dialog_for([], {"default": DEFAULT_STYLE}, {
        "dialogue": 100, "interface": 20, "other": 7,
    })
    assert fresh.changes
    assert fresh.styles.item(0, 2).text() == tr(
        "{p0} records without their own category style", p0="7",
    )
    assert fresh.styles.item(1, 2).text() == tr("{p0} records in this category", p0="100")
