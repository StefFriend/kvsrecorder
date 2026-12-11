"""Application entry point."""

from __future__ import annotations

import sys
import warnings


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    warnings.filterwarnings("ignore", category=FutureWarning)

    if "--version" in argv:
        from kvsrecorder import APP_VERSION

        print(APP_VERSION)
        return 0
    if "--self-test" in argv:
        from kvsrecorder import selftest

        i = argv.index("--self-test")
        return selftest.run(argv[i + 1] if len(argv) > i + 1 else None)

    from PyQt6 import QtGui, QtWidgets

    from kvsrecorder import APP_NAME, APP_ORG, APP_VERSION
    from kvsrecorder.paths import bundle_dir
    from kvsrecorder.ui import theme
    from kvsrecorder.ui.main_window import MainWindow

    app = QtWidgets.QApplication(argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(APP_ORG)
    app.setApplicationVersion(APP_VERSION)
    icon = bundle_dir() / "packaging" / "icon.png"
    if icon.is_file():
        app.setWindowIcon(QtGui.QIcon(str(icon)))
    theme.apply(app)

    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
