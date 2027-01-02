"""Model page: model list and connection test."""

from typing import Any

from unitytranslator.ui.i18n import tr
from unitytranslator.ui.pages.base import STOP, Completion, PageController


class ModelController(PageController):
    """Complete Model page results."""

    COMMANDS = {
        "models": "models_listed",
        "connection_test": "connection_tested",
        "cancel_connection_test": "cancel_requested",
    }

    def models_listed(self, command: str, result: Any) -> Completion:
        window = self.window
        previous_model = window.model.currentText()
        window.model.clear()
        for model in result:
            window.model.addItem(model["id"], model)
        previous_index = window.model.findText(previous_model)
        if previous_index >= 0:
            window.model.setCurrentIndex(previous_index)
        window.model_status.setText(
            tr("Model list received. Loaded state: ")
            + ", ".join(
                f"{item['id']}: "
                + {True: tr("Loaded"), False: tr("Not loaded")}.get(
                    item["loaded"], "bilinmiyor"
                )
                for item in result
            )
        )
        return None

    def connection_tested(self, command: str, result: Any) -> Completion:
        window = self.window
        window.set_testing(False)
        if result.get("cancelled"):
            window.model_status.setText(tr("The connection test was cancelled."))
            return STOP
        passed = (
            tr(
                (
                    "Generation and format check passed: {p1}. No human quality "
                    "approval was granted."
                ),
                p1=f"{result['translation']}",
            )
        )
        seconds = result.get("elapsed_seconds")
        usage = result.get("usage")
        tokens = usage.get("completion_tokens") if isinstance(usage, dict) else None
        if seconds and type(tokens) is int and tokens > 0:
            # The whole request counts, so a busy server shows its real speed.
            passed += "\n" + tr(
                "Answer time: {p0} s · {p1} tokens with reasoning · {p2} tokens/s.",
                p0=f"{seconds:,.1f}", p1=f"{tokens:,}", p2=f"{tokens / seconds:,.1f}",
            )
        window.model_status.setText(passed)
        return None

    def cancel_requested(self, command: str, result: Any) -> Completion:
        return STOP  # The test's own completion reports the cancellation.
