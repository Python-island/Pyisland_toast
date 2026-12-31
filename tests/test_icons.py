"""图标模块单元测试：真实图标文件存在且能读成 Data URL。"""

from __future__ import annotations

import unittest

from PySide6.QtWidgets import QApplication

from pyisland_toast.icons import ICON_NAMES, icon_data_url, icon_path
from pyisland_toast.tray import build_icon

_app: QApplication | None = None


def setUpModule() -> None:
    global _app
    _app = QApplication.instance() or QApplication([])


class IconTests(unittest.TestCase):
    def test_icon_file_is_found(self) -> None:
        path = icon_path()

        self.assertIsNotNone(path)
        self.assertTrue(path.is_file())
        self.assertIn(path.name, ICON_NAMES)

    def test_icon_data_url(self) -> None:
        url = icon_data_url()

        self.assertIsNotNone(url)
        self.assertTrue(url.startswith("data:image/"))
        self.assertIn(";base64,", url)
        self.assertGreater(len(url), 100)

    def test_tray_icon_is_usable(self) -> None:
        self.assertFalse(build_icon().isNull())


if __name__ == "__main__":
    unittest.main()
