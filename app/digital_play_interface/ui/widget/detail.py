"""Game detail panel with hero, rankings, and action buttons."""

from PyQt6.QtCore import Qt, pyqtSignal, QSize, QPoint, QEvent, QObject, QTimer
from PyQt6.QtGui import QPixmap, QIcon, QPainter, QColor
from PyQt6.QtSvg import QSvgRenderer
from PyQt6.QtWidgets import (
    QScrollArea, QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel,
    QToolTip, QSpacerItem, QSizePolicy, QGridLayout,
)

from art.util import get_logo_position, set_logo_position
from library import Game
from ..theme import (
    TEXT, TEXT_SECONDARY, SECONDARY_BTN_STYLE, get_play_button_style,
    SECONDARY_BTN_STYLE_FOCUSED, PLAY_BTN_STYLE_RUNNING,
)
from .hero import (
    HeroBackdrop, HeroBackgroundWidget, ContentOverlayWidget, LogoLayer,
    HERO_CLEAR_HEIGHT, HERO_CONTENT_FROM_BOTTOM,
)
from .rank_table import RankingsTable
from .ludusavi_status import BackupSection, LudusaviStatus
from .play_glow import PlayButtonGlow
from .info_table import InfoTable
from .storage_panel import StoragePanel
from save.dropbox import SyncStatus
from play.emulator import uses_setup


# Spacing between action buttons, and between the button group / backup / rank table
BUTTON_SPACING = 6
BLOCK_SPACING = 6  # Between the buttons, the backup table and the rank table

_ICON_PX = 64
_ICON_COLOR = "#e0e0e0"

# Lucide Icons (ISC license) - stroke-based SVGs
_SVG_PLAY = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
    'fill="{c}" stroke="none">'
    '<path d="M5 5a2 2 0 0 1 3.008-1.728l11.997 6.998a2 2 0 0 1 '
    '.003 3.458l-12 7A2 2 0 0 1 5 19z"/></svg>'
)

_SVG_SETTINGS = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
    'fill="{c}" stroke="none">'
    '<path fill-rule="evenodd" d="M9.671 4.136a2.34 2.34 0 0 1 4.659 0 2.34 2.34 0 0 0 '
    '3.319 1.915 2.34 2.34 0 0 1 2.33 4.033 2.34 2.34 0 0 0 0 3.831 '
    '2.34 2.34 0 0 1-2.33 4.033 2.34 2.34 0 0 0-3.319 1.915 2.34 '
    '2.34 0 0 1-4.659 0 2.34 2.34 0 0 0-3.32-1.915 2.34 2.34 0 0 '
    '1-2.33-4.033 2.34 2.34 0 0 0 0-3.831A2.34 2.34 0 0 1 6.35 '
    '6.051a2.34 2.34 0 0 0 3.319-1.915z'
    'M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6z"/></svg>'
)

_SVG_PAINTBRUSH = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
    'fill="none" stroke="{c}" stroke-width="2" '
    'stroke-linecap="round" stroke-linejoin="round">'
    '<path d="m14.622 17.897-10.68-2.913"/>'
    '<path d="M18.376 2.622a1 1 0 1 1 3.002 3.002L17.36 9.643a.5.5 '
    '0 0 0 0 .707l.944.944a2.41 2.41 0 0 1 0 3.408l-.944.944a.5.5 '
    '0 0 1-.707 0L8.354 7.348a.5.5 0 0 1 0-.707l.944-.944a2.41 '
    '2.41 0 0 1 3.408 0l.944.944a.5.5 0 0 0 .707 0z"/>'
    '<path d="M9 8c-1.804 2.71-3.97 3.46-6.583 3.948a.507.507 0 0 '
    '0-.302.819l7.32 8.883a1 1 0 0 0 1.185.204C12.735 20.405 16 '
    '16.792 16 15"/></svg>'
)

_SVG_CHEVRON_LEFT = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
    'fill="none" stroke="{c}" stroke-width="2" '
    'stroke-linecap="round" stroke-linejoin="round">'
    '<path d="m15 18-6-6 6-6"/></svg>'
)

_SVG_CHEVRON_RIGHT = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
    'fill="none" stroke="{c}" stroke-width="2" '
    'stroke-linecap="round" stroke-linejoin="round">'
    '<path d="m9 18 6-6-6-6"/></svg>'
)


def _svg_to_icon(svg_template: str) -> QIcon:
    """Render an SVG template string to a QIcon at _ICON_PX resolution."""
    svg_bytes = svg_template.format(c=_ICON_COLOR).encode()
    renderer = QSvgRenderer(svg_bytes)
    pixmap = QPixmap(_ICON_PX, _ICON_PX)
    pixmap.fill(QColor(0, 0, 0, 0))
    with QPainter(pixmap) as p:
        renderer.render(p)
    return QIcon(pixmap)



# Height the buttons and tables need below the hero: what they get in the
# 1280x720 reference layout (ScaledHost) under a standard 1920x620 hero
CONTENT_HEIGHT = 720 - round(1280 * 620 / 1920)

class _HoverFilter(QObject):
    """Calls back with True/False when the mouse enters/leaves the watched widget.
    (GameDetail is a QScrollArea, whose own eventFilter Qt uses internally.)"""

    def __init__(self, callback, parent=None):
        super().__init__(parent)
        self._callback = callback

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Enter:
            self._callback(True)
        elif event.type() == QEvent.Type.Leave:
            self._callback(False)
        return False


class GameDetail(QScrollArea):
    """Right panel showing game details."""

    change_cover_requested = pyqtSignal(Game)
    go_to_game_requested = pyqtSignal(Game)  # Previous/Next Title (games.tsv Follows)
    play_requested = pyqtSignal(Game)
    setup_requested = pyqtSignal(Game)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.current_game: Game | None = None
        self._backdrop: HeroBackdrop | None = None
        self._game_playable = False
        self._game_running = False  # This game is being played (Play reads "Playing")

        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        # Never scroll the panel itself; the rank table scrolls internally
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self.container = HeroBackgroundWidget()
        self.setWidget(self.container)
        self.logo_layer: LogoLayer | None = None  # Created with the backdrop (set_backdrop)

        # Transparent so the window-wide hero backdrop shows through
        self.setStyleSheet(
            "GameDetail, GameDetail > QWidget, HeroBackgroundWidget, "
            "QScrollBar:vertical { background: transparent; }"
        )
        self.viewport().setAutoFillBackground(False)
        self.verticalScrollBar().valueChanged.connect(self._on_scrolled)

        self._setup_layout()

    def _on_logo_position_changed(self, position: dict):
        if self.current_game:
            set_logo_position(self.current_game.normalized_title, position)

    def _setup_layout(self):
        main_layout = QVBoxLayout(self.container)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # Space for hero (resized to keep content near the hero's bottom)
        self._hero_spacer = QSpacerItem(0, HERO_CLEAR_HEIGHT, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        main_layout.addSpacerItem(self._hero_spacer)
        self._main_layout = main_layout

        # Content overlay
        self.content_overlay = ContentOverlayWidget()
        main_layout.addWidget(self.content_overlay, 1)

        content_layout = QVBoxLayout(self.content_overlay)
        content_layout.setContentsMargins(16, 16, 4, 16)  # Right: table gutter adds 12
        content_layout.setSpacing(12)

        # Title label (fallback when no logo available)
        self.title_label = QLabel()
        self.title_label.setStyleSheet(f"color: {TEXT}; font-size: 24px; font-weight: bold;")
        self.title_label.setWordWrap(True)
        self.title_label.hide()  # Hidden by default - logo shown in hero instead
        content_layout.addWidget(self.title_label)

        # Buttons
        btn_row = QHBoxLayout()
        btn_row.setSpacing(BUTTON_SPACING)

        self.play_btn = QPushButton("Play")
        self.play_btn.setIconSize(QSize(16, 16))
        self.play_btn.setIcon(_svg_to_icon(_SVG_PLAY))
        self.play_btn.clicked.connect(self._on_play_clicked)
        self.play_btn.setEnabled(False)
        self.play_btn.setStyleSheet(get_play_button_style(False))
        self.play_btn.hide()
        self._play_glow = PlayButtonGlow(self.play_btn)  # Animated highlight when focused or hovered
        self._play_hovered = False
        self._play_hover_filter = _HoverFilter(self._on_play_hover, self)
        self.play_btn.installEventFilter(self._play_hover_filter)
        btn_row.addWidget(self.play_btn)

        self.setup_btn = QPushButton("Setup")
        self.setup_btn.setIconSize(QSize(16, 16))
        self.setup_btn.setIcon(_svg_to_icon(_SVG_SETTINGS))
        self.setup_btn.setStyleSheet(SECONDARY_BTN_STYLE)
        self.setup_btn.clicked.connect(self._on_setup_clicked)
        self.setup_btn.hide()
        btn_row.addWidget(self.setup_btn)

        self.change_cover_btn = QPushButton("Change Art")
        self.change_cover_btn.setIconSize(QSize(16, 16))
        self.change_cover_btn.setIcon(_svg_to_icon(_SVG_PAINTBRUSH))
        self.change_cover_btn.setStyleSheet(SECONDARY_BTN_STYLE)
        self.change_cover_btn.clicked.connect(self._on_change_cover_clicked)
        self.change_cover_btn.hide()
        btn_row.addWidget(self.change_cover_btn)
        btn_row.addStretch()

        # Series navigation (games.tsv Follows column), on a second row under the buttons
        series_row = QHBoxLayout()
        series_row.setSpacing(BUTTON_SPACING)
        self.prev_title_btn = QPushButton("Previous Title")
        self.prev_title_btn.setIconSize(QSize(16, 16))
        self.prev_title_btn.setIcon(_svg_to_icon(_SVG_CHEVRON_LEFT))
        self.prev_title_btn.setStyleSheet(SECONDARY_BTN_STYLE)
        self.prev_title_btn.clicked.connect(self._on_prev_title_clicked)
        self.prev_title_btn.hide()
        series_row.addWidget(self.prev_title_btn)

        self.next_title_btn = QPushButton("Next Title")
        self.next_title_btn.setIconSize(QSize(16, 16))
        self.next_title_btn.setIcon(_svg_to_icon(_SVG_CHEVRON_RIGHT))
        self.next_title_btn.setLayoutDirection(Qt.LayoutDirection.RightToLeft)  # Chevron on the right
        self.next_title_btn.setStyleSheet(SECONDARY_BTN_STYLE)
        self.next_title_btn.clicked.connect(self._on_next_title_clicked)
        self.next_title_btn.hide()
        series_row.addWidget(self.next_title_btn)
        series_row.addStretch()

        # Play/Setup/Change Art equally wide, as wide as the widest icon and text
        # (no gaps to spare in a 1280px-wide window with the monospace font);
        # Previous/Next Title split that row's span between them
        main_row = (self.play_btn, self.setup_btn, self.change_cover_btn)
        series = (self.prev_title_btn, self.next_title_btn)
        for btn in main_row + series:
            btn.ensurePolished()
        width = max(btn.sizeHint().width() for btn in main_row)
        for btn in main_row:
            btn.setFixedWidth(width)
        span = len(main_row) * width + (len(main_row) - 1) * BUTTON_SPACING
        series_width = max(
            (span - BUTTON_SPACING) // 2,
            max(btn.sizeHint().width() for btn in series),
        )
        self.prev_title_btn.setFixedWidth(series_width)
        # Odd span: Next Title takes the extra pixel, so both rows end level
        self.next_title_btn.setFixedWidth(max(span - BUTTON_SPACING - series_width, series_width))

        # Storage: locations table + its buttons, under the series row,
        # as wide as the button rows
        self.storage_panel = StoragePanel(span)
        self.storage_panel.hide()



        # Controller focus (see "controller button focus" below)
        self._window_buttons: list[QPushButton] = []  # Minimize/fullscreen/close, added by the window
        # Buttons living outside this panel: btn -> (style, focused_style)
        self._extra_button_styles: dict[QPushButton, tuple[str, str]] = {}
        self._focused_btn: QPushButton | None = self.play_btn
        self._last_main_btn: QPushButton = self.play_btn
        self._buttons_active = False  # Detail panel has controller focus
        self._table_return_btn: QPushButton | None = None  # Where Left from the backup table goes

        # Rankings
        self.rankings_table = RankingsTable()
        # One row, always this layout (sized to fit a 1280px-wide window next to the
        # sidebar): buttons on the left, the backup table centered, the rank table
        # far right, all three tops level with Play/Setup/Change Art.
        # Previous/Next Title sit under the buttons.
        # A gutter right of each table is given up to its scrollbar when the
        # table scrolls, so its columns never move.
        # The Dropbox sync status is the backup table's border colour.
        self.backup_section = BackupSection()
        # Table titles as tall as the buttons beside them
        for table in (self.backup_section, self.rankings_table, self.storage_panel):
            table.set_header_height(self.setup_btn.sizeHint().height())
        self._gutters: dict[InfoTable, QSpacerItem] = {}
        self._table_boxes: dict[InfoTable, QHBoxLayout] = {}
        for table in (self.backup_section, self.rankings_table):
            column = QVBoxLayout()
            column.setSpacing(0)
            column.addWidget(table, 1)
            column.addStretch()  # Spare height below a short table, not around it
            gutter = QSpacerItem(table.scrollbar_width(), 0, QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Minimum)
            self._gutters[table] = gutter
            box = QHBoxLayout()
            box.setSpacing(0)
            box.addLayout(column)
            box.addSpacerItem(gutter)
            self._table_boxes[table] = box
            table.scrollbar_shown.connect(
                lambda shown, t=table: self._on_table_scrollbar_shown(t, shown)
            )

        top = Qt.AlignmentFlag.AlignTop
        left = Qt.AlignmentFlag.AlignLeft
        grid = QGridLayout()
        grid.setHorizontalSpacing(BLOCK_SPACING)
        grid.setVerticalSpacing(BUTTON_SPACING)
        grid.addLayout(btn_row, 0, 0, top | left)
        grid.addLayout(series_row, 1, 0, top | left)
        # Bottom level with the tables' (a gap above it, under the series row)
        grid.addWidget(self.storage_panel, 2, 0, Qt.AlignmentFlag.AlignBottom | left)
        # Backup table: placed by a leading spacer (see _balance_gaps) so the
        # visible gaps Change Art -> backup table -> rank table are equal (its
        # gutter, on its right, counts as gap)
        # Preferred: may shrink, so it never adds to the panel's minimum width
        self._backup_lead = QSpacerItem(0, 0, QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        backup_cell = QHBoxLayout()
        backup_cell.setSpacing(0)
        backup_cell.addSpacerItem(self._backup_lead)
        backup_cell.addLayout(self._table_boxes[self.backup_section])
        backup_cell.addStretch()
        self._backup_cell = backup_cell
        self._btn_row = btn_row
        self._content_layout = content_layout
        grid.addLayout(backup_cell, 0, 1, 3, 1, top)
        grid.addLayout(self._table_boxes[self.rankings_table], 0, 2, 3, 1, top | Qt.AlignmentFlag.AlignRight)
        grid.setColumnStretch(1, 1)  # The space between the buttons and the rank table
        grid.setRowStretch(2, 1)     # Tables (and the storage table) grow downwards
        self._row_grid = grid
        content_layout.addLayout(grid, 1)

        content_layout.addStretch()

    def _balance_gaps(self):
        """Equal visible gaps Change Art -> backup table -> rank table (the backup
        table's gutter or scrollbar, on its right, counts as gap). Measured from
        the laid-out widgets."""
        overlay = self.content_overlay
        change_art_right = self.change_cover_btn.geometry().right()
        change_art_right = self.change_cover_btn.parentWidget().mapTo(
            overlay, QPoint(change_art_right, 0)).x() + 1
        rank_left = self.rankings_table.parentWidget().mapTo(
            overlay, self.rankings_table.geometry().topLeft()).x()
        cell_left = self._backup_cell.geometry().x()
        table = self.backup_section.base_width()  # Without its scrollbar
        free = rank_left - change_art_right - table
        lead = max(0, change_art_right + round(free / 2) - cell_left)
        if lead != self._backup_lead.sizeHint().width():
            self._backup_lead.changeSize(lead, 0, QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
            self._backup_cell.invalidate()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.oldSize().height() != event.size().height() and hasattr(self, "_hero_height"):
            self._on_hero_height_changed(self._hero_height)  # Room below the hero changed
        self._balance_gaps()
        QTimer.singleShot(0, self._balance_gaps)  # Again once the layout has settled
        self._place_logo_layer()

    def moveEvent(self, event):
        super().moveEvent(event)
        self._place_logo_layer()

    def _place_logo_layer(self):
        """The sidebar is everything left of this panel."""
        if self.logo_layer and self._backdrop:
            self.logo_layer.place(self.x(), self.geometry(), self._backdrop.hero_height())

    def _on_table_scrollbar_shown(self, table: InfoTable, shown: bool):
        """A table's scrollbar takes its gutter's place, so nothing else moves."""
        width = 0 if shown else table.scrollbar_width()
        self._gutters[table].changeSize(width, 0, QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Minimum)
        self._table_boxes[table].invalidate()

    def set_backdrop(self, backdrop: HeroBackdrop):
        """Hero is drawn by a window-wide backdrop behind this panel."""
        self._backdrop = backdrop
        # The logo lives in the backdrop, above the sidebar and this panel, so it
        # can be placed partly over the sidebar
        self.logo_layer = LogoLayer(backdrop)
        self.logo_layer.logo_position_changed.connect(self._on_logo_position_changed)
        backdrop.set_scroll_offset(self.verticalScrollBar().value())
        backdrop.hero_height_changed.connect(self._on_hero_height_changed)
        self._on_hero_height_changed(backdrop.hero_height())

    def _on_hero_height_changed(self, hero_height: int):
        """Place backup status, buttons and table at the bottom of the hero, as
        long as they still fit below (a tall hero, a wide window: they rise over
        its bottom part, so the panel never scrolls)."""
        self._hero_height = hero_height
        clear = max(HERO_CLEAR_HEIGHT, hero_height - HERO_CONTENT_FROM_BOTTOM)
        clear = max(0, min(clear, self.viewport().height() - CONTENT_HEIGHT))
        self._hero_spacer.changeSize(0, clear, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        self._main_layout.invalidate()
        self.container.set_hero_height(hero_height)
        self._place_logo_layer()

    def _on_scrolled(self, value: int):
        if self._backdrop:
            self._backdrop.set_scroll_offset(value)

    def set_game(self, game: Game | None):
        if self.logo_layer:
            self.logo_layer.flush_pending_save()  # Save edits under the previous game
        self.current_game = game

        if not game:
            self.title_label.clear()
            self.title_label.hide()
            if self.logo_layer:
                self.logo_layer.clear()
            if self._backdrop:
                self._backdrop.clear()
            self.rankings_table.set_game(None)
            self.play_btn.hide()
            self.setup_btn.hide()
            self.storage_panel.hide()
            self.change_cover_btn.hide()
            self.prev_title_btn.hide()
            self.next_title_btn.hide()
            return

        # Store title for fallback (shown if no logo loads)
        self.title_label.setText(game.name)
        self.title_label.hide()  # Will show as fallback if no logo

        # Clear previous art
        if self.logo_layer:
            self.logo_layer.clear()
            self.logo_layer.set_logo_position(get_logo_position(game.normalized_title))
        if self._backdrop:
            self._backdrop.clear()

        self.rankings_table.set_game(game)

        self.play_btn.show()
        self.setup_btn.show()
        # Only Windows games are set up by hand; emulated ones Play straight away.
        # games.tsv "Windows Steam" games don't run here: no Setup (nor Play)
        self.setup_btn.setEnabled(uses_setup(game.system) and not game.windows_only)
        # Where it is / install / copy / move: every game with a platform folder
        # (not Web Browser ones)
        self.storage_panel.set_game(game)
        self.storage_panel.setVisible(self.storage_panel.game is not None)
        self.change_cover_btn.show()
        self._update_series_buttons(game)

    def _update_series_buttons(self, game: Game):
        prev_game = game.previous
        next_game = game.next_titles[0] if game.next_titles else None
        for btn, target in ((self.prev_title_btn, prev_game), (self.next_title_btn, next_game)):
            btn.setEnabled(target is not None)
            btn.setToolTip(target.name if target else "")
            btn.show()
        self._ensure_focus_valid()

    def set_game_playable(self, playable: bool, running: bool = False):
        """Play is only enabled for installed games (and not while a game runs).
        running: this game is the one being played: Play turns into a blue Playing."""
        self._game_playable = playable and not running
        self._game_running = running
        self.play_btn.setText("Playing" if running else "Play")
        self.play_btn.setEnabled(self._game_playable)
        if not self._play_glow.active:
            self.play_btn.setStyleSheet(self._play_style())
        self._ensure_focus_valid()
        self._update_button_highlight()

    def _play_style(self) -> str:
        return PLAY_BTN_STYLE_RUNNING if self._game_running else get_play_button_style(self._game_playable)

    def set_hero(self, pixmap: QPixmap):
        if self._backdrop:
            self._backdrop.set_hero(pixmap)

    def set_logo(self, pixmap: QPixmap):
        if self.logo_layer:
            self.logo_layer.set_logo(pixmap)
        if pixmap and not pixmap.isNull():
            self.title_label.hide()
        elif self.current_game:
            self.title_label.setText(self.current_game.name)
            self.title_label.show()

    def _on_play_hover(self, hovered: bool):
        # Mouse over Play: same animated highlight as controller/keyboard focus
        self._play_hovered = hovered
        self._update_button_highlight()

    def set_dropbox_status(self, status: SyncStatus):
        self.backup_section.set_dropbox_status(status)

    def set_ludusavi_status(self, status: LudusaviStatus) -> str | None:
        return self.backup_section.set_status(status)

    def _on_play_clicked(self):
        if self.current_game:
            self.play_requested.emit(self.current_game)

    def _on_setup_clicked(self):
        if self.current_game:
            self.setup_requested.emit(self.current_game)

    def _on_change_cover_clicked(self):
        if self.current_game:
            self.change_cover_requested.emit(self.current_game)

    def _on_prev_title_clicked(self):
        if self.current_game and self.current_game.previous:
            self.go_to_game_requested.emit(self.current_game.previous)

    def _on_next_title_clicked(self):
        # Series that branch (several games follow this one): the earliest released
        if self.current_game and self.current_game.next_titles:
            self.go_to_game_requested.emit(self.current_game.next_titles[0])

    # --- controller button focus ---
    #
    # Three rows of buttons, then the backup and rank tables to their right:
    #   window:  Minimize  Fullscreen  Close        (top-right corner, via add_nav_button)
    #   main:    Play  Setup  Change Art
    #   series:  Previous Title  Next Title
    # Up from main -> Minimize; down from the window row -> rank table (backup if no
    # rankings; Change Art if neither); Up at the top of a table -> Minimize.
    # Down from Play/Setup -> Previous Title (else Next Title); from Change Art ->
    # Next Title (else Previous Title); greyed-out titles are skipped.
    # Up from Previous Title -> Play, from Next Title -> Change Art.
    # Up from the top of the rank table -> Close (the backup table -> Minimize).
    # Left from the leftmost button of any row -> back to the game list (from Minimize:
    # to its search box; Right from the search box / filter comes back to Minimize).
    # Greyed-out buttons (Play when not installed, missing titles) are skipped:
    # with Play greyed out, Setup takes its place (Change Art when Setup is greyed
    # out too: emulated games have no Setup).
    # Right from the last main/series button -> backup table -> rank table; Up/Down
    # scroll the focused table; Left goes back (rank -> backup -> that button).

    def add_nav_button(self, btn: QPushButton, style: str, focused_style: str):
        """Add an external button to the window row (top-right corner)."""
        self._extra_button_styles[btn] = (style, focused_style)
        self._window_buttons.append(btn)
        btn.setStyleSheet(style)

    def _rows(self) -> tuple[list[QPushButton], list[QPushButton], list[QPushButton]]:
        window = [b for b in self._window_buttons if b.isVisible()]
        main = [b for b in self._main_buttons() if b.isVisible() and b.isEnabled()]
        series = [b for b in (self.prev_title_btn, self.next_title_btn) if b.isVisible() and b.isEnabled()]
        return window, main, series

    def _main_buttons(self) -> tuple[QPushButton, ...]:
        return (self.play_btn, self.setup_btn, self.change_cover_btn)

    def _row_of(self, btn: QPushButton | None) -> list[QPushButton]:
        for row in self._rows():
            if btn in row:
                return row
        return []

    def _all_buttons(self) -> list[QPushButton]:
        return [
            *self._main_buttons(),
            self.prev_title_btn, self.next_title_btn, *self._window_buttons,
        ]

    def window_row_focused(self) -> bool:
        return self._focused_btn in self._window_buttons

    def focus_window_row(self) -> bool:
        """Focus Minimize (from the sidebar's search box / filter)."""
        window, _, _ = self._rows()
        if not window:
            return False
        self._set_focus_button(window[0])
        return True

    def _tables(self) -> list[InfoTable]:
        """Focusable tables: none (the backup and rank tables are information only)."""
        return []

    def _set_focus_button(self, btn):
        """Focus a button or a table."""
        self._focused_btn = btn
        if btn in self._main_buttons():
            self._last_main_btn = btn
        self._update_button_highlight()

    def _update_button_highlight(self):
        self.storage_panel.set_focused(self._focused_btn is self.storage_panel and self._buttons_active)
        for btn in self._all_buttons():
            focused = btn is self._focused_btn and self._buttons_active
            if btn in self._extra_button_styles:
                style, focused_style = self._extra_button_styles[btn]
                btn.setStyleSheet(focused_style if focused else style)
            elif btn is self.play_btn:
                if (focused or self._play_hovered) and self._game_playable:
                    self._play_glow.start()  # Animates the button's style itself
                else:
                    self._play_glow.stop()
                    btn.setStyleSheet(self._play_style())
            else:
                btn.setStyleSheet(SECONDARY_BTN_STYLE_FOCUSED if focused else SECONDARY_BTN_STYLE)

    def _clear_button_highlight(self):
        saved, self._buttons_active = self._buttons_active, False
        self._update_button_highlight()
        self._buttons_active = saved

    def _first_main_button(self) -> QPushButton:
        """The first of Play / Setup / Change Art that isn't greyed out."""
        for btn in (self.play_btn, self.setup_btn):
            if btn.isEnabled():
                return btn
        return self.change_cover_btn

    def reset_button_focus(self):
        self._buttons_active = True
        self._set_focus_button(self._first_main_button())

    def clear_button_focus(self):
        self._buttons_active = False
        self._focused_btn = self._first_main_button()
        self._last_main_btn = self._focused_btn
        self._clear_button_highlight()

    def _ensure_focus_valid(self):
        """Don't sit on a button that got greyed out (new game, install state changed)."""
        btn = self._focused_btn
        if btn is self.storage_panel:
            if not self.storage_panel.is_active():  # New game isn't a Windows one
                self._set_focus_button(self._first_main_button())
            return
        if isinstance(btn, InfoTable):
            if btn not in self._tables():  # New game without rankings
                tables = self._tables()
                self._set_focus_button(tables[0] if tables else self._first_main_button())
            return
        if btn in (self.prev_title_btn, self.next_title_btn) and not btn.isEnabled():
            _, _, series = self._rows()
            last_main = self._last_main_btn if self._last_main_btn.isEnabled() else self._first_main_button()
            self._set_focus_button(series[0] if series else last_main)
        elif btn in (self.play_btn, self.setup_btn) and not btn.isEnabled():
            self._set_focus_button(self._first_main_button())

    def focus_next_button(self) -> bool:
        """Move focus right. Returns False if already at the end."""
        tables = self._tables()
        if self._focused_btn is self.storage_panel:
            if self.storage_panel.nav_right():
                return True
            if tables:
                self._table_return_btn = self.storage_panel  # Left from the backup table comes back
                self._set_focus_button(tables[0])
            return True
        if isinstance(self._focused_btn, InfoTable):
            i = tables.index(self._focused_btn) if self._focused_btn in tables else len(tables)
            if i + 1 < len(tables):
                self._set_focus_button(tables[i + 1])
                return True
            return False
        window, main, series = self._rows()
        row = self._row_of(self._focused_btn)
        i = row.index(self._focused_btn) if self._focused_btn in row else -1
        if i < 0:
            return False
        if i < len(row) - 1:
            self._set_focus_button(row[i + 1])
            return True
        if self._focused_btn in main + series and tables:
            self._table_return_btn = self._focused_btn  # Left from the backup table comes back here
            self._set_focus_button(tables[0])
            return True
        return False

    def focus_prev_button(self) -> bool:
        """Move focus left within the row. Returns False (-> game list) at the left edge
        of a row."""
        if self._focused_btn is self.storage_panel:
            return self.storage_panel.nav_left()
        if isinstance(self._focused_btn, InfoTable):
            tables = self._tables()
            i = tables.index(self._focused_btn) if self._focused_btn in tables else 0
            if i > 0:
                self._set_focus_button(tables[i - 1])
            else:
                back = self._table_return_btn
                if back is None or not back.isVisible() or not back.isEnabled():
                    back = self.change_cover_btn
                elif back is self.storage_panel and not self.storage_panel.is_active():
                    back = self.change_cover_btn
                self._set_focus_button(back)
            return True
        window, _, _ = self._rows()
        row = self._row_of(self._focused_btn)
        i = row.index(self._focused_btn) if self._focused_btn in row else -1
        if i > 0:
            self._set_focus_button(row[i - 1])
            return True
        return False  # Left edge of any row (incl. Minimize): back to the game list

    def activate_focused_button(self):
        if self._focused_btn is self.storage_panel:
            self.storage_panel.activate()
            return
        if isinstance(self._focused_btn, InfoTable):
            return  # Information only
        if self._focused_btn is not None and self._focused_btn.isVisible():
            self._focused_btn.click()

    # --- detail zone navigation (UP/DOWN) ---

    def _series_target(self, prefer_next: bool) -> QPushButton | None:
        order = (self.next_title_btn, self.prev_title_btn) if prefer_next else (self.prev_title_btn, self.next_title_btn)
        for btn in order:
            if btn.isVisible() and btn.isEnabled():
                return btn
        return None

    def handle_back(self) -> bool:
        """B / Escape inside the storage panel (leave its buttons, stop picking a
        destination). False: not handled (back to the game list)."""
        if self._focused_btn is self.storage_panel and self._buttons_active:
            return self.storage_panel.back()
        return False

    def focus_down(self) -> bool:
        """Window row -> main row -> series row -> storage. In a table: scroll down a row."""
        if self._focused_btn is self.storage_panel:
            return self.storage_panel.nav_down()
        if isinstance(self._focused_btn, InfoTable):
            self._focused_btn.scroll_rows(1)
            return True
        window, main, series = self._rows()
        btn = self._focused_btn
        if btn in window:
            # The rank table under them isn't focusable: down to Change Art
            if self.change_cover_btn.isVisible():
                self._set_focus_button(self.change_cover_btn)
            return True
        if btn in main:
            # No previous/next title (both greyed out): on to the storage panel
            target = self._series_target(prefer_next=btn is self.change_cover_btn)
            if target is not None:
                self._set_focus_button(target)
                return True
        if (btn in main or btn in series) and self.storage_panel.is_active():
            self._set_focus_button(self.storage_panel)
            return True
        return False

    def focus_up(self) -> bool:
        """Storage -> series row -> main row -> window row. In a table: scroll up a row."""
        window, main, series = self._rows()
        if self._focused_btn is self.storage_panel:
            if not self.storage_panel.nav_up():
                # Top row: up to the series row (else the main row)
                self._set_focus_button(series[0] if series else self._last_main_btn
                                       if self._last_main_btn.isEnabled() else self._first_main_button())
            return True
        if isinstance(self._focused_btn, InfoTable):
            table = self._focused_btn
            if table.verticalScrollBar().value() > 0:
                table.scroll_rows(-1)
            elif window:
                self._set_focus_button(window[0])  # Already at the top: up to the window buttons
            return True
        btn = self._focused_btn
        if btn is self.prev_title_btn:
            self._set_focus_button(self._first_main_button())
        elif btn is self.next_title_btn:
            self._set_focus_button(self.change_cover_btn)
        elif btn in main and window:
            self._set_focus_button(window[0])
        else:
            return False
        return True

    def activate_focused(self):
        """Activate the focused button."""
        self.activate_focused_button()
