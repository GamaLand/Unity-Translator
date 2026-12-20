"""Export page: exports, packages and imports."""

from typing import Any

from unitytranslator.ui.i18n import diagnostic, tr
from unitytranslator.ui.pages.base import STOP, Completion, PageController


class ExportController(PageController):
    """Complete Export page results."""

    COMMANDS = {
        "import_apply": "import_changed",
        "import_restore": "import_changed",
        "export": "exported",
        "renpy_export": "renpy_exported",
        "renpy_package": "renpy_packaged",
        "renpy_package_route": "renpy_routed",
        "font_coverage": "fonts_checked",
        "textasset_export": "textassets_exported",
        "shareable_export": "shareable_exported",
        "runtime_export": "runtime_exported",
        "import_preview": "import_previewed",
    }

    def import_changed(self, command: str, result: Any) -> Completion:
        window = self.window
        window.refresh()
        window.refresh_installation()
        if command == "import_apply":
            window.export_status.setPlainText(
                tr(
                    "Imported {p0} translation candidates. Existing approvals are preserved.",
                    p0=f"{result['applied']}",
                )
            )
            window.import_button.setEnabled(False)
        if command == "import_restore":
            window.export_status.setPlainText(
                tr(
                    (
                        "Restored {p0} records with history. Imported approvals "
                        "remain archive information; review and approve translations "
                        "again in this project."
                    ),
                    p0=f"{result['restored_units']}",
                )
            )
            window.restore_button.setEnabled(False)
            window.bridge.submit("policies")
        return None

    def exported(self, command: str, result: Any) -> Completion:
        window = self.window
        window.export_status.setPlainText(tr("Translation project exported:\n") + result)
        return None

    def renpy_exported(self, command: str, result: Any) -> Completion:
        window = self.window
        if result.get("project_id") != window.current_project_id:
            return STOP
        window.export_status.setPlainText(tr(
            "Staged {files} Ren'Py files with {approved} approved translations. "
            "Files remain in the project. Folder: {folder}",
            files=str(result["files"]), approved=str(result["approved_translations"]),
            folder=result["folder"],
        ))
        return None

    def renpy_packaged(self, command: str, result: Any) -> Completion:
        window = self.window
        if result.get("project_id") != window.current_project_id:
            return STOP
        if result.get("package_format") != 4:
            window.export_status.setPlainText(tr(
                "Created a Ren'Py ZIP with {records} approved translations. "
                "Install.cmd adds the patch to the selected game without copying it. ZIP: {path}",
                records=str(result["records"]), path=result["path"],
            ))
            return None
        text = tr(
            "Created a format-4 Ren'Py ZIP with {records} approved translations for runtime "
            "family {family}. ZIP: {path}",
            records=str(result["records"]), family=result["runtime_family"],
            path=result["path"],
        )
        if result.get("runtime_family_status") == "static":
            text += "\n" + tr(
                "Static engine evidence only: installing is a pilot on a full copy of the "
                "game folder. Review with Install.cmd -ReviewOnly, then install into the copy "
                "with Install-Pilot.cmd and type PILOT."
            )
        selector = result.get("language_selector")
        omitted = result.get("language_selector_omitted")
        if selector:
            text += "\n" + tr(
                "In game, Alt+L switches between the original, untranslated script language and "
                "{language}; it is based on engine source only and has not been tested in a "
                "running game yet. Ren'Py remembers the choice for normal launches; "
                "Play-Translated.cmd selects {language} again whenever Ren'Py restarts the game "
                "(start, return to the main menu, end of the game), after each load and on "
                "replay. Switch back with Alt+L and close the game before removing the patch.",
                language=selector["language"],
            )
        elif omitted and omitted.get("reason") == "contracts":
            text += "\n" + tr(
                "No Alt+L language selector was added because its engine code is not verified "
                "for this build: {p0}. Ren'Py keeps the translated language for normal launches "
                "until the patch is removed.",
                p0=omitted["detail"],
            )
        elif omitted and omitted.get("reason") == "fixed_language":
            text += "\n" + tr(
                "No Alt+L language selector was added because a game script sets a fixed "
                "language ({p0}) that Ren'Py prefers to the stored choice at every start, load "
                "and return to the main menu, so normal launches may use the game's language. "
                "Play-Translated.cmd selects the translated language.",
                p0=omitted["detail"],
            )
        elif omitted and omitted.get("reason") == "default_language":
            text += "\n" + tr(
                "No Alt+L language selector was added because a game script sets its own default "
                "language ({p0}); Alt+L could only return to the untranslated script language. "
                "Ren'Py keeps the translated language for normal launches until the patch is "
                "removed.",
                p0=omitted["detail"],
            )
        elif omitted:
            text += "\n" + tr(
                "No Alt+L language selector was added because a game script conflicts with it: "
                "{p0}. Ren'Py keeps the translated language for normal launches until the patch "
                "is removed.",
                p0=omitted["detail"],
            )
        if result.get("engine_overrides"):
            text += "\n" + tr(
                "Game scripts change {p0} language or string settings; the package records "
                "them for review.",
                p0=str(result["engine_overrides"]),
            )
        unscanned = result.get("verified_inputs", {}).get("unscanned_compiled_scripts")
        if unscanned:
            text += "\n" + tr(
                "{p0} compiled scripts have no text source; they are bound by hash but could "
                "not be checked for existing translations or language overrides.",
                p0=str(unscanned),
            )
        window.export_status.setPlainText(text)
        return None

    def renpy_routed(self, command: str, result: Any) -> Completion:
        window = self.window
        if (
            result.get("project_id") != window.current_project_id
            or result.get("language") != window.renpy_language.text().strip()
        ):
            return STOP
        if not result["available"]:
            window.renpy_route_label.setText(
                tr("Installation ZIP unavailable: {p0}", p0=diagnostic(result["reason"]))
            )
        elif result["format"] == 3:
            window.renpy_route_label.setText(tr(
                "Installation ZIP: format 3 for the pinned Ren'Py 8.1.2 build."
            ))
        elif result["evidence_status"] == "static":
            window.renpy_route_label.setText(tr(
                "Installation ZIP: format 4, runtime family {family}, static engine evidence. "
                "Installing is a pilot on a full copy of the game folder; keep the original "
                "untouched.",
                family=result["family"],
            ))
        else:
            window.renpy_route_label.setText(tr(
                "Installation ZIP: format 4, runtime family {family}, recorded runtime "
                "evidence.",
                family=result["family"],
            ))
        return STOP

    def fonts_checked(self, command: str, result: Any) -> Completion:
        window = self.window
        if (
            result.get("project_id") != window.current_project_id
            or result.get("request_token") != window.font_check_token
        ):
            return STOP
        window.font_check_token = None
        if result["status"] != "checked":
            reasons = {
                "game_unavailable": tr("The game folder is not available."),
                "no_sources": tr("The project has no extracted text."),
                "unity_fonts_in_assets": tr(
                    "Unity fonts are inside game assets and are not checked."
                ),
            }
            text = tr("Fonts were not checked. Report: {path}", path=result["report"])
            reason = reasons.get(result.get("reason") or "")
            window.font_check_label.setText(text if reason is None else reason + "\n" + text)
            return STOP
        lines = [tr(
            "Font check ({language}): {game} game and {engine} engine font files read, "
            "{lacking} lack needed characters, {unreadable} could not be read, {skipped} "
            "not checked. Report: {path}",
            language=result["target_language"], game=str(result["game_fonts"]),
            engine=str(result["engine_fonts"]), lacking=str(result["lacking_count"]),
            unreadable=str(result["unreadable"]), skipped=str(result["not_checked"]),
            path=result["report"],
        )]
        if result.get("limits_reached"):
            lines.append(tr(
                "Check limits were reached: some font files or archives were not read. "
                "See the report."
            ))
        if not result["found"]:
            lines.append(tr("No font files were found in the game folder."))
        elif not result["lacking"]:
            lines.append(tr("No checked font lacks the needed characters."))
        for font in result["lacking"][:8]:
            characters = " ".join(font["characters"]) + ("…" if font["more_characters"] else "")
            if font["location"]:
                lines.append(tr("{font}: missing {characters} (named in {location})",
                                font=font["path"], characters=characters,
                                location=font["location"]))
            else:
                lines.append(tr("{font}: missing {characters}", font=font["path"],
                                characters=characters))
        if result["lacking_count"] > 8:
            lines.append(tr("and {count} more fonts; see the report.",
                            count=str(result["lacking_count"] - 8)))
        lines.append(tr(
            "Static evidence only: a listed font may be unused, and a game can choose fonts "
            "in code. Replacing fonts is not supported yet."
        ))
        window.font_check_label.setText("\n".join(lines))
        return STOP

    def textassets_exported(self, command: str, result: Any) -> Completion:
        window = self.window
        if result.get("project_id") != window.current_project_id:
            return STOP
        window.export_status.setPlainText(tr(
            "Exported {sources} payloads with {approved} approved translations. "
            "Staged data only; use Apply to game for a reviewed installation. Folder: {folder}",
            sources=str(result["sources"]), approved=str(result["approved_translations"]),
            folder=result["folder"],
        ))
        return None

    def shareable_exported(self, command: str, result: Any) -> Completion:
        window = self.window
        if (
            result.get("project_id") != window.current_project_id
            or result.get("request_token") != window.shareable_export_token
        ):
            return STOP
        window.shareable_export_button.setEnabled(window.shareable_available)
        window.export_status.setPlainText(
            tr(
                (
                    "Shareable ZIP ready: {p1} · {p3} approved records · {p5} MiB"
                    " ZIP. The recipient extracts the ZIP and selects the game "
                    "folder with Kur.cmd. UnityTranslator, Python or a model is "
                    "not required. Existing files are not overwritten. "
                    "Compatibility is experimental; the game version is checked "
                    "on installation."
                ),
                p1=f"{result['path']}",
                p3=f"{result['records']}",
                p5=f"{result['bytes'] / 1048576:.1f}",
            )
        )
        return None

    def runtime_exported(self, command: str, result: Any) -> Completion:
        window = self.window
        if (
            result["project_id"] != window.current_project_id
            or result["request_token"] != window.runtime_export_token
        ):
            return STOP
        window.export_status.setPlainText(
            tr(
                (
                    "Trial data prepared for {p0} approved translations: {p2}. "
                    "In-game application is not yet verified. This file is not an"
                    " installation package. No files were added to the game "
                    "folder."
                ),
                p0=f"{result['records']}",
                p2=f"{result['path']}",
            )
        )
        return None

    def import_previewed(self, command: str, result: Any) -> Completion:
        window = self.window
        window.export_status.setPlainText(
            tr(
                (
                    "Eligible: {p1} · Conflicting human approvals: {p3} · "
                    "Different source revisions: {p5} · Missing: {p7} · "
                    "Importable history: {p9} · Archive ID conflicts: {p11}. "
                    "Approved records are not automatically overwritten. Restore "
                    "requires an empty project; imported approvals are not local "
                    "approvals."
                ),
                p1=f"{len(result['applicable'])}",
                p3=f"{len(result['approved_conflicts'])}",
                p5=f"{len(result['source_conflicts'])}",
                p7=f"{len(result['unknown'])}",
                p9=f"{len(result['archive_applicable'])}",
                p11=f"{len(result['archive_conflicts'])}",
            )
        )
        window.import_button.setEnabled(
            bool(result["applicable"] or result["archive_applicable"])
        )
        window.restore_button.setEnabled(result["restore_available"])
        return None
