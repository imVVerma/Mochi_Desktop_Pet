#!/usr/bin/env python3
"""
Desktop Pet: An autonomous, charming, and productive desktop companion.
Zero-install, pure Python & Tkinter with vector procedural graphics.
"""
import argparse
import ctypes
import logging
import os
import sys

# Ensure desktop_pet root is on PYTHONPATH
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

# PyInstaller --noconsole safety: redirect None streams to devnull to avoid write errors
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")


from core.pal.ipc import CrossPlatformInstanceLock


class SingleInstanceLock(CrossPlatformInstanceLock):
    """Cross-platform single-instance mutex and IPC toggle for Windows, macOS, and Linux."""

    def __init__(
        self,
        name: str = "DesktopPet_SingleInstance_Mutex_Global",
        event_name: str = "DesktopPet_ToggleEvent_Global",
    ):
        super().__init__(app_id=name)


def setup_logging():
    # Setup file logging in user's AppData/Temp as well as console
    log_dir = os.environ.get("APPDATA") or os.environ.get("TEMP") or "."
    log_file = os.path.join(log_dir, "DesktopPet", "desktop_pet.log")
    try:
        os.makedirs(os.path.dirname(log_file), exist_ok=True)
        handlers = [
            logging.StreamHandler(sys.stdout),
            logging.FileHandler(log_file, encoding="utf-8", mode="a")
        ]
    except Exception:
        handlers = [logging.StreamHandler(sys.stdout)]

    logging.basicConfig(
        level=logging.INFO,
        format="[%(asctime)s] [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
        handlers=handlers
    )

    # Global unhandled exception hook to log fatal errors without crash popup loops
    def handle_fatal_exception(exc_type, exc_value, exc_traceback):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_traceback)
            return
        logging.getLogger("DesktopPet").critical(
            "Unhandled fatal exception: %s: %s", exc_type.__name__, exc_value,
            exc_info=(exc_type, exc_value, exc_traceback)
        )

    sys.excepthook = handle_fatal_exception


def main():
    setup_logging()
    logger = logging.getLogger("DesktopPet")

    # Check single-instance lock to prevent infinite execution / error loops
    lock = SingleInstanceLock()
    if lock.already_running:
        logger.info("Another instance of Desktop Pet is already running. Signaled existing instance to toggle open/close. Exiting cleanly.")
        sys.exit(0)

    from core.physics import enable_high_dpi_awareness
    enable_high_dpi_awareness()

    parser = argparse.ArgumentParser(description="Desktop Pet - Virtual Desk Companion")
    parser.add_argument("--config", default="config.json", help="Path to config.json")
    parser.add_argument("--tk", action="store_true", help="Force legacy Tkinter renderer")
    args = parser.parse_args()

    logger.info("Initializing Desktop Pet...")

    try:
        from ui.qt_renderer import PYSIDE6_AVAILABLE

        if PYSIDE6_AVAILABLE and not args.tk:
            import signal
            from PySide6.QtWidgets import QApplication
            from ui.qt_renderer import QtMochiWindow

            signal.signal(signal.SIGINT, signal.SIG_DFL)
            app = QApplication(sys.argv)
            window = QtMochiWindow(config_path=args.config, toggle_event=lock.toggle_event)
            window.show()
            logger.info("Desktop Pet (PySide6) running. Press Alt+Q to toggle or right-click to exit.")
            app.exec()
            window.exit_app()
        else:
            from core.engine import PetEngine

            engine = PetEngine(config_path=args.config, toggle_event=lock.toggle_event)
            logger.info("Desktop Pet (Tkinter) running. Press Ctrl+C, Alt+Q, or right-click to exit.")
            engine.start()
    except KeyboardInterrupt:
        logger.info("Shutdown requested via KeyboardInterrupt.")
    except Exception as e:
        logger.exception("Fatal engine error: %s", e)
    finally:
        lock.release()


if __name__ == "__main__":
    main()
