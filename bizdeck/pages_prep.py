"""'Prepare car DB' dialog: from a job's vehicle, start the one-car knowledge DB build on the PC, watch it, pull the
result to the deck. The ssh calls run in a thread so the window stays alive while the PC answers."""
from PyQt6.QtCore import QThread, pyqtSignal
from PyQt6.QtWidgets import QCheckBox, QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QVBoxLayout

from . import prepdb
from .ui import button, error, info, label, row


class Worker(QThread):
    done = pyqtSignal(object)

    def __init__(self, fn):
        super().__init__()
        self.fn = fn

    def run(self):
        try:
            self.done.emit(self.fn())
        except Exception as e:  # noqa: BLE001
            self.done.emit((False, f"{e}"))


class PrepDialog(QDialog):
    def __init__(self, parent, db, vehicle, job_id=None):
        super().__init__(parent)
        self.db, self.vehicle, self.job_id = db, vehicle, job_id
        self.worker = None
        self.prep = (prepdb.preps(db, vehicle_id=vehicle.get("id")) or [None])[0]
        self.setWindowTitle("Prepare car DB on the PC")
        self.resize(900, 640)
        lay = QVBoxLayout(self)
        car = f"{vehicle.get('year', '')} {vehicle.get('make', '')} {vehicle.get('model', '')} {vehicle.get('engine', '') or ''}".strip()
        lay.addWidget(label(car, "h1"))
        why = prepdb.car_ok(vehicle)
        lay.addWidget(label(why or f"Builds kb/cars/{prepdb.slug(vehicle['make'], vehicle['model'], vehicle['year'])}.db on "
                            f"{db.setting('pc_ssh')} (manual pages, DTCs, NHTSA, cards and community rows for this car, "
                            "embedded on the PC's GPU), then Pull to deck copies it here.", "warn" if why else "muted"))
        self.fresh = QCheckBox("Also run a fresh, time-boxed extraction of this car's forum/Reddit threads first "
                               f"(GPU, up to {db.setting('car_extract_hours')} h; the quick build only copies rows "
                               "already extracted for the make)")
        self.rebuild = QCheckBox("Rebuild even if the PC already has this car's DB (old one is kept as .db.old_<date>)")
        lay.addWidget(self.fresh)
        lay.addWidget(self.rebuild)
        self.fresh.toggled.connect(self.preview)
        self.rebuild.toggled.connect(self.preview)
        self.state = label("", "h2")
        lay.addWidget(self.state)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        lay.addWidget(self.log, 1)
        self.b_start = button("Start on the PC", self.start, primary=True)
        self.b_status = button("Check status", self.check)
        self.b_pull = button("Pull to deck", self.pull)
        self.b_preview = button("Show commands", self.preview)
        lay.addWidget(row(self.b_start, self.b_status, self.b_pull, self.b_preview, None, button("Close", self.accept)))
        self.b_start.setEnabled(not why)
        self.show_prep()

    def show_prep(self):
        if self.prep:
            self.state.setText(f"Last run {self.prep['started']}: {self.prep['state']}"
                               + (" (fresh community extraction)" if self.prep.get("fresh") else ""))
            self.log.setPlainText(self.prep.get("detail") or "")
        else:
            self.state.setText("Not started yet for this car.")
            self.preview()
        self.b_status.setEnabled(bool(self.prep))
        self.b_pull.setEnabled(bool(self.prep))

    def preview(self):
        if prepdb.car_ok(self.vehicle):
            return
        _, script = prepdb.pipeline(self.vehicle, self.db.settings(), fresh=self.fresh.isChecked(),
                                    rebuild=self.rebuild.isChecked())
        self.log.setPlainText("# This runs on the PC, detached, when you press Start:\n" + script)

    def busy(self, on, what=""):
        for b in (self.b_start, self.b_status, self.b_pull):
            b.setEnabled(not on)
        if on:
            self.state.setText(what)

    def _go(self, fn, after):
        if self.worker and self.worker.isRunning():
            return
        self.worker = Worker(fn)
        self.worker.done.connect(after)
        self.worker.start()

    def start(self):
        self.busy(True, "Talking to the PC...")
        fresh, rebuild = self.fresh.isChecked(), self.rebuild.isChecked()
        self._go(lambda: prepdb.start(self.db, self.vehicle, job_id=self.job_id, fresh=fresh, rebuild=rebuild), self._started)

    def _started(self, res):
        self.busy(False)
        ok, msg, pid = res if len(res) == 3 else (False, res[1], None)
        self.prep = self.db.get("car_prep", pid) if pid else self.prep
        self.show_prep()
        (info if ok else error)(self, msg)

    def check(self):
        if not self.prep:
            return
        self.busy(True, "Asking the PC...")
        prep = self.prep
        self._go(lambda: prepdb.status(self.db, prep), self._checked)

    def _checked(self, res):
        self.busy(False)
        state, tail = res
        self.prep = self.db.get("car_prep", self.prep["id"])
        self.state.setText(f"PC says: {state}")
        self.log.setPlainText(tail or "(no log yet)")
        self.b_pull.setEnabled(state.startswith("done"))

    def pull(self):
        if not self.prep:
            return
        self.busy(True, "Copying the DB from the PC (can take a few minutes)...")
        prep = self.prep
        self._go(lambda: prepdb.pull(self.db, prep), self._pulled)

    def _pulled(self, res):
        self.busy(False)
        ok, msg = res
        self.prep = self.db.get("car_prep", self.prep["id"])
        self.show_prep()
        (info if ok else error)(self, msg)
