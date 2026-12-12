"""Prepare one car's knowledge DB on the PC before a visit: from a quote's vehicle, send the PC the commands that
build kb/cars/<make>_<model>_<year>.db (tools/build_car_db.sh), optionally after a fresh, time-boxed extraction of
that car's forum/Reddit threads (kb/car_db.py community-select + build_community.py extract), then pull the finished
DB to the deck. Everything on the PC runs detached (survives the deck going offline) and logs to logs/car_<slug>.log;
the exit code lands in logs/car_<slug>.exit. Read-only toward kb/<make>.db: the builder only copies from it."""
import os
import re
import shlex
import subprocess

from . import db as dbm

LOCAL_CARS = os.path.join(dbm.ROOT, "kb", "cars")
SSH_OPTS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o", "StrictHostKeyChecking=accept-new"]


def _run(cmd, timeout=30, input_text=None):
    """Run a local command -> (rc, output). Replaced in tests."""
    try:
        p = subprocess.run(cmd, input=input_text, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as e:
        return 127, f"{cmd[0]} is not installed: {e}"
    except subprocess.TimeoutExpired:
        return 124, f"timed out after {timeout} s"
    return p.returncode, (p.stdout + p.stderr).strip()


RUN = _run


def slug_part(s):
    return re.sub(r"[^a-z0-9]+", "_", (s or "").strip().lower()).strip("_")


def slug(make, model, year):
    """Same rule as tools/build_car_db.sh: <make>_<model>_<year>, lowercase, runs of non-alphanumerics -> _."""
    return f"{slug_part(make)}_{slug_part(model)}_{re.sub(r'[^0-9]', '', str(year))[:4]}"


def car_ok(vehicle):
    """Why a vehicle can't be built, or '' when make, model and a 4-digit year are there."""
    v = vehicle or {}
    missing = [k for k in ("make", "model", "year") if not (v.get(k) or "").strip()]
    if missing:
        return "the vehicle needs " + ", ".join(missing) + " (edit it under Clients)"
    if not re.fullmatch(r"(19|20)\d\d", re.sub(r"\D", "", str(v["year"]))[:4] or ""):
        return f"the year '{v['year']}' isn't a 4-digit model year"
    return ""


def ssh_target(settings):
    return (settings.get("pc_ssh") or "").strip()


def pipeline(vehicle, settings, fresh=False, rebuild=False):
    """The bash script that runs ON THE PC (detached). Returns (slug, script_text)."""
    s = slug(vehicle["make"], vehicle["model"], vehicle["year"])
    mk = slug_part(vehicle["make"])
    year = re.sub(r"\D", "", str(vehicle["year"]))[:4]
    root = settings.get("pc_root") or "~/open-diag-cyberdeck"
    dev = (settings.get("car_build_device") or "cuda").strip() or "cuda"
    q = shlex.quote
    lines = ["#!/bin/bash", f"# Cyberdeck Office: prepare {vehicle['make']} {vehicle['model']} {year} (slug {s})",
             f"cd {root} || exit 9", "export HF_HUB_OFFLINE=1", "PY=venv/bin/python; [ -x $PY ] || PY=python3",
             f'echo "== prepare car DB {vehicle["make"]} {vehicle["model"]} {year}  $(date)"']
    if dev == "cuda":
        mins = re.sub(r"\D", "", str(settings.get("car_lease_minutes") or "180")) or "180"
        lines.append(f"$PY tools/gpu_lease.py hold {mins} || true       # keep background GPU work paused meanwhile")
    lines.append("CW=()")
    if fresh:
        hours = settings.get("car_extract_hours") or "2"
        rate = settings.get("car_extract_rate") or "600"
        model = settings.get("car_extract_model") or "qwen3.5:9b"
        lines += [f"W=kb/cars/.comm_{s}",
                  f"$PY kb/car_db.py community-select --work-dir \"$W\" --make {mk} --model {q(vehicle['model'])} --year {year} "
                  f"--min-replies 1 --budget-hours {q(str(hours))} --rate {q(str(rate))} --force"
                  " && $PY kb/build_community.py --work-dir \"$W\" --make " + mk + f" --model {q(model)} --force extract"
                  " && CW=(--community-work \"$W\")"
                  " || echo '!! fresh community extraction failed; the make DB community rows are used instead'"]
    if rebuild:
        lines.append(f"[ -e kb/cars/{s}.db ] && mv kb/cars/{s}.db kb/cars/{s}.db.old_$(date +%Y%m%d_%H%M)")
    lines += [f"bash tools/build_car_db.sh --make {q(vehicle['make'])} --model {q(vehicle['model'])} --year {year} "
              f"--device {q(dev)} --reuse-vectors \"${{CW[@]}}\"", "rc=$?"]
    if fresh:
        lines.append("[ $rc = 0 ] && rm -rf \"$W\"")
    if dev == "cuda":
        lines.append("$PY tools/gpu_lease.py release || true")
    lines.append('echo "== finished with exit $rc  $(date)"')
    return s, "\n".join(lines) + "\n"


def start_script(slug_, script, settings, rebuild=False):
    root = settings.get("pc_root") or "~/open-diag-cyberdeck"
    exists = "" if rebuild else f"if [ -e kb/cars/{slug_}.db ]; then echo 'EXISTS'; exit 4; fi; "
    return (f"set -u; cd {root} || {{ echo \"no {root} on the PC\"; exit 9; }}; mkdir -p logs kb/cars; "
            f"if pgrep -f 'logs/car_{slug_}.sh' >/dev/null; then echo 'ALREADY RUNNING'; exit 3; fi; {exists}"
            f"rm -f logs/car_{slug_}.exit; cat > logs/car_{slug_}.sh <<'EOS'\n{script}EOS\n"
            f"setsid nohup bash -c 'bash logs/car_{slug_}.sh; echo $? > logs/car_{slug_}.exit' "
            f"> logs/car_{slug_}.log 2>&1 < /dev/null & echo STARTED")


def status_script(slug_, settings):
    root = settings.get("pc_root") or "~/open-diag-cyberdeck"
    return (f"cd {root} 2>/dev/null || {{ echo NOROOT; exit 9; }}; "
            f"echo \"EXIT:$(cat logs/car_{slug_}.exit 2>/dev/null)\"; "
            f"echo \"DB:$(stat -c %s kb/cars/{slug_}.db 2>/dev/null)\"; "
            f"echo \"RUN:$(pgrep -f 'logs/car_{slug_}.sh' | head -1)\"; "
            f"echo \"LOG:$(test -f logs/car_{slug_}.log && echo yes)\"; echo ---; tail -n 40 logs/car_{slug_}.log 2>/dev/null")


def ssh(settings, script, timeout=30):
    target = ssh_target(settings)
    if not target:
        return 2, "no PC ssh target in Settings (PC for car DB builds)"
    return RUN(["ssh", *SSH_OPTS, target, "bash -s"], timeout=timeout, input_text=script)


def start(db, vehicle, job_id=None, fresh=False, rebuild=False):
    """Kick off the build on the PC. -> (ok, message, prep_id)."""
    why = car_ok(vehicle)
    if why:
        return False, why, None
    s = db.settings()
    slug_, script = pipeline(vehicle, s, fresh=fresh, rebuild=rebuild)
    rc, out = ssh(s, start_script(slug_, script, s, rebuild=rebuild))
    ok = rc == 0 and "STARTED" in out
    state = "started" if ok else ("running" if "ALREADY RUNNING" in out else "failed to start")
    if ("ALREADY RUNNING" in out or "EXISTS" in out) and not ok:
        old = preps(db, vehicle_id=vehicle.get("id"))
        st = "running" if "ALREADY RUNNING" in out else "done (built earlier)"
        if old:
            pid = old[0]["id"]
            db.update("car_prep", pid, state=st, updated=dbm.now())
        else:
            pid = db.insert("car_prep", vehicle_id=vehicle.get("id"), job_id=job_id, slug=slug_, make=vehicle["make"],
                            model=vehicle["model"], year=str(vehicle["year"]), fresh=0, started=dbm.now(), state=st,
                            detail=out[-2000:], updated=dbm.now())
        return False, ("That car's build is already running on the PC. Use Check status." if st == "running" else
                       "The PC already has this car's DB: press Pull to deck, or tick Rebuild to build it again."), pid
    pid = db.insert("car_prep", vehicle_id=vehicle.get("id"), job_id=job_id, slug=slug_, make=vehicle["make"],
                    model=vehicle["model"], year=str(vehicle["year"]), fresh=int(bool(fresh)), started=dbm.now(),
                    state=state, detail=out[-2000:], updated=dbm.now())
    if ok:
        msg = (f"Started on the PC: {vehicle['make']} {vehicle['model']} {vehicle['year']} -> kb/cars/{slug_}.db"
               + (" with a fresh community extraction" if fresh else "") + ".\nLog on the PC: logs/car_" + slug_ + ".log")
    elif "ALREADY RUNNING" in out:
        msg = "That car's build is already running on the PC. Use Check status."
    else:
        msg = f"Could not start (ssh exit {rc}): {out or 'no output'}"
    return ok, msg, pid


def parse_status(out):
    """ssh status output -> (state, tail)."""
    head, _, tail = out.partition("---")
    f = dict(ln.split(":", 1) for ln in head.strip().splitlines() if ":" in ln)
    if "NOROOT" in head:
        return "no project folder on the PC", tail.strip()
    exit_ = (f.get("EXIT") or "").strip()
    has_db = bool((f.get("DB") or "").strip())
    if exit_ == "0" and has_db:
        state = "done"
    elif exit_ and exit_ != "0":
        state = f"failed (exit {exit_})"
    elif (f.get("RUN") or "").strip():
        state = "running"
    elif (f.get("LOG") or "").strip():
        state = "stopped before finishing (no exit code)"
    elif has_db:
        state = "done (built earlier)"
    else:
        state = "not started"
    return state, tail.strip()


def status(db, prep):
    s = db.settings()
    rc, out = ssh(s, status_script(prep["slug"], s))
    if rc != 0 and "---" not in out:
        state, tail = "PC not reachable", out
    else:
        state, tail = parse_status(out)
    db.update("car_prep", prep["id"], state=state, detail=tail[-4000:], updated=dbm.now())
    return state, tail


def pull(db, prep, timeout=3600):
    """Copy kb/cars/<slug>.db (+ its app folder) from the PC to this deck and make the <make>.db symlink."""
    s = db.settings()
    target = ssh_target(s)
    if not target:
        return False, "no PC ssh target in Settings"
    root = (s.get("pc_root") or "~/open-diag-cyberdeck").rstrip("/")
    slug_ = prep["slug"]
    os.makedirs(LOCAL_CARS, exist_ok=True)
    rc, out = RUN(["rsync", "-a", "--partial", "-e", "ssh " + " ".join(SSH_OPTS), f"{target}:{root}/kb/cars/{slug_}.db",
                   LOCAL_CARS + "/"], timeout=timeout)
    if rc != 0:
        return False, f"rsync failed (exit {rc}): {out}"
    folder = os.path.join(LOCAL_CARS, slug_)
    os.makedirs(folder, exist_ok=True)
    link = os.path.join(folder, slug_part(prep["make"]) + ".db")
    if not os.path.lexists(link):
        os.symlink(os.path.join("..", slug_ + ".db"), link)
    db.update("car_prep", prep["id"], state="on the deck", updated=dbm.now())
    local = os.path.join(LOCAL_CARS, slug_ + ".db")
    size = os.path.getsize(local) / 1e6 if os.path.exists(local) else 0
    return True, (f"Pulled {local} ({size:.0f} MB).\nIn the diagnosis app point kb_dir at {folder}/ "
                  f"(or start it with --kb-dir) and it reads this car's DB.")


def preps(db, vehicle_id=None, job_id=None):
    if job_id:
        return db.q("SELECT * FROM car_prep WHERE job_id=? ORDER BY id DESC", (job_id,))
    if vehicle_id:
        return db.q("SELECT * FROM car_prep WHERE vehicle_id=? ORDER BY id DESC", (vehicle_id,))
    return db.q("SELECT * FROM car_prep ORDER BY id DESC")
