"""python -m quickask [--home] [--install-icon]"""
import os
import sys


def install_icon():
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    d = os.path.expanduser("~/.local/share/applications")
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, "cyberdeck-quickask.desktop")
    with open(p, "w") as f:
        f.write(f"[Desktop Entry]\nType=Application\nName=Quick Ask\nComment=Ask the deck's models about any make\n"
                f"Exec={sys.executable} -m quickask\nPath={here}\nIcon=help-faq\nTerminal=false\nCategories=Utility;\n")
    print("wrote", p)


if __name__ == "__main__":
    if "--install-icon" in sys.argv:
        install_icon()
    else:
        from .gui import run
        sys.exit(run())
