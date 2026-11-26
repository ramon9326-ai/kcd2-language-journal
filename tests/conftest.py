"""Pytest session cleanup for PySide6 on Windows so queued deleteLater() events flush before Py_FinalizeEx."""
from __future__ import annotations

import gc

import pytest


@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session, exitstatus):  # noqa: ARG001
    try:
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        if app is not None:
            for w in list(app.topLevelWidgets()):
                try:
                    w.close()
                    w.deleteLater()
                except Exception:
                    pass
            app.processEvents()
            gc.collect()
            app.processEvents()
    except Exception:
        pass
