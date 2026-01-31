"""Dark grey theme for the launcher."""

# Grey color palette
STEAM_DARK_BG = "#1a1a1a"           # Main background
STEAM_DARK_BG_LIGHT = "#2d2d2d"     # Lighter panels
STEAM_DARK_BG_HOVER = "#383838"     # Hover state
STEAM_DARK_BG_SELECTED = "#585858"  # Selected state (focused)
STEAM_DARK_BG_SELECTED_DIM = "#404040"  # Selected state (unfocused/dimmed)
STEAM_TEXT = "#e0e0e0"              # Primary text
STEAM_TEXT_DIM = "#909090"          # Secondary text
STEAM_ACCENT = "#a0a0a0"            # Accent grey
STEAM_BORDER = "#383838"            # Border color

# Widget dimensions
COVER_WIDTH = 150
COVER_HEIGHT = 225
DOT_SIZE = 10
DOT_SPACING = 4


def get_dark_stylesheet() -> str:
    """Get the Steam dark theme stylesheet."""
    return f"""
        /* Main window */
        QMainWindow {{
            background-color: {STEAM_DARK_BG};
        }}

        /* General widget styling */
        QWidget {{
            background-color: {STEAM_DARK_BG};
            color: {STEAM_TEXT};
            font-family: Arial, sans-serif;
            font-size: 13px;
        }}

        /* Labels */
        QLabel {{
            color: {STEAM_TEXT};
            background-color: transparent;
        }}

        /* Line edits (search box) */
        QLineEdit {{
            background-color: {STEAM_DARK_BG_LIGHT};
            color: {STEAM_TEXT};
            border: 1px solid {STEAM_BORDER};
            border-radius: 4px;
            padding: 8px 12px;
            font-size: 14px;
        }}

        QLineEdit:focus {{
            border-color: {STEAM_ACCENT};
        }}

        QLineEdit::placeholder {{
            color: {STEAM_TEXT_DIM};
        }}

        /* Scroll areas */
        QScrollArea {{
            background-color: {STEAM_DARK_BG};
            border: none;
        }}

        QScrollArea > QWidget > QWidget {{
            background-color: {STEAM_DARK_BG};
        }}

        /* Scrollbars */
        QScrollBar:vertical {{
            background-color: {STEAM_DARK_BG};
            width: 12px;
            border: none;
        }}

        QScrollBar::handle:vertical {{
            background-color: {STEAM_DARK_BG_LIGHT};
            border-radius: 6px;
            min-height: 30px;
            margin: 2px;
        }}

        QScrollBar::handle:vertical:hover {{
            background-color: {STEAM_DARK_BG_HOVER};
        }}

        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
            height: 0px;
        }}

        QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
            background: none;
        }}

        QScrollBar:horizontal {{
            background-color: {STEAM_DARK_BG};
            height: 12px;
            border: none;
        }}

        QScrollBar::handle:horizontal {{
            background-color: {STEAM_DARK_BG_LIGHT};
            border-radius: 6px;
            min-width: 30px;
            margin: 2px;
        }}

        QScrollBar::handle:horizontal:hover {{
            background-color: {STEAM_DARK_BG_HOVER};
        }}

        QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
            width: 0px;
        }}

        /* List widgets (sidebar) */
        QListWidget {{
            background-color: {STEAM_DARK_BG};
            border: none;
            outline: none;
        }}

        QListWidget::item {{
            padding: 8px 12px;
            border: none;
            color: {STEAM_TEXT};
        }}

        QListWidget::item:hover {{
            background-color: {STEAM_DARK_BG_LIGHT};
        }}

        QListWidget::item:selected {{
            background-color: {STEAM_DARK_BG_SELECTED};
            color: {STEAM_TEXT};
        }}

        /* Table widgets (rankings) */
        QTableWidget {{
            background-color: {STEAM_DARK_BG};
            border: none;
            gridline-color: {STEAM_BORDER};
            outline: none;
        }}

        QTableWidget::item {{
            padding: 6px;
            border: none;
            color: {STEAM_TEXT};
        }}

        QTableWidget::item:selected {{
            background-color: {STEAM_DARK_BG_SELECTED};
        }}

        QHeaderView::section {{
            background-color: {STEAM_DARK_BG_LIGHT};
            color: {STEAM_TEXT};
            padding: 8px;
            border: none;
            border-bottom: 1px solid {STEAM_BORDER};
            font-weight: bold;
        }}

        /* Splitters */
        QSplitter::handle {{
            background-color: {STEAM_BORDER};
        }}

        QSplitter::handle:horizontal {{
            width: 2px;
        }}

        QSplitter::handle:vertical {{
            height: 2px;
        }}

        /* Frame panels */
        QFrame#sidebar_frame {{
            background-color: {STEAM_DARK_BG};
            border-right: 1px solid {STEAM_BORDER};
        }}

        QFrame#detail_frame {{
            background-color: {STEAM_DARK_BG};
            border-left: 1px solid {STEAM_BORDER};
        }}

        QFrame#grid_frame {{
            background-color: {STEAM_DARK_BG};
        }}
    """
