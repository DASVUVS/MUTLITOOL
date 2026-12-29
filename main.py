"""MultiTool desktop application entry point."""

from __future__ import annotations

import ctypes
import sys

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from multitool.ui.main_window import MainWindow
from multitool.ui.theme import DARK_STYLESHEET
from multitool.ui.widgets import NoWheelChangeFilter
from multitool.utils.file_utils import get_asset_path
from version import APP_NAME, APP_VERSION

# Unique AppUserModelID so Windows Taskbar binds directly to MultiTool's custom icon
APP_USER_MODEL_ID = "DASVUVS.MultiTool.App.2"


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
    icon = QIcon()
    if ico_path.is_file():
        icon = QIcon(str(ico_path))
    if png_path.is_file():
        icon.addFile(str(png_path))
    return icon


def main() -> int:
    _set_windows_app_id()

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    app.setStyleSheet(DARK_STYLESHEET)

    # Globally block MouseWheel from accidentally changing any dropdown/spinbox/slider
    wheel_filter = NoWheelChangeFilter(app)
    app.installEventFilter(wheel_filter)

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
