"""Main window: a side nav and one page per business area. Works landscape and portrait (nav collapses to a
narrow strip under 1000 px)."""
import sys

from PyQt6.QtCore import Qt, QSize
from PyQt6.QtWidgets import QApplication, QHBoxLayout, QListWidget, QListWidgetItem, QMainWindow, QStackedWidget, QWidget

from . import db as dbm, pages, pages_diag, pages_inspection
from .ui import EXTRA_QSS, theme

PAGES = [("Today", pages.DashboardPage), ("Clients", pages.ClientsPage), ("Jobs", pages.JobsPage),
         ("Inspection", pages_inspection.InspectionPage), ("Diagnose", pages_diag.DiagPage), ("Time clock", pages.TimePage), ("Invoices", pages.InvoicesPage), ("Expenses", pages.ExpensesPage),
         ("Client files", pages.DocumentsPage), ("Email", pages.EmailPage), ("Reports", pages.ReportsPage),
         ("Settings", pages.SettingsPage)]
SHORT = {"Today": "TODAY", "Clients": "CLNT", "Jobs": "JOBS", "Inspection": "INSP", "Diagnose": "DIAG", "Time clock": "TIME", "Invoices": "INV",
         "Expenses": "EXP", "Client files": "FILES", "Email": "MAIL", "Reports": "RPT", "Settings": "SET"}


class MainWindow(QMainWindow):
    def __init__(self, db=None):
        super().__init__()
        self.db = db or dbm.DB()
        name = self.db.setting("business_name") or "Cyberdeck Office"
        self.setWindowTitle(f"{name} - office")
        self.resize(1280, 810)
        root = QWidget()
        root.setObjectName("page")
        h = QHBoxLayout(root)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)
        self.nav = QListWidget()
        self.nav.setObjectName("nav")
        self.nav.setFixedWidth(170)
        self.stack = QStackedWidget()
        self.pages = {}
        for name, cls in PAGES:
            self.nav.addItem(QListWidgetItem(name))
            page = cls(self)
            self.pages[name] = page
            self.stack.addWidget(page)
        self.nav.currentRowChanged.connect(self._switch)
        h.addWidget(self.nav)
        h.addWidget(self.stack, 1)
        self.setCentralWidget(root)
        self.nav.setCurrentRow(0)
        self.setMinimumSize(QSize(640, 480))

    def _switch(self, i):
        self.stack.setCurrentIndex(i)
        self.stack.currentWidget().refresh()

    def show_page(self, name):
        self.nav.setCurrentRow([n for n, _ in PAGES].index(name))

    def open_job(self, job_id):
        if job_id:
            self.pages["Jobs"].open_job(job_id)

    def diagnose_job(self, job_id):
        self.show_page("Diagnose")
        self.pages["Diagnose"].open_for(job_id)

    def refresh_all(self):
        self.stack.currentWidget().refresh()
        self.pages["Today"].refresh()

    def resizeEvent(self, e):
        narrow = e.size().width() < 1000
        self.nav.setFixedWidth(80 if narrow else 170)
        for i, (name, _) in enumerate(PAGES):
            self.nav.item(i).setText(SHORT[name] if narrow else name)
        super().resizeEvent(e)


def run(argv=None):
    app = QApplication(argv or sys.argv)
    app.setApplicationName("Cyberdeck Office")
    app.setStyleSheet(theme.qss(15) + EXTRA_QSS)
    win = MainWindow()
    win.show()
    return app.exec()
