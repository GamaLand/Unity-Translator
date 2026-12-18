"""Glossary page: translation policies."""

from typing import Any

from unitytranslator.language import DEFAULT_STYLE
from unitytranslator.ui.i18n import tr
from unitytranslator.ui.pages.base import STOP, Completion, PageController
from unitytranslator.ui.policy_template import origin_text


class PoliciesController(PageController):
    """Complete Glossary page results."""

    COMMANDS = {
        "policies": "policies_loaded",
        "set_policies": "policies_saved",
        "set_control_markers": "policies_saved",
        "control_marker_candidates": "control_marker_candidates_loaded",
        "set_presentation_tags": "policies_saved",
        "presentation_tag_candidates": "presentation_tag_candidates_loaded",
        "policy_template_preview": "policy_template",
        "policy_template_apply": "policy_template",
        "policy_template_restore_preview": "policy_template",
        "policy_template_restore": "policy_template",
    }

    def policies_loaded(self, command: str, result: Any) -> Completion:
        window = self.window
        window.glossary.setRowCount(0)
        for value in result["glossary"]:
            window.add_rule(value)
        # Stored keys load unchanged: an empty category text is an effective empty style.
        window.stored_styles = dict(result["styles"])
        window.styles = dict(result["styles"])
        if not window.styles:
            window.styles = {"default": DEFAULT_STYLE}
        # Saved category styles stay selectable before the Review page lists categories.
        window.style_category.blockSignals(True)
        for key in window.styles:
            if key != "default" and window.style_category.findData(key) < 0:
                window.style_category.addItem(key, key)
        window.style_category.blockSignals(False)
        window.style_editor.setPlainText(window.styles.get(window.style_key, ""))
        window.loaded_policy = {
            "glossary": window.policy_rows(), "styles": window.current_styles(),
        }
        window.policy_templates = list(result.get("templates") or [])
        window.set_policy_template_request(window.policy_template_token)
        origins = {
            kind: value for kind, value in (result.get("template_origin") or {}).items()
            if value is not None
        }
        window.template_origin.setVisible(bool(origins))
        window.template_restore_button.setVisible(bool(origins))
        if origins:
            window.template_origin.setText(origin_text(origins))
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
        tags = result.get("presentation_tags") or {"version": None, "tags": []}
        window.presentation_tag_table.setRowCount(0)
        for name in tags["tags"]:
            window.add_presentation_tag({"name": name})
        window.presentation_tag_state.setText(
            tr(
                "{p0} presentation-only tags are active (version {p1}).",
                p0=f"{len(tags['tags'])}", p1=tags["version"][:12],
            )
            if tags["version"]
            else tr("No presentation-only tags are active.")
        )
        return None

    def control_marker_candidates_loaded(self, command: str, result: Any) -> Completion:
        self.window.show_control_marker_candidates(result)
        return None

    def presentation_tag_candidates_loaded(self, command: str, result: Any) -> Completion:
        self.window.show_presentation_tag_candidates(result)
        return None

    def policy_template(self, command: str, result: Any) -> Completion:
        window = self.window
        if result["project_id"] != window.current_project_id:
            return STOP
        current = result["request_token"] == window.policy_template_token
        if command in ("policy_template_apply", "policy_template_restore"):
            # A finished change always reloads the page, even when another template
            # request has replaced its token, so the table never keeps stale rules.
            if current:
                window.set_policy_template_request(None)
            return self.policies_saved(command, result)
        if not current:
            return STOP
        if command == "policy_template_preview":
            window.confirm_policy_template(result)
        else:
            window.confirm_template_restore(result)
        return STOP

    def policies_saved(self, command: str, result: Any) -> Completion:
        window = self.window
        window.bridge.submit("policies")
        window.schedule_bulk_readiness()
        return None
