"""Game detail panel showing hero banner with logo and rankings."""

from PyQt6.QtCore import Qt, pyqtSignal, QSize
from PyQt6.QtGui import QPixmap, QIcon
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QLabel, QHBoxLayout, QPushButton, QScrollArea, QStyle,
)

from ...core.data import Game
from .ludusavi_status import LudusaviStatusIndicator, LudusaviStatus
from .hero_widget import HeroBackgroundWidget, ContentOverlayWidget, HERO_CLEAR_HEIGHT
from .rankings_table import RankingsTable
from .game_links_section import GameLinksSection
from .detail_buttons import (
    ButtonFocusManager, SECONDARY_BTN_STYLE, get_play_button_style,
)
from ..themes import STEAM_TEXT, STEAM_TEXT_DIM


class GameDetail(QScrollArea):
    """Right panel showing details for the selected game."""

    change_cover_requested = pyqtSignal(Game)
    play_requested = pyqtSignal(Game)
    setup_requested = pyqtSignal(Game)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("detail_frame")
        self.current_game: Game | None = None
        self._game_configured: bool = False

        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        # Container with hero background
        self.container = HeroBackgroundWidget()
        self.setWidget(self.container)

        # Status indicator
        self.ludusavi_indicator = LudusaviStatusIndicator(self.container)
        self.ludusavi_indicator.move(12, HERO_CLEAR_HEIGHT - 36)
        self.ludusavi_indicator.raise_()

        self._setup_layout()
        self._setup_buttons()

    def _setup_layout(self):
        """Set up the main layout."""
        main_layout = QVBoxLayout(self.container)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # Spacer to push content to blur zone
        main_layout.addSpacing(HERO_CLEAR_HEIGHT)

        # Content overlay with gradient background
        self.content_overlay = ContentOverlayWidget()
        main_layout.addWidget(self.content_overlay, 1)

        # Layout inside content overlay
        self._content_layout = QVBoxLayout(self.content_overlay)
        self._content_layout.setContentsMargins(16, 16, 16, 16)
        self._content_layout.setSpacing(12)

    def _setup_buttons(self):
        """Set up action buttons."""
        btn_row = QHBoxLayout()

        # Play button
        self.play_btn = QPushButton("  Play")
        self.play_btn.setFixedWidth(100)
        self.play_btn.setIconSize(QSize(16, 16))
        self.play_btn.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_MediaPlay))
        self.play_btn.clicked.connect(self._on_play_clicked)
        self.play_btn.setEnabled(False)
        self.play_btn.setStyleSheet(get_play_button_style(False))
        self.play_btn.hide()
        btn_row.addWidget(self.play_btn)

        # Setup button
        self.setup_btn = QPushButton("  Setup")
        self.setup_btn.setFixedWidth(90)
        self.setup_btn.setIconSize(QSize(16, 16))
        self.setup_btn.setIcon(QIcon.fromTheme("configure"))
        self.setup_btn.setStyleSheet(SECONDARY_BTN_STYLE)
        self.setup_btn.clicked.connect(self._on_setup_clicked)
        self.setup_btn.hide()
        btn_row.addWidget(self.setup_btn)

        # Change art button
        self.change_cover_btn = QPushButton("  Change Art")
        self.change_cover_btn.setFixedWidth(120)
        self.change_cover_btn.setIconSize(QSize(16, 16))
        self.change_cover_btn.setIcon(QIcon.fromTheme("draw-brush"))
        self.change_cover_btn.setStyleSheet(SECONDARY_BTN_STYLE)
        self.change_cover_btn.clicked.connect(self._on_change_cover_clicked)
        self.change_cover_btn.hide()
        btn_row.addWidget(self.change_cover_btn)

        btn_row.addStretch()
        self._content_layout.addLayout(btn_row)

        # Button focus manager
        self._button_manager = ButtonFocusManager(
            buttons=[self.play_btn, self.setup_btn, self.change_cover_btn],
            play_button=self.play_btn,
        )

        # Links section
        self.links_section = GameLinksSection()
        self._content_layout.addWidget(self.links_section)

        # Rankings header
        rankings_header_row = QHBoxLayout()
        rankings_header_row.setSpacing(8)
        rankings_header = QLabel("Rankings")
        rankings_header.setStyleSheet(f"""
            color: {STEAM_TEXT};
            font-size: 16px;
            font-weight: bold;
            margin-top: 8px;
            background: transparent;
        """)
        rankings_header_row.addWidget(rankings_header)

        self.source_count_label = QLabel("")
        self.source_count_label.setStyleSheet(
            f"color: {STEAM_TEXT_DIM}; font-size: 12px; margin-top: 10px; background: transparent;"
        )
        rankings_header_row.addWidget(self.source_count_label)
        rankings_header_row.addStretch()
        self._content_layout.addLayout(rankings_header_row)

        # Rankings table
        self.rankings_table = RankingsTable()
        self._content_layout.addWidget(self.rankings_table)

        self._content_layout.addStretch()

    def set_game(self, game: Game | None):
        """Display details for a game."""
        self.current_game = game

        if not game:
            self._show_empty()
            return

        # Update source count
        self.source_count_label.setText(f"Appears in {game.source_count} ranking sources")

        # Clear hero and logo
        self.container.clear()

        # Show buttons
        self.play_btn.show()
        self.setup_btn.show()
        self.change_cover_btn.show()

        # Update links section
        self.links_section.set_game(game)

        # Update rankings table
        self.rankings_table.populate(game.rankings)

    def _show_empty(self):
        """Show empty state."""
        self.source_count_label.setText("")
        self.container.clear()
        self.play_btn.hide()
        self.setup_btn.hide()
        self.change_cover_btn.hide()
        self.rankings_table.setRowCount(0)
        self.links_section.set_game(None)

    def _on_change_cover_clicked(self):
        """Handle change art button click."""
        if self.current_game:
            self.change_cover_requested.emit(self.current_game)

    def _on_play_clicked(self):
        """Handle play button click."""
        if self.current_game and self._game_configured:
            self.play_requested.emit(self.current_game)

    def _on_setup_clicked(self):
        """Handle setup button click."""
        if self.current_game:
            self.setup_requested.emit(self.current_game)

    def set_game_configured(self, configured: bool):
        """Update the play button based on whether game has launch config."""
        self._game_configured = configured
        self.play_btn.setEnabled(configured)
        self._button_manager.set_game_configured(configured)

    def set_hero(self, pixmap: QPixmap):
        """Set hero banner for current game."""
        self.container.set_hero(pixmap)

    def set_logo(self, pixmap: QPixmap):
        """Set logo for current game."""
        self.container.set_logo(pixmap)

    # --- Controller navigation methods ---

    def set_button_focus(self, focused: bool):
        """Set or clear focus on buttons."""
        self._button_manager.set_focus(focused)

    def navigate_button(self, delta: int) -> bool:
        """Navigate between buttons."""
        return self._button_manager.navigate(delta)

    def activate_focused_button(self):
        """Click the currently focused button."""
        self._button_manager.activate()

    # --- Status indicators ---

    def set_ludusavi_status(self, status: LudusaviStatus):
        """Update Ludusavi backup status indicator."""
        self.ludusavi_indicator.set_status(status)

    def resizeEvent(self, event):
        """Handle resize to reposition status indicator."""
        super().resizeEvent(event)
        margin = 12
        self.ludusavi_indicator.move(margin, HERO_CLEAR_HEIGHT - 36)
        self.ludusavi_indicator.raise_()

    # --- Links manager passthrough ---

    def set_links_manager(self, manager):
        """Set the game links manager."""
        self.links_section.set_links_manager(manager)
