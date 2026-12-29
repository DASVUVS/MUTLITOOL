"""MultiTool desktop application entry point."""

from __future__ import annotations

import ctypes
import sys

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from multitool.ui.main_window import MainWindow
from multitool.ui.theme import DARK_STYLESHEET
from multitool.utils.file_utils import get_asset_path
from version import APP_NAME, APP_VERSION

APP_USER_MODEL_ID = "DASVUVS.MultiTool.App"


def _set_windows_app_id() -> None:
    """Ensure Windows taskbar uses MultiTool's own icon instead of a generic Python/host icon."""
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
        except Exception:
            pass


def load_app_icon() -> QIcon:
    """Load the application QIcon from bundled assets/icon.ico (or assets/icon.png)."""
    ico_path = get_asset_path("icon.ico")
    png_path = get_asset_path("icon.png")
    if sys.platform == "win32" and ico_path.is_file():
        icon = QIcon(str(ico_path))
        if not icon.isNull():
            return icon
    if png_path.is_file():
        return QIcon(str(png_path))
    if ico_path.is_file():
        return QIcon(str(ico_path))
    return QIcon()


def main() -> int:
    _set_windows_app_id()

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    app.setStyleSheet(DARK_STYLESHEET)

    app_icon = load_app_icon()
    if not app_icon.isNull():
        app.setWindowIcon(app_icon)

    window = MainWindow()
    if not app_icon.isNull():
        window.setWindowIcon(app_icon)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
