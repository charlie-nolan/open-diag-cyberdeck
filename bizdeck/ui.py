"""Shared widgets and the theme. The palette comes from the deck app's app/theme.py when it is next door (so the
two apps never drift); otherwise a copy of the same colours is used."""
import importlib.util
import os

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QComboBox, QDateEdit, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
                             QHeaderView, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton,
                             QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget, QDoubleSpinBox)

from . import db as dbm


def _load_theme():
    p = os.path.join(dbm.ROOT, "app", "theme.py")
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
        FOREST_TEXT, AQUA, TEAL, PURPLE, PURPLE_TEXT = "#6fae86", "#27ffc2", "#00897B", "#8b6fc0", "#a991d8"
        OK, AMBER, RED, GREY, TEXT, MUTED = "#7fbf8f", "#d9a441", "#c4544a", "#6b7570", "#e3e8e4", "#93a39a"
        SANS = '"Noto Sans", "DejaVu Sans", "Liberation Sans", sans-serif'
        MONO = '"DejaVu Sans Mono", "Noto Sans Mono", "Liberation Mono", monospace'

        @staticmethod
        def qss(font_px=14):
            t = T
            return f"""
            QMainWindow, QDialog, QWidget#page, QScrollArea, QStackedWidget {{ background-color: {t.BG}; }}
            QWidget {{ color: {t.TEXT}; font-family: {t.SANS}; font-size: {font_px}px; }}
            QPushButton {{ background-color: {t.PANEL_2}; color: {t.TEXT}; border: 1px solid {t.AIR_CORPS};
                          padding: 9px; border-radius: 6px; min-height: 22px; }}
            QPushButton:hover {{ border-color: {t.FOREST}; }}
            QPushButton:checked, QPushButton#primary {{ background-color: {t.FOREST}; border-color: {t.FOREST}; }}
            QPushButton#stop {{ color: {t.RED}; border-color: {t.RED}; background-color: {t.BG}; }}
            QTextEdit, QPlainTextEdit, QTextBrowser {{ background-color: {t.PANEL_2}; color: {t.TEXT};
                          font-family: {t.MONO}; border: 1px solid {t.AIR_CORPS}; border-radius: 6px; padding: 7px; }}
            QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QDateEdit {{ background-color: {t.PANEL}; color: {t.TEXT};
                          border: 1px solid {t.AIR_CORPS}; border-radius: 6px; padding: 7px; }}
            QComboBox QAbstractItemView {{ background-color: {t.PANEL}; color: {t.TEXT}; selection-background-color: {t.FOREST}; }}
            QGroupBox {{ border: 1px solid {t.AIR_CORPS}; border-radius: 6px; margin-top: 12px; padding-top: 8px; }}
            QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 5px; color: {t.MUTED}; }}
            QTreeWidget, QListWidget, QTableWidget {{ background-color: {t.PANEL_2}; border: 1px solid {t.AIR_CORPS};
                          border-radius: 6px; alternate-background-color: {t.BG}; }}
            QTreeWidget::item:selected, QListWidget::item:selected, QTableWidget::item:selected {{ background-color: {t.FOREST}; color: {t.TEXT}; }}
            QHeaderView::section {{ background-color: {t.AIR_CORPS}; color: {t.TEXT}; border: 0; padding: 4px; }}
            QTabWidget::pane {{ border: 1px solid {t.AIR_CORPS}; border-radius: 6px; }}
            QTabBar::tab {{ background-color: {t.PANEL}; color: {t.MUTED}; border: 1px solid {t.AIR_CORPS}; padding: 8px 14px; }}
            QTabBar::tab:selected {{ background-color: {t.FOREST}; color: {t.TEXT}; }}
            QScrollBar:vertical {{ background: {t.BG}; width: 12px; }}
            QScrollBar::handle:vertical {{ background: {t.AIR_CORPS}; border-radius: 5px; min-height: 30px; }}
            """
    return T


theme = _load_theme()
EXTRA_QSS = f"""
QListWidget#nav {{ border: 0; background-color: {theme.PANEL}; font-size: 16px; }}
QListWidget#nav::item {{ padding: 12px 14px; }}
QListWidget#nav::item:selected {{ background-color: {theme.FOREST}; border-radius: 6px; }}
QLabel#h1 {{ font-size: 22px; font-weight: bold; }}
QLabel#h2 {{ font-size: 16px; font-weight: bold; color: {theme.FOREST_TEXT}; }}
QLabel#muted {{ color: {theme.MUTED}; }}
QLabel#big {{ font-size: 28px; font-weight: bold; color: {theme.AQUA}; }}
QLabel#warn {{ color: {theme.AMBER}; }}
QFrame#card {{ background-color: {theme.PANEL_2}; border: 1px solid {theme.AIR_CORPS}; border-radius: 8px; }}
QTableWidget {{ gridline-color: {theme.AIR_CORPS}; }}
"""

STATUS_COLOUR = {"quote": theme.MUTED, "approved": theme.FOREST_TEXT, "scheduled": theme.FOREST_TEXT,
                 "in_progress": theme.AQUA, "done": theme.OK, "invoiced": theme.AMBER, "paid": theme.OK,
                 "cancelled": theme.GREY, "draft": theme.MUTED, "sent": theme.AMBER, "void": theme.GREY,
                 "overdue": theme.RED}


def label(text, name=None):
    w = QLabel(text)
    if name:
        w.setObjectName(name)
    w.setWordWrap(True)
    return w


def button(text, slot=None, primary=False, stop=False):
    b = QPushButton(text)
    if primary:
        b.setObjectName("primary")
    if stop:
        b.setObjectName("stop")
    if slot:
        b.clicked.connect(slot)
    return b


def row(*widgets, stretch_last=False):
    w = QWidget()
    h = QHBoxLayout(w)
    h.setContentsMargins(0, 0, 0, 0)
    for x in widgets:
        if x is None:
            h.addStretch(1)
        else:
            h.addWidget(x)
    if stretch_last:
        h.addStretch(1)
    return w


def fill_table(table, rows, columns, keys=None, fmt=None):
    """rows = list of dicts; columns = header labels; keys = dict keys (default = columns lowercased)."""
    keys = keys or [c.lower() for c in columns]
    fmt = fmt or {}
    table.setSortingEnabled(False)
    table.setColumnCount(len(columns))
    table.setHorizontalHeaderLabels(columns)
    table.setRowCount(len(rows))
    for r, d in enumerate(rows):
        for c, k in enumerate(keys):
            v = d.get(k, "")
            text = fmt[k](v, d) if k in fmt else ("" if v is None else str(v))
            it = QTableWidgetItem(text)
            it.setData(Qt.ItemDataRole.UserRole, d.get("id"))
            if k == "status":
                from PyQt6.QtGui import QColor
                it.setForeground(QColor(STATUS_COLOUR.get(str(v), theme.TEXT)))
            if isinstance(v, (int, float)) and k not in ("id",):
                it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            table.setItem(r, c, it)
    table.setSortingEnabled(True)
    hh = table.horizontalHeader()
    hh.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    hh.setStretchLastSection(True)
    table.verticalHeader().setVisible(False)
    table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
    table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    table.setAlternatingRowColors(True)


def selected_id(table):
    items = table.selectedItems()
    return items[0].data(Qt.ItemDataRole.UserRole) if items else None


def money_fmt(v, _d=None):
    return dbm.money(v)


class FormDialog(QDialog):
    """A quick record editor: fields = [(key, label, kind, extra)], kind in text|multi|money|number|date|choice."""

    def __init__(self, title, fields, values=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(520)
        self.widgets = {}
        values = values or {}
        lay = QVBoxLayout(self)
        form = QFormLayout()
        for key, lab, kind, extra in fields:
            v = values.get(key, "")
            if kind == "multi":
                w = QPlainTextEdit()
                w.setPlainText(str(v or ""))
                w.setMinimumHeight(int(extra or 70))
            elif kind == "money" or kind == "number":
                w = QDoubleSpinBox()
                w.setRange(-1e7, 1e7)
                w.setDecimals(2)
                if kind == "money":
                    w.setPrefix("$ ")
                try:
                    w.setValue(float(v or 0))
                except (TypeError, ValueError):
                    pass
            elif kind == "date":
                from PyQt6.QtCore import QDate
                w = QDateEdit()
                w.setCalendarPopup(True)
                w.setDisplayFormat("yyyy-MM-dd")
                d = QDate.fromString(str(v)[:10], "yyyy-MM-dd") if v else QDate.currentDate()
                w.setDate(d if d.isValid() else QDate.currentDate())
            elif kind == "choice":
                w = QComboBox()
                opts = extra or []
                for o in opts:
                    if isinstance(o, tuple):
                        w.addItem(o[1], o[0])
                    else:
                        w.addItem(str(o), o)
                i = w.findData(v)
                if i >= 0:
                    w.setCurrentIndex(i)
                elif isinstance(extra, list) and extra and not isinstance(extra[0], tuple):
                    w.setEditable(True)
                    w.setCurrentText(str(v or ""))
            else:
                w = QLineEdit(str(v or ""))
                if extra:
                    w.setPlaceholderText(str(extra))
            form.addRow(lab, w)
            self.widgets[key] = (w, kind)
        lay.addLayout(form)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def values(self):
        out = {}
        for k, (w, kind) in self.widgets.items():
            if kind == "multi":
                out[k] = w.toPlainText().strip()
            elif kind in ("money", "number"):
                out[k] = round(w.value(), 2)
            elif kind == "date":
                out[k] = w.date().toString("yyyy-MM-dd")
            elif kind == "choice":
                out[k] = w.currentData() if w.currentData() is not None and not w.isEditable() else w.currentText()
            else:
                out[k] = w.text().strip()
        return out


def edit_record(parent, title, fields, values=None):
    d = FormDialog(title, fields, values, parent)
    return d.values() if d.exec() == QDialog.DialogCode.Accepted else None


def info(parent, text, title="Cyberdeck Office"):
    QMessageBox.information(parent, title, text)


def error(parent, text, title="Problem"):
    QMessageBox.warning(parent, title, text)


def confirm(parent, text, title="Are you sure?"):
    return QMessageBox.question(parent, title, text) == QMessageBox.StandardButton.Yes
