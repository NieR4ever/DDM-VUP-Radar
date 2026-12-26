"""Run the plugin's own offline fixtures without a running DD Monitor."""
import importlib
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace as NS

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtWidgets import QApplication, QWidget

root = Path(__file__).resolve().parent
plugin = json.loads((root / "plugin.json").read_text("utf-8"))["id"]
from types import ModuleType
sys.modules[plugin] = ModuleType(plugin)
sys.modules[plugin].__path__ = [str(root)]
app = QApplication([])
sys.modules["ddm"] = NS(plugins=NS(Plugin=object, EVENT_DANMAKU="danmaku", EVENT_CLOSING="closing"))
sys.modules["ddm.playback_badges"] = NS(_TopBadge=QWidget)
sys.modules["ddm.danmaku_filter"] = NS(event_blocked=lambda e, rid, s: e["text"] in s.get("danmaku_block_words", []))
sys.modules["ddm.wall_replay"] = NS(_ReplaySource=lambda room, minutes: NS(room=room, minutes=minutes, comments=[]))
sys.modules["ddm.wall_replay_settings"] = NS(cache_minutes=int, use_memory=lambda s: s["recording_replay_storage"] == "ram")
# Verify live palette changes without relying on an installed CE theme module.
from PySide6.QtWidgets import QDialog, QPushButton
module = importlib.import_module(plugin + ".plugin")
host = QWidget()
dialog = QDialog(host)
button = QPushButton("test", dialog)
button.setProperty("role", "primary")
module.ui.bind_panel(dialog, host, module.ACCENT, module.radar_icon)
for light in (True, False, True):
    host.setProperty("appearanceLight", light)
    app.processEvents()
    app.processEvents()
    assert dialog.light_mode == light
    assert module.ACCENT[0 if light else 1][0] in dialog.styleSheet()
    assert not dialog.windowIcon().isNull()
    assert not dialog.theme_watch.defer.isActive()
dialog.deleteLater()
code = importlib.import_module(plugin + ".tests.selfcheck").run()
print((root / "tests" / "selfcheck_result.json").read_text("utf-8"))
raise SystemExit(code)
