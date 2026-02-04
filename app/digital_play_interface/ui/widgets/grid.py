"""Scrollable grid of game cards."""

from PyQt6.QtCore import Qt, pyqtSignal, QTimer
from PyQt6.QtWidgets import (
    QScrollArea, QWidget, QGridLayout, QLabel,
)

from library.models import Game
from ..theme import COVER_WIDTH, TEXT_SECONDARY
from .card import GameCard

# How many cards to create per batch
BATCH_SIZE = 50


class GameGrid(QScrollArea):
    """Scrollable grid displaying game cards."""

    game_selected = pyqtSignal(Game)
    change_cover_requested = pyqtSignal(Game)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.games: list[Game] = []
        self.cards: dict[int, GameCard] = {}  # game_id -> card
        self.selected_game_id: int | None = None
        self._batch_index = 0
        self._columns = 6
        self._batch_timer: QTimer | None = None

        # Configure scroll area
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        # Container widget
        self.container = QWidget()
        self.setWidget(self.container)

        # Grid layout
        self.grid_layout = QGridLayout(self.container)
        self.grid_layout.setSpacing(8)
        self.grid_layout.setContentsMargins(16, 16, 16, 16)
        self.grid_layout.setAlignment(
            Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft
        )

        # Empty state label
        self.empty_label = QLabel("No games found")
        self.empty_label.setStyleSheet(
            f"color: {TEXT_SECONDARY}; font-size: 16px;"
        )
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.hide()

    def set_games(self, games: list[Game]):
        """Set games to display in the grid."""
        self.games = games
        self.cards.clear()
        self.selected_game_id = None
        self._rebuild_grid()

    def _rebuild_grid(self):
        """Clear and start batch loading cards."""
        # Stop any existing batch timer
        if self._batch_timer:
            self._batch_timer.stop()
            self._batch_timer = None

        # Clear existing widgets
        while self.grid_layout.count():
            item = self.grid_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        self.cards.clear()

        if not self.games:
            self.empty_label.show()
            self.grid_layout.addWidget(self.empty_label, 0, 0)
            return

        self.empty_label.hide()
        self._columns = self._calculate_columns()
        self._batch_index = 0

        # Start batch loading
        self._load_next_batch()

    def _load_next_batch(self):
        """Load the next batch of cards."""
        start = self._batch_index
        end = min(start + BATCH_SIZE, len(self.games))

        for i in range(start, end):
            game = self.games[i]
            row = i // self._columns
            col = i % self._columns

            card = GameCard(game)
            card.clicked.connect(self._on_card_clicked)
            card.change_cover_requested.connect(self.change_cover_requested.emit)
            self.cards[game.id] = card
            self.grid_layout.addWidget(card, row, col)

        self._batch_index = end

        # Schedule next batch if more games remain
        if self._batch_index < len(self.games):
            self._batch_timer = QTimer()
            self._batch_timer.setSingleShot(True)
            self._batch_timer.timeout.connect(self._load_next_batch)
            self._batch_timer.start(10)  # 10ms delay between batches

    def _calculate_columns(self) -> int:
        """Calculate number of columns based on available width."""
        available_width = self.viewport().width() - 32  # Minus margins
        card_width = COVER_WIDTH + 24  # Card width plus spacing
        columns = max(1, available_width // card_width)
        return columns

    def resizeEvent(self, event):
        """Handle resize to recalculate grid columns."""
        super().resizeEvent(event)
        if self.games:
            old_columns = self._get_current_columns()
            new_columns = self._calculate_columns()
            if old_columns != new_columns:
                self._rebuild_grid()
                # Re-select the previously selected game
                if self.selected_game_id and self.selected_game_id in self.cards:
                    self.cards[self.selected_game_id].set_selected(True)

    def _get_current_columns(self) -> int:
        """Get current column count from grid layout."""
        if self.grid_layout.count() == 0:
            return 0
        return self.grid_layout.columnCount()

    def _on_card_clicked(self, game: Game):
        """Handle card click."""
        # Deselect previous
        if self.selected_game_id and self.selected_game_id in self.cards:
            self.cards[self.selected_game_id].set_selected(False)

        # Select new
        self.selected_game_id = game.id
        if game.id in self.cards:
            self.cards[game.id].set_selected(True)

        self.game_selected.emit(game)

    def select_game(self, game: Game | None):
        """Programmatically select a game."""
        # Deselect previous
        if self.selected_game_id and self.selected_game_id in self.cards:
            self.cards[self.selected_game_id].set_selected(False)

        if game and game.id in self.cards:
            self.selected_game_id = game.id
            self.cards[game.id].set_selected(True)
            # Scroll to card
            card = self.cards[game.id]
            self.ensureWidgetVisible(card)
        else:
            self.selected_game_id = None

    def get_card(self, game_id: int) -> GameCard | None:
        """Get card for a game ID."""
        return self.cards.get(game_id)

    def filter_games(self, query: str):
        """Filter displayed games by search query."""
        query = query.lower().strip()

        if not query:
            # Show all cards
            for card in self.cards.values():
                card.show()
            return

        # Filter cards
        for game_id, card in self.cards.items():
            matches = query in card.game.normalized_title
            card.setVisible(matches)
