"""Drive the real window offscreen. usage: ui_smoke.py <partition> <screenshot dir>"""
import os
import sys

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["XDG_STATE_HOME"] = sys.argv[2] + "/state"
os.environ["XDG_CONFIG_HOME"] = sys.argv[2] + "/cfg"

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QLineEdit, QMessageBox

from ocwb.ui.appearance import Appearance
from ocwb.ui.window import Window

errors = []
sys.excepthook = lambda t, v, tb: (errors.append(v), sys.__excepthook__(t, v, tb))
app = QApplication([])
look = Appearance(app)
window = Window(look)
window.show()
out = sys.argv[2]


def spin():
    for _ in range(10):
        app.processEvents()


def shot(name):
    spin()
    window.grab().save(f"{out}/{name}.png")


shot("welcome")
assert window.open_path(sys.argv[1])
spin()
editor = window.editor
editor.reveal(("Misc", "Boot", "PickerAttributes"))
look.set_mode("light")
shot("light")
look.set_mode("dark")
shot("dark")

# flag checkbox -> value
before = window.doc.get(("Misc", "Boot", "PickerAttributes"))
box = [b for b in editor.inspector.findChildren(type(__import__("PySide6.QtWidgets").QtWidgets.QCheckBox()))
       if "0x10)" in b.text()][0]
box.toggle()
spin()
assert window.doc.get(("Misc", "Boot", "PickerAttributes")) == before ^ 0x10
assert window.doc.dirty
window.undo()
spin()
assert not window.doc.dirty

# typed but unconfirmed text is applied by Save
editor.reveal(("Misc", "Boot", "Timeout"))
spin()
editor.inspector.findChildren(QLineEdit)[0].setText("7")
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
assert window.save()
assert b"<key>Timeout</key>" in open(sys.argv[1] + "/EFI/OC/config.plist", "rb").read()
assert window.doc.get(("Misc", "Boot", "Timeout")) == 7

# data editing
editor.reveal(("ACPI", "Patch", 0, "Find"))
spin()
line = editor.inspector.findChildren(QLineEdit)[0]
line.setText("DE AD BE EF")
line.setModified(True)
assert editor.inspector.commit()
assert window.doc.get(("ACPI", "Patch", 0, "Find")) == bytes.fromhex("deadbeef")

# every node can be shown in the inspector
def walk(node, path=()):
    for key, value in (node.items() if isinstance(node, dict) else enumerate(node)):
        editor.inspector.show_value(path + (key,), value)
        if isinstance(value, (dict, list)):
            walk(value, path + (key,))


walk(window.doc.root)
spin()

# add / duplicate / delete through the toolbar actions
editor.reveal(("Kernel", "Add"))
spin()
count = len(window.doc.get(("Kernel", "Add")))
editor.act_add.trigger()
spin()
editor.act_duplicate.trigger()
spin()
assert len(window.doc.get(("Kernel", "Add"))) == count + 2
window.undo()
window.undo()

window.search.setText("scanpolicy")
shot("search")
window.search.clear()

# themes
window.sidebar.setCurrentRow(window.sidebar.count() - 1)
spin()
page = window.themes
names = [page.list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(page.list.count())]
assert names == ["Acidanthera\\Chardonnay", "Acidanthera\\GoldenGate", "Acidanthera\\Syrah"], names
page.list.setCurrentRow(2)
QMessageBox.information = staticmethod(lambda *a, **k: None)
page.apply()
spin()
assert window.doc.get(("Misc", "Boot", "PickerVariant")) == "Acidanthera\\Syrah"
assert window.save()
shot("themes-dark")
look.set_mode("light")
shot("themes-light")
window.resize(1000, 650)
shot("themes-small")
assert not errors, errors
print("UI OK")
look.stop()
