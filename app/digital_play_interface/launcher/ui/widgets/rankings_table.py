"""Rankings table widget for game detail panel."""

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QWidget, QTableWidget, QTableWidgetItem, QHeaderView, QHBoxLayout, QLabel,
)

from ...core.data import get_source_name, get_source_color
from ..themes import STEAM_TEXT


class RankingsTable(QTableWidget):
    """Table displaying game rankings across sources."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setColumnCount(2)
        self.setHorizontalHeaderLabels(["Rank", "Source"])
        self.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.setColumnWidth(0, 70)
        self.verticalHeader().setVisible(False)
        self.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._setup_style()

    def _setup_style(self):
        """Apply transparent table styling."""
        self.setStyleSheet(f"""
            QTableWidget {{
                background-color: transparent;
                border: none;
            }}
            QTableWidget::item {{
                background-color: transparent;
                color: {STEAM_TEXT};
                padding: 4px;
            }}
            QHeaderView::section {{
                background-color: rgba(0, 0, 0, 0.3);
                color: {STEAM_TEXT};
                border: none;
                padding: 6px;
                font-weight: bold;
            }}
        """)
        self.viewport().setStyleSheet("background-color: transparent;")

    def populate(self, rankings: list):
        """Populate the rankings table.

        Args:
            rankings: List of Ranking objects with source_id and rank attributes.
        """
        sorted_rankings = sorted(rankings, key=lambda r: r.rank)
        self.setRowCount(len(sorted_rankings))

        for row, ranking in enumerate(sorted_rankings):
            rank_item = QTableWidgetItem(f"#{ranking.rank}")
            rank_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.setItem(row, 0, rank_item)

            source_widget = self._create_source_cell(ranking.source_id)
            self.setCellWidget(row, 1, source_widget)

        self.resizeRowsToContents()
        self._resize_to_content()

    def _create_source_cell(self, source_id: str) -> QWidget:
        """Create a cell widget with color dot and source name."""
        widget = QWidget()
        widget.setStyleSheet("background: transparent;")
        layout = QHBoxLayout(widget)
        layout.setContentsMargins(4, 2, 4, 2)
        layout.setSpacing(8)

        dot = QLabel()
        dot.setFixedSize(12, 12)
        color = get_source_color(source_id)
        dot.setStyleSheet(f"background-color: {color}; border-radius: 6px;")
        layout.addWidget(dot)

        name = QLabel(get_source_name(source_id))
        name.setStyleSheet(f"color: {STEAM_TEXT}; background: transparent;")
        layout.addWidget(name)
        layout.addStretch()

        return widget

    def _resize_to_content(self):
        """Resize table to fit all rows."""
        total_height = self.horizontalHeader().height()
        for row in range(self.rowCount()):
            total_height += self.rowHeight(row)
        self.setFixedHeight(total_height + 2)
