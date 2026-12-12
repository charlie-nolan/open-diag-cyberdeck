"""python -m bizdeck            the office window
   python -m bizdeck --install-icon   add it to the app drawer (no autostart)
   python -m bizdeck --export         write the ledger .ods and quit
   python -m bizdeck --demo           open with a throwaway demo database (BIZDECK_DATA=/tmp/bizdeck_demo)"""
import os
import sys


def install_icon():
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    py = sys.executable
    d = os.path.expanduser("~/.local/share/applications")
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, "cyberdeck-office.desktop")
    with open(p, "w") as f:
        f.write(f"[Desktop Entry]\nType=Application\nName=Cyberdeck Office\nComment=Clients, jobs, invoices, expenses\n"
                f"Exec={py} -m bizdeck\nPath={here}\nIcon=x-office-address-book\nTerminal=false\nCategories=Office;\n")
    print("wrote", p)


def main():
    args = sys.argv[1:]
    if "--install-icon" in args:
        return install_icon()
    if "--demo" in args:
        os.environ["BIZDECK_DATA"] = "/tmp/bizdeck_demo"
    from . import db as dbm
    if "--export" in args:
        from . import docs
        print(docs.export_ledger(dbm.DB()))
        return
    from .gui import run
    sys.exit(run())


if __name__ == "__main__":
    main()
