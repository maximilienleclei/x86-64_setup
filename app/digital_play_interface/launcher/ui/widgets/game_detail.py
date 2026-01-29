"""Game detail panel showing hero banner and rankings."""

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import (
    QFrame, QVBoxLayout, QLabel, QTableWidget, QTableWidgetItem,
    QHeaderView, QWidget, QHBoxLayout, QPushButton, QScrollArea,
)

from ...core.models import Game
from ...core.sources import get_source_name, get_source_color
from ..themes import (
    STEAM_TEXT, STEAM_TEXT_DIM, STEAM_DARK_BG_LIGHT, STEAM_DARK_BG_HOVER,
)

# Hero banner dimensions
HERO_HEIGHT = 200


class GameDetail(QScrollArea):
    """Right panel showing details for the selected game."""

    change_cover_requested = pyqtSignal(Game)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("detail_frame")
        self.current_game: Game | None = None

        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        # Container widget
        container = QWidget()
        self.setWidget(container)

        # Layout
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # Hero banner
        self.hero_label = QLabel()
        self.hero_label.setMinimumHeight(HERO_HEIGHT)
        self.hero_label.setMaximumHeight(HERO_HEIGHT)
        self.hero_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hero_label.setStyleSheet(f"background-color: {STEAM_DARK_BG_LIGHT};")
        self.hero_label.setScaledContents(False)
        layout.addWidget(self.hero_label)

        # Content below hero
        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(16, 16, 16, 16)
        content_layout.setSpacing(12)

        # Title
        self.title_label = QLabel("Select a game")
        self.title_label.setStyleSheet(f"color: {STEAM_TEXT}; font-size: 24px; font-weight: bold;")
        self.title_label.setWordWrap(True)
        content_layout.addWidget(self.title_label)

        # Source count
        self.source_count_label = QLabel("")
        self.source_count_label.setStyleSheet(f"color: {STEAM_TEXT_DIM}; font-size: 14px;")
        content_layout.addWidget(self.source_count_label)

        # Change art button
        self.change_cover_btn = QPushButton("Change Art")
        self.change_cover_btn.setFixedWidth(120)
        self.change_cover_btn.setStyleSheet(f"""
            QPushButton {{
                background-color: {STEAM_DARK_BG_LIGHT};
                color: {STEAM_TEXT};
                border: none;
                border-radius: 4px;
                padding: 8px 16px;
                font-size: 12px;
            }}
            QPushButton:hover {{
                background-color: {STEAM_DARK_BG_HOVER};
            }}
        """)
        self.change_cover_btn.clicked.connect(self._on_change_cover_clicked)
        self.change_cover_btn.hide()
        content_layout.addWidget(self.change_cover_btn)

        # Rankings section header
        rankings_header = QLabel("Rankings")
        rankings_header.setStyleSheet(f"color: {STEAM_TEXT}; font-size: 16px; font-weight: bold; margin-top: 16px;")
        content_layout.addWidget(rankings_header)

        # Rankings table (no internal scroll - parent ScrollArea handles it)
        self.rankings_table = QTableWidget()
        self.rankings_table.setColumnCount(2)
        self.rankings_table.setHorizontalHeaderLabels(["Rank", "Source"])
        self.rankings_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.rankings_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.rankings_table.setColumnWidth(0, 70)
        self.rankings_table.verticalHeader().setVisible(False)
        self.rankings_table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.rankings_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.rankings_table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content_layout.addWidget(self.rankings_table)

        content_layout.addStretch()
        layout.addWidget(content)

    def set_game(self, game: Game | None):
        """Display details for a game."""
        self.current_game = game

        if not game:
            self._show_empty()
            return

        # Update title
        self.title_label.setText(game.title)
        self.source_count_label.setText(f"Appears in {game.source_count} ranking sources")

        # Clear hero
        self.hero_label.clear()
        self.hero_label.setStyleSheet(f"background-color: {STEAM_DARK_BG_LIGHT};")

        # Show button
        self.change_cover_btn.show()

        # Update rankings table
        self._populate_rankings(game)

    def _show_empty(self):
        """Show empty state."""
        self.title_label.setText("Select a game")
        self.source_count_label.setText("")
        self.hero_label.clear()
        self.change_cover_btn.hide()
        self.rankings_table.setRowCount(0)

    def _on_change_cover_clicked(self):
        """Handle change art button click."""
        if self.current_game:
            self.change_cover_requested.emit(self.current_game)

    def _populate_rankings(self, game: Game):
        """Populate the rankings table."""
        rankings = sorted(game.rankings, key=lambda r: r.rank)

        self.rankings_table.setRowCount(len(rankings))

        for row, ranking in enumerate(rankings):
            rank_item = QTableWidgetItem(f"#{ranking.rank}")
            rank_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.rankings_table.setItem(row, 0, rank_item)

            source_widget = self._create_source_cell(ranking.source_id)
            self.rankings_table.setCellWidget(row, 1, source_widget)

        self.rankings_table.resizeRowsToContents()

        # Size table to fit all rows (no internal scroll)
        total_height = self.rankings_table.horizontalHeader().height()
        for row in range(self.rankings_table.rowCount()):
            total_height += self.rankings_table.rowHeight(row)
        self.rankings_table.setFixedHeight(total_height + 2)

    def _create_source_cell(self, source_id: str) -> QWidget:
        """Create a cell widget with color dot and source name."""
        widget = QWidget()
        layout = QHBoxLayout(widget)
        layout.setContentsMargins(4, 2, 4, 2)
        layout.setSpacing(8)

        dot = QLabel()
        dot.setFixedSize(12, 12)
        color = get_source_color(source_id)
        dot.setStyleSheet(f"background-color: {color}; border-radius: 6px;")
        layout.addWidget(dot)

        name = QLabel(get_source_name(source_id))
        name.setStyleSheet(f"color: {STEAM_TEXT};")
        layout.addWidget(name)
        layout.addStretch()

        return widget

    def set_hero(self, pixmap: QPixmap):
        """Set hero banner for current game."""
        if pixmap and not pixmap.isNull():
            # Scale to fit width while maintaining aspect ratio
            label_width = self.hero_label.width()
            if label_width < 100:
                label_width = 800  # Default width

            scaled = pixmap.scaledToWidth(
                label_width,
                Qt.TransformationMode.SmoothTransformation
            )

            # Crop height if needed
            if scaled.height() > HERO_HEIGHT:
                y = (scaled.height() - HERO_HEIGHT) // 2
                scaled = scaled.copy(0, y, scaled.width(), HERO_HEIGHT)

            self.hero_label.setPixmap(scaled)
