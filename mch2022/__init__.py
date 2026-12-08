"""Entry point when the MCH2022 launcher starts Badgeon from /apps/python/badgeon."""

import os
import sys


def _app_directory():
    if "__file__" in globals() and "/" in __file__:
        directory = __file__.rsplit("/", 1)[0]
        return directory if directory else "/"
    for candidate in ("/apps/python/badgeon", "/sd/apps/python/badgeon"):
        try:
            os.stat(candidate + "/mch2022.py")
            return candidate
        except OSError:
            pass
    return "."


def _start():
    app_dir = _app_directory()
    os.chdir(app_dir)
    cwd = os.getcwd()
    if cwd not in sys.path:
        sys.path.insert(0, cwd)
    import mch2022 as frontend

    if not hasattr(frontend, "main"):
        from mch2022 import mch2022 as frontend
    frontend.main()


_start()
