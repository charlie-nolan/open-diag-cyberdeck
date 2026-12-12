"""The window: pick a make (and optionally a car), ask. The answer streams in; the manual excerpts it was given
sit on the right so you can check the model against the source."""
import importlib.util
import os
import sys

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtWidgets import (QApplication, QCheckBox, QComboBox, QHBoxLayout, QLabel, QLineEdit, QMainWindow,
                             QPlainTextEdit, QPushButton, QSplitter, QTextBrowser, QVBoxLayout, QWidget)

from . import core


def _theme():
    p = os.path.join(core.APP, "theme.py")
    if os.path.exists(p):
        spec = importlib.util.spec_from_file_location("deck_theme", p)
        mod = importlib.util.module_from_spec(spec)
        try:
            spec.loader.exec_module(mod)
            return mod
        except Exception:  # noqa: BLE001
            pass

    class T:
        BG, PANEL, PANEL_2, AIR_CORPS, FOREST = "#0f1412", "#163538", "#18211c", "#1f4a4f", "#3e7a55"
        FOREST_TEXT, AQUA, PURPLE_TEXT, AMBER, RED, TEXT, MUTED = "#6fae86", "#27ffc2", "#a991d8", "#d9a441", "#c4544a", "#e3e8e4", "#93a39a"

        @staticmethod
        def qss(font_px=14):
            t = T
            return (f"QMainWindow, QWidget {{ background-color: {t.BG}; color: {t.TEXT}; font-size: {font_px}px; }}"
                    f"QPushButton {{ background-color: {t.PANEL_2}; border: 1px solid {t.AIR_CORPS}; padding: 9px; border-radius: 6px; }}"
                    f"QPushButton#primary {{ background-color: {t.FOREST}; }}"
                    f"QTextBrowser, QPlainTextEdit {{ background-color: {t.PANEL_2}; border: 1px solid {t.AIR_CORPS}; border-radius: 6px; }}"
                    f"QLineEdit, QComboBox {{ background-color: {t.PANEL}; border: 1px solid {t.AIR_CORPS}; border-radius: 6px; padding: 7px; }}")
    return T


T = _theme()


class AskWorker(QThread):
    token = pyqtSignal(str)
    status = pyqtSignal(str)
    done = pyqtSignal(str, str)

    def __init__(self, know, models, db_path, make, car, question, history, deep):
        super().__init__()
        self.know, self.models, self.db_path, self.make, self.car = know, models, db_path, make, car
        self.question, self.history, self.deep = question, history, deep

    def run(self):
        ctx = ""
        try:
            self.status.emit("searching the manual...")
            r = self.know.retriever(self.db_path, self.car)
            ctx = core.context(r, self.question, budget=3500 if not self.models.cfg.get("home") else 9000)
            role = "deep" if self.deep else "fast"
            self.status.emit(f"loading {role} model..." if role not in self.models.models else "thinking...")
            m = self.models.get(role)
            self.status.emit(f"{self.models.label(role)} answering...")
            text = m.generate(core.build_prompt(self.make, self.car, self.question, ctx, self.history),
                              self.token.emit, keep_history=False, max_new_tokens=400)
        except Exception as e:  # noqa: BLE001
            text = f"\n[error: {e}]"
            self.token.emit(text)
        self.done.emit(text, ctx)


class LookupWorker(QThread):
    done = pyqtSignal(str)

    def __init__(self, know, db_path, car, text):
        super().__init__()
        self.know, self.db_path, self.car, self.text = know, db_path, car, text

    def run(self):
        try:
            r = self.know.retriever(self.db_path, self.car)
            self.done.emit(core.slash(r, self.text) or "")
        except Exception as e:  # noqa: BLE001
            self.done.emit(f"lookup failed: {e}")


class Window(QMainWindow):
    def __init__(self, cfg=None, know=None, models=None):
        super().__init__()
        self.cfg = cfg or core.load_config()
        self.know = know or core.Knowledge(self.cfg)
        self.models = models or core.Models(self.cfg)
        self.history = []
        self.worker = None
        self.setWindowTitle("Quick ask" + (" (Home: PC models)" if self.cfg.get("home") else ""))
        self.resize(1280, 810)
        root = QWidget()
        v = QVBoxLayout(root)
        v.setContentsMargins(14, 12, 14, 12)
        top = QHBoxLayout()
        self.make = QComboBox()
        self.makes = core.makes(self.cfg.get("kb_dir"))
        for label, path in self.makes:
            self.make.addItem(label, path)
        self.make.currentIndexChanged.connect(self.clear)
        self.car = QLineEdit()
        self.car.setPlaceholderText("car (optional): 2005 Outback 2.5, 2003 Tahoe 5.3")
        self.deep = QCheckBox("Deeper model")
        top.addWidget(QLabel("Make"))
        top.addWidget(self.make, 1)
        top.addWidget(self.car, 2)
        top.addWidget(self.deep)
        v.addLayout(top)
        split = QSplitter(Qt.Orientation.Horizontal)
        self.chat = QTextBrowser()
        self.chat.setOpenExternalLinks(True)
        self.src = QPlainTextEdit()
        self.src.setReadOnly(True)
        self.src.setPlaceholderText("The manual data the model was given shows here, so you can check it.")
        split.addWidget(self.chat)
        split.addWidget(self.src)
        split.setSizes([760, 460])
        v.addWidget(split, 1)
        self.status = QLabel("")
        self.status.setStyleSheet(f"color: {T.MUTED};")
        v.addWidget(self.status)
        bottom = QHBoxLayout()
        self.inp = QLineEdit()
        self.inp.setPlaceholderText("ask anything about this make, or /torque <part>, /fsm <words>, /labor <job>, /dtc <code>")
        self.inp.returnPressed.connect(self.ask)
        self.btn_ask = QPushButton("Ask")
        self.btn_ask.setObjectName("primary")
        self.btn_ask.clicked.connect(self.ask)
        self.btn_manual = QPushButton("Manual only")
        self.btn_manual.setToolTip("Show the closest manual pages without asking the model")
        self.btn_manual.clicked.connect(self.manual_only)
        self.btn_stop = QPushButton("Stop")
        self.btn_stop.clicked.connect(self.models.abort)
        self.btn_clear = QPushButton("Clear")
        self.btn_clear.clicked.connect(self.clear)
        for w in (self.inp, self.btn_ask, self.btn_manual, self.btn_stop, self.btn_clear):
            bottom.addWidget(w, 1 if w is self.inp else 0)
        v.addLayout(bottom)
        self.setCentralWidget(root)
        if not self.makes:
            self.say("Deck", f"No make DBs found in {self.cfg.get('kb_dir')} (kb/<make>.db). Run tools/deck_pull.sh.", T.AMBER)
        self.inp.setFocus()

    def say(self, who, text, colour=None):
        colour = colour or (T.FOREST_TEXT if who == "You" else T.TEXT)
        import html
        self.chat.append(f'<div style="color:{colour}; margin-top:8px"><b>{who}:</b> {html.escape(text)}</div>')

    def busy(self):
        return self.worker is not None and self.worker.isRunning()

    def ask(self):
        q = self.inp.text().strip()
        if not q or self.busy() or not self.makes:
            return
        self.inp.clear()
        self.say("You", q)
        db_path, make, car = self.make.currentData(), self.make.currentText(), self.car.text().strip()
        if q.startswith("/"):
            self.worker = LookupWorker(self.know, db_path, car, q)
            self.worker.done.connect(lambda t: self.say("DB", t or "unknown command: /torque /fsm /labor /dtc", T.PURPLE_TEXT))
            self.worker.start()
            return
        self.chat.append(f'<div style="color:{T.TEXT}; margin-top:8px"><b>Deck:</b> </div>')
        self.worker = AskWorker(self.know, self.models, db_path, make, car, q, self.history, self.deep.isChecked())
        self.worker.token.connect(self._token)
        self.worker.status.connect(self.status.setText)
        self.worker.done.connect(lambda t, ctx: self._done(q, t, ctx))
        self.worker.start()

    def _token(self, t):
        self.chat.moveCursor(self.chat.textCursor().MoveOperation.End)
        self.chat.insertPlainText(t)
        self.chat.ensureCursorVisible()

    def _done(self, q, text, ctx):
        self.status.setText("")
        self.src.setPlainText(ctx)
        if "[error" not in text:
            self.history.append((q, text.strip()[:600]))
            self.history = self.history[-4:]

    def manual_only(self):
        q = self.inp.text().strip()
        if not q or self.busy() or not self.makes:
            return
        self.inp.clear()
        self.say("You", q + "  (manual only)")
        self.worker = LookupWorker(self.know, self.make.currentData(), self.car.text().strip(), "/fsm " + q)
        self.worker.done.connect(lambda t: self.say("Manual", t, T.PURPLE_TEXT))
        self.worker.start()

    def clear(self):
        self.history = []
        self.chat.clear()
        self.src.clear()


def _add_battery(win):
    """Battery chip from app/battery_widget.py (shared by every deck app); does nothing on the PC."""
    try:
        import importlib.util
        import os
        p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "battery_widget.py")
        spec = importlib.util.spec_from_file_location("battery_widget", p)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod.install(win)
    except Exception:  # noqa: BLE001
        pass


def run(argv=None):
    app = QApplication(argv or sys.argv)
    app.setStyleSheet(T.qss(15))
    w = Window()
    _add_battery(w)
    w.show()
    return app.exec()
