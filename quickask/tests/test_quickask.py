"""Headless: car parsing, prompt, slash lookups and the window with a fake retriever and fake model."""
import os
import sys
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from quickask import core  # noqa: E402


class FakeRetriever:
    def __init__(self, *a, **k):
        self.calls = []

    def specs(self, term, limit=8):
        return [f"[FSM p.12, Cooling] Water pump bolt: 12 N·m (9 ft-lb)"] if "pump" in term else []

    def search_fsm(self, text, k=3, chars=900):
        return [f"[FSM p.40 Water pump] remove the timing belt ... ({text[:20]})"]

    def labor(self, term, limit=8):
        return ["Cooling > Water Pump > Replace: 1.8 h"]

    def dtc(self, code, chars=1500):
        return f"[DTC] {code}: Coolant thermostat below regulating temperature"

    def card(self, code):
        return ""

    def context_for(self, text, budget=2500):
        return "[MANUAL] " + self.search_fsm(text)[0] + "\n|------|"


class FakeModel:
    def __init__(self):
        self.prompts = []

    def generate(self, prompt, on_token, **k):
        self.prompts.append(prompt)
        for t in ("Per FSM p.40, ", "pull the heat shield first."):
            on_token(t)
        return "Per FSM p.40, pull the heat shield first."

    def abort(self):
        pass


class FakeModels:
    cfg = {"home": False}
    models = {}

    def __init__(self):
        self.m = FakeModel()

    def get(self, role):
        return self.m

    def label(self, role):
        return "fake"

    def abort(self):
        pass


def test_parse_car():
    assert core.parse_car("2005 Outback 2.5") == ("Outback", "2005", "2.5")
    assert core.parse_car("outback 2005") == ("outback", "2005", None)
    assert core.parse_car("2003 Tahoe 5.3L") == ("Tahoe", "2003", "5.3L")
    assert core.parse_car("") == (None, None, None)
    assert core.parse_car("Legacy EJ253")[0] == "Legacy" and core.parse_car("Legacy EJ253")[2] == "EJ253"


def test_makes_list():
    d = tempfile.mkdtemp()
    for n in ("subaru", "chevrolet", "vin", "romid", "subaru.threads", "general", "land_rover"):
        open(os.path.join(d, n + ".db"), "w").close()
    m = core.makes(d)
    assert [x[0] for x in m] == ["Chevrolet", "Land Rover", "Subaru", "General (any car)"]


def test_context_prompt_slash():
    r = FakeRetriever()
    ctx = core.context(r, "torque for the water pump bolts")
    assert ctx.startswith("[TORQUE SPECS") and "12 N·m" in ctx and "|---|" in ctx and "|------|" not in ctx
    p = core.build_prompt("Subaru", "2005 Outback", "how tight?", ctx, [("hi", "hello")])
    assert "CAR: Subaru, 2005 Outback" in p and "Mechanic: hi" in p and "Mechanic: how tight?" in p
    assert "no particular model" in core.build_prompt("Subaru", "", "q", "", [])
    assert "12 N·m" in core.slash(r, "/torque water pump")
    assert "No torque spec" in core.slash(r, "/torque wiper arm")
    assert "timing belt" in core.slash(r, "/fsm water pump")
    assert "1.8 h" in core.slash(r, "/labor water pump")
    assert "thermostat" in core.slash(r, "/dtc p0128")
    assert core.slash(r, "plain question") is None and core.slash(r, "/torque").startswith("usage")


def test_window():
    from PyQt6.QtWidgets import QApplication
    from quickask import gui
    app = QApplication.instance() or QApplication([])
    d = tempfile.mkdtemp()
    open(os.path.join(d, "subaru.db"), "w").close()
    cfg = dict(core.DEFAULTS, kb_dir=d, home=False)
    know = core.Knowledge(cfg)
    know.retriever = lambda db_path, car="": FakeRetriever()
    models = FakeModels()
    w = gui.Window(cfg, know, models)
    w.show()
    assert w.make.count() == 1 and w.make.currentText() == "Subaru"
    w.car.setText("2005 Outback")
    w.inp.setText("what torque on the water pump bolts?")
    w.ask()
    w.worker.wait(5000)
    for _ in range(20):
        app.processEvents()
    assert "heat shield first" in w.chat.toPlainText()
    assert "12 N·m" in w.src.toPlainText() and len(w.history) == 1
    assert "CAR: Subaru, 2005 Outback" in models.m.prompts[0]
    w.inp.setText("/labor water pump")
    w.ask()
    w.worker.wait(5000)
    for _ in range(20):
        app.processEvents()
    assert "1.8 h" in w.chat.toPlainText()
    w.clear()
    assert w.history == [] and w.chat.toPlainText() == ""
    w.close()


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("all passed")
