"""Windows .ico and macOS .icns from the SVG icon, written to build/."""
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

root = Path(__file__).resolve().parent.parent
app = QGuiApplication(sys.argv)
picture = QImage(1024, 1024, QImage.Format.Format_RGBA8888)
picture.fill(Qt.GlobalColor.transparent)
painter = QPainter(picture)
QSvgRenderer(str(root / "packaging" / "oc-workbench.svg")).render(painter)
painter.end()
(root / "build").mkdir(exist_ok=True)
png = root / "build" / "icon.png"
picture.save(str(png))
with Image.open(png) as image:
    image.save(root / "build" / "oc-workbench.ico",
               sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
    image.save(root / "build" / "oc-workbench.icns")
