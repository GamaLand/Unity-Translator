"""The synthetic connection test: visible while it runs, cancellable, never doubled."""

import asyncio
import contextlib

import pytest

from unitytranslator.application import ApplicationSession
from unitytranslator.providers import LocalProvider

PROFILE = {"provider": "llama-cpp", "address": "http://127.0.0.1:8080", "model": "synthetic"}


@pytest.fixture
def run(tmp_path):
    (tmp_path / "game").mkdir()

    async def session_run(steps):
        session = ApplicationSession()
        try:
            await session.dispatch("open", {
                "game": str(tmp_path / "game"), "project": str(tmp_path / "project"),
            })
            return await steps(session)
        finally:
            await session.close()

    return lambda steps: asyncio.run(session_run(steps))


@pytest.fixture
def server():
    """A loopback server that accepts one request and never answers it."""
    state = {"requests": 0, "closed": 0}

    async def handle(reader, writer):
        await reader.readuntil(b"\r\n\r\n")
        state["requests"] += 1
        while await reader.read(65536):
            pass
        state["closed"] += 1  # The client closed its connection.
        writer.close()

    async def start():
        listening = await asyncio.start_server(handle, "127.0.0.1", 0)
        port = listening.sockets[0].getsockname()[1]
        return listening, {**PROFILE, "address": f"http://127.0.0.1:{port}"}

    async def until(key, count):
        async with asyncio.timeout(10):
            while state[key] < count:
                await asyncio.sleep(0.01)

    return state, start, until


def test_cancelling_a_running_test_closes_its_request(run, server):
    state, start, until = server

    async def steps(session):
        listening, profile = await start()
        async with listening:
            assert await session.dispatch("cancel_connection_test", {}) is False
            for count in (1, 2):  # A cancelled test leaves the next one possible.
                test = asyncio.create_task(session.dispatch("connection_test", profile))
                await until("requests", count)
                with pytest.raises(ValueError, match="already running"):
                    await session.dispatch("connection_test", profile)
                assert await session.dispatch("cancel_connection_test", {}) is True
                assert await asyncio.wait_for(test, 10) == {"cancelled": True}
                assert session.connection_test is None
                await until("closed", count)
        assert state["requests"] == 2

    run(steps)


def test_closing_the_session_stops_a_running_test(run, server):
    _state, start, until = server

    async def steps(session):
        listening, profile = await start()
        async with listening:
            test = asyncio.create_task(session.dispatch("connection_test", profile))
            await until("requests", 1)
            await session.close()
            assert await asyncio.wait_for(test, 10) == {"cancelled": True}
            await until("closed", 1)

    run(steps)


@pytest.mark.parametrize("closing", [False, True])
def test_a_swallowed_cancellation_is_repeated(run, monkeypatch, closing):
    async def sample(self, *args, **settings):
        # As anyio does when a cancellation arrives while its connection succeeds.
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.Event().wait()
        await asyncio.Event().wait()

    monkeypatch.setattr(LocalProvider, "translate_sample", sample)

    async def steps(session):
        test = asyncio.create_task(session.dispatch("connection_test", PROFILE))
        await asyncio.sleep(0.01)
        stop = session.close() if closing else session.dispatch("cancel_connection_test", {})
        assert await asyncio.wait_for(stop, 10) is (None if closing else True)
        assert await asyncio.wait_for(test, 10) == {"cancelled": True}

    run(steps)


def test_a_cancelled_command_is_not_reported_as_a_cancelled_test(run, monkeypatch):
    async def sample(self, *args, **settings):
        await asyncio.Event().wait()

    monkeypatch.setattr(LocalProvider, "translate_sample", sample)

    async def steps(session):
        command = asyncio.create_task(session.dispatch("connection_test", PROFILE))
        await asyncio.sleep(0.01)
        command.cancel()
        with pytest.raises(asyncio.CancelledError):
            await command
        assert session.connection_test is None

    run(steps)


def test_a_failed_test_allows_the_next_one(run, monkeypatch):
    async def sample(self, *args, **settings):
        raise ValueError("Broken.")

    monkeypatch.setattr(LocalProvider, "translate_sample", sample)

    async def steps(session):
        for _ in range(2):
            with pytest.raises(ValueError, match="Broken"):
                await session.dispatch("connection_test", PROFILE)

    run(steps)


@pytest.fixture
def window(monkeypatch):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication
    from test_ui import wait_for

    from unitytranslator.ui import i18n
    from unitytranslator.ui.window import MainWindow

    monkeypatch.setenv("UNITYTRANSLATOR_UI_LANGUAGE", "en")
    i18n.active_language.cache_clear()
    app = QApplication.instance() or QApplication([])
    window = MainWindow()
    window.submitted, window.warned = [], []
    with monkeypatch.context() as patch:
        patch.setattr(window.bridge, "submit", lambda *args: window.submitted.append(args))
        patch.setattr(
            "unitytranslator.ui.window.QMessageBox.warning",
            lambda *args: window.warned.append(args[-1]),
        )
        window.tabs.setTabEnabled(2, True)
        window.provider.setCurrentIndex(window.provider.findData("llama-cpp"))
        yield window
    window.close()
    wait_for(app, lambda: window.backend_closed)
    i18n.active_language.cache_clear()


def shown(window):
    """Test button enabled, cancel button offered, running note shown."""
    return (
        window.test_button.isEnabled(), not window.cancel_test_button.isHidden(),
        not window.test_status.isHidden(),
    )


def test_desktop_shows_a_running_test_and_its_speed(window, monkeypatch):
    now = [100.0]
    monkeypatch.setattr("unitytranslator.ui.window.monotonic", lambda: now[0])
    assert shown(window) == (True, False, False)
    window.test_button.click()
    assert window.submitted == [("connection_test", window.profile())]
    assert shown(window) == (False, True, True) and window.test_timer.isActive()
    assert "0 s" in window.test_status.text()
    window.test_button.click()
    assert len(window.submitted) == 1  # No second request while one runs.

    assert window.test_timer.interval() == 1000
    now[0] += 29
    window.test_timer.timeout.emit()
    assert "29 s" in window.test_status.text() and "\n" not in window.test_status.text()
    now[0] += 1
    window.test_timer.timeout.emit()
    assert "graphics card" in window.test_status.text()
    assert "adaptive budget" in window.test_status.text()

    window.completed("connection_test", {
        "translation": "Sonuç", "elapsed_seconds": 237.7, "usage": {"completion_tokens": 2325},
    })
    assert shown(window) == (True, False, False) and not window.test_timer.isActive()
    text = window.model_status.text()
    assert window.model_status.textFormat() == window.test_status.textFormat()  # Plain text.
    assert "PlainText" in str(window.model_status.textFormat())
    assert "Sonuç" in text and "237.7 s" in text and "2,325 tokens" in text
    assert "9.8 tokens/s" in text


def test_desktop_names_unlimited_reasoning_only_for_the_tested_settings(window, monkeypatch):
    now = [0.0]
    monkeypatch.setattr("unitytranslator.ui.window.monotonic", lambda: now[0])
    window.reasoning.setCurrentIndex(window.reasoning.findData("adaptive"))
    window.test_button.click()
    window.reasoning.setCurrentIndex(window.reasoning.findData("default"))
    now[0] = 60
    window.show_connection_test()
    assert "graphics card" in window.test_status.text()
    assert "adaptive budget" not in window.test_status.text()


def test_desktop_offers_the_adaptive_budget_only_where_it_exists(window, monkeypatch):
    now = [0.0]
    monkeypatch.setattr("unitytranslator.ui.window.monotonic", lambda: now[0])
    window.provider.setCurrentIndex(window.provider.findData("lm-studio"))
    window.test_button.click()
    now[0] = 60
    window.test_timer.timeout.emit()
    assert "graphics card" in window.test_status.text()
    assert "adaptive budget" not in window.test_status.text()


@pytest.mark.parametrize("usage", [None, [], {}, {"completion_tokens": "9"},
                                   {"completion_tokens": True}, {"completion_tokens": 0}])
def test_desktop_result_without_usable_counts_shows_no_speed(window, usage):
    window.test_button.click()
    window.completed("connection_test", {
        "translation": "Sonuç", "elapsed_seconds": 1.0, "usage": usage,
    })
    assert "Sonuç" in window.model_status.text()
    assert "tokens/s" not in window.model_status.text()


def test_desktop_cancels_a_test_without_a_warning(window):
    window.test_button.click()
    window.cancel_test_button.click()
    assert window.submitted[-1] == ("cancel_connection_test",)
    window.completed("cancel_connection_test", True)
    assert shown(window) == (False, True, True)  # The test's own completion ends it.
    window.completed("connection_test", {"cancelled": True})
    assert shown(window) == (True, False, False) and window.warned == []
    assert window.model_status.text() == "The connection test was cancelled."
    window.test_button.click()
    assert window.model_status.text() == ""  # The old outcome is not this test's.


def test_desktop_failed_test_can_be_repeated(window):
    window.test_button.click()
    window.failed("models", "Refused.")  # Another request's failure.
    assert shown(window) == (False, True, True)
    window.failed("connection_test", "Refused.")
    assert shown(window) == (True, False, False) and len(window.warned) == 2
    assert window.model_status.text() == window.warned[-1]


def test_desktop_keyboard_focus_moves_between_test_and_cancel(window):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    window.show()
    window.tabs.setCurrentIndex(2)
    window.activateWindow()
    QApplication.processEvents()
    window.test_button.setFocus()
    QTest.keyClick(window.test_button, Qt.Key.Key_Space)
    assert QApplication.focusWidget() is window.cancel_test_button
    QTest.keyClick(window.cancel_test_button, Qt.Key.Key_Space)
    assert [args[0] for args in window.submitted] == ["connection_test", "cancel_connection_test"]
    window.completed("connection_test", {"cancelled": True})
    assert QApplication.focusWidget() is window.test_button

    window.test_button.click()
    window.address.setFocus()  # Focus elsewhere is left alone.
    window.completed("connection_test", {"cancelled": True})
    assert QApplication.focusWidget() is window.address
