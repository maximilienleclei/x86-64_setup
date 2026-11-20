"""Game detail panel: action buttons, storage panel, backup and rank tables,
over the hero (which the window-wide HeroBackdrop paints behind it).

Layout (one grid, laid out for the 1280x720 reference size, see ScaledHost):

    [  Play   ] [ Change Art  ]      | backup table |      | rank table |
    [Previous Title] [Next Title]    |              |      |            |
    [ storage panel              ]   |              |      |            |

Controller / keyboard focus moves between the buttons and the storage panel
(see "controller button focus" below); the tables are information only.
"""

from PyQt6.QtCore import Qt, pyqtSignal, QSize, QPoint, QEvent, QObject, QTimer
from PyQt6.QtGui import QIcon, QPixmap
from PyQt6.QtWidgets import (
    QScrollArea, QVBoxLayout, QHBoxLayout, QPushButton, QSpacerItem, QSizePolicy, QGridLayout,
)

from art.util import get_logo_position, set_logo_position
from library import Game
from play.online import can_go_online, plays_online
from play.storage import format_size
from save.dropbox import SyncStatus
from ..theme import (
    SECONDARY_BTN_STYLE, SECONDARY_BTN_STYLE_FOCUSED, PLAY_BTN_STYLE_RUNNING, ONLINE_GREEN, OFFLINE_RED,
    INSTALL_BTN_STYLE_FOCUSED, get_play_button_style, set_style,
)
from .hero import (
    HeroBackdrop, HeroBackgroundWidget, ContentOverlayWidget, LogoLayer,
    HERO_CLEAR_HEIGHT, HERO_CONTENT_FROM_BOTTOM,
)
from .icon import (
    SVG_DOWNLOAD, SVG_DROPBOX, SVG_STEAM, SVG_PLAY, SVG_PAINTBRUSH, SVG_CHEVRON_LEFT, SVG_CHEVRON_RIGHT, SVG_WIFI, SVG_WIFI_OFF, svg_icon,
)
from .ludusavi_status import BackupSection, LudusaviStatus
from .play_glow import PlayButtonGlow
from .rank_table import RankingsTable
from .storage_panel import StoragePanel

BUTTON_SPACING = 6  # Between action buttons
BLOCK_SPACING = 6   # Between the buttons, the backup table and the rank table
TABLE_GUTTER = 10   # Empty space kept right of the backup and rank tables
ICON_SIZE = QSize(16, 16)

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


_SIZE_CHARS = 8  # The longest _button_size() ("999.9 GB")


def _button_size(n: int) -> str:
    """A size as Download shows it: always one decimal and a two-letter unit (KB, MB,
    GB, TB), so that right-aligned in its room, the dot and the unit always fall in the
    same columns ("  33.6 MB", " 617.3 MB", "  19.5 GB")."""
    for unit in ("KB", "MB", "GB"):
        n /= 1000
        if round(n, 1) < 1000:
            return f"{n:.1f} {unit}"
    return f"{n / 1000:.1f} TB"
DOTS_MS = 400  # Download's size being asked: one more dot every this


class GameDetail(QScrollArea):
    """Right panel showing game details."""

    change_cover_requested = pyqtSignal(Game)
    go_to_game_requested = pyqtSignal(Game)  # Previous/Next Title (games.tsv Follows)
    play_requested = pyqtSignal(Game)
    install_requested = pyqtSignal(Game)  # Play reading Download (a Steam game that is nowhere)
    online_changed = pyqtSignal(Game, bool)  # The wifi button under Play (play/online.py)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.current_game: Game | None = None
        # The game whose hero and logo are shown: the previous one's stay up until
        # the new page's are decoded (see set_page_art)
        self._art_game: Game | None = None
        self._backdrop: HeroBackdrop | None = None
        self._game_playable = False
        self._game_running = False  # This game is being played (Play reads "Playing")
        self._install = False  # Play reads Download: the game is nowhere, steamcmd installs it
        self._play_icon = SVG_PLAY  # Play's icon (SVG): Download's is where the game comes from
        self._download_size: int | None = None
        self._dots = 0  # Download's size being asked: dots going round where it will be
        self._dots_timer = QTimer(self)
        self._dots_timer.setInterval(DOTS_MS)
        self._dots_timer.timeout.connect(self._step_dots)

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
        if self._art_game:
            set_logo_position(self._art_game.normalized_title, position)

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

        # Buttons
        btn_row = QHBoxLayout()
        btn_row.setSpacing(BUTTON_SPACING)

        self.play_btn = self._make_button("Play", SVG_PLAY, self._on_play_clicked)
        self.play_btn.setEnabled(False)
        self.play_btn.setStyleSheet(get_play_button_style(False))
        self._play_glow = PlayButtonGlow(self.play_btn)  # Animated highlight when focused or hovered
        self._play_hovered = False
        self._play_hover_filter = _HoverFilter(self._on_play_hover, self)
        self.play_btn.installEventFilter(self._play_hover_filter)
        self.change_cover_btn = self._make_button("Change Art", SVG_PAINTBRUSH, self._on_change_cover_clicked)
        for btn in (self.play_btn, self.change_cover_btn):
            btn_row.addWidget(btn)
        btn_row.addStretch()

        # Series navigation (games.tsv Follows column), on a second row under the buttons
        series_row = QHBoxLayout()
        series_row.setSpacing(BUTTON_SPACING)
        # Online / offline, per game: a small square wifi button under Play, on every
        # game's page; greyed out (offline, not focusable) for games that can't go online
        self.online_btn = self._make_button("", SVG_WIFI_OFF, self._on_online_clicked)
        self.online_btn.setCheckable(True)
        self.online_btn.toggled.connect(self._show_online)
        self._show_online(False)
        self._online_applies = False
        series_row.addWidget(self.online_btn)
        self.prev_title_btn = self._make_button("Previous Title", SVG_CHEVRON_LEFT, self._on_prev_title_clicked)
        self.next_title_btn = self._make_button("Next Title", SVG_CHEVRON_RIGHT, self._on_next_title_clicked)
        self.next_title_btn.setLayoutDirection(Qt.LayoutDirection.RightToLeft)  # Chevron on the right
        series_row.addWidget(self.prev_title_btn)
        series_row.addWidget(self.next_title_btn)
        series_row.addStretch()

        # The buttons' span: three of the widest of Play / Change Art (what fits next to
        # the tables in a 1280px-wide window with the monospace font), shared equally by
        # Play and Change Art (Play: room for "Download 33.6 MB"); Previous/Next Title
        # split that span between them, under them
        main_row = (self.play_btn, self.change_cover_btn)
        series = (self.prev_title_btn, self.next_title_btn)
        for btn in main_row + series + (self.online_btn,):
            btn.ensurePolished()
        span = 3 * max(btn.sizeHint().width() for btn in main_row) + 2 * BUTTON_SPACING
        width = (span - BUTTON_SPACING) // 2
        self.play_btn.setFixedWidth(width)
        self.change_cover_btn.setFixedWidth(span - BUTTON_SPACING - width)  # (Odd span: the extra pixel)
        # The wifi button square, Previous/Next Title sharing the rest of the row
        online_size = self.prev_title_btn.sizeHint().height()
        self.online_btn.setFixedSize(online_size, online_size)
        self._span = span
        titles_span = span - online_size - BUTTON_SPACING
        series_width = max((titles_span - BUTTON_SPACING) // 2, max(btn.sizeHint().width() for btn in series))
        self.prev_title_btn.setFixedWidth(series_width)
        # Odd span: Next Title takes the extra pixel, so both rows end level
        self.next_title_btn.setFixedWidth(max(titles_span - BUTTON_SPACING - series_width, series_width))

        # Storage: locations table + its buttons, under the series row,
        # as wide as the button rows
        self.storage_panel = StoragePanel(span)
        self.storage_panel.hide()

        # Controller focus (see "controller button focus" below)
        self._window_buttons: list[QPushButton] = []  # Minimize/fullscreen/close, added by the window
        # Buttons living outside this panel: btn -> (style, focused_style)
        self._extra_button_styles: dict[QPushButton, tuple[str, str]] = {}
        # What has the controller focus: a button, or the storage panel
        self._focused_btn: QPushButton | StoragePanel | None = self.play_btn
        self._last_main_btn: QPushButton = self.play_btn
        self._buttons_active = False  # Detail panel has controller focus

        # Backup table (its border colour: the Dropbox sync status) and rank
        # table, each with spare height below it and a gutter on its right
        self.backup_section = BackupSection()
        self.rankings_table = RankingsTable()
        table_boxes = {}
        for table in (self.backup_section, self.rankings_table):
            column = QVBoxLayout()
            column.setSpacing(0)
            column.addWidget(table, 1)
            column.addStretch()  # Spare height below a short table, not around it
            box = QHBoxLayout()
            box.setSpacing(0)
            box.addLayout(column)
            box.addSpacing(TABLE_GUTTER)
            table_boxes[table] = box

        # One row, always this layout (sized to fit a 1280px-wide window next to the
        # sidebar): buttons on the left, the backup table centered, the rank table
        # far right, all three tops level with Play / Change Art.
        # Previous/Next Title sit under the buttons.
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
        backup_cell.addLayout(table_boxes[self.backup_section])
        backup_cell.addStretch()
        self._backup_cell = backup_cell
        grid.addLayout(backup_cell, 0, 1, 3, 1, top)
        grid.addLayout(table_boxes[self.rankings_table], 0, 2, 3, 1, top | Qt.AlignmentFlag.AlignRight)
        grid.setColumnStretch(1, 1)  # The space between the buttons and the rank table
        grid.setRowStretch(2, 1)     # Tables (and the storage table) grow downwards
        content_layout.addLayout(grid, 1)

        content_layout.addStretch()

    def _make_button(self, text: str, svg: str, on_click) -> QPushButton:
        """A (hidden) secondary button with an icon."""
        btn = QPushButton(text)
        btn.setIconSize(ICON_SIZE)
        btn.setIcon(svg_icon(svg))
        btn.setStyleSheet(SECONDARY_BTN_STYLE)
        btn.clicked.connect(on_click)
        btn.hide()
        return btn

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
        table = self.backup_section.base_width()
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
        """Show a game's page. Its hero and logo come separately (set_page_art):
        until then the previous game's stay up."""
        self.current_game = game

        if not game:
            self.set_page_art(None, None, None)
            self.rankings_table.set_game(None)
            self.play_btn.hide()
            self._online_applies = False
            self.online_btn.hide()
            self.storage_panel.hide()
            self.change_cover_btn.hide()
            self.prev_title_btn.hide()
            self.next_title_btn.hide()
            return

        self.rankings_table.set_game(game)

        self.play_btn.show()
        # Online or not (play/online.py); the games that can't always play offline (greyed out)
        self._online_applies = can_go_online(game)
        self.online_btn.setEnabled(self._online_applies)
        self.online_btn.setChecked(plays_online(game))
        self._show_online(self.online_btn.isChecked())
        self.online_btn.show()
        # Where it is / install / copy / move: every game with a platform folder
        # (not Web Browser ones)
        self.storage_panel.set_game(game)
        self.storage_panel.setVisible(self.storage_panel.game is not None)
        self.change_cover_btn.show()
        self._update_series_buttons(game)

    def refresh_storage(self):
        """Drives or Dropbox changed: where the game is now. One that had no storage
        panel may have one now (its platform is nowhere here, but the game is in Dropbox)."""
        panel = self.storage_panel
        if panel.game is not None:
            panel.reload_locations()
        elif self.current_game is not None:
            panel.set_game(self.current_game)
            panel.setVisible(panel.game is not None)
            self._ensure_focus_valid()

    def _update_series_buttons(self, game: Game):
        prev_game = game.previous
        next_game = game.next_titles[0] if game.next_titles else None
        for btn, target in ((self.prev_title_btn, prev_game), (self.next_title_btn, next_game)):
            btn.setEnabled(target is not None)
            btn.setToolTip(target.name if target else "")
            btn.show()
        self._ensure_focus_valid()

    def set_game_playable(self, playable: bool, running: bool = False, install: bool = False,
                          source: str | None = None, size: int | None = None, size_loading: bool = False):
        """Play is only enabled for installed games (and not while a game runs).
        running: this game is the one being played: Play turns into a blue Playing.
        install: a game that is nowhere: Play is a Download button (playable: it can be
        downloaded now), with where it comes from (source "dropbox" / "steam": its logo)
        "Download", then its size once known (size_loading: being asked, dots go round
        where it will be)."""
        self._game_playable = playable and not running
        self._game_running = running
        self._install = install
        icon = {"dropbox": SVG_DROPBOX, "steam": SVG_STEAM}.get(source, SVG_DOWNLOAD) if install else SVG_PLAY
        if icon != self._play_icon:
            self._play_icon = icon
            self.play_btn.setIcon(svg_icon(icon))
            # Download: the Dropbox / Steam logo on the right of the text (mirrored button)
            self.play_btn.setLayoutDirection(Qt.LayoutDirection.RightToLeft if install
                                             else Qt.LayoutDirection.LeftToRight)
        if install:
            where = {"dropbox": "Dropbox", "steam": "Steam"}.get(source)
            self._download_size = size
            dots = size is None and size_loading
            if dots and not self._dots_timer.isActive():
                self._dots = 0
                self._dots_timer.start()
            elif not dots:
                self._dots_timer.stop()
            text = self._download_text()
            self.play_btn.setToolTip(f"Download from {where}" + (f": {format_size(size)}" if size else "")
                                     if where else "Download")
        else:
            self._dots_timer.stop()
            text = "Playing" if running else "Play"
            self.play_btn.setToolTip("")
        self.play_btn.setText(text)
        self.play_btn.setEnabled(self._game_playable)
        if not self._play_glow.active:
            set_style(self.play_btn, self._play_style())
        self._ensure_focus_valid()
        self._update_button_highlight()

    def _download_text(self) -> str:
        """The size's room kept (the font is monospaced, the text centered): "Download"
        stays where it is when the size arrives. A space after it: a wider gap before
        the Dropbox / Steam logo (on its right). Being asked: 1, 2, 3 dots in that room,
        going round. Between left-to-right marks: in the mirrored button, the spaces
        would otherwise be drawn on the left."""
        if self._download_size is not None:
            slot = f"{_button_size(self._download_size):>{_SIZE_CHARS}}"  # Dot and unit always in place
        elif self._dots_timer.isActive():
            slot = "." * (self._dots % 3 + 1)
        else:
            slot = ""
        return f"\u200eDownload {slot:<{_SIZE_CHARS}} \u200e"

    def _step_dots(self):
        self._dots += 1
        if self._install:
            self.play_btn.setText(self._download_text())

    def _play_style(self) -> str:
        return PLAY_BTN_STYLE_RUNNING if self._game_running else get_play_button_style(self._game_playable,
                                                                                         self._install)

    def set_page_art(self, game: Game | None, hero: QPixmap | None, logo: QPixmap | None):
        """The hero and logo of a game's page, both at once (None: it has none)."""
        if self.logo_layer:
            self.logo_layer.flush_pending_save()  # Save edits under the game they were made on
        self._art_game = game
        if self.logo_layer:
            self.logo_layer.clear()
            self.logo_layer.set_logo_position(get_logo_position(game.normalized_title) if game else None)
        self.set_hero(hero)
        self.set_logo(logo)

    def set_hero(self, pixmap: QPixmap | None):
        if self._backdrop:
            self._backdrop.set_hero(pixmap)

    def set_logo(self, pixmap: QPixmap | None):
        if self.logo_layer:
            self.logo_layer.set_logo(pixmap)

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
            (self.install_requested if self._install else self.play_requested).emit(self.current_game)

    def _show_online(self, online: bool):
        """A green wifi (online) or a red crossed-out one (offline, greyed-out button too)."""
        icon = svg_icon(SVG_WIFI, ONLINE_GREEN) if online else svg_icon(SVG_WIFI_OFF, OFFLINE_RED)
        icon.addPixmap(icon.pixmap(ICON_SIZE * 4), QIcon.Mode.Disabled)  # Red, not Qt's grey
        self.online_btn.setIcon(icon)
        if not self.online_btn.isEnabled():
            self.online_btn.setToolTip("")  # (Always offline: nothing to say)
        else:
            self.online_btn.setToolTip("Online: plays with network" if online else "Offline: plays without network")

    def _on_online_clicked(self, online: bool):
        if self.current_game:
            self.online_changed.emit(self.current_game, online)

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
    # Three rows of buttons, then the storage panel:
    #   window:  Minimize  Fullscreen  Close        (top-right corner, via add_nav_button)
    #   main:    Play  Change Art
    #   series:  [wifi]  Previous Title  Next Title   (wifi: online / offline; greyed out but for Windows games)
    #   storage panel (moves its own focus inside: nav_up/down/left/right, activate, back)
    # Left / Right: along the row; Left from the leftmost button of any row -> back
    #   to the game list (from Minimize: to its search box; Right from the search
    #   box / filter comes back to Minimize).
    # Down: window row -> Change Art; Play -> wifi (else Previous Title, else Next
    #   Title); Change Art -> Next Title (else Previous Title, else wifi); series
    #   row (or the main row when it has nothing) -> storage panel.
    # Up: storage panel's top row -> series row (else main row); wifi, Previous
    #   Title -> Play; Next Title -> Change Art; main row -> Minimize.
    # Greyed-out buttons (Play when not installed, missing titles) are skipped:
    #   with Play greyed out, Change Art takes its place.
    # The backup and rank tables are never focused (information only).
    #
    # self._focused_btn is the focused button, or self.storage_panel.

    def add_nav_button(self, btn: QPushButton, style: str, focused_style: str):
        """Add an external button to the window row (top-right corner)."""
        self._extra_button_styles[btn] = (style, focused_style)
        self._window_buttons.append(btn)
        btn.setStyleSheet(style)

    def _rows(self) -> tuple[list[QPushButton], list[QPushButton], list[QPushButton]]:
        """(window, main, series) rows: their buttons that can take the focus."""
        window = [b for b in self._window_buttons if b.isVisible()]
        main = [b for b in self._main_buttons() if b.isVisible() and b.isEnabled()]
        series = [b for b in self._series_buttons() if b.isVisible() and b.isEnabled()]
        return window, main, series

    def _series_buttons(self) -> tuple[QPushButton, ...]:
        return (self.online_btn, self.prev_title_btn, self.next_title_btn)

    def _main_buttons(self) -> tuple[QPushButton, ...]:
        return (self.play_btn, self.change_cover_btn)

    def _row_of(self, btn: QPushButton | None) -> list[QPushButton]:
        for row in self._rows():
            if btn in row:
                return row
        return []

    def _all_buttons(self) -> list[QPushButton]:
        return [
            *self._main_buttons(),
            *self._series_buttons(), *self._window_buttons,
        ]

    def _in_storage_panel(self) -> bool:
        return self._focused_btn is self.storage_panel

    def window_row_focused(self) -> bool:
        return self._focused_btn in self._window_buttons

    def focus_window_row(self) -> bool:
        """Focus Minimize (from the sidebar's search box / filter)."""
        window, _, _ = self._rows()
        if not window:
            return False
        self._set_focus_button(window[0])
        return True

    def _set_focus_button(self, btn):
        """Focus a button or the storage panel."""
        self._focused_btn = btn
        if btn in self._main_buttons():
            self._last_main_btn = btn
        self._update_button_highlight()

    def _update_button_highlight(self):
        self.storage_panel.set_focused(self._in_storage_panel() and self._buttons_active)
        for btn in self._all_buttons():
            focused = btn is self._focused_btn and self._buttons_active
            if btn in self._extra_button_styles:
                style, focused_style = self._extra_button_styles[btn]
                set_style(btn, focused_style if focused else style)
            elif btn is self.play_btn:
                if (focused or self._play_hovered) and self._game_playable and not self._install:
                    self._play_glow.start()  # Animates the button's style itself
                else:
                    self._play_glow.stop()
                    # Download: no animation, just its hover colour while focused
                    set_style(btn, INSTALL_BTN_STYLE_FOCUSED if focused and self._install and self._game_playable
                              else self._play_style())
            else:
                set_style(btn, SECONDARY_BTN_STYLE_FOCUSED if focused else SECONDARY_BTN_STYLE)

    def _clear_button_highlight(self):
        saved, self._buttons_active = self._buttons_active, False
        self._update_button_highlight()
        self._buttons_active = saved

    def _first_main_button(self) -> QPushButton:
        """Play, unless it's greyed out: Change Art."""
        return self.play_btn if self.play_btn.isEnabled() else self.change_cover_btn

    def _last_or_first_main_button(self) -> QPushButton:
        """The main row button last focused, if it can still be."""
        return self._last_main_btn if self._last_main_btn.isEnabled() else self._first_main_button()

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
        if self._in_storage_panel():
            if not self.storage_panel.is_active():  # New game has no storage panel
                self._set_focus_button(self._first_main_button())
        elif btn in self._series_buttons() and not (btn.isVisible() and btn.isEnabled()):
            # The other title first, then the wifi button
            _, _, series = self._rows()
            series.sort(key=lambda b: b is self.online_btn)
            self._set_focus_button(series[0] if series else self._last_or_first_main_button())
        elif btn is self.play_btn and not btn.isEnabled():
            self._set_focus_button(self._first_main_button())


    def focus_next_button(self) -> bool:
        """Move focus right. Returns False if already at the end."""
        if self._in_storage_panel():
            self.storage_panel.nav_right()
            return True
        row = self._row_of(self._focused_btn)
        i = row.index(self._focused_btn) if self._focused_btn in row else -1
        if 0 <= i < len(row) - 1:
            self._set_focus_button(row[i + 1])
            return True
        return False

    def focus_prev_button(self) -> bool:
        """Move focus left within the row. Returns False (-> game list) at the left edge
        of a row."""
        if self._in_storage_panel():
            return self.storage_panel.nav_left()
        row = self._row_of(self._focused_btn)
        i = row.index(self._focused_btn) if self._focused_btn in row else -1
        if i > 0:
            self._set_focus_button(row[i - 1])
            return True
        return False  # Left edge of any row (incl. Minimize): back to the game list

    def activate_focused(self):
        """A / Enter: press the focused button."""
        if self._in_storage_panel():
            self.storage_panel.activate()
        elif self._focused_btn is not None and self._focused_btn.isVisible():
            self._focused_btn.click()

    def _series_target(self, above: QPushButton) -> QPushButton | None:
        """The series row button Down goes to from a main row button."""
        wifi, previous, following = self._series_buttons()
        order = {
            self.play_btn: (wifi, previous, following),
            self.change_cover_btn: (following, previous, wifi),
        }.get(above, (previous, following, wifi))
        for btn in order:
            if btn.isVisible() and btn.isEnabled():
                return btn
        return None

    def handle_back(self) -> bool:
        """B / Escape inside the storage panel (leave its buttons, stop picking a
        destination). False: not handled (back to the game list)."""
        if self._in_storage_panel() and self._buttons_active:
            return self.storage_panel.back()
        return False

    def focus_down(self) -> bool:
        """Window row -> main row -> series row -> storage panel."""
        if self._in_storage_panel():
            return self.storage_panel.nav_down()
        window, main, series = self._rows()
        btn = self._focused_btn
        if btn in window:
            # The rank table under them isn't focusable: down to Change Art
            if self.change_cover_btn.isVisible():
                self._set_focus_button(self.change_cover_btn)
            return True
        if btn in main:
            # Nothing on the series row: on to the storage panel
            target = self._series_target(btn)
            if target is not None:
                self._set_focus_button(target)
                return True
        if (btn in main or btn in series) and self.storage_panel.is_active():
            self._set_focus_button(self.storage_panel)
            return True
        return False

    def focus_up(self) -> bool:
        """Storage panel -> series row -> main row -> window row."""
        window, main, series = self._rows()
        btn = self._focused_btn
        if self._in_storage_panel():
            if not self.storage_panel.nav_up():
                # Top row: up to the series row (else the main row)
                self._set_focus_button(series[0] if series else self._last_or_first_main_button())
        elif btn in (self.online_btn, self.prev_title_btn):
            self._set_focus_button(self._first_main_button())
        elif btn is self.next_title_btn:
            self._set_focus_button(self.change_cover_btn)
        elif btn in main and window:
            self._set_focus_button(window[0])
        else:
            return False
        return True
