"""
Manual viewer window (PyQt6). Read-only: factory manuals and CHARM pages with their pictures, plus the make DB's
bulletins/NHTSA, owner threads and baked DTC cards. No LLM. Fully keyboard-driven (the deck has no touchscreen):

  Ctrl+L  VIN box          Ctrl+M  make list        F2  contents         F3 / Ctrl+F  search box
  Ctrl+1..7  search scope  Enter  open / search     Alt+Left/Right  back / forward
  Ctrl+PgDn / Ctrl+PgUp  next / previous page        Ctrl+= / Ctrl+-  text size     F6  list <-> page
  Tab in the page moves through its links, Enter follows one. Esc closes a picture.  Ctrl+Q quit.
"""
import json
import os
import sys
import urllib.parse

from PyQt6.QtCore import QObject, QRunnable, QThreadPool, Qt, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices, QImage, QImageReader, QKeySequence, QPixmap, QShortcut, QTextDocument
from PyQt6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QHBoxLayout, QLabel, QLineEdit,
                             QListWidget, QListWidgetItem, QMainWindow, QPushButton, QScrollArea, QSplitter,
                             QTabWidget, QTextBrowser, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from manualdeck import pictures, render
from manualdeck.store import KNOWLEDGE_KINDS, ROOT, Store, decode_vin, makes

import theme
from ui_fit import ReflowRow

HERE = os.path.dirname(os.path.abspath(__file__))
ICON = os.path.join(HERE, "icon.svg")
LAST = os.path.expanduser("~/.cache/manualdeck_last_car.json")
SCOPES = [("manual", "Manual pages"), ("dtc", "Trouble code"), ("spec", "Torque specs"), ("labor", "Labor & parts"),
          ("kb", "Bulletins / NHTSA"), ("comm", "Owner threads"), ("card", "DTC cards")]
ANY = "(any)"
MAX_IMG_W = 1100


class _Sig(QObject):
    done = pyqtSignal(object, object)


class Job(QRunnable):
    def __init__(self, fn, token, sig):
        super().__init__()
        self.fn, self.token, self.sig = fn, token, sig

    def run(self):
        try:
            res = self.fn()
        except Exception as e:
            res = e
        self.sig.done.emit(self.token, res)


def load_image(path):
    """QImage of a picture, shrunk to MAX_IMG_W. Pillow decodes it when Qt has no WebP plugin."""
    r = QImageReader(path)
    r.setAutoTransform(True)
    img = r.read()
    if img.isNull():
        try:
            from PIL import Image
            with Image.open(path) as im:
                im = im.convert("RGBA")
                img = QImage(im.tobytes(), im.width, im.height, im.width * 4, QImage.Format.Format_RGBA8888).copy()
        except Exception:
            return QImage()
    if img.width() > MAX_IMG_W:
        img = img.scaledToWidth(MAX_IMG_W, Qt.TransformationMode.SmoothTransformation)
    return img


class PictureDialog(QDialog):
    """One picture at full size. +/- zoom, arrows scroll, Esc closes."""

    def __init__(self, parent, path, title):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.src = QPixmap(path)
        if self.src.isNull():
            self.src = QPixmap.fromImage(load_image(path))
        self.zoom = 1.0
        self.lbl = QLabel()
        self.lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sc = QScrollArea()
        sc.setWidget(self.lbl)
        sc.setWidgetResizable(True)
        lay = QVBoxLayout(self)
        lay.addWidget(sc)
        lay.addWidget(QLabel("+ / - zoom, 0 fit, arrows scroll, Esc close"))
        for k, f in (("+", 1.25), ("=", 1.25), ("-", 0.8)):
            QShortcut(QKeySequence(k), self, activated=lambda f=f: self._zoom(f))
        QShortcut(QKeySequence("0"), self, activated=lambda: self._zoom(None))
        self.resize(int(parent.width() * 0.9), int(parent.height() * 0.9))
        self._zoom(None)

    def _zoom(self, f):
        if self.src.isNull():
            self.lbl.setText("Picture could not be read.")
            return
        if f is None:
            self.zoom = min(1.0, (self.width() - 60) / max(1, self.src.width()))
        else:
            self.zoom = max(0.1, min(6.0, self.zoom * f))
        self.lbl.setPixmap(self.src.scaledToWidth(max(1, int(self.src.width() * self.zoom)),
                                                  Qt.TransformationMode.SmoothTransformation))


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Manual viewer")
        self.store = None
        self.pool = QThreadPool.globalInstance()
        self.sig = _Sig()
        self.sig.done.connect(self._job_done)
        self.jobs = {}
        self.tok = 0
        self.history, self.hpos = [], -1
        self.current = None
        self.cur_sec = None
        self.font_px = 15
        self._tree_nodes = {}
        self._build()
        self._keys()
        self._fill_makes()

    def _build(self):
        root = QWidget(objectName="page")
        self.setCentralWidget(root)
        v = QVBoxLayout(root)
        v.setContentsMargins(8, 8, 8, 8)

        self.vin = QLineEdit(placeholderText="VIN (Ctrl+L), Enter decodes")
        self.vin.returnPressed.connect(self.act_vin)
        self.cmb_make, self.cmb_model, self.cmb_year, self.cmb_engine = (QComboBox() for _ in range(4))
        for c, tip in ((self.cmb_make, "Make (Ctrl+M)"), (self.cmb_model, "Model"), (self.cmb_year, "Year"),
                       (self.cmb_engine, "Engine (narrows the pages when the manual names it)")):
            c.setToolTip(tip)
            c.setMinimumContentsLength(10)
        self.cmb_make.activated.connect(lambda _: self.act_make())
        self.cmb_model.activated.connect(lambda _: self.act_model())
        self.cmb_year.activated.connect(lambda _: self.act_year())
        self.cmb_engine.activated.connect(lambda _: self.act_car())
        b_last = QPushButton("LAST CAR")
        b_last.setToolTip("Pick the car you last viewed")
        b_last.clicked.connect(self.act_last)
        v.addWidget(ReflowRow([self.vin, self.cmb_make, self.cmb_model, self.cmb_year, self.cmb_engine, b_last]))
        self.lbl_car = QLabel("")
        self.lbl_car.setStyleSheet(theme.fg(theme.MUTED))
        v.addWidget(self.lbl_car)

        self.split = QSplitter(Qt.Orientation.Horizontal)
        v.addWidget(self.split, 1)

        self.tabs = QTabWidget()
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(4, 4, 4, 4)
        self.toc_filter = QLineEdit(placeholderText="Filter the contents (words in the page path)")
        self.toc_filter.textChanged.connect(lambda _: self._filter_timer.start(300))
        self._filter_timer = QTimer(singleShot=True, timeout=self._apply_filter)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.itemExpanded.connect(self._expand)
        self.tree.itemActivated.connect(self._tree_open)
        self.tree.itemClicked.connect(self._tree_open)
        lay.addWidget(self.toc_filter)
        lay.addWidget(self.tree, 1)
        self.tabs.addTab(w, "CONTENTS")
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(4, 4, 4, 4)
        self.cmb_scope = QComboBox()
        for i, (_, lab) in enumerate(SCOPES):
            self.cmb_scope.addItem(f"{lab}  (Ctrl+{i + 1})")
        self.cmb_scope.currentIndexChanged.connect(self._scope_changed)
        self.cmb_kind = QComboBox()
        self.cmb_kind.addItem("All kinds", None)
        for k, lab in KNOWLEDGE_KINDS:
            self.cmb_kind.addItem(lab, k)
        self.chk_all = QCheckBox("All models of this make")
        self.query = QLineEdit(placeholderText="Search (F3), Enter")
        self.query.returnPressed.connect(self.act_search)
        b_go = QPushButton("SEARCH", objectName="primary")
        b_go.clicked.connect(self.act_search)
        row = QHBoxLayout()
        row.addWidget(self.query, 1)
        row.addWidget(b_go)
        self.results = QListWidget()
        self.results.itemActivated.connect(self._result_open)
        self.results.itemClicked.connect(self._result_open)
        self.lbl_results = QLabel("")
        self.lbl_results.setStyleSheet(theme.fg(theme.MUTED))
        self.lbl_results.setWordWrap(True)
        for x in (self.cmb_scope, self.cmb_kind, self.chk_all):
            lay.addWidget(x)
        lay.addLayout(row)
        lay.addWidget(self.lbl_results)
        lay.addWidget(self.results, 1)
        self.tabs.addTab(w, "SEARCH")
        self.split.addWidget(self.tabs)

        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(4, 0, 0, 0)
        self.b_back, self.b_fwd = QPushButton("< BACK"), QPushButton("FORWARD >")
        self.b_prev, self.b_next = QPushButton("PREV PAGE"), QPushButton("NEXT PAGE")
        b_small, b_big = QPushButton("TEXT -"), QPushButton("TEXT +")
        self.b_back.clicked.connect(lambda: self.go_history(-1))
        self.b_fwd.clicked.connect(lambda: self.go_history(1))
        self.b_prev.clicked.connect(lambda: self.go_page(-1))
        self.b_next.clicked.connect(lambda: self.go_page(1))
        b_small.clicked.connect(lambda: self.set_font(-1))
        b_big.clicked.connect(lambda: self.set_font(1))
        lay.addWidget(ReflowRow([self.b_back, self.b_fwd, self.b_prev, self.b_next, b_small, b_big]))
        self.view = QTextBrowser()
        self.view.setOpenLinks(False)
        self.view.setOpenExternalLinks(False)
        self.view.anchorClicked.connect(self._link)
        self.view.setStyleSheet(f"font-family: {theme.SANS};")
        self.view.document().setDefaultStyleSheet(f"a {{ color: {theme.PYCHECK}; }}")
        lay.addWidget(self.view, 1)
        self.split.addWidget(w)
        self.split.setStretchFactor(0, 2)
        self.split.setStretchFactor(1, 5)
        self.split.setSizes([420, 900])

        self.status = QLabel("")
        self.status.setStyleSheet(theme.fg(theme.MUTED))
        self.statusBar().addWidget(self.status, 1)
        self._scope_changed(0)
        self._nav_buttons()
        self.view.setHtml(render.page("Manual viewer", "", "Pick a make (or type a VIN), then a model and year. "
                                      "Search works with only the make picked."))

    def _keys(self):
        k = lambda seq, fn: QShortcut(QKeySequence(seq), self, activated=fn)   # noqa: E731
        k("Ctrl+L", lambda: (self.vin.setFocus(), self.vin.selectAll()))
        k("Ctrl+M", lambda: (self.cmb_make.setFocus(), self.cmb_make.showPopup()))
        k("F2", lambda: (self.tabs.setCurrentIndex(0), self.tree.setFocus()))
        for seq in ("F3", "Ctrl+F"):
            k(seq, lambda: (self.tabs.setCurrentIndex(1), self.query.setFocus(), self.query.selectAll()))
        for i in range(len(SCOPES)):
            k(f"Ctrl+{i + 1}", lambda i=i: (self.tabs.setCurrentIndex(1), self.cmb_scope.setCurrentIndex(i),
                                            self.query.setFocus()))
        k("Alt+Left", lambda: self.go_history(-1))
        k("Alt+Right", lambda: self.go_history(1))
        k("Ctrl+PgDown", lambda: self.go_page(1))
        k("Ctrl+PgUp", lambda: self.go_page(-1))
        for seq in ("Ctrl+=", "Ctrl++"):
            k(seq, lambda: self.set_font(1))
        k("Ctrl+-", lambda: self.set_font(-1))
        k("F6", self._swap_focus)
        k("Ctrl+Q", self.close)

    def _swap_focus(self):
        if self.view.hasFocus():
            (self.tree if self.tabs.currentIndex() == 0 else self.results).setFocus()
        else:
            self.view.setFocus()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        o = Qt.Orientation.Vertical if self.width() < self.height() else Qt.Orientation.Horizontal
        if self.split.orientation() != o:
            self.split.setOrientation(o)

    def set_font(self, d):
        self.font_px = max(10, min(30, self.font_px + d))
        f = self.view.font()
        f.setPixelSize(self.font_px)
        self.view.document().setDefaultFont(f)

    def run(self, fn, cb, msg="Working..."):
        self.tok += 1
        self.jobs[self.tok] = cb
        self.status.setText(msg)
        self.pool.start(Job(fn, self.tok, self.sig))
        return self.tok

    def _job_done(self, tok, res):
        cb = self.jobs.pop(tok, None)
        if not self.jobs:
            self.status.setText("")
        if isinstance(res, Exception):
            self.status.setText(f"Problem: {type(res).__name__}: {res}")
            return
        if cb:
            cb(res)

    def _fill_makes(self):
        self.cmb_make.clear()
        self.cmb_make.addItem("Make...", None)
        for m in makes():
            self.cmb_make.addItem(m, m)

    def _set_combo(self, c, items, first=ANY):
        c.blockSignals(True)
        c.clear()
        c.addItem(first, None)
        for x in items:
            c.addItem(str(x), x)
        c.blockSignals(False)

    def _pick(self, c, value):
        i = c.findData(value)
        if i >= 0:
            c.setCurrentIndex(i)
        return i >= 0

    def act_make(self, then=None):
        make = self.cmb_make.currentData()
        if self.store:
            self.store.close()
            self.store = None
        self.tree.clear()
        self.results.clear()
        for c in (self.cmb_model, self.cmb_year, self.cmb_engine):
            self._set_combo(c, [])
        if not make:
            return
        try:
            self.store = Store(make)
        except FileNotFoundError as e:
            self.status.setText(str(e))
            return
        self._set_combo(self.cmb_model, self.store.models(), "Model...")
        self.lbl_car.setText(f"{make}: pick a model and year to browse its contents. Search works now.")
        st = self.store
        self.run(st.counts, lambda c: self.status.setText(
            f"{make} DB: " + ", ".join(f"{v:,} {k}" for k, v in c.items())) if st is self.store else None,
            "Counting...")
        if then:
            then()

    def act_model(self):
        if not self.store:
            return
        m = self.cmb_model.currentData()
        self._set_combo(self.cmb_year, self.store.years(m) if m else [], "Year...")
        self._set_combo(self.cmb_engine, [])
        self.act_car()

    def act_year(self):
        m, y = self.cmb_model.currentData(), self.cmb_year.currentData()
        self._set_combo(self.cmb_engine, self.store.engines(m, y) if (self.store and m and y) else [])
        self.act_car()

    def act_car(self):
        if not self.store:
            return
        m, y, e = self.cmb_model.currentData(), self.cmb_year.currentData(), self.cmb_engine.currentData()
        st = self.store
        st.set_car(m, y, e)
        self.lbl_car.setText(st.car_label() + ("" if (m and y) else "   (pick model and year to browse)"))
        self.tree.clear()
        if m and y:
            try:
                os.makedirs(os.path.dirname(LAST), exist_ok=True)
                with open(LAST, "w") as f:
                    json.dump({"make": st.make, "model": m, "year": y, "engine": e}, f)
            except OSError:
                pass
            self.run(st.toc, lambda rows: self._fill_tree(rows) if st is self.store else None, "Loading contents...")

    def act_last(self):
        try:
            with open(LAST) as f:
                last = json.load(f)
        except (OSError, ValueError):
            self.status.setText("No car viewed yet.")
            return
        self.set_car(last.get("make"), last.get("model"), last.get("year"), last.get("engine"))

    def set_car(self, make, model=None, year=None, engine=None):
        if not self._pick(self.cmb_make, make):
            self.status.setText(f"No knowledge DB for {make or 'that make'} on this machine.")
            return False
        self.act_make()
        if model and self.store:
            model = self.store.match_model(model) or model
            if self._pick(self.cmb_model, model):
                self._set_combo(self.cmb_year, self.store.years(model), "Year...")
                if year and self._pick(self.cmb_year, int(year)):
                    self._set_combo(self.cmb_engine, self.store.engines(model, int(year)))
                    if engine:
                        self._pick(self.cmb_engine, engine)
            else:
                self.status.setText(f"{make} DB has no model named {model}: pick it from the list.")
        self.act_car()
        return True

    def act_vin(self):
        d = decode_vin(self.vin.text())
        if not d.get("make"):
            self.status.setText("VIN: " + (d.get("note") or "make not known; pick it from the list."))
            return
        if self.set_car(d["make"], d.get("model"), d.get("year"), None):
            note = f"VIN {d['vin']}: {d.get('year') or ''} {d['make']} {d.get('model') or ''}".strip()
            self.status.setText(note + (f" ({d['note']})" if d.get("note") else ""))

    def _fill_tree(self, rows):
        self.toc_rows = rows
        root = {}
        for sid, kind, doc_title, path, page in rows:
            top = "CHARM" if kind == "charm" else doc_title
            node = root.setdefault(top, [{}, []])
            for part in path.split(" > "):
                node = node[0].setdefault(part, [{}, []])
            node[1].append(sid)
        self._toc_root = root
        self.tree.clear()
        self._tree_nodes = {}
        self._add_children(self.tree.invisibleRootItem(), root)
        if self.tree.topLevelItemCount() == 1:
            self.tree.topLevelItem(0).setExpanded(True)
        self.status.setText(f"{len(rows):,} pages for {self.store.car_label()}")
        if self.toc_filter.text().strip():
            self._apply_filter()

    def _add_children(self, parent, children):
        for name in sorted(children, key=lambda n: (not children[n][0], n) if parent is not self.tree.invisibleRootItem()
                           else (n == "CHARM", n)):
            kids, ids = children[name]
            it = QTreeWidgetItem(parent, [name + (f"  ({len(ids)} parts)" if len(ids) > 1 else "")])
            it.setData(0, Qt.ItemDataRole.UserRole, ids[0] if ids else None)
            if kids:
                self._tree_nodes[id(it)] = kids
                QTreeWidgetItem(it, ["..."])
            it.setToolTip(0, name)

    def _expand(self, it):
        kids = self._tree_nodes.pop(id(it), None)
        if kids is None:
            return
        it.takeChildren()
        self._add_children(it, kids)

    def _tree_open(self, it, _col=0):
        sid = it.data(0, Qt.ItemDataRole.UserRole)
        if sid:
            self.open(("sec", sid))
        elif it.childCount():
            it.setExpanded(not it.isExpanded())

    def _apply_filter(self):
        words = [w.lower() for w in self.toc_filter.text().split() if w]
        if not getattr(self, "toc_rows", None):
            return
        if not words:
            if getattr(self, "_filtered", False):
                self._filtered = False
                self._fill_tree(self.toc_rows)
            return
        self._filtered = True
        self.tree.clear()
        n = 0
        for sid, kind, doc_title, path, page in self.toc_rows:
            low = path.lower()
            if all(w in low for w in words):
                it = QTreeWidgetItem(self.tree, [("CHARM: " if kind == "charm" else "FSM: ") + path])
                it.setData(0, Qt.ItemDataRole.UserRole, sid)
                it.setToolTip(0, path)
                n += 1
                if n >= 800:
                    break
        self.status.setText(f"{n}{'+' if n >= 800 else ''} pages match the filter")

    def _scope_changed(self, i):
        key = SCOPES[i][0]
        self.cmb_kind.setVisible(key == "kb")
        self.chk_all.setVisible(key in ("kb", "comm", "card"))
        hints = {"manual": "Words or a code, e.g. 'fuel pump removal' or 'P0455'",
                 "dtc": "A trouble code, e.g. P0171 or C1234",
                 "spec": "A part, e.g. 'intake manifold' or 'wheel nut'",
                 "labor": "A job, e.g. 'water pump replace'",
                 "kb": "Words or a code; empty lists the car's newest",
                 "comm": "Words or a code, e.g. 'P0455 purge valve'",
                 "card": "A code, or words in the card; empty lists the car's cards"}
        self.query.setPlaceholderText(hints[key] + "  (F3, Enter)")

    def act_search(self):
        if not self.store:
            self.status.setText("Pick a make first.")
            return
        key = SCOPES[self.cmb_scope.currentIndex()][0]
        text = self.query.text().strip()
        st, allm = self.store, self.chk_all.isChecked()
        if key == "dtc":
            if not text:
                return
            self.open(("dtc", text.split()[0].upper()))
            return
        if key in ("manual", "spec", "labor") and not text:
            return
        fns = {"manual": lambda: st.search_manual(text),
               "spec": lambda: st.specs(text),
               "labor": lambda: st.labor(text),
               "kb": lambda: st.knowledge_search(text, [self.cmb_kind.currentData()] if self.cmb_kind.currentData()
                                                 else None, allm),
               "comm": lambda: st.community_search(text, allm),
               "card": lambda: st.cards_search(text, allm)}
        if key == "comm" and not st.has_comm:
            self.lbl_results.setText(f"No owner-thread data merged into the {st.make} DB yet.")
            self.results.clear()
            return
        self.results.clear()
        self.lbl_results.setText("Searching...")
        self.run(fns[key], lambda rows: self._show_results(key, text, rows) if st is self.store else None,
                 "Searching...")

    def _show_results(self, key, text, rows):
        self.results.clear()
        car = self.store.car_label()
        add = lambda label, data: self.results.addItem(self._item(label, data))   # noqa: E731
        if key == "manual":
            for r in rows:
                add(render.sec_line(r), ("sec", r[0]))
        elif key in ("spec", "labor"):
            for s in rows:
                add(s, None)
            self.view.setHtml(render.lines_html(("Torque specs" if key == "spec" else "Labor and parts") + f": {text}",
                                                car, rows))
            self._set_current((key, text), push=True)
        elif key == "kb":
            for kid, kind, ref, model, y0, y1, title in rows:
                yr = f"{y0}" + (f"-{y1}" if y1 and y1 != y0 else "") if y0 else ""
                add(f"[{kind}] {model or ''} {yr}  {title}", ("kb", kid))
        elif key == "comm":
            for tid, title, model, year, fix, status, ncodes in rows:
                add(f"{year or ''} {model or ''}  {title}" + (f"  ->  fix: {fix}" if fix else ""), ("th", tid))
        elif key == "card":
            for c in rows:
                add(f"{c[1]}  {c[2]} {c[3]}-{c[4]}  {render.clean_desc(c[5])}", ("card", c[:5]))
        self.lbl_results.setText(f"{len(rows)} results for {car}" + ("" if rows else
                                 ". Nothing is shown rather than a guess."))
        if self.results.count():
            self.results.setCurrentRow(0)
            self.results.setFocus()

    def _item(self, label, data):
        it = QListWidgetItem(label)
        it.setData(Qt.ItemDataRole.UserRole, data)
        it.setToolTip(label)
        return it

    def _result_open(self, it):
        d = it.data(Qt.ItemDataRole.UserRole)
        if d:
            self.open(tuple(d) if d[0] != "card" else ("card", tuple(d[1])))

    def open(self, target, push=True):
        if not self.store:
            return
        kind, key = target
        st = self.store
        if kind == "sec":
            self.run(lambda: st.section(int(key)), lambda s: self._show_section(s, target, push)
                     if st is self.store else None, "Opening page...")
        elif kind == "dtc":
            def fn():
                desc, rows = st.dtc(key)
                cards = st.cards_search(key)
                n = len(st.community_search(key)) if st.has_comm else 0
                return desc, rows, cards, n
            self.run(fn, lambda r: self._show_html(render.dtc_html(key, *r), target, push), "Looking up code...")
        elif kind == "kb":
            self.run(lambda: st.knowledge(int(key)), lambda k: self._show_html(render.knowledge_html(k), target, push)
                     if k else None, "Opening...")
        elif kind == "th":
            self.run(lambda: st.thread(int(key)), lambda t: self._show_html(render.thread_html(t), target, push)
                     if t else None, "Opening thread...")
        elif kind == "card":
            self.run(lambda: st.card(*key), lambda c: self._show_html(render.card_html(c), target, push)
                     if c else None, "Opening card...")
        elif kind in ("spec", "labor"):
            fn = st.specs if kind == "spec" else st.labor
            self.run(lambda: fn(key), lambda rows: self._show_html(render.lines_html(
                ("Torque specs" if kind == "spec" else "Labor and parts") + f": {key}", st.car_label(), rows),
                target, push), "Searching...")
        elif kind == "comm":
            self.tabs.setCurrentIndex(1)
            self.cmb_scope.setCurrentIndex([s[0] for s in SCOPES].index("comm"))
            self.query.setText(key)
            self.act_search()

    def _set_current(self, target, push):
        self.current = target
        if push:
            del self.history[self.hpos + 1:]
            self.history.append(target)
            self.hpos = len(self.history) - 1
        self._nav_buttons()

    def _nav_buttons(self):
        self.b_back.setEnabled(self.hpos > 0)
        self.b_fwd.setEnabled(self.hpos < len(self.history) - 1)
        is_sec = bool(self.current and self.current[0] == "sec")
        self.b_prev.setEnabled(is_sec)
        self.b_next.setEnabled(is_sec)

    def _show_html(self, h, target, push):
        self.cur_sec = None
        self.view.document().clear()
        self.view.document().setDefaultStyleSheet(f"a {{ color: {theme.PYCHECK}; }}")
        self.view.setHtml(h)
        self._set_current(target, push)

    def _show_section(self, sec, target, push):
        if not sec:
            self.status.setText("That page is not in this DB.")
            return
        self.cur_sec = sec
        figs = self.store.figures(sec)
        self._draw_section(sec, figs, "")
        self._set_current(target, push)
        charm = [n for n, _, c in figs if c and not pictures.cached(n)]
        if charm:
            sid = sec["id"]
            self.run(lambda: pictures.fetch(charm), lambda r: self._pics_done(sid, figs, r),
                     f"Fetching {len(charm)} CHARM picture(s)...")

    def _pics_done(self, sid, figs, res):
        _, why = res
        if self.cur_sec and self.cur_sec["id"] == sid:
            y = self.view.verticalScrollBar().value()
            self._draw_section(self.cur_sec, figs, why)
            self.view.verticalScrollBar().setValue(y)
        if why:
            self.status.setText(f"Some pictures not shown: {why}")

    def _draw_section(self, sec, figs, why):
        doc = self.view.document()
        doc.clear()
        doc.setDefaultStyleSheet(f"a {{ color: {theme.PYCHECK}; }}")
        names = {}
        for name, path, is_charm in figs:
            p = pictures.cached(name) if is_charm else path
            if not p:
                continue
            img = load_image(p)
            if img.isNull():
                continue
            doc.addResource(QTextDocument.ResourceType.ImageResource,
                            QUrl("img:" + urllib.parse.quote(name, safe="")), img)
            names[name] = p
        self._pic_paths = names
        self.view.setHtml(render.section_html(sec, figs, names, why))

    def go_history(self, d):
        i = self.hpos + d
        if 0 <= i < len(self.history):
            self.hpos = i
            self.open(self.history[i], push=False)

    def go_page(self, d):
        if not (self.store and self.current and self.current[0] == "sec"):
            return
        st, sid = self.store, int(self.current[1])
        self.run(lambda: st.neighbour(sid, d), lambda n: self.open(("sec", n)) if n else
                 self.status.setText("No more pages in this manual for this car."), "Turning page...")

    def _link(self, url):
        s = url.toString()
        scheme, _, rest = s.partition(":")
        rest = urllib.parse.unquote(rest)
        if scheme == "sec" and rest.isdigit():
            self.open(("sec", int(rest)))
        elif scheme == "dtc":
            self.open(("dtc", rest.upper()))
        elif scheme == "comm":
            self.open(("comm", rest))
        elif scheme == "card":
            parts = [urllib.parse.unquote(x) for x in s[5:].split("|")]
            if len(parts) == 5:
                self.open(("card", (parts[0], parts[1], parts[2], int(parts[3]), int(parts[4]))))
        elif scheme == "pic":
            p = getattr(self, "_pic_paths", {}).get(rest)
            if p:
                PictureDialog(self, p, rest).exec()
        elif scheme in ("http", "https"):
            QDesktopServices.openUrl(url)


def install_icon():
    """Add the viewer to the app list (KDE on the PC, the deck's Ubuntu menu). It never autostarts."""
    apps = os.path.expanduser("~/.local/share/applications")
    os.makedirs(apps, exist_ok=True)
    path = os.path.join(apps, "manualdeck.desktop")
    run = f"sh -c 'cd \"{ROOT}\" && exec \"{sys.executable}\" -m manualdeck'"
    with open(path, "w") as f:
        f.write("[Desktop Entry]\nType=Application\nName=Manual Viewer\nGenericName=Service manuals\n"
                "Comment=Factory manuals, CHARM pages, bulletins, owner threads and DTC cards (read-only)\n"
                f"Exec={run}\nIcon={ICON}\nTerminal=false\nCategories=Utility;\nStartupWMClass=manualdeck\n")
    os.chmod(path, 0o755)
    print(f"added {path}")
    return 0


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(prog="python -m manualdeck", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--install-icon", action="store_true", help="add Manual Viewer to the app menu (never autostart)")
    ap.add_argument("--vin", help="decode this VIN at start")
    ap.add_argument("--make")
    ap.add_argument("--model")
    ap.add_argument("--year", type=int)
    ap.add_argument("--open", help="open a target at start: sec:<id>, dtc:<code>")
    ap.add_argument("--shot", help="(testing) save a screenshot to this file after start, then quit")
    a = ap.parse_args(argv)
    if a.install_icon:
        return install_icon()
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName("manualdeck")
    app.setDesktopFileName("manualdeck")
    app.setStyleSheet(theme.qss(15))
    w = Window()
    if os.environ.get("MANUALDECK_NO_MAX"):
        w.resize(1280, 820)
        w.show()
    else:
        w.showMaximized()
    if a.vin:
        w.vin.setText(a.vin)
        w.act_vin()
    elif a.make:
        w.set_car(a.make, a.model, a.year)
    if a.open:
        kind, _, key = a.open.partition(":")
        w.open((kind, int(key) if key.isdigit() else key))
    if a.shot:
        def shot():
            if w.jobs:
                QTimer.singleShot(500, shot)
                return
            w.grab().save(a.shot)
            app.quit()
        QTimer.singleShot(2500, shot)
    return app.exec()
