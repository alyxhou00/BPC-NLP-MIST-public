import sys

from PyQt6.QtCore import QtMsgType, qInstallMessageHandler
from PyQt6.QtGui import QFont, QFontDatabase
from PyQt6.QtWidgets import QApplication

from lo_editor import resources
from lo_editor.main_window import MainWindow
from lo_editor.theme import light_stylesheet


def _qt_message_handler(mode, context, message):
    # Qt warns for every font it tries when a script has no OpenType support
    # (e.g. N'Ko, script 66).  The text still renders via fallback glyphs, so
    # these messages are noise.
    if "OpenType support missing" in message:
        return
    if mode in (QtMsgType.QtDebugMsg, QtMsgType.QtInfoMsg):
        print(message, file=sys.stderr)
    elif mode == QtMsgType.QtWarningMsg:
        print(f"Qt warning: {message}", file=sys.stderr)
    else:
        print(f"Qt error: {message}", file=sys.stderr)


if __name__ == "__main__":
    qInstallMessageHandler(_qt_message_handler)
    app = QApplication(sys.argv)
    app.setStyle("Fusion")   # cross-platform style; respects QPalette on all widgets
    app.setFont(QFont("Segoe UI", 10))

    # print(QFontDatabase.families())
    families = QFontDatabase.families()
    mono_family = "JuliaMono Light" if "JuliaMono Light" in families else "Courier New"
    resources._EDIT_FONT = QFont(mono_family, 11)

    zh_hans_family = next((f for f in resources._ZH_HANS_FONT_CANDIDATES if f in families), None)
    if zh_hans_family is not None:
        resources._ZH_HANS_FONT = QFont(zh_hans_family, 11)

    app.setStyleSheet(light_stylesheet())

    window = MainWindow()
    window.show()
    sys.exit(app.exec())
