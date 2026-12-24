"""Game detail panel: action buttons, storage panel, backup and rank tables,
over the hero (which the window-wide HeroBackdrop paints behind it).

Layout (one grid, laid out for the 1280x720 reference size, see ScaledHost):

    [  Play   ] [ Change Art  ]      | backup table |      | rank table |
    [Previous] [Next]               |              |      |            |
    [ storage panel              ]   |              |      |            |

Controller / keyboard focus moves between the buttons and the storage panel
(see "controller button focus" below); the tables are information only.
"""

from PyQt6.QtCore import Qt, pyqtSignal, QSize, QPoint, QEvent, QObject, QTimer
from PyQt6.QtGui import QColor, QIcon, QImage, QPainter, QPixmap
from PyQt6.QtSvg import QSvgRenderer
from PyQt6.QtWidgets import (
    QScrollArea, QVBoxLayout, QHBoxLayout, QPushButton, QSpacerItem, QSizePolicy, QGridLayout, QWidget,
)

import paths
from art.util import get_logo_position, set_logo_position
from library import Game
from play import launchers, other_system, proton
from play.config import proton_choice
from play.online import can_go_online, plays_online
from play.storage import format_size
from save.proton_drive import SyncStatus
from ..input.input_mode import focus_shown, mode as input_mode
from ..theme import (
    SECONDARY_BTN_STYLE, SECONDARY_BTN_STYLE_FOCUSED, PLAY_BTN_STYLE_RUNNING, ONLINE_GREEN, OFFLINE_RED,
    PROTON_FAILED, PROTON_OFF, PROTON_PUT_BACK, TEXT_SECONDARY,
    INSTALL_BTN_STYLE_FOCUSED, DOWNLOAD_HOST_STYLE, DELETE_BTN_STYLE, DELETE_BTN_STYLE_FOCUSED,
    DELETE_BTN_STYLE_CONFIRM, PLAY_BTN_STYLE_DISABLED, get_play_button_style, set_style,
)
from .hero import (
    HeroBackdrop, HeroBackgroundWidget, ContentOverlayWidget, LogoLayer,
    HERO_CLEAR_HEIGHT, HERO_CONTENT_FROM_BOTTOM,
)
from .controller_bar import ControllerBar
from .download_label import DownloadLabel, download_width
from .restart_label import RestartLabel
from .icon import (
    SVG_QBITTORRENT, SVG_PROTON_DRIVE, SVG_STEAM, SVG_PLAY, SVG_PAINTBRUSH, SVG_CHEVRON_LEFT, SVG_CHEVRON_RIGHT, SVG_WIFI, SVG_WIFI_OFF,
    SVG_PROTON, SVG_PROTON_TIPS, SVG_DOWNLOAD, SVG_SHIELD, svg_icon,
)
from .ludusavi_status import BackupSection, LudusaviStatus
from .play_glow import PlayButtonGlow
from .rank_table import RankingsTable
from .storage_panel import StoragePanel

BUTTON_SPACING = 6  # Between action buttons
BLOCK_SPACING = 6   # Between the buttons, the backup table and the rank table
SIDE_MARGIN = BLOCK_SPACING  # Left (after the game list) and right (the window's edge) of the panel's content
ICON_SIZE = QSize(16, 16)
DBOX_LOGO_HEIGHT = 9  # The D-BOX button's logo (its width follows: about 6 times as wide)
DBOX_PADDING = 6  # Each side of the D-BOX button's logo (narrower than the other buttons': room for the rank table)
DBOX_OFF = "#777777"  # Its logo while off (on: its own orange)
LOGO_RENDER_SCALE = 4  # Logos drawn this many times larger than shown (sharp once the window is scaled up)


def brand_icon(name: str, height: int, color: str | None = None) -> tuple[QIcon, QSize] | None:
    """A company's logo (paths.BRAND_LOGOS/<name>.svg, kept out of git) height px tall, in its own colours or
    all in color, and its size; None: no such logo."""
    renderer = QSvgRenderer(str(paths.BRAND_LOGOS / f"{name}.svg"))
    box = renderer.viewBoxF().size() if renderer.isValid() else None
    if box is None or box.width() <= 0 or box.height() <= 0:
        return None
    size = QSize(round(height * box.width() / box.height()), height)
    image = QImage(size * LOGO_RENDER_SCALE, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QColor(0, 0, 0, 0))
    with QPainter(image) as p:
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        renderer.render(p)
        if color is not None:
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
            p.fillRect(image.rect(), QColor(color))
    pixmap = QPixmap.fromImage(image)
    pixmap.setDevicePixelRatio(LOGO_RENDER_SCALE)
    return QIcon(pixmap), size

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
    install_requested = pyqtSignal(Game)  # (Unused: Download's sources say which, download_chosen)
    download_chosen = pyqtSignal(Game, int)  # One of Download's sources pressed (its index)
    download_cancel = pyqtSignal(Game)  # Download's Cancel pressed (the job running for this game)
    update_requested = pyqtSignal(Game)  # Play reading Update pressed (a game played online, behind Steam)
    delete_requested = pyqtSignal(Game)  # Play reading Delete / Confirm pressed (the storage panel's selected row)
    online_changed = pyqtSignal(Game, bool)  # The wifi button under Play (play/online.py)
    proton_requested = pyqtSignal(Game)  # The Proton button beside it: its list (play/proton.py)

    def __init__(self, parent=None):
        super().__init__(parent)
        input_mode.changed.connect(self._update_button_highlight)  # (Its buttons made below)
        self.current_game: Game | None = None
        # The game whose hero and logo are shown: the previous one's stay up until
        # the new page's are decoded (see set_page_art)
        self._art_game: Game | None = None
        self._backdrop: HeroBackdrop | None = None
        self._game_playable = False
        self._game_running = False  # This game is being played (Play reads "Playing")
        self._play_svg = SVG_PLAY  # Play's icon: another system's when it restarts into it
        self._install = False  # Play reads Download: the game is nowhere, steamcmd installs it
        self._update = False  # Play reads Update: played online, its copy behind Steam (play/steam_updates.py)
        self._delete: tuple[str, bool] | None = None  # Play reads Delete (its label, confirming): set_game_delete
        self._source_icons: dict[str | None, QIcon] = {}  # Download's logos (Proton Drive, Steam, qBittorrent), made once
        self._launcher_icons: dict[str, QIcon] = {}  # A publisher's launcher's own (set_launcher_icon())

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
        content_layout.setContentsMargins(SIDE_MARGIN, 16, SIDE_MARGIN, 16)
        content_layout.setSpacing(12)

        # Buttons
        btn_row = QHBoxLayout()
        btn_row.setSpacing(BUTTON_SPACING)

        self.play_btn = self._make_button("Play", SVG_PLAY, self._on_play_clicked)
        self.play_btn.setEnabled(False)
        self.play_btn.setStyleSheet(get_play_button_style(False))
        self.download_label = DownloadLabel(self.play_btn)  # Play's label while it's a Download button
        self.download_label.chosen.connect(lambda i: self.current_game and self.download_chosen.emit(self.current_game, i))
        self.download_label.cancel_requested.connect(
            lambda: self.current_game and self.download_cancel.emit(self.current_game))
        self.restart_label = RestartLabel(self.play_btn)  # Play's label when it restarts into Windows
        self._play_glow = PlayButtonGlow(self.play_btn)  # Animated highlight when focused or hovered
        self._play_hovered = False
        self._play_hover_filter = _HoverFilter(self._on_play_hover, self)
        self.play_btn.installEventFilter(self._play_hover_filter)
        # The controllers connected, P1, P2, ... on top of Play, each with its last press fading over it
        self.controller_bar = ControllerBar(self.container)
        self.controller_bar.follow(self.play_btn)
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
        # Which Proton build the game plays with: as square, beside it; greyed out when there's no other to choose
        self.proton_btn = self._make_button("", SVG_PROTON, self._on_proton_clicked)
        self.proton_btn.setEnabled(False)
        series_row.addWidget(self.proton_btn)
        # D-BOX (the motion seats), on or off: one state for every game (set_game leaves it; one that doesn't run here: greyed
        # out, off); does nothing yet; its
        # logo (data/brand_logos/D-BOX.svg), else its name
        self.dbox_btn = QPushButton()
        self.dbox_btn.setCheckable(True)
        self.dbox_btn.setStyleSheet(SECONDARY_BTN_STYLE)
        self.dbox_btn.hide()
        self._dbox_icons = {on: brand_icon("D-BOX", DBOX_LOGO_HEIGHT, None if on else DBOX_OFF) for on in (True, False)}
        self._dbox_on = False  # Its state, every game's but those that don't run here (greyed out and off there)
        self._incompatible: set[str] = set()  # Those games (set_incompatible_games)
        self.dbox_btn.toggled.connect(self._on_dbox_toggled)
        self._show_dbox(False)
        series_row.addWidget(self.dbox_btn)
        self.prev_title_btn = self._make_button("Prev", SVG_CHEVRON_LEFT, self._on_prev_title_clicked)
        self.next_title_btn = self._make_button("Next", SVG_CHEVRON_RIGHT, self._on_next_title_clicked)
        self.next_title_btn.setLayoutDirection(Qt.LayoutDirection.RightToLeft)  # Chevron on the right
        series_row.addWidget(self.prev_title_btn)
        series_row.addWidget(self.next_title_btn)
        series_row.addStretch()

        # The buttons' span: as narrow as what's in it lets it be (the rest goes to the rank table): Play
        # (room for "Download 33.6 MB": three sources and the size) and Change Art; the wifi button,
        # the D-BOX button, Previous Title and Next Title; the storage panel (its longest location name)
        main_row = (self.play_btn, self.change_cover_btn)
        series = (self.prev_title_btn, self.next_title_btn)
        for btn in main_row + series + (self.online_btn, self.proton_btn, self.dbox_btn):
            btn.ensurePolished()
        online_size = self.prev_title_btn.sizeHint().height()
        # D-BOX: its logo and DBOX_PADDING each side (no logo: its name's width)
        logo = self._dbox_icons[True]
        dbox_width = max(logo[1].width() + 2 * DBOX_PADDING if logo else self.dbox_btn.sizeHint().width(), online_size)
        before_series = 2 * online_size + dbox_width + 3 * BUTTON_SPACING  # The wifi, Proton and D-BOX buttons, their gaps
        play_width = max(self.play_btn.sizeHint().width(), download_width(self.play_btn))
        span = max(play_width + BUTTON_SPACING + self.change_cover_btn.sizeHint().width(),
                   before_series + 2 * max(btn.sizeHint().width() for btn in series) + BUTTON_SPACING,
                   StoragePanel.needed_width())
        # Exactly as wide: Previous and Next Title
        if (span - before_series - BUTTON_SPACING) % 2:
            span += 1
        # Change Art as narrow as it can be, Play the rest
        art_width = self.change_cover_btn.sizeHint().width()
        self.play_btn.setFixedWidth(span - BUTTON_SPACING - art_width)
        self.change_cover_btn.setFixedWidth(art_width)
        # The wifi button square, Previous/Next Title sharing the rest of the row equally
        self.online_btn.setFixedSize(online_size, online_size)
        self.proton_btn.setFixedSize(online_size, online_size)
        self.dbox_btn.setFixedSize(dbox_width, online_size)
        self._span = span
        series_width = (span - before_series - BUTTON_SPACING) // 2
        for btn in series:
            btn.setFixedWidth(series_width)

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

        # Backup table (its border colour: the Proton Drive sync status) and rank
        # table, each with spare height below it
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
        # From under the series row down to the tables' bottom, whatever the number
        # of locations (its table's rows share the height, like the rank table's)
        grid.addWidget(self.storage_panel, 2, 0, left)
        # Backup table: placed by a leading spacer (see _balance_gaps) so the
        # visible gaps Change Art -> backup table -> rank table are equal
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
        """Equal visible gaps Change Art -> backup table -> rank table. Measured from
        the laid-out widgets."""
        overlay = self.content_overlay
        change_art_right = self.change_cover_btn.geometry().right()
        change_art_right = self.change_cover_btn.parentWidget().mapTo(
            overlay, QPoint(change_art_right, 0)).x() + 1
        rank_left = self.rankings_table.parentWidget().mapTo(
            overlay, self.rankings_table.geometry().topLeft()).x()
        # The rank table: all the room left, its gaps BLOCK_SPACING (Change Art -> backup table -> it -> SIDE_MARGIN)
        rank_right = overlay.width() - SIDE_MARGIN
        table = self.backup_section.base_width()
        rank_width = rank_right - (change_art_right + 2 * BLOCK_SPACING + table)
        if rank_width > 0 and rank_width != self.rankings_table.width():
            self.rankings_table.set_width(rank_width)
            rank_left = rank_right - self.rankings_table.width()
        cell_left = self._backup_cell.geometry().x()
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
            self.proton_btn.hide()
            self.dbox_btn.hide()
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
        self.refresh_proton()
        self.proton_btn.show()
        # D-BOX: greyed out and off for a game that doesn't run here, else the state of all
        runs_elsewhere = game.normalized_title in self._incompatible
        self.dbox_btn.setEnabled(not runs_elsewhere)
        self.dbox_btn.blockSignals(True)  # (Its state stays as it is: shown again on the next game that runs here)
        self.dbox_btn.setChecked(self._dbox_on and not runs_elsewhere)
        self.dbox_btn.blockSignals(False)
        self._show_dbox(self.dbox_btn.isChecked())
        self.dbox_btn.show()
        # Where it is / what Play does there (download, delete): every game with a platform folder
        # (not Web Browser ones)
        self.storage_panel.set_game(game)
        self.storage_panel.setVisible(self.storage_panel.game is not None)
        self.change_cover_btn.show()
        self._update_series_buttons(game)

    def refresh_storage(self):
        """Drives or Proton Drive changed: where the game is now. One that had no storage
        panel may have one now (its platform is nowhere here, but the game is in Proton Drive)."""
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
                          source: str | None = None, size: int | None = None, size_loading: bool = False,
                          sources: list[tuple[str, str]] | None = None, job: float | None | bool = False,
                          restart: str | None = None, confirm: tuple[int, int] | None = None, update: bool = False):
        """Play is only enabled for installed games (and not while a game runs).
        running: this game is the one being played: Play turns into a blue Playing.
        install: a game that is nowhere: Play is a Download button (playable: it can be
        downloaded now), with where it comes from (source "proton" / "steam" / "torrent": its logo)
        and "Download" on the left, its size on the right once known (size_loading:
        being asked, a ring spins there): download_label.DownloadLabel, painted over it; confirm: a source
        pressed once that asks first (its index, what it would leave free on the hard drive). update: a game played
        online whose copy is behind Steam: Play reads Update (blue), and updates it instead.
        restart: the system Play restarts into for this game (play/other_system.py): its icon,
        Windows' in "Play (Reboot into ...)" (restart_label.RestartLabel, painted over it)."""
        self._game_playable = playable and not running
        if running != self._game_running:
            self._game_running = running
            self.refresh_proton()  # (Not changed while the game runs)
        self._install = install
        self._update = update and not install and not running
        self._delete = None
        into_windows = restart == other_system.WINDOWS and not running and not install
        self.restart_label.setVisible(into_windows)
        if install:
            # Its own buttons (a source each: a logo, or a place's dot), the size and the ring painted over it
            if sources is None:
                sources = [(source, "")] if source else []
            shown = [self._source_icon(kind) if kind != "copy" else color for kind, color in sources]
            self.download_label.set_sources(shown, size, size_loading, enabled=playable, job=job, confirm=confirm)
            self.download_label.show()
            self.play_btn.setIcon(QIcon())
            self.play_btn.setText("")
            where = {"proton": "Proton Drive", "steam": "Steam", "torrent": "qBittorrent",
                     "launcher": self._launcher_name()}.get(sources[0][0] if len(sources) == 1 else None)
            self.play_btn.setToolTip(f"Leaves only {format_size(confirm[1])} free on this hard drive: what's written to it "
                                     "now comes out in small pieces, slow to read. Pressed again: it starts" if confirm else
                                     f"Download from {where}" + (f": {format_size(size)}" if size else "")
                                     if where else "Download: from where each button says (a dot: the place of its colour)")
        else:
            self.download_label.hide()
            svg = SVG_DOWNLOAD if self._update else SVG_SHIELD if restart == other_system.EAC else SVG_PLAY
            if into_windows:
                self.play_btn.setIcon(QIcon())
            elif self.play_btn.icon().isNull() or svg != self._play_svg:
                self._play_svg = svg
                self.play_btn.setIcon(svg_icon(svg))
            self.play_btn.setText("" if into_windows else "Playing" if running else "Update" if self._update else "Play")
            self.play_btn.setToolTip(
                "Behind Steam's current version: online, its servers would turn it away. Updates it (only what "
                "changed downloads); Play comes back once done" if self._update
                else f"Restarts into {other_system.NAMES[restart]} to play it" if restart else "")
        # Download: enabled while it has buttons (they grey themselves out), so they get the mouse
        self.play_btn.setEnabled(self._game_playable or (install and (bool(sources) or job is not False)))
        if not self._play_glow.active:
            set_style(self.play_btn, self._play_style())
        self._ensure_focus_valid()
        self._update_button_highlight()

    def set_game_delete(self, text: str, enabled: bool, confirming: bool):
        """Play reads Delete: the storage panel's selected row has the game (text: Delete, or Confirm /
        Delete ×3 once pressed; enabled: no job running, the game not being played)."""
        self._game_playable = enabled
        self._game_running = False
        self._install = False
        self._update = False
        self._delete = (text, confirming)
        self.download_label.hide()
        self.restart_label.hide()
        self.play_btn.setIcon(QIcon())
        self.play_btn.setText(text)
        self.play_btn.setToolTip("Delete it from the selected place (pressed again: done)")
        self.play_btn.setEnabled(enabled)
        self._play_glow.stop()
        self._ensure_focus_valid()
        self._update_button_highlight()

    def _play_style(self) -> str:
        if self._delete is not None:
            if not self._game_playable:
                return PLAY_BTN_STYLE_DISABLED
            return DELETE_BTN_STYLE_CONFIRM if self._delete[1] else DELETE_BTN_STYLE
        return PLAY_BTN_STYLE_RUNNING if self._game_running else get_play_button_style(self._game_playable,
                                                                                         self._install or self._update)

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

    def set_sync_status(self, status: SyncStatus):
        self.backup_section.set_sync_status(status)

    def set_ludusavi_status(self, status: LudusaviStatus | None, machine: str = ""):
        """What is happening to the game's saves now (None: nothing; the backup table's top row)."""
        self.backup_section.set_live(status, machine)

    def _launcher_name(self) -> str | None:
        """The publisher's launcher the shown game comes with (play/launchers.py), None: none."""
        launcher = launchers.of(self.current_game.source) if self.current_game else None
        return launcher.name if launcher else None

    def set_launcher_icon(self, name: str, image):
        """A publisher's launcher's own icon (ui/interface/launcher_icons.py), for Download's button."""
        self._launcher_icons[name] = QIcon(QPixmap.fromImage(image))

    def _source_icon(self, kind: str) -> QIcon:
        name = self._launcher_name() if kind == "launcher" else None
        if name in self._launcher_icons:
            return self._launcher_icons[name]
        svg = {"proton": SVG_PROTON_DRIVE, "steam": SVG_STEAM, "torrent": SVG_QBITTORRENT,
               "launcher": SVG_DOWNLOAD}.get(kind)
        if svg not in self._source_icons:
            self._source_icons[svg] = svg_icon(svg) if svg else QIcon()
        return self._source_icons[svg]

    def set_download_progress(self, fraction: float | None):
        """The download running for this game: its Cancel button's fill."""
        self.download_label.set_progress(fraction)

    def _on_play_clicked(self):
        if not self.current_game:
            return
        if self._delete is not None:
            self.delete_requested.emit(self.current_game)
        elif self._install:
            self.download_label.activate()  # (Enter / A: the source the focus is on, or Cancel)
        elif self._update:
            self.update_requested.emit(self.current_game)
        else:
            self.play_requested.emit(self.current_game)

    def set_incompatible_games(self, titles: set[str]):
        """The games that don't run here (normalized titles): their D-BOX button greyed out."""
        self._incompatible = set(titles)

    def _on_dbox_toggled(self, on: bool):
        self._dbox_on = on
        self._show_dbox(on)

    def _show_dbox(self, on: bool):
        """The D-BOX button's look: its logo orange (on) or grey (off). It does nothing yet."""
        icon = self._dbox_icons[on]
        if icon is None:  # No logo: its name
            self.dbox_btn.setIcon(QIcon())
            self.dbox_btn.setText("D-BOX")
            set_style(self.dbox_btn, SECONDARY_BTN_STYLE + (f"QPushButton {{ color: {DBOX_OFF}; }}" if not on else ""))
        else:
            self.dbox_btn.setIcon(icon[0])
            self.dbox_btn.setIconSize(icon[1])
        self.dbox_btn.setToolTip("D-BOX: on" if on else "D-BOX: off")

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

    def refresh_proton(self):
        """The Proton button's look: grey (the newest build), orange (put back on an earlier one, or with players'
        launch options), yellow (it closed right after starting: another choice may do better); greyed out with
        nothing else to choose, or while the game runs. A dot: players suggest something, nothing is chosen."""
        choice = proton_choice(self.current_game) if self.current_game else proton.Choice()
        self.proton_btn.setEnabled(choice.others and not self._game_running)
        color = PROTON_FAILED if choice.failed and choice.others else PROTON_PUT_BACK if choice.changed else TEXT_SECONDARY
        icon = svg_icon(SVG_PROTON_TIPS if choice.tips else SVG_PROTON, color)
        off = svg_icon(SVG_PROTON, PROTON_OFF)  # Clearly darker: Qt's own grey is as light as the newest build's
        icon.addPixmap(off.pixmap(ICON_SIZE * 4), QIcon.Mode.Disabled)
        self.proton_btn.setIcon(icon)
        if choice.used is None:
            self.proton_btn.setToolTip("")
            return
        says = [f"Proton: {' '.join([proton.label(choice.used), *choice.options])}"]
        if choice.missing:
            says.append(f"{proton.label(choice.missing)} isn't here yet")
        if choice.failed:
            says.append("it closed right after starting")
        if choice.tips:
            says.append("players suggest something")
        self.proton_btn.setToolTip(", ".join(says))

    def _on_proton_clicked(self):
        if self.current_game:
            self.proton_requested.emit(self.current_game)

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
    #   series:  [wifi] [Proton] [D-BOX]  Previous Title  Next Title   (wifi: online / offline; greyed out but for
    #            Windows games; Proton: which build, greyed out with one to choose from; D-BOX: on / off, does nothing yet)
    #   storage panel (moves its own focus inside: nav_up/down/left/right, activate, back)
    # Left / Right: along the row; Right from a storage row -> Play, what it does there (greyed out: Minimize);
    #   from the end of the main or series row -> Minimize (past the tables); Left from the leftmost button of any row -> back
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

    def set_nav_button_styles(self, btn: QPushButton, style: str, focused_style: str):
        """A window button's styles changed (the fullscreen one: green to enter, yellow to leave)."""
        if btn in self._extra_button_styles:
            self._extra_button_styles[btn] = (style, focused_style)
            self._update_button_highlight()

    def add_nav_button(self, btn: QPushButton, style: str, focused_style: str):
        """Add an external button to the window row (top-right corner)."""
        self._extra_button_styles[btn] = (style, focused_style)
        self._window_buttons.append(btn)
        btn.setStyleSheet(style)

    def _rows(self) -> tuple[list[QPushButton], list[QPushButton], list[QPushButton]]:
        """(window, main, series) rows: their buttons that can take the focus."""
        window = [b for b in self._window_buttons if b.isVisible()]
        main = [b for b in self._main_buttons() if self._focusable(b)]
        series = [b for b in self._series_buttons() if b.isVisible() and b.isEnabled()]
        return window, main, series

    def _series_buttons(self) -> tuple[QPushButton, ...]:
        return (self.online_btn, self.proton_btn, self.dbox_btn, self.prev_title_btn, self.next_title_btn)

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

    def _in_controller_bar(self) -> bool:
        return self._focused_btn is self.controller_bar

    def set_controllers(self, players: list):
        """The controllers connected (ControllerBar.set_players); the focus leaves their row once there's none."""
        self.controller_bar.set_players(players)
        self._ensure_focus_valid()
        self._update_button_highlight()

    def window_row_focused(self) -> bool:
        return self._focused_btn in self._window_buttons

    def focus_window_row(self) -> bool:
        """Focus Minimize (from the sidebar's search box / filter)."""
        window, _, _ = self._rows()
        if not window:
            return False
        self._set_focus_button(window[0])
        return True

    def nav_target(self, widget: QWidget) -> QPushButton | StoragePanel | None:
        """What a click on widget gives the controller's focus to: the button it's in (one that can take
        the focus), or the storage panel; None: nothing of this panel's."""
        window, main, series = self._rows()
        for btn in (*window, *main, *series):
            if btn is widget or btn.isAncestorOf(widget):
                return btn
        panel = self.storage_panel
        if panel.is_active() and (panel is widget or panel.isAncestorOf(widget)):
            return panel
        return None

    def focus_target(self, target: QPushButton | StoragePanel):
        """The controller's focus on target (nav_target's)."""
        self._buttons_active = True
        self._set_focus_button(target)

    def _set_focus_button(self, btn):
        """Focus a button, the storage panel or the controllers' row."""
        if btn is not self.play_btn:
            self.storage_panel.reset_confirm()  # Delete asks again
        if btn is self.controller_bar:
            self.controller_bar.enter()
        elif self._in_controller_bar():
            self.controller_bar.leave()  # (A label picked up is put down where it is)
        self._focused_btn = btn
        if btn in self._main_buttons():
            self._last_main_btn = btn
        self._update_button_highlight()

    def _update_button_highlight(self):
        self.storage_panel.set_focused(self._in_storage_panel() and self._buttons_active)
        self.controller_bar.set_focus_shown(self._in_controller_bar() and self._buttons_active)
        for btn in self._all_buttons():
            focused = btn is self._focused_btn and self._buttons_active and focus_shown()
            if btn in self._extra_button_styles:
                style, focused_style = self._extra_button_styles[btn]
                set_style(btn, focused_style if focused else style)
            elif btn is self.play_btn and self._delete is not None:
                self._play_glow.stop()
                set_style(btn, DELETE_BTN_STYLE_FOCUSED if focused and self._game_playable and not self._delete[1]
                          else self._play_style())
            elif btn is self.play_btn and self._install:
                self._play_glow.stop()
                set_style(btn, DOWNLOAD_HOST_STYLE)  # Its buttons are painted (and lit) by the label
                self.download_label.set_focused(focused)
            elif btn is self.play_btn:
                if (focused or self._play_hovered) and self._game_playable and not self._install and not self._update:
                    self._play_glow.start()  # Animates the button's style itself
                else:
                    self._play_glow.stop()
                    # Download: no animation, just its hover colour while focused
                    set_style(btn, INSTALL_BTN_STYLE_FOCUSED if focused and (self._install or self._update)
                              and self._game_playable
                              else self._play_style())
            else:
                set_style(btn, SECONDARY_BTN_STYLE_FOCUSED if focused else SECONDARY_BTN_STYLE)

    def _clear_button_highlight(self):
        saved, self._buttons_active = self._buttons_active, False
        self._update_button_highlight()
        self._buttons_active = saved

    def _focusable(self, btn: QPushButton) -> bool:
        """The controller can land on it: shown, not greyed out; Download, while one of its sources (or Cancel)
        can be pressed (greyed-out sources leave it enabled only for the mouse's hover)."""
        if btn.isHidden() or not btn.isEnabled():
            return False
        return not (btn is self.play_btn and self._install) or self.download_label.usable()

    def _first_main_button(self) -> QPushButton:
        """Play, unless it's greyed out: Change Art."""
        return self.play_btn if self._focusable(self.play_btn) else self.change_cover_btn

    def _last_or_first_main_button(self) -> QPushButton:
        """The main row button last focused, if it can still be."""
        return self._last_main_btn if self._focusable(self._last_main_btn) else self._first_main_button()

    def reset_button_focus(self):
        self._buttons_active = True
        self._set_focus_button(self._first_main_button())

    def clear_button_focus(self):
        if self._in_controller_bar():
            self.controller_bar.leave()
        self._buttons_active = False
        self._focused_btn = self._first_main_button()
        self._last_main_btn = self._focused_btn
        self._clear_button_highlight()

    def _ensure_focus_valid(self):
        """Don't sit on a button that got greyed out (new game, install state changed)."""
        btn = self._focused_btn
        if self._in_controller_bar():
            if not self.controller_bar.has_players():  # The last controller unplugged
                self._set_focus_button(self._first_main_button())
        elif self._in_storage_panel():
            if not self.storage_panel.is_active():  # New game has no storage panel
                self._set_focus_button(self._first_main_button())
        elif btn in self._series_buttons() and not (btn.isVisible() and btn.isEnabled()):
            # The other title first, then the D-BOX button, then the Proton and wifi ones
            _, _, series = self._rows()
            series.sort(key=lambda b: (b is self.online_btn, b is self.proton_btn, b is self.dbox_btn))
            self._set_focus_button(series[0] if series else self._last_or_first_main_button())
        elif btn is self.play_btn and not self._focusable(btn):
            self._set_focus_button(self._first_main_button())


    def focus_next_button(self) -> bool:
        """Move focus right; from a storage row to Play; from the end of the main or series row to Minimize (the
        tables right of them are never focused). Returns False if already at the end (Close)."""
        if self._in_controller_bar():
            self.controller_bar.step(1)  # (Its last label: stays)
            return True
        if self._in_storage_panel():
            if self.storage_panel.selected_row() >= 0 and self._focusable(self.play_btn):
                self._set_focus_button(self.play_btn)  # On to what Play does on that row
                return True
            self.storage_panel.unselect()  # Left by the d-pad: no row (Play plays again)
            return self.focus_window_row()
        if self._focused_btn is self.play_btn and self._install and self.download_label.move(1):
            return True  # The next of Download's sources
        row = self._row_of(self._focused_btn)
        i = row.index(self._focused_btn) if self._focused_btn in row else -1
        if 0 <= i < len(row) - 1:
            self._set_focus_button(row[i + 1])
            return True
        if self._focused_btn in self._window_buttons:
            return False
        return self.focus_window_row()

    def focus_prev_button(self) -> bool:
        """Move focus left within the row. Returns False (-> game list) at the left edge
        of a row."""
        if self._in_controller_bar():
            self.controller_bar.step(-1)  # (Its first label: stays)
            return True
        if self._in_storage_panel():
            if self.storage_panel.nav_left():
                return True
            self.storage_panel.unselect()  # Left by the d-pad: no row (Play plays again)
            return False
        if self._focused_btn is self.play_btn and self._install and self.download_label.move(-1):
            return True  # The previous of Download's sources
        row = self._row_of(self._focused_btn)
        i = row.index(self._focused_btn) if self._focused_btn in row else -1
        if i > 0:
            self._set_focus_button(row[i - 1])
            return True
        return False  # Left edge of any row (incl. Minimize): back to the game list

    def activate_focused(self):
        """A / Enter: press the focused button; on a storage row: the first time on to Play (what it does on that
        row), again (B from Play comes back to it) the row opened (Play greyed out: opened at once); on the
        controllers' row: its label picked up, or put down."""
        if self._in_controller_bar():
            self.controller_bar.activate()
        elif self._in_storage_panel():
            if self.storage_panel.first_press() and self._focusable(self.play_btn):
                self._set_focus_button(self.play_btn)
            else:
                self.storage_panel.activate()
        elif self._focused_btn is not None and self._focused_btn.isVisible():
            self._focused_btn.click()

    def _series_target(self, above: QPushButton) -> QPushButton | None:
        """The series row button Down goes to from a main row button."""
        wifi, previous, following = self.online_btn, self.prev_title_btn, self.next_title_btn
        order = {
            self.play_btn: (wifi, self.dbox_btn, previous, following),
            self.change_cover_btn: (following, previous, self.dbox_btn, wifi),
        }.get(above, (previous, following, self.dbox_btn, wifi))
        for btn in order:
            if btn.isVisible() and btn.isEnabled():
                return btn
        return None

    def handle_back(self) -> bool:
        """B / Escape: to Play when the game can be played, from anywhere but Play and the window buttons (from
        the storage panel its row unselected first: Play plays again); on Play while it acts on the storage
        panel's selected row (its Download / Delete): back to that row. False: not handled, back to the game list."""
        if not self._buttons_active or self._focused_btn in self._window_buttons:
            return False
        if self._in_controller_bar():
            if self.controller_bar.picked() is not None:
                self.controller_bar.put_down()
            else:
                self._set_focus_button(self.play_btn)
            return True
        if self._focused_btn is self.play_btn:
            if self.storage_panel.is_active() and self.storage_panel.selected_row() >= 0:
                self._set_focus_button(self.storage_panel)
                return True
            return False
        self.storage_panel.unselect()  # (The window then says what Play does: set_game_playable)
        if self._plays():
            self._set_focus_button(self.play_btn)
            return True
        return False

    def _plays(self) -> bool:
        """Play can start the game now (it isn't Download, Delete, Playing nor greyed out)."""
        return self._game_playable and not self._install and self._delete is None and self._focusable(self.play_btn)

    def focus_down(self) -> bool:
        """Controllers' row -> Play; window row -> main row -> series row -> storage panel."""
        if self._in_controller_bar():
            if self.controller_bar.picked() is None:
                self._set_focus_button(self.play_btn)
            return True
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
        """Storage panel -> series row -> main row -> window row; Play -> the controllers' row (any connected)."""
        window, main, series = self._rows()
        btn = self._focused_btn
        if self._in_controller_bar():
            return True  # (Its top: stays)
        if btn is self.play_btn and self.controller_bar.has_players():
            self._set_focus_button(self.controller_bar)
        elif self._in_storage_panel():
            if not self.storage_panel.nav_up():
                # Top row: up to the series row (else the main row), the row no longer selected
                self.storage_panel.unselect()
                self._set_focus_button(series[0] if series else self._last_or_first_main_button())
        elif btn in (self.online_btn, self.proton_btn, self.dbox_btn, self.prev_title_btn):
            self._set_focus_button(self._first_main_button())
        elif btn is self.next_title_btn:
            self._set_focus_button(self.change_cover_btn)
        elif btn in main and window:
            self._set_focus_button(window[0])
        else:
            return False
        return True
