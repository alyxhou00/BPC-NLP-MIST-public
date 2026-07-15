from PyQt6.QtGui import QColor, QPalette


def build_dark_palette() -> QPalette:
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window,          QColor(45,  45,  45))
    palette.setColor(QPalette.ColorRole.WindowText,      QColor(220, 220, 220))
    palette.setColor(QPalette.ColorRole.Base,            QColor(30,  30,  30))
    palette.setColor(QPalette.ColorRole.AlternateBase,   QColor(50,  50,  50))
    palette.setColor(QPalette.ColorRole.Text,            QColor(220, 220, 220))
    palette.setColor(QPalette.ColorRole.Button,          QColor(60,  60,  60))
    palette.setColor(QPalette.ColorRole.ButtonText,      QColor(220, 220, 220))
    palette.setColor(QPalette.ColorRole.Highlight,       QColor(42,  130, 218))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor(255, 255, 255))
    palette.setColor(QPalette.ColorRole.ToolTipBase,     QColor(45,  45,  45))
    palette.setColor(QPalette.ColorRole.ToolTipText,     QColor(220, 220, 220))
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(130, 130, 130))
    palette.setColor(QPalette.ColorRole.Mid,             QColor(80,  80,  80))
    palette.setColor(QPalette.ColorRole.Dark,            QColor(35,  35,  35))
    palette.setColor(QPalette.ColorRole.Shadow,          QColor(20,  20,  20))
    palette.setColor(QPalette.ColorRole.BrightText,      QColor(255, 80,  80))
    palette.setColor(QPalette.ColorRole.Link,            QColor(100, 170, 255))
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text,
                 QPalette.ColorRole.ButtonText):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor(127, 127, 127))
    palette.setColor(QPalette.ColorGroup.Disabled,
                     QPalette.ColorRole.Highlight,       QColor(80,  80,  80))
    palette.setColor(QPalette.ColorGroup.Disabled,
                     QPalette.ColorRole.HighlightedText, QColor(127, 127, 127))
    return palette


def dark_stylesheet() -> str:
    return (
        "QComboBox { min-height: 26px; }"
        " QLineEdit { min-height: 26px; }"
        " QScrollBar:vertical   { background: #2d2d2d; width:  12px; border: none; }"
        " QScrollBar::handle:vertical   { background: #555; border-radius: 5px;"
        "   min-height: 20px; margin: 1px; }"
        " QScrollBar::handle:vertical:hover { background: #777; }"
        " QScrollBar::add-line:vertical,"
        " QScrollBar::sub-line:vertical   { height: 0; border: none; }"
        " QScrollBar:horizontal { background: #2d2d2d; height: 12px; border: none; }"
        " QScrollBar::handle:horizontal  { background: #555; border-radius: 5px;"
        "   min-width: 20px; margin: 1px; }"
        " QScrollBar::handle:horizontal:hover { background: #777; }"
        " QScrollBar::add-line:horizontal,"
        " QScrollBar::sub-line:horizontal  { width: 0; border: none; }"
        " QToolTip { background: #2d2d2d; color: #dcdcdc; border: 1px solid #555; }"
        " QListView::indicator { border: 1px solid #aaa; border-radius: 2px; }"
        " QListView::indicator:checked {"
        "   background-color: #2a82da; border: 1px solid #2a82da;"
        "   image: url(\"data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg'"
        "     viewBox='0 0 12 12'><polyline points='1,6 5,10 11,2' fill='none'"
        "     stroke='white' stroke-width='2.2' stroke-linecap='round'"
        "     stroke-linejoin='round'/></svg>\"); }"
    )


def light_stylesheet() -> str:
    return "QComboBox { min-height: 26px; } QLineEdit { min-height: 26px; }"
