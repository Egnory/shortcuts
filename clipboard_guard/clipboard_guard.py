from krita import Extension, Krita
from PyQt6 import QtCore, QtGui, QtWidgets

T = QtCore.QEvent.Type
EMPTY_TYPES = {"grouplayer", "transparencymask", "filtermask", "transformmask", "colorizemask", "selectionmask"}
TARGETS = ("edit_cut", "edit_copy", "cut_layer_clipboard", "copy_layer_clipboard")


def is_empty():
    doc = Krita.instance().activeDocument()
    if doc is None:
        return False
    sel = doc.selection()
    if sel is not None:
        return not (sel.width() and sel.height())
    view = Krita.instance().activeWindow().activeView()
    nodes = list(view.selectedNodes()) if view else []
    if not nodes and doc.activeNode():
        nodes = [doc.activeNode()]
    if not nodes:
        return True
    if all(not n.hasExtents() for n in nodes):
        return True
    return len(nodes) > 1 and all(n.type() in EMPTY_TYPES for n in nodes)


class Guard(QtCore.QObject):
    def __init__(self, window):
        super().__init__()
        self.qwin = window.qwindow()
        self.combo = []
        self.acts = []
        QtWidgets.QApplication.instance().installEventFilter(self)

    def load(self):
        for name in TARGETS:
            act = Krita.instance().action(name)
            if act is None:
                continue
            self.acts.append(act)
            for seq in act.shortcuts():
                if seq.count():
                    self.combo.append(seq)

    def hit(self, act):
        if act is None:
            return False
        if act in self.acts or act.objectName() in TARGETS:
            return True
        text = act.text().replace("&", "").split("(")[0].strip().lower()
        return text in ("cut", "copy", "剪切", "复制")

    def eventFilter(self, obj, event):
        etype = event.type()
        if etype == T.ShortcutOverride or etype == T.KeyPress:
            if not self.acts:
                self.load()
            if QtGui.QKeySequence(event.keyCombination()) in self.combo and is_empty():
                event.accept()
                return True
            return False
        if etype == T.MouseButtonRelease:
            popup = QtWidgets.QApplication.activePopupWidget()
            act = None
            if isinstance(popup, QtWidgets.QMenu):
                act = popup.actionAt(popup.mapFromGlobal(QtGui.QCursor.pos()))
            else:
                widget = QtWidgets.QApplication.widgetAt(QtGui.QCursor.pos())
                while widget is not None and not isinstance(widget, QtWidgets.QToolButton):
                    widget = widget.parentWidget()
                if widget is not None:
                    act = widget.defaultAction()
            if not self.acts:
                self.load()
            return self.hit(act) and is_empty()
        if etype == T.MouseMove and event.buttons() & QtCore.Qt.MouseButton.LeftButton and is_empty():
            widget = obj if isinstance(obj, QtWidgets.QWidget) else None
            while widget is not None:
                if isinstance(widget, QtWidgets.QDockWidget):
                    if widget.objectName() == "KisLayerBox":
                        event.accept()
                        return True
                    break
                widget = widget.parentWidget()
        return False


class ClipboardGuardExtension(Extension):
    def __init__(self, parent):
        super().__init__(parent)
        self.guards = []

    def setup(self):
        pass

    def createActions(self, window):
        self.guards.append(Guard(window))
