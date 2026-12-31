# SPDX-License-Identifier: GPL-3.0-or-later

import colorsys
import copy
import json
import os
import time

from krita import Extension, Krita

try:
    from PyQt6 import QtCore, QtGui, QtWidgets
except ImportError:
    from PyQt5 import QtCore, QtGui, QtWidgets

Qt = QtCore.Qt
QTimer = QtCore.QTimer
QEvent = QtCore.QEvent
T = getattr(QEvent, "Type", QEvent)

CH_INDEX = {"H": 0, "S": 1, "L": 2}
CH_LIMITS = {"H": (0.0, 360.0), "S": (0.0, 100.0), "L": (0.0, 100.0), "O": (0.0, 100.0)}
CH_NAMES = {"H": "色相", "S": "饱和度", "L": "亮度"}
CH_CHOICES = [("", "无"), ("H", "色相"), ("S", "饱和度"), ("L", "亮度"), ("O", "不透明度")]
OPACITY = "O"
BRUSH_TOOL = "KritaShape/KisToolBrush"
DIGIT_INTERVAL = 500
AXIS_DEADZONE = 5
SETTINGS_ID = "shortcuts_settings"
SETTINGS_TEXT = "滑块设置"
STEPS = [(ch, sign) for ch in ("L", "S", "H") for sign in (1, -1)]
DIGITS = [(str(d), "shortcuts_opacity_%d" % d, "不透明度 %d" % d) for d in range(10)]

OK_BUTTON = getattr(getattr(QtWidgets.QDialogButtonBox, "StandardButton", QtWidgets.QDialogButtonBox), "Ok")
CANCEL_BUTTON = getattr(getattr(QtWidgets.QDialogButtonBox, "StandardButton", QtWidgets.QDialogButtonBox), "Cancel")
DIALOG_ACCEPT = getattr(getattr(QtWidgets.QDialog, "DialogCode", QtWidgets.QDialog), "Accepted")


def _int(value):
    return value.value if hasattr(value, "value") else int(value)


K = getattr(Qt, "Key", Qt)
KM = getattr(Qt, "KeyboardModifier", Qt)
MOD_KEY_NAMES = {"Ctrl": "Key_Control", "Alt": "Key_Alt", "Shift": "Key_Shift", "Meta": "Key_Meta"}


def _qkey(name):
    value = getattr(K, name, None)
    return _int(value) if value is not None else _int(getattr(Qt, name))


MOD_KEYS = {name: _qkey(key) for name, key in MOD_KEY_NAMES.items()}
MOD_VALUES = frozenset(MOD_KEYS.values())
MOD_FLAGS = ((KM.ShiftModifier, "Shift"), (KM.ControlModifier, "Ctrl"),
             (KM.AltModifier, "Alt"), (KM.MetaModifier, "Meta"))


def step_key(channel, sign):
    return channel + ("+" if sign > 0 else "-")


def step_id(channel, sign):
    return "shortcuts_%s_%s" % (channel.lower(), "inc" if sign > 0 else "dec")


def event_mod_keys(modifiers):
    keys = set()
    try:
        for flag, name in MOD_FLAGS:
            if modifiers & flag:
                keys.add(MOD_KEYS[name])
    except Exception:
        return frozenset()
    return frozenset(keys)


def combo_keys(text):
    keys = set()
    for token in (text or "").split("+"):
        token = token.strip()
        if not token:
            continue
        if token in MOD_KEYS:
            keys.add(MOD_KEYS[token])
            continue
        seq = QtGui.QKeySequence(token)
        if seq.count() == 0:
            return frozenset()
        item = seq[0]
        value = _int(item.key()) if hasattr(item, "key") else _int(item) & 0x01FFFFFF
        if not value:
            return frozenset()
        keys.add(value)
    return frozenset(keys)


def label_core(text):
    return (text or "").strip().rstrip(":：").strip()


def default_config():
    return {
        "steps": {"H": 1, "S": 1, "L": 1},
        "slide": {"enabled": True, "px_per_unit": 10.0, "axis_lock": 25},
        "opacity": {"enabled": True},
        "repeat": {"delay_ms": 250, "interval_ms": 40},
        "sliders": [
            {"keys": "Alt+Shift", "h": "S", "v": "L"},
            {"keys": "Alt", "h": "H", "v": ""},
        ],
        "shortcuts": {},
    }


class ConfigStore:
    def __init__(self):
        base = ""
        try:
            base = Krita.getAppDataLocation() or ""
        except Exception:
            base = ""
        base = base or os.path.join(os.path.expanduser("~"), "AppData", "Roaming", "krita")
        self.path = os.path.join(base, "shortcuts.json")
        self.legacy_path = os.path.join(base, "hsl_sliders.json")

    def load(self):
        cfg = default_config()
        for path in (self.path, self.legacy_path):
            try:
                with open(path, "r", encoding="utf-8") as handle:
                    data = json.load(handle)
            except Exception:
                continue
            for key, value in data.items():
                if key not in cfg:
                    continue
                if isinstance(cfg[key], dict) and isinstance(value, dict):
                    cfg[key].update(value)
                else:
                    cfg[key] = value
            break
        return cfg

    def save(self, cfg):
        try:
            with open(self.path, "w", encoding="utf-8") as handle:
                json.dump(cfg, handle, ensure_ascii=False, indent=2)
        except Exception:
            pass


def _shortcutsrc_path():
    candidates = [os.path.join(os.environ[env], "kritashortcutsrc")
                  for env in ("LOCALAPPDATA", "APPDATA", "XDG_CONFIG_HOME")
                  if os.environ.get(env)]
    candidates.append(os.path.join(os.path.expanduser("~"), ".config", "kritashortcutsrc"))
    for path in candidates:
        if os.path.isfile(path):
            return path
    return candidates[0]


def read_krita_shortcuts(ids):
    result = {}
    try:
        with open(_shortcutsrc_path(), "r", encoding="utf-8") as handle:
            lines = handle.read().splitlines()
    except Exception:
        return result
    inside = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            inside = stripped == "[Shortcuts]"
            continue
        if not inside or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key not in ids:
            continue
        value = value.strip()
        if value == "none":
            result[key] = ""
        else:
            result[key] = value.strip('"').replace('\\"', '"').replace("\\\\", "\\")
    return result


def write_krita_shortcuts(mapping):
    path = _shortcutsrc_path()
    try:
        with open(path, "r", encoding="utf-8") as handle:
            lines = handle.read().splitlines()
    except Exception:
        lines = []
    start = next((i for i, line in enumerate(lines) if line.strip() == "[Shortcuts]"), None)
    if start is None:
        if lines and lines[-1].strip():
            lines.append("")
        lines.append("[Shortcuts]")
        start = len(lines) - 1
    end = next((i for i in range(start + 1, len(lines))
                if lines[i].strip().startswith("[") and lines[i].strip().endswith("]")), len(lines))
    pending = {aid: (seq.strip() or "none") for aid, seq in mapping.items()}
    for index in range(start + 1, end):
        if "=" not in lines[index]:
            continue
        key = lines[index].split("=", 1)[0].strip()
        if key in pending:
            lines[index] = "%s=%s" % (key, pending.pop(key))
    lines[end:end] = ["%s=%s" % item for item in pending.items()]
    try:
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write("\n".join(lines) + "\n")
    except Exception:
        pass


def _is_rgb(mc):
    model = mc.colorModel() or ""
    return model.startswith("RGB") or model.startswith("BGR")


class HslBridge:
    def __init__(self, qwindow):
        self.qwindow = qwindow
        self.spins = []
        self.xlabel = None
        self.last_fail = 0.0

    def _locate(self):
        self.spins = []
        self.xlabel = None
        if self.qwindow is None:
            return False
        owner = None
        for widget in self.qwindow.findChildren(QtWidgets.QWidget):
            try:
                if widget.isVisible() and "KisHsvColorInput" in widget.metaObject().className():
                    owner = widget
                    break
            except Exception:
                continue
        if owner is None:
            return False
        spins = owner.findChildren(QtWidgets.QDoubleSpinBox)
        if len(spins) < 3:
            return False
        xlabel = None
        for label in owner.findChildren(QtWidgets.QLabel):
            if label_core(label.text()) in ("L", "V", "Y", "I"):
                xlabel = label
                break
        if xlabel is None:
            return False
        self.spins = spins[:3]
        self.xlabel = xlabel
        return True

    def ready(self):
        try:
            if self.spins and label_core(self.xlabel.text()) in ("L", "V", "Y", "I"):
                return True
        except Exception:
            pass
        if time.time() - self.last_fail < 1.0:
            return False
        if self._locate():
            return True
        self.last_fail = time.time()
        return False

    def values(self):
        try:
            return [float(spin.value()) for spin in self.spins]
        except Exception:
            return None

    def set(self, index, value):
        try:
            self.spins[index].setValue(value)
            return True
        except Exception:
            return False


class KeyCaptureButton(QtWidgets.QPushButton):
    def __init__(self, value=""):
        super().__init__()
        self.text_value = value or ""
        self.capturing = False
        self.down = []
        self.order = []
        self._refresh()
        self.clicked.connect(self._begin)

    def _refresh(self):
        self.setText(self.text_value or "点击录制")

    def _begin(self):
        self.capturing = True
        self.down = []
        self.order = []
        self.setText("按下按键…")
        self.setFocus()

    def _cancel(self):
        self.capturing = False
        self.down = []
        self.order = []
        self._refresh()

    def _combo(self):
        mods = {name for name, value in MOD_KEYS.items() if value in self.order}
        keys = [key for key in self.order if key not in MOD_VALUES]
        tokens = [name for name in ("Ctrl", "Alt", "Shift", "Meta") if name in mods]
        if keys:
            token = QtGui.QKeySequence(keys[-1]).toString()
            if token:
                tokens.append(token)
        return "+".join(tokens)

    def value(self):
        return self.text_value

    def keyPressEvent(self, event):
        if not self.capturing:
            super().keyPressEvent(event)
            return
        event.accept()
        if event.isAutoRepeat():
            return
        key = _int(event.key())
        if key == _qkey("Key_Escape"):
            self._cancel()
            return
        if key not in self.down:
            self.down.append(key)
        if key not in self.order:
            self.order.append(key)
        self.setText(self._combo() or "按下按键…")

    def keyReleaseEvent(self, event):
        if not self.capturing:
            super().keyReleaseEvent(event)
            return
        event.accept()
        if event.isAutoRepeat():
            return
        key = _int(event.key())
        if key in self.down:
            self.down.remove(key)
        if self.down:
            return
        combo = self._combo()
        if combo:
            self.text_value = combo
        self.capturing = False
        self._refresh()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        if self.capturing:
            self._cancel()


def _spin(lo, hi, value, step=1, decimals=0):
    if decimals:
        spin = QtWidgets.QDoubleSpinBox()
        spin.setDecimals(decimals)
    else:
        spin = QtWidgets.QSpinBox()
    spin.setRange(lo, hi)
    spin.setSingleStep(step)
    spin.setValue(value)
    return spin


class SettingsDialog(QtWidgets.QDialog):
    def __init__(self, ctrl):
        super().__init__()
        self.cfg = ctrl.config_copy()
        self.edits = {}
        self.rows = []
        self.setWindowTitle("滑块设置")
        root = QtWidgets.QVBoxLayout(self)

        root.addLayout(self._section("快捷键"))
        grid = QtWidgets.QGridLayout()
        grid.addWidget(QtWidgets.QLabel("增加"), 0, 1)
        grid.addWidget(QtWidgets.QLabel("减少"), 0, 2)
        shortcuts = self.cfg.get("shortcuts") or {}
        for row, ch in enumerate(("L", "S", "H"), 1):
            grid.addWidget(QtWidgets.QLabel(CH_NAMES[ch]), row, 0)
            for col, sign in ((1, 1), (2, -1)):
                key = step_key(ch, sign)
                edit = QtWidgets.QKeySequenceEdit(QtGui.QKeySequence(shortcuts.get(key, "")))
                grid.addWidget(edit, row, col)
                self.edits[key] = edit
        root.addLayout(grid)

        root.addLayout(self._section("数值"))
        grid = QtWidgets.QGridLayout()
        steps = self.cfg.get("steps") or {}
        self.steps = {
            "H": _spin(1, 180, int(steps.get("H", 1))),
            "S": _spin(1, 100, int(steps.get("S", 1))),
            "L": _spin(1, 100, int(steps.get("L", 1))),
        }
        for col, ch in enumerate(("H", "S", "L")):
            grid.addWidget(QtWidgets.QLabel(CH_NAMES[ch] + "步进"), 0, col * 2)
            grid.addWidget(self.steps[ch], 0, col * 2 + 1)
        repeat = self.cfg.get("repeat") or {}
        self.delay = _spin(0, 2000, int(repeat.get("delay_ms", 250)), 50)
        self.interval = _spin(10, 500, int(repeat.get("interval_ms", 40)), 10)
        grid.addWidget(QtWidgets.QLabel("连发延迟(ms)"), 1, 0)
        grid.addWidget(self.delay, 1, 1)
        grid.addWidget(QtWidgets.QLabel("连发间隔(ms)"), 1, 2)
        grid.addWidget(self.interval, 1, 3)
        self.digits = QtWidgets.QCheckBox("启用 0-9 不透明度")
        self.digits.setChecked(bool((self.cfg.get("opacity") or {}).get("enabled", True)))
        grid.addWidget(self.digits, 2, 0, 1, 4)
        root.addLayout(grid)

        root.addLayout(self._section("鼠标滑动"))
        slide = self.cfg.get("slide") or {}
        self.slide_on = QtWidgets.QCheckBox("启用鼠标滑动")
        self.slide_on.setChecked(bool(slide.get("enabled", True)))
        root.addWidget(self.slide_on)
        container = QtWidgets.QWidget()
        self.slide_layout = QtWidgets.QVBoxLayout(container)
        self.slide_layout.setContentsMargins(0, 0, 0, 0)
        root.addWidget(container)
        add = QtWidgets.QPushButton("添加")
        add.clicked.connect(lambda *_: self._add_row())
        root.addWidget(add)
        grid = QtWidgets.QGridLayout()
        self.px = _spin(1.0, 200.0, float(slide.get("px_per_unit", 10.0)), 1.0, 1)
        self.axis = _spin(0, 200, int(slide.get("axis_lock", 25)))
        grid.addWidget(QtWidgets.QLabel("全局灵敏度"), 0, 0)
        grid.addWidget(self.px, 0, 1)
        grid.addWidget(QtWidgets.QLabel("双轴阈值(px)"), 0, 2)
        grid.addWidget(self.axis, 0, 3)
        root.addLayout(grid)
        for row in self.cfg.get("sliders") or []:
            self._add_row(row.get("keys", ""), row.get("h", ""), row.get("v", ""))
        buttons = QtWidgets.QDialogButtonBox(OK_BUTTON | CANCEL_BUTTON)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    @staticmethod
    def _section(title):
        box = QtWidgets.QVBoxLayout()
        label = QtWidgets.QLabel(title)
        font = label.font()
        font.setBold(True)
        label.setFont(font)
        box.addWidget(label)
        line = QtWidgets.QFrame()
        shape = getattr(QtWidgets.QFrame, "Shape", QtWidgets.QFrame)
        shadow = getattr(QtWidgets.QFrame, "Shadow", QtWidgets.QFrame)
        line.setFrameShape(shape.HLine)
        line.setFrameShadow(shadow.Sunken)
        box.addWidget(line)
        return box

    @staticmethod
    def _channel_combo(current):
        combo = QtWidgets.QComboBox()
        for value, label in CH_CHOICES:
            combo.addItem(label, value)
        combo.setCurrentIndex(max(0, combo.findData(current or "")))
        return combo

    def _add_row(self, keys="", h="", v=""):
        widget = QtWidgets.QWidget()
        layout = QtWidgets.QHBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)
        capture = KeyCaptureButton(keys)
        combo_h = self._channel_combo(h)
        combo_v = self._channel_combo(v)
        delete = QtWidgets.QPushButton("删除")
        for item in (QtWidgets.QLabel("触发键"), capture, QtWidgets.QLabel("水平"),
                     combo_h, QtWidgets.QLabel("垂直"), combo_v):
            layout.addWidget(item)
        layout.addStretch(1)
        layout.addWidget(delete)
        row = {"widget": widget, "keys": capture, "h": combo_h, "v": combo_v}
        delete.clicked.connect(lambda *_, _row=row: self._remove_row(_row))
        self.rows.append(row)
        self.slide_layout.addWidget(widget)

    def _remove_row(self, row):
        if row in self.rows:
            self.rows.remove(row)
        row["widget"].setParent(None)
        row["widget"].deleteLater()

    def result_config(self):
        cfg = self.cfg
        cfg["steps"] = {ch: self.steps[ch].value() for ch in ("H", "S", "L")}
        cfg["opacity"] = {"enabled": self.digits.isChecked()}
        cfg["slide"] = {"enabled": self.slide_on.isChecked(),
                        "px_per_unit": float(self.px.value()),
                        "axis_lock": self.axis.value()}
        cfg["repeat"] = {"delay_ms": self.delay.value(), "interval_ms": self.interval.value()}
        cfg["shortcuts"] = {key: edit.keySequence().toString() for key, edit in self.edits.items()}
        cfg["sliders"] = [{"keys": r["keys"].value(),
                           "h": r["h"].currentData() or "",
                           "v": r["v"].currentData() or ""} for r in self.rows]
        return cfg


class SlideEntry:
    __slots__ = ("keys", "h", "v")

    def __init__(self, keys, h, v):
        self.keys = keys
        self.h = h
        self.v = v


class SlideTracker:
    def __init__(self, ctrl, view, entry, mc, base):
        self.ctrl = ctrl
        self.view = view
        self.entry = entry
        self.mc = mc
        self.base = list(base) if base is not None else None
        self.axis_lock = int(ctrl.cfg["slide"].get("axis_lock", 25))
        pos = ctrl.cursor_pos()
        self.ox = pos.x()
        self.oy = pos.y()
        self.axis = None
        self.channel = None
        self.base_value = 0.0
        self.origin = 0.0
        self.px = 10.0
        self.step = 1.0
        self.timer = QTimer(ctrl)
        self.timer.setInterval(16)
        self.timer.timeout.connect(self._tick)

    def start(self):
        self.timer.start()

    def stop(self):
        self.timer.stop()

    def _tick(self):
        try:
            self._update()
        except Exception:
            self.timer.stop()

    def _update(self):
        pos = self.ctrl.cursor_pos()
        h, v = self.entry.h, self.entry.v
        if self.axis is None:
            dx = abs(pos.x() - self.ox)
            dy = abs(pos.y() - self.oy)
            if h and v:
                if dx <= self.axis_lock and dy <= self.axis_lock:
                    return
                axis = "h" if dx >= dy else "v"
            elif h:
                if dx <= AXIS_DEADZONE:
                    return
                axis = "h"
            else:
                if dy <= AXIS_DEADZONE:
                    return
                axis = "v"
            channel = h if axis == "h" else v
            if channel == OPACITY:
                base = self.ctrl.read_opacity(self.view)
            elif channel in CH_INDEX and self.base is not None:
                base = self.base[CH_INDEX[channel]]
            else:
                base = None
            if base is None:
                self.timer.stop()
                return
            self.axis = axis
            self.channel = channel
            self.base_value = base
            self.px = max(0.05, float(self.ctrl.cfg["slide"].get("px_per_unit", 10.0)))
            self.step = 1.0 if channel == OPACITY else max(1e-6, float(self.ctrl.cfg["steps"].get(channel, 1)))
            self.origin = pos.x() if axis == "h" else -pos.y()
            return
        cur = pos.x() if self.axis == "h" else -pos.y()
        value = self.base_value + (cur - self.origin) / self.px * self.step
        lo, hi = CH_LIMITS[self.channel]
        if value < lo or value > hi:
            value = min(hi, max(lo, value))
            self.origin = cur - (value - self.base_value) * self.px / self.step
        if self.channel == OPACITY:
            self.ctrl.write_opacity(self.view, value)
        else:
            hsl = list(self.base)
            hsl[CH_INDEX[self.channel]] = value
            self.ctrl.write_hsl(self.view, self.mc, hsl, self.channel)


class WindowController(QtCore.QObject):
    def __init__(self, window):
        super().__init__()
        self.krita = Krita.instance()
        self.qwin = window.qwindow()
        self.store = ConfigStore()
        self.cfg = self.store.load()
        self.bridge = HslBridge(self.qwin)
        self.actions = {}
        self.ids = {}
        self.digit_ids = {}
        self.applying = False
        self.pressed = set()
        self.swallowed = set()
        self.mods = frozenset()
        self.entries = []
        self.trigger_keys = frozenset()
        self.tracker = None
        self.pending = None
        self.dialog_open = False
        self.tool = None
        self.tracked_view = None
        self.hsl_state = None
        self.digit_buf = ""
        self.repeat_key = None
        self.eval_timer = self._timer(True, 80, self._start_pending)
        self.digit_timer = self._timer(True, DIGIT_INTERVAL, self._clear_digits)
        self.repeat_delay = self._timer(True, 250, self._begin_repeat)
        self.repeat_timer = self._timer(False, 40, self._repeat_step)
        self._build_actions(window)
        self._sync_from_krita()
        self._apply()
        self._sync_to_krita()
        app = QtWidgets.QApplication.instance()
        if app is not None:
            app.installEventFilter(self)

    def _timer(self, single, interval, slot):
        timer = QTimer(self)
        timer.setSingleShot(single)
        timer.setInterval(interval)
        timer.timeout.connect(slot)
        return timer

    def cursor_pos(self):
        return QtGui.QCursor.pos()

    def config_copy(self):
        return copy.deepcopy(self.cfg)

    def _build_actions(self, window):
        settings = window.createAction(SETTINGS_ID, SETTINGS_TEXT, "tools/scripts")
        settings.setAutoRepeat(False)
        settings.triggered.connect(lambda *_: self.dialog())
        self.actions["settings"] = settings
        for ch, sign in STEPS:
            key = step_key(ch, sign)
            action_id = step_id(ch, sign)
            act = window.createAction(action_id, CH_NAMES[ch] + (" +" if sign > 0 else " -"), "")
            act.setAutoRepeat(False)
            act.triggered.connect(lambda *_, _c=ch, _s=sign: self._on_step(_c, _s))
            act.changed.connect(lambda _k=key: self._on_action_changed(_k))
            self.actions[key] = act
            self.ids[key] = action_id
        for digit, action_id, text in DIGITS:
            act = window.createAction(action_id, text, "")
            act.setAutoRepeat(False)
            act.triggered.connect(lambda *_, _d=int(digit): self._on_digit(_d))
            act.changed.connect(lambda _k=digit: self._on_action_changed(_k))
            self.actions[digit] = act
            self.digit_ids[digit] = action_id

    def _wanted_shortcut(self, key):
        if key in self.digit_ids:
            return key
        if key in self.ids:
            return (self.cfg.get("shortcuts") or {}).get(key, "") or ""
        return None

    def _set_shortcut(self, key, sequence):
        self.applying = True
        try:
            act = self.actions[key]
            act.setShortcut(QtGui.QKeySequence(sequence) if sequence else QtGui.QKeySequence())
        finally:
            self.applying = False

    def _on_action_changed(self, key):
        if self.applying:
            return
        want = self._wanted_shortcut(key)
        if want is None:
            return
        got = self.actions[key].shortcut().toString()
        if got == want:
            return
        if got and key in self.ids:
            self.cfg.setdefault("shortcuts", {})[key] = got
            self.store.save(self.cfg)
            return
        if want:
            self._set_shortcut(key, want)

    def _apply(self):
        for key in self.ids:
            self._set_shortcut(key, self._wanted_shortcut(key))
        for digit in self.digit_ids:
            self._set_shortcut(digit, digit)
        entries = []
        keys = set()
        for row in self.cfg.get("sliders") or []:
            h = row.get("h") if row.get("h") in CH_LIMITS else ""
            v = row.get("v") if row.get("v") in CH_LIMITS else ""
            combo = combo_keys(row.get("keys", ""))
            if combo and (h or v):
                entries.append(SlideEntry(combo, h, v))
                keys |= combo
        self.entries = entries
        self.trigger_keys = frozenset(keys)
        self.pressed &= self.trigger_keys
        self._stop()

    def _sync_from_krita(self):
        stored = read_krita_shortcuts(set(self.ids.values()))
        if not stored:
            return
        shortcuts = self.cfg.setdefault("shortcuts", {})
        changed = False
        for key, action_id in self.ids.items():
            if action_id in stored and (shortcuts.get(key) or "") != stored[action_id]:
                shortcuts[key] = stored[action_id]
                changed = True
        if changed:
            self.store.save(self.cfg)

    def _sync_to_krita(self):
        mapping = {action_id: self._wanted_shortcut(key) or ""
                   for key, action_id in self.ids.items()}
        mapping.update({action_id: digit for digit, action_id in self.digit_ids.items()})
        write_krita_shortcuts(mapping)

    def dialog(self):
        self._reset()
        dlg = SettingsDialog(self)
        self.dialog_open = True
        try:
            accepted = dlg.exec() == DIALOG_ACCEPT
        finally:
            self.dialog_open = False
        if accepted:
            self.cfg = dlg.result_config()
            self.store.save(self.cfg)
            self._sync_to_krita()
            self._apply()

    def active_view(self):
        try:
            win = self.krita.activeWindow()
            return win.activeView() if win is not None else None
        except Exception:
            return None

    def read_hsl(self, view):
        bridge = self.bridge
        if bridge.ready():
            values = bridge.values()
            if values is not None:
                try:
                    mc = view.foregroundColor()
                    rgb = list(mc.components())[:3] if mc is not None and _is_rgb(mc) else None
                except Exception:
                    mc, rgb = None, None
                self.hsl_state = (view, rgb, list(values)) if rgb is not None else None
                return mc, list(values)
        try:
            mc = view.foregroundColor()
            if mc is None or not _is_rgb(mc):
                return None, None
            rgb = list(mc.components())[:3]
        except Exception:
            return None, None
        state = self.hsl_state
        if state is not None:
            try:
                if state[0] == view and all(abs(rgb[i] - state[1][i]) <= 0.008 for i in range(3)):
                    return mc, list(state[2])
            except Exception:
                pass
        hue, light, sat = colorsys.rgb_to_hls(rgb[0], rgb[1], rgb[2])
        hsl = [hue * 360.0, sat * 100.0, light * 100.0]
        self.hsl_state = (view, rgb, hsl)
        return mc, list(hsl)

    def write_hsl(self, view, mc, hsl, channel):
        hsl = [max(0.0, min(360.0, float(hsl[0]))),
               max(0.0, min(100.0, float(hsl[1]))),
               max(0.0, min(100.0, float(hsl[2])))]
        bridge = self.bridge
        if bridge.ready() and bridge.set(CH_INDEX[channel], hsl[CH_INDEX[channel]]):
            values = bridge.values() or list(hsl)
            try:
                rgb = list(view.foregroundColor().components())[:3]
            except Exception:
                rgb = None
            self.hsl_state = (view, rgb, list(values)) if rgb is not None else None
            return
        hue, light, sat = hsl[0] / 360.0, hsl[2] / 100.0, hsl[1] / 100.0
        red, green, blue = colorsys.hls_to_rgb(hue, light, sat)
        comps = list(mc.components())
        comps[0], comps[1], comps[2] = red, green, blue
        mc.setComponents(comps)
        view.setForeGroundColor(mc)
        try:
            rgb = list(mc.components())[:3]
        except Exception:
            rgb = None
        self.hsl_state = (view, rgb, hsl) if rgb is not None else None

    def adjust_hsl(self, view, channel, delta):
        mc, hsl = self.read_hsl(view)
        if mc is None:
            return None
        index = CH_INDEX[channel]
        lo, hi = CH_LIMITS[channel]
        hsl[index] = max(lo, min(hi, hsl[index] + delta))
        self.write_hsl(view, mc, hsl, channel)
        return hsl

    def _flash(self, view, text):
        try:
            view.showFloatingMessage(text, self.krita.icon("opacity-increase"), 1000, 0)
        except Exception:
            pass

    def _on_step(self, channel, sign):
        view = self.active_view()
        if view is not None:
            self._step(view, channel, sign)
        self.repeat_key = (channel, sign)
        self.repeat_timer.stop()
        self.repeat_delay.start(int((self.cfg.get("repeat") or {}).get("delay_ms", 250)))

    def _step(self, view, channel, sign):
        step = (self.cfg.get("steps") or {}).get(channel, 1)
        hsl = self.adjust_hsl(view, channel, step * sign)
        if hsl is not None:
            suffix = "°" if channel == "H" else "%"
            self._flash(view, "%s %.0f%s" % (CH_NAMES[channel], hsl[CH_INDEX[channel]], suffix))

    def _begin_repeat(self):
        self.repeat_timer.start(int((self.cfg.get("repeat") or {}).get("interval_ms", 40)))
        self._repeat_step()

    def _repeat_step(self):
        if self.repeat_key is None:
            return
        view = self.active_view()
        if view is not None:
            self._step(view, *self.repeat_key)

    def _stop_repeat(self):
        self.repeat_delay.stop()
        self.repeat_timer.stop()
        self.repeat_key = None

    def _current_tool(self):
        if self.tool is not None:
            return self.tool
        if self.qwin is None:
            return None
        for button in self.qwin.findChildren(QtWidgets.QToolButton):
            try:
                if not button.isChecked():
                    continue
                name = button.objectName()
                if "ToolBoxButton" in button.metaObject().className() or name.startswith("KritaShape/"):
                    if name:
                        self.tool = name
                        return name
            except Exception:
                continue
        return None

    def is_brush(self):
        tool = self._current_tool()
        if tool is not None:
            return tool == BRUSH_TOOL
        try:
            act = self.krita.action(BRUSH_TOOL)
            return bool(act is not None and act.isChecked())
        except Exception:
            return False

    def read_opacity(self, view):
        try:
            if self.is_brush():
                return float(view.paintingOpacity()) * 100.0
            node = view.document().activeNode()
            return float(node.opacity()) * 100.0 / 255.0 if node is not None else None
        except Exception:
            return None

    def write_opacity(self, view, percent):
        percent = max(0.0, min(100.0, float(percent)))
        try:
            if self.is_brush():
                view.setPaintingOpacity(percent / 100.0)
            else:
                node = view.document().activeNode()
                if node is None:
                    return False
                node.setOpacity(int(round(percent * 255.0 / 100.0)))
        except Exception:
            return False
        self._flash(view, "%d%%" % int(round(percent)))
        return True

    def _clear_digits(self):
        self.digit_buf = ""

    def _on_digit(self, digit):
        if not (self.cfg.get("opacity") or {}).get("enabled", True):
            return
        self.digit_buf = (self.digit_buf + str(digit))[-2:]
        buf = self.digit_buf
        percent = 100 if buf == "0" else (int(buf) * 10 if len(buf) == 1 else int(buf))
        self.digit_timer.start()
        view = self._ensure_view()
        if view is not None:
            self.write_opacity(view, percent)

    def _ensure_view(self):
        view = self.active_view()
        try:
            same = view is not None and self.tracked_view is not None and self.tracked_view == view
        except Exception:
            same = False
        if not same:
            self.tracked_view = view
            self.tool = None
            if view is not None:
                try:
                    view.currentToolChanged.connect(self._on_tool_changed)
                except Exception:
                    pass
        return view

    def _on_tool_changed(self, *args):
        self.tool = str(args[0]) if args else None

    def _intercept(self):
        try:
            if self.qwin is not None and not self.qwin.isActiveWindow():
                return False
        except Exception:
            return False
        app = QtWidgets.QApplication.instance()
        widget = app.focusWidget() if app is not None else None
        if widget is None:
            return True
        for name in ("QLineEdit", "QTextEdit", "QPlainTextEdit",
                     "QAbstractSpinBox", "QComboBox", "QKeySequenceEdit"):
            cls = getattr(QtWidgets, name, None)
            if cls is not None and isinstance(widget, cls):
                return False
        return True

    def _reset(self):
        self.pressed.clear()
        self.swallowed.clear()
        self.mods = frozenset()
        self._stop()
        self._stop_repeat()

    def _entry_active(self, entry, extra=None, mods=None):
        held = self.mods if mods is None else mods
        need_mods = entry.keys & MOD_VALUES
        need_keys = entry.keys - need_mods
        if need_mods != held:
            return False
        pressed = self.pressed | {extra} if extra is not None else self.pressed
        return need_keys <= pressed

    def _match(self):
        return any(self._entry_active(entry) for entry in self.entries)

    def _refresh(self):
        best = None
        for entry in self.entries:
            if self._entry_active(entry) and (best is None or len(entry.keys) > len(best.keys)):
                best = entry
        if self.tracker is not None:
            if not self._entry_active(self.tracker.entry):
                self._stop()
            return
        if best is None:
            self.eval_timer.stop()
            self.pending = None
            return
        if self.pending is not best:
            self.pending = best
            self.eval_timer.start(80)

    def _start_pending(self):
        entry = self.pending
        if entry is None or self.tracker is not None or not self._entry_active(entry):
            return
        self.pending = None
        view = self.active_view()
        if view is None:
            return
        needs_hsl = entry.h in CH_INDEX or entry.v in CH_INDEX
        mc, base = self.read_hsl(view) if needs_hsl else (None, None)
        if needs_hsl and mc is None:
            return
        self.tracker = SlideTracker(self, view, entry, mc, base)
        self.tracker.start()

    def _stop(self):
        if self.tracker is not None:
            self.tracker.stop()
            self.tracker = None
        self.pending = None
        self.eval_timer.stop()

    def eventFilter(self, obj, event):
        try:
            etype = event.type()
        except Exception:
            return False
        if etype in (T.KeyPress, T.KeyRelease, T.ShortcutOverride):
            try:
                self.mods = event_mod_keys(event.modifiers())
            except Exception:
                pass
        try:
            if etype == T.KeyRelease:
                if not event.isAutoRepeat():
                    self._stop_repeat()
                    return self._release(event)
                return False
            if etype == T.KeyPress:
                return self._press(event)
            if etype == T.ShortcutOverride:
                return self._override(event)
            if etype in (T.WindowDeactivate, T.ApplicationDeactivate):
                self._reset()
                return False
            if etype in (T.MouseButtonPress, T.MouseButtonRelease):
                return self._mouse_button(obj)
        except Exception:
            return False
        return False

    def _press(self, event):
        if self.dialog_open or not self.trigger_keys or not self.entries:
            return False
        key = _int(event.key())
        if key not in self.trigger_keys or not self._intercept():
            return False
        self.pressed.add(key)
        if not event.isAutoRepeat():
            self._refresh()
        if key not in MOD_VALUES and self._match():
            self.swallowed.add(key)
            return True
        return False

    def _release(self, event):
        key = _int(event.key())
        if key not in self.pressed and key not in self.swallowed:
            return False
        was_swallowed = key in self.swallowed
        self.swallowed.discard(key)
        self.pressed.discard(key)
        if self.tracker is not None and not self._entry_active(self.tracker.entry):
            self._stop()
        self._refresh()
        return was_swallowed

    def _override(self, event):
        if self.dialog_open or not self.entries:
            return False
        key = _int(event.key())
        if key not in self.trigger_keys or key in MOD_VALUES or not self._intercept():
            return False
        mods = event_mod_keys(event.modifiers())
        return any(self._entry_active(entry, extra=key, mods=mods) for entry in self.entries)

    def _mouse_button(self, obj):
        if self.dialog_open or not self.entries or not self._intercept():
            return False
        if self.tracker is None and not self._match():
            return False
        try:
            return "Canvas" in obj.metaObject().className()
        except Exception:
            return False


class ShortcutsExtension(Extension):
    def __init__(self, parent):
        super().__init__(parent)
        self.controllers = []

    def setup(self):
        pass

    def createActions(self, window):
        try:
            self.controllers.append(WindowController(window))
        except Exception:
            pass
