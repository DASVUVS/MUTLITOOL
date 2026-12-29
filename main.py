"""MultiTool desktop application entry point."""

from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from multitool.ui.main_window import MainWindow
from multitool.ui.theme import DARK_STYLESHEET
from version import APP_NAME, APP_VERSION


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    app.setStyleSheet(DARK_STYLESHEET)

    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
