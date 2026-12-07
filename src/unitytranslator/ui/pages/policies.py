"""Glossary page: translation policies."""

from typing import Any

from unitytranslator.language import DEFAULT_STYLE
from unitytranslator.ui.i18n import tr
from unitytranslator.ui.pages.base import Completion, PageController


class PoliciesController(PageController):
    """Complete Glossary page results."""

    COMMANDS = {
        "policies": "policies_loaded",
        "set_policies": "policies_saved",
        "set_control_markers": "policies_saved",
        "control_marker_candidates": "control_marker_candidates_loaded",
    }

    def policies_loaded(self, command: str, result: Any) -> Completion:
        window = self.window
        window.glossary.setRowCount(0)
        for value in result["glossary"]:
            window.add_rule(value)
        window.styles = result["styles"].copy()
        if not window.styles:
            window.styles = {"default": DEFAULT_STYLE}
        window.style_editor.setPlainText(window.styles.get(window.style_key, ""))
        window.impact_note.setText(
            tr(
                (
                    "{p0} records affected by policy changes; regeneration "
                    "requires user action. Approved text is preserved."
                ),
                p0=f"{len(result['impacted'])}",
            )
        )
        window.affected_job_button.setEnabled(bool(result["impacted"]))
        markers = result.get("control_markers") or {"version": None, "markers": []}
        window.control_marker_table.setRowCount(0)
        for value in markers["markers"]:
            window.add_control_marker(value)
        window.control_marker_state.setText(
            tr(
                "{p0} control markers are active (version {p1}).",
                p0=f"{len(markers['markers'])}", p1=markers["version"][:12],
            )
            if markers["version"]
            else tr("No control markers are active.")
        )
        return None

    def control_marker_candidates_loaded(self, command: str, result: Any) -> Completion:
        self.window.show_control_marker_candidates(result)
        return None

    def policies_saved(self, command: str, result: Any) -> Completion:
        window = self.window
        window.bridge.submit("policies")
        window.schedule_bulk_readiness()
        return None
