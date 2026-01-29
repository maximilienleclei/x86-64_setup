"""Source color legend widget."""

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QFrame, QVBoxLayout, QHBoxLayout, QLabel, QWidget, QScrollArea

from ...core.sources import get_all_sources
from ..themes import STEAM_TEXT, STEAM_TEXT_DIM, STEAM_DARK_BG_LIGHT


class SourceLegend(QScrollArea):
    """Widget showing a legend of all sources and their colors."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setMaximumHeight(200)

        # Container
        container = QWidget()
        self.setWidget(container)

        # Layout
        layout = QVBoxLayout(container)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(4)

        # Header
        header = QLabel("Sources")
        header.setStyleSheet(f"color: {STEAM_TEXT}; font-weight: bold; font-size: 12px;")
        layout.addWidget(header)

        # Add sources
        for source in get_all_sources():
            row = self._create_source_row(source.source_id, source.name, source.color)
            layout.addWidget(row)

        layout.addStretch()

    def _create_source_row(self, source_id: str, name: str, color: str) -> QWidget:
        """Create a row for a source with color dot and name."""
        widget = QWidget()
        layout = QHBoxLayout(widget)
        layout.setContentsMargins(0, 2, 0, 2)
        layout.setSpacing(8)

        # Color dot
        dot = QLabel()
        dot.setFixedSize(10, 10)
        dot.setStyleSheet(f"background-color: {color}; border-radius: 5px;")
        layout.addWidget(dot)

        # Source name
        label = QLabel(name)
        label.setStyleSheet(f"color: {STEAM_TEXT_DIM}; font-size: 11px;")
        layout.addWidget(label)
        layout.addStretch()

        return widget
