from __future__ import annotations
import sys

MAC_PYTHON = "/Library/Frameworks/Python.framework/Versions/3.13/bin/python3.13"

def runtime_problem() -> str | None:
    """Explain why this Python cannot run the program, or return None."""
    if sys.version_info < (3, 12):
        return f"Нужен Python 3.12 или новее, а запущен {sys.version.split()[0]} ({sys.executable})."
    try:
        import tkinter
    except ImportError:
        return f"В этом Python нет Tk (модуль tkinter): {sys.executable}."
    if float(tkinter.TkVersion) < 8.6:
        return f"Нужен Tk 8.6 или новее, а у этого Python Tk {tkinter.TkVersion} ({sys.executable})."
    return None

def main() -> int:
    problem = runtime_problem()
    if problem:
        print("Sibir Silk не может запуститься.\n" + problem, file=sys.stderr)
        if sys.platform == "darwin":
            print("На macOS установите Python с python.org и создайте окружение именно им:\n"
                  f"  {MAC_PYTHON} -m venv .venv\n"
                  "Подробнее: docs/USER_GUIDE_RU.md, раздел «Запуск на macOS».", file=sys.stderr)
        return 1
    if "--self-test" in sys.argv:
        from sibir_cut.selftest import main as selftest_main
        return selftest_main()
    if "--ui-self-test" in sys.argv:
        try:
            from sibir_cut.app import calibration_gui_self_test
            calibration_gui_self_test()
            return 0
        except Exception:
            import traceback, tempfile
            from pathlib import Path
            tb=traceback.format_exc()
            try:(Path(tempfile.gettempdir())/'sibir-silk-ui-selftest-error.txt').write_text(tb,encoding='utf-8')
            except Exception:pass
            return 3
    from sibir_cut.app import main as gui_main
    gui_main()
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
