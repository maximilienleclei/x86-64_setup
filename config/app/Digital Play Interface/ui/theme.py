"""Dark theme stylesheet and source colors."""

import re
from dataclasses import dataclass

SIDEBAR_ICON_SIZE = 24  # Logical px of game icons in the sidebar

# Color palette (grey theme)
BACKGROUND = "#1a1a1a"
BACKGROUND_LIGHT = "#2d2d2d"
BACKGROUND_HOVER = "#383838"
BACKGROUND_SELECTED = "#585858"
BACKGROUND_SELECTED_UNFOCUSED = "#404040"
TEXT = "#e0e0e0"
TEXT_SECONDARY = "#909090"
# A game not on this machine but on another one's Home or drive, both greyed and darker than the white: yellow
# on a machine SSH reaches over the direct cable (fast to copy here), dark orange on one over the tailnet
TEXT_ELSEWHERE_CABLE = "#ab9c5e"
TEXT_ELSEWHERE_SSH = "#a8764e"
ACCENT = "#a0a0a0"
BORDER = "#383838"

# Each storage's colour (play.scan.STORAGES labels, in their order): a drive's row in the storage panel, its
# oval in the sidebar. "main" and "proton": the layout before's Home rows
STORAGE_COLORS = {
    "main": "#c83232",  # Red
    "proton": "#4a78e8",  # Blue
    "nvme": "#4a78e8",  # Blue (NVMe_SSD_1000GB)
    "ssd480": "#8b1a1a",  # Dark red
    "ssd240": "#e03c3c",  # Red
    "hdd": "#1e6b28",   # Dark green (SATA_HDD_8000GB)
    "ehdd": "#5a5a5a",  # Dark grey (USB_HDD_2000GB)
    "essd": "#e0892c",  # Orange (USB_SSD_900GB)
}

# Each machine's Home in the storage panel (play.devices: every machine's places): its name and space bar.
# None of the drives' STORAGE_COLORS but "main" and "proton" (the layout before's Home rows, never beside these)
HOST_COLORS = {
    "deck": "#9b5ad2",     # Purple
    "desktop": "#ffffff",  # White
    "legion": "#000000",   # Black
    "macbook": "#9a9a9a",  # Grey
}


# Around the sidebar's ovals (ui/widget/game_row.py): black and dark grey on the dark background, white and
# grey beside the text, all stand out
OUTLINE = "#c8c8c8"


def host_color(host: str) -> str:
    """A machine's colour (one not listed: the text's)."""
    return HOST_COLORS.get(host, TEXT)


# The sidebar's ovals (ui/widget/game_row.py): where a game is, on any machine, as the storage panel's rows:
# in a row: the machines' Homes ("home:<host>"), then the drives (their storage label)
HOME_SLOTS = [f"home:{host}" for host in HOST_COLORS]
DRIVE_SLOTS = [label for label in STORAGE_COLORS if label not in ("main", "proton")]
HOME_LABELS = ("main", "proton")  # Storage labels that are a machine's Home (today's layout: "proton")


def home_slot(host: str) -> str:
    return f"home:{host}"


def slot_color(slot: str) -> str:
    return host_color(slot.removeprefix("home:")) if slot.startswith("home:") else STORAGE_COLORS.get(slot, TEXT)


# Each player's colour, P1 first (its label above Play: ui/widget/controller_stage.py): Smash Bros. Ultimate's
# eight, then eight more apart from them; P17 starts over
PLAYER_COLORS = (
    "#e8312f", "#2f7de8", "#f2c21b", "#2fb84a", "#f28a1b", "#2fc8d8", "#f06bb0", "#8e5bd8",  # Smash's
    "#8e1f2f", "#24358f", "#9bd12a", "#8a5a2e", "#c4248f", "#138a7e", "#8c929c", "#d9b77e",
)

# Button colors (matching old detail_buttons.py)
PLAY_BUTTON_GREEN = "#2e7d32"
PLAY_BUTTON_GREEN_HOVER = "#388e3c"
# Play reading Download (a Steam game that is nowhere): Steam's blue
INSTALL_BUTTON_BLUE = "#1a7fd4"
INSTALL_BUTTON_BLUE_HOVER = "#5cb2ff"  # Hovered or d-padded onto: clearly lighter than INSTALL_BUTTON_BLUE
# The wifi button under Play (play/online.py): online / offline
ONLINE_GREEN = "#4caf50"
OFFLINE_RED = "#e53935"
# The Proton button beside it (play/proton.py): the game put back on an earlier build / it closed right after starting
PROTON_PUT_BACK = "#ff9800"
PROTON_FAILED = "#ffeb3b"
PROTON_OFF = "#505050"  # Nothing to choose
PROTON_TIPS = "#5cb2ff"  # Its dot: players suggest something
SETUP_BUTTON_GREY = "#4a4a4a"
SETUP_BUTTON_GREY_HOVER = "#5a5a5a"

# Play button styles
PLAY_BTN_STYLE = f"""
    QPushButton {{
        background-color: {PLAY_BUTTON_GREEN};
        color: white;
        border: none;
        border-radius: 4px;
        padding: 6px 12px;
        font-size: 11px;
        font-weight: bold;
    }}
    QPushButton:hover {{
        background-color: {PLAY_BUTTON_GREEN_HOVER};
    }}
"""

INSTALL_BTN_STYLE = PLAY_BTN_STYLE.replace(PLAY_BUTTON_GREEN_HOVER, INSTALL_BUTTON_BLUE_HOVER).replace(
    PLAY_BUTTON_GREEN, INSTALL_BUTTON_BLUE)
# Download with controller/keyboard focus: its hover colour (no animated glow, unlike Play)
INSTALL_BTN_STYLE_FOCUSED = INSTALL_BTN_STYLE.replace(
    f"background-color: {INSTALL_BUTTON_BLUE};", f"background-color: {INSTALL_BUTTON_BLUE_HOVER};", 1)

# The Play button while Download's buttons cover it (download_label.DownloadLabel paints them): no background of its own
DOWNLOAD_HOST_STYLE = INSTALL_BTN_STYLE.replace(f"background-color: {INSTALL_BUTTON_BLUE_HOVER};", "background-color: transparent;").replace(
    f"background-color: {INSTALL_BUTTON_BLUE};", "background-color: transparent;")

# Play reading Delete (a storage row with the game selected): red; Confirm (pressed once) brighter
DELETE_BUTTON_RED = "#8b1c1c"
DELETE_BUTTON_RED_HOVER = "#a32424"
DELETE_BUTTON_CONFIRM = "#c62828"
DELETE_BTN_STYLE = PLAY_BTN_STYLE.replace(PLAY_BUTTON_GREEN_HOVER, DELETE_BUTTON_RED_HOVER).replace(
    PLAY_BUTTON_GREEN, DELETE_BUTTON_RED)
DELETE_BTN_STYLE_FOCUSED = DELETE_BTN_STYLE.replace(
    f"background-color: {DELETE_BUTTON_RED};", f"background-color: {DELETE_BUTTON_RED_HOVER};", 1)
DELETE_BTN_STYLE_CONFIRM = PLAY_BTN_STYLE.replace(PLAY_BUTTON_GREEN_HOVER, DELETE_BUTTON_CONFIRM).replace(
    PLAY_BUTTON_GREEN, DELETE_BUTTON_CONFIRM)

PLAY_BTN_STYLE_DISABLED = f"""
    QPushButton {{
        background-color: {SETUP_BUTTON_GREY};
        color: #666666;
        border: none;
        border-radius: 4px;
        padding: 6px 12px;
        font-size: 11px;
        font-weight: bold;
    }}
    QPushButton:disabled {{
        background-color: {SETUP_BUTTON_GREY};
        color: #666666;
    }}
"""

# Secondary button style (semi-transparent for overlay on hero)
# A grey button hovered or d-padded onto: clearly lighter than its rgba(45, 45, 45, 0.8)
SECONDARY_LIT = "rgba(100, 100, 100, 0.95)"

SECONDARY_BTN_STYLE = f"""
    QPushButton {{
        background-color: rgba(45, 45, 45, 0.8);
        color: {TEXT};
        border: none;
        border-radius: 4px;
        padding: 6px 12px;
        font-size: 11px;
    }}
    QPushButton:hover {{
        background-color: {SECONDARY_LIT};
    }}
    QPushButton:disabled {{
        background-color: rgba(45, 45, 45, 0.5);
        color: #606060;
    }}
"""


SECONDARY_BTN_STYLE_FOCUSED = f"""
    QPushButton {{
        background-color: {SECONDARY_LIT};
        color: {TEXT}; border: none; border-radius: 4px;
        padding: 6px 12px; font-size: 11px;
    }}
    QPushButton:disabled {{
        background-color: rgba(64, 64, 64, 0.6);
        color: #707070;
    }}
"""


# The blue of a syncing Proton Drive (backup table header) and of the Playing button
SYNC_BLUE = "#1e64b4"

# Play while its game is running (disabled: it can't be started twice)
PLAY_BTN_STYLE_RUNNING = f"""
    QPushButton, QPushButton:disabled {{
        background-color: {SYNC_BLUE};
        color: white;
        border: none;
        border-radius: 4px;
        padding: 6px 12px;
        font-size: 11px;
        font-weight: bold;
    }}
"""


def set_style(widget, style: str):
    """widget.setStyleSheet(style), unless that's its style already: Qt works out
    a widget's whole look again on every setStyleSheet, even with the same text.
    Use this wherever a style is (re)applied on events (focus, hover, new game)."""
    if widget.styleSheet() != style:
        widget.setStyleSheet(style)


def get_play_button_style(configured: bool, install: bool = False) -> str:
    """install: Play reads Download (blue, not green)."""
    if not configured:
        return PLAY_BTN_STYLE_DISABLED
    return INSTALL_BTN_STYLE if install else PLAY_BTN_STYLE


# Source metadata. Names: what's ranked, as the media ranking bookmarks name it (config/service/media_ranking),
# then | and the site
@dataclass
class Source:
    source_id: str
    name: str
    color: str


SOURCES: dict[str, Source] = {
    "backloggd_avg_rating": Source("backloggd_avg_rating", "μ rating | Backloggd", "#FF6B6B"),
    "backloggd_num_plays": Source("backloggd_num_plays", "# plays | Backloggd", "#FF8E8E"),
    "gamalytic_copies_sold": Source("gamalytic_copies_sold", "# sales | Gamalytic", "#4ECDC4"),
    "gamalytic_revenue": Source("gamalytic_revenue", "revenue | Gamalytic", "#45B7AA"),
    "grouvee_custom_top": Source("grouvee_custom_top", "f(μ rating,# ratings) | Grouvee", "#9B59B6"),
    "hltb_num_completions": Source("hltb_num_completions", "# completions | HLTB", "#3498DB"),
    "hltb_num_reviews": Source("hltb_num_reviews", "# ratings | HLTB", "#5DADE2"),
    "hltb_avg_rating": Source("hltb_avg_rating", "μ rating | HLTB", "#2980B9"),
    "steamdb_avg_rating": Source("steamdb_avg_rating", "μ rating | SteamDB", "#F39C12"),
    "steamdb_num_reviews": Source("steamdb_num_reviews", "# ratings | SteamDB", "#E67E22"),
    "steamdb_peak_players": Source("steamdb_peak_players", "# peak players | SteamDB", "#D35400"),
    "steam250_custom_top": Source("steam250_custom_top", "f(μ rating,# ratings) | Steam250", "#2ECC71"),
    "steam250_num_reviews": Source("steam250_num_reviews", "# ratings | Steam250", "#27AE60"),
    "steam_custom_popular": Source("steam_custom_popular", "popular free-to-play | Steam", "#1ABC9C"),
    "wikipedia_copies_sold": Source("wikipedia_copies_sold", "# sales (titles) | Wikipedia", "#E74C3C"),
    "wikipedia_franchise_sales": Source("wikipedia_franchise_sales", "# sales (franchise) | Wikipedia", "#C0392B"),
}


def get_source(source_id: str) -> Source:
    if source_id in SOURCES:
        return SOURCES[source_id]
    return Source(source_id, source_id.replace("_", " ").title(), "#888888")


def get_source_color(source_id: str) -> str:
    return get_source(source_id).color


def get_source_name(source_id: str) -> str:
    return get_source(source_id).name


def shown_name(name: str) -> str:
    """A source's name as the rank table shows it: a space after each
    comma, its words capitalized ("f(μ rating,# ratings) | Grouvee" -> "f(μ Rating, # Ratings) | Grouvee";
    f and μ stay symbols)."""
    name = re.sub(r",(?! )", ", ", name)
    return re.sub(r"\b([a-z])(?=[a-z])", lambda m: m.group(1).upper(), name)


def get_shown_source_name(source_id: str) -> str:
    return shown_name(get_source_name(source_id))


# Same font as Konsole: its profile sets none, so it uses Plasma's default
# fixed-width font, Hack
FONT_FAMILY = "Hack"

# Stylesheet (uses color constants above)
DARK_THEME = f"""
QWidget {{
    background-color: {BACKGROUND};
    color: {TEXT};
    font-family: "{FONT_FAMILY}", monospace;
    font-size: 11px;
}}

QMainWindow {{
    background-color: {BACKGROUND};
}}

QLabel {{
    color: {TEXT};
    background-color: transparent;
}}

QScrollArea {{
    background-color: {BACKGROUND};
    border: none;
}}

QScrollArea > QWidget > QWidget {{
    background-color: {BACKGROUND};
}}

QScrollBar:vertical {{
    background-color: {BACKGROUND};
    width: 12px;
    border: none;
}}

QScrollBar::handle:vertical {{
    background-color: {BACKGROUND_LIGHT};
    border-radius: 6px;
    min-height: 30px;
    margin: 2px;
}}

QScrollBar::handle:vertical:hover {{
    background-color: {BACKGROUND_HOVER};
}}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0;
}}

QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: none;
}}

QScrollBar:horizontal {{
    background-color: {BACKGROUND};
    height: 12px;
    border: none;
}}

QScrollBar::handle:horizontal {{
    background-color: {BACKGROUND_LIGHT};
    border-radius: 6px;
    min-width: 30px;
    margin: 2px;
}}

QScrollBar::handle:horizontal:hover {{
    background-color: {BACKGROUND_HOVER};
}}

QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
    width: 0;
}}

QPushButton {{
    background-color: {BACKGROUND_HOVER};
    color: {TEXT};
    border: none;
    padding: 4px 8px;
    border-radius: 4px;
    font-size: 11px;
}}

QPushButton:hover {{
    background-color: {BACKGROUND_SELECTED};
}}

QPushButton:pressed {{
    background-color: {BACKGROUND_LIGHT};
}}

QPushButton:disabled {{
    background-color: {BACKGROUND_LIGHT};
    color: {TEXT_SECONDARY};
}}

QLineEdit {{
    background-color: {BACKGROUND_LIGHT};
    color: {TEXT};
    border: 1px solid {BORDER};
    border-radius: 4px;
    padding: 8px 12px;
    font-size: 12px;
}}

QLineEdit:focus {{
    background-color: {BACKGROUND_HOVER};
}}

QLineEdit::placeholder {{
    color: {TEXT_SECONDARY};
}}

QComboBox {{
    combobox-popup: 0;
    background-color: {BACKGROUND_LIGHT};
    color: {TEXT};
    border: 1px solid {BORDER};
    padding: 8px;
    border-radius: 4px;
}}

QComboBox::drop-down {{
    border: none;
    width: 24px;
}}

QComboBox::down-arrow {{
    image: none;
    width: 8px;
    height: 5px;
    margin-right: 8px;
}}

QComboBox QAbstractItemView {{
    background-color: {BACKGROUND_LIGHT};
    color: {TEXT};
    selection-background-color: {BACKGROUND_SELECTED};
}}

QListWidget {{
    background-color: {BACKGROUND};
    border: none;
    outline: none;
}}

QListWidget::item {{
    padding: 8px 12px;
    border: none;
    color: {TEXT};
}}

QListWidget::item:hover {{
    background-color: {BACKGROUND_LIGHT};
}}

QListWidget::item:selected {{
    background-color: {BACKGROUND_SELECTED};
    color: {TEXT};
}}

QTableWidget {{
    background-color: {BACKGROUND};
    border: none;
    gridline-color: {BORDER};
    outline: none;
}}

QTableWidget::item {{
    padding: 6px;
    border: none;
}}

QTableWidget::item:selected {{
    background-color: {BACKGROUND_SELECTED};
}}

QHeaderView::section {{
    background-color: {BACKGROUND_LIGHT};
    color: {TEXT};
    padding: 8px;
    border: none;
    border-bottom: 1px solid {BORDER};
    font-weight: bold;
}}

QMenu {{
    background-color: {BACKGROUND_LIGHT};
    color: {TEXT};
    border: 1px solid {BORDER};
}}

QMenu::item {{
    padding: 8px 24px;
}}

QMenu::item:selected {{
    background-color: {BACKGROUND_HOVER};
}}

QDialog {{
    background-color: {BACKGROUND};
}}

QCheckBox {{
    spacing: 8px;
}}

QCheckBox::indicator {{
    width: 18px;
    height: 18px;
    border: 1px solid {BORDER};
    border-radius: 3px;
    background-color: {BACKGROUND_LIGHT};
}}

QCheckBox::indicator:checked {{
    background-color: {BACKGROUND_SELECTED};
}}

QProgressBar {{
    background-color: {BACKGROUND_LIGHT};
    border: none;
    border-radius: 4px;
    text-align: center;
}}

QProgressBar::chunk {{
    background-color: {ACCENT};
    border-radius: 4px;
}}

QToolTip {{
    background-color: {BACKGROUND_LIGHT};
    color: {TEXT};
    border: 1px solid {BORDER};
    padding: 4px;
}}

QSplitter::handle {{
    background-color: {BORDER};
}}

QSplitter::handle:horizontal {{
    width: 2px;
}}

QSplitter::handle:vertical {{
    height: 2px;
}}
"""


def _create_combo_arrow() -> str:
    """Create a small arrow PNG for QComboBox and return its path."""
    from pathlib import Path
    from PyQt6.QtGui import QPixmap, QPainter, QColor, QPolygonF
    from PyQt6.QtCore import QPointF, Qt

    path = Path(__file__).parent / "asset" / "combo_arrow.png"
    if path.exists():
        return str(path)  # Not written again on every start (it's in Proton Drive and in git)
    path.parent.mkdir(exist_ok=True)
    pixmap = QPixmap(8, 5)
    pixmap.fill(QColor(0, 0, 0, 0))
    with QPainter(pixmap) as painter:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(TEXT))
        triangle = QPolygonF([QPointF(0, 0), QPointF(8, 0), QPointF(4, 5)])
        painter.drawPolygon(triangle)
    pixmap.save(str(path))
    return str(path)


def apply_theme(app):
    """Apply the dark theme to the application."""
    from PyQt6.QtGui import QPalette, QColor

    # Also for text painted outside the stylesheet (e.g. custom-drawn rows)
    font = app.font()
    font.setFamily(FONT_FAMILY)
    app.setFont(font)

    # Force a dark palette so widgets that fall through the stylesheet
    # (alternating row colors, icon themes, etc.) still render dark.
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(BACKGROUND))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Base, QColor(BACKGROUND))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(BACKGROUND_LIGHT))
    palette.setColor(QPalette.ColorRole.Text, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Button, QColor(BACKGROUND_HOVER))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(BACKGROUND_SELECTED))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(BACKGROUND_LIGHT))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(TEXT_SECONDARY))
    app.setPalette(palette)

    arrow_path = _create_combo_arrow()
    stylesheet = DARK_THEME.replace(
        "image: none;",
        f"image: url({arrow_path});"
    )
    app.setStyleSheet(stylesheet)
