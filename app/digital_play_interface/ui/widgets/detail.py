"""Game detail panel with hero, rankings, and action buttons."""

from PyQt6.QtCore import Qt, pyqtSignal, QSize
from PyQt6.QtGui import QPixmap, QIcon
from PyQt6.QtWidgets import (
    QScrollArea, QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QStyle, QLabel,
)

from library import Game
from ..theme import TEXT, TEXT_SECONDARY, SECONDARY_BTN_STYLE, get_play_button_style
from .hero import HeroBackgroundWidget, ContentOverlayWidget, HERO_CLEAR_HEIGHT
from .rank_table import RankingsTable
from .links import GameLinksSection
from .ludusavi_status import LudusaviStatusIndicator, LudusaviStatus


class ButtonFocusManager:
    """Manages keyboard focus between buttons."""

    def __init__(self, buttons: list[QPushButton], play_button: QPushButton):
        self._buttons = buttons
        self._play_button = play_button
        self._current_index = 0

    def focus_next(self):
        visible = [b for b in self._buttons if b.isVisible()]
        if not visible:
            return
        self._current_index = (self._current_index + 1) % len(visible)
        visible[self._current_index].setFocus()

    def focus_prev(self):
        visible = [b for b in self._buttons if b.isVisible()]
        if not visible:
            return
        self._current_index = (self._current_index - 1) % len(visible)
        visible[self._current_index].setFocus()

    def focus_play(self):
        if self._play_button.isVisible():
            self._play_button.setFocus()
            self._current_index = self._buttons.index(self._play_button)

    def activate_focused(self):
        visible = [b for b in self._buttons if b.isVisible()]
        if visible and 0 <= self._current_index < len(visible):
            visible[self._current_index].click()


class GameDetail(QScrollArea):
    """Right panel showing game details."""

    change_cover_requested = pyqtSignal(Game)
    play_requested = pyqtSignal(Game)
    setup_requested = pyqtSignal(Game)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.current_game: Game | None = None
        self._game_configured = False

        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self.container = HeroBackgroundWidget()
        self.setWidget(self.container)

        # Ludusavi indicator overlay
        self.ludusavi_indicator = LudusaviStatusIndicator(self.container)
        self.ludusavi_indicator.move(12, HERO_CLEAR_HEIGHT - 36)
        self.ludusavi_indicator.raise_()

        self._setup_layout()

    def _setup_layout(self):
        main_layout = QVBoxLayout(self.container)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # Space for hero
        main_layout.addSpacing(HERO_CLEAR_HEIGHT)

        # Content overlay
        self.content_overlay = ContentOverlayWidget()
        main_layout.addWidget(self.content_overlay, 1)

        content_layout = QVBoxLayout(self.content_overlay)
        content_layout.setContentsMargins(16, 16, 16, 16)
        content_layout.setSpacing(12)

        # Title label (fallback when no logo available)
        self.title_label = QLabel()
        self.title_label.setStyleSheet(f"color: {TEXT}; font-size: 24px; font-weight: bold;")
        self.title_label.setWordWrap(True)
        self.title_label.hide()  # Hidden by default - logo shown in hero instead
        content_layout.addWidget(self.title_label)

        # Tags
        self.tags_label = QLabel()
        self.tags_label.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 12px;")
        self.tags_label.hide()
        content_layout.addWidget(self.tags_label)

        # Buttons
        btn_row = QHBoxLayout()

        self.play_btn = QPushButton("  Play")
        self.play_btn.setFixedWidth(100)
        self.play_btn.setIconSize(QSize(16, 16))
        self.play_btn.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_MediaPlay))
        self.play_btn.clicked.connect(self._on_play_clicked)
        self.play_btn.setEnabled(False)
        self.play_btn.setStyleSheet(get_play_button_style(False))
        self.play_btn.hide()
        btn_row.addWidget(self.play_btn)

        self.setup_btn = QPushButton("  Setup")
        self.setup_btn.setFixedWidth(90)
        self.setup_btn.setIconSize(QSize(16, 16))
        self.setup_btn.setIcon(QIcon.fromTheme("configure"))
        self.setup_btn.setStyleSheet(SECONDARY_BTN_STYLE)
        self.setup_btn.clicked.connect(self._on_setup_clicked)
        self.setup_btn.hide()
        btn_row.addWidget(self.setup_btn)

        self.change_cover_btn = QPushButton("  Change Art")
        self.change_cover_btn.setFixedWidth(120)
        self.change_cover_btn.setIconSize(QSize(16, 16))
        self.change_cover_btn.setIcon(QIcon.fromTheme("draw-brush"))
        self.change_cover_btn.setStyleSheet(SECONDARY_BTN_STYLE)
        self.change_cover_btn.clicked.connect(self._on_change_cover_clicked)
        self.change_cover_btn.hide()
        btn_row.addWidget(self.change_cover_btn)

        btn_row.addStretch()
        content_layout.addLayout(btn_row)

        self._button_manager = ButtonFocusManager(
            buttons=[self.play_btn, self.setup_btn, self.change_cover_btn],
            play_button=self.play_btn,
        )

        # Rankings and Links side by side
        info_row = QHBoxLayout()
        info_row.setSpacing(24)

        self.rankings_table = RankingsTable()
        info_row.addWidget(self.rankings_table, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)

        self.links_section = GameLinksSection()
        info_row.addWidget(self.links_section, 1, Qt.AlignmentFlag.AlignTop)

        content_layout.addLayout(info_row)

        content_layout.addStretch()

    def set_game(self, game: Game | None):
        self.current_game = game

        if not game:
            self.title_label.clear()
            self.title_label.hide()
            self.tags_label.hide()
            self.container.clear()
            self.rankings_table.set_game(None)
            self.links_section.set_game(None)
            self.play_btn.hide()
            self.setup_btn.hide()
            self.change_cover_btn.hide()
            return

        # Store title for fallback (shown if no logo loads)
        self.title_label.setText(game.title)
        self.title_label.hide()  # Will show as fallback if no logo

        # Clear previous art
        self.container.clear()

        if game.tags:
            self.tags_label.setText(" • ".join(game.tags))
            self.tags_label.show()
        else:
            self.tags_label.hide()

        self.rankings_table.set_game(game)
        self.links_section.set_game(game.normalized_title)

        self.play_btn.show()
        self.setup_btn.show()
        self.change_cover_btn.show()

    def set_game_configured(self, configured: bool):
        self._game_configured = configured
        self.play_btn.setEnabled(configured)
        self.play_btn.setStyleSheet(get_play_button_style(configured))

    def set_hero(self, pixmap: QPixmap):
        self.container.set_hero(pixmap)

    def set_logo(self, pixmap: QPixmap):
        self.container.set_logo(pixmap)
        if pixmap and not pixmap.isNull():
            self.title_label.hide()
        elif self.current_game:
            self.title_label.setText(self.current_game.title)
            self.title_label.show()

    def set_ludusavi_status(self, status: LudusaviStatus):
        self.ludusavi_indicator.set_status(status)

    def _on_play_clicked(self):
        if self.current_game:
            self.play_requested.emit(self.current_game)

    def _on_setup_clicked(self):
        if self.current_game:
            self.setup_requested.emit(self.current_game)

    def _on_change_cover_clicked(self):
        if self.current_game:
            self.change_cover_requested.emit(self.current_game)

    def get_button_manager(self) -> ButtonFocusManager:
        return self._button_manager
