from PyQt6.QtGui import QFont

# Overwritten in __main__ once QApplication + QFontDatabase are available.
_EDIT_FONT = QFont("Courier New", 11)

# Simplified-Chinese-capable font, in family-preference order. Populated in
# __main__ once QFontDatabase is available. Needed because on a Traditional-
# Chinese system locale, the default CJK font fallback renders Han-unified
# characters with Traditional-Chinese glyph shapes, which looks wrong/confusing
# when reviewing `zh` (Simplified) localized/translated content.
_ZH_HANS_FONT_CANDIDATES = ["Microsoft YaHei", "Noto Sans SC", "Source Han Sans SC", "SimSun", "NSimSun"]
_ZH_HANS_FONT: QFont | None = None


def font_for_lang(lang_code: str | None) -> QFont:
    """Return the editor font to use for content localized/translated to `lang_code`."""
    if lang_code == "zh" and _ZH_HANS_FONT is not None:
        return _ZH_HANS_FONT
    return _EDIT_FONT
