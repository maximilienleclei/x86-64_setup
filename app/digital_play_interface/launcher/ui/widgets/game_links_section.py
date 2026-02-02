"""Game links section widget for game detail panel."""

from PyQt6.QtCore import Qt, QEvent
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QLineEdit,
)

from ..themes import STEAM_TEXT, STEAM_TEXT_DIM


class GameLinksSection(QWidget):
    """Section displaying and managing game links."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._links_manager = None
        self._current_game = None
        self._link_widgets: list[QWidget] = []

        self._setup_ui()

    def _setup_ui(self):
        """Build the links section UI."""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        # Header row with + button
        header_row = QHBoxLayout()
        header_row.setSpacing(8)

        header = QLabel("Links")
        header.setStyleSheet(f"""
            color: {STEAM_TEXT};
            font-size: 16px;
            font-weight: bold;
            margin-top: 8px;
            background: transparent;
        """)
        header_row.addWidget(header)

        self.add_btn = QPushButton("+")
        self.add_btn.setFixedSize(24, 24)
        self.add_btn.setStyleSheet(f"""
            QPushButton {{
                background-color: rgba(45, 45, 45, 0.8);
                color: {STEAM_TEXT};
                border: none;
                border-radius: 4px;
                font-size: 16px;
                font-weight: bold;
            }}
            QPushButton:hover {{
                background-color: rgba(60, 60, 60, 0.9);
            }}
        """)
        self.add_btn.clicked.connect(self._on_add_clicked)
        self.add_btn.hide()
        header_row.addWidget(self.add_btn)
        header_row.addStretch()
        layout.addLayout(header_row)

        # Links list container
        self.links_container = QVBoxLayout()
        self.links_container.setSpacing(4)
        layout.addLayout(self.links_container)

        # Link input field (hidden by default)
        self.link_input = QLineEdit()
        self.link_input.setPlaceholderText("Paste link and press Enter...")
        self.link_input.setStyleSheet(f"""
            QLineEdit {{
                background-color: rgba(30, 30, 30, 0.8);
                color: {STEAM_TEXT};
                border: 1px solid rgba(100, 100, 100, 0.5);
                border-radius: 4px;
                padding: 6px;
            }}
        """)
        self.link_input.returnPressed.connect(self._on_link_submitted)
        self.link_input.installEventFilter(self)
        self.link_input.hide()
        layout.addWidget(self.link_input)

    def set_links_manager(self, manager):
        """Set the game links manager."""
        self._links_manager = manager

    def set_game(self, game):
        """Set the current game and refresh links."""
        self._current_game = game
        if game:
            self.add_btn.show()
            self.refresh()
        else:
            self.add_btn.hide()
            self.clear()

    def eventFilter(self, obj, event):
        """Handle escape key in link input."""
        if obj == self.link_input and event.type() == QEvent.Type.KeyPress:
            if event.key() == Qt.Key.Key_Escape:
                self._on_input_cancel()
                return True
        return super().eventFilter(obj, event)

    def _on_add_clicked(self):
        """Show the link input field."""
        self.add_btn.hide()
        self.link_input.show()
        self.link_input.setFocus()
        self.link_input.clear()

    def _on_input_cancel(self):
        """Cancel link input and restore + button."""
        self.link_input.clear()
        self.link_input.hide()
        self.add_btn.show()

    def _on_link_submitted(self):
        """Handle link submission."""
        url = self.link_input.text().strip()
        if url and self._current_game and self._links_manager:
            from ...core.integrations import GameLink
            link = GameLink(url=url)
            self._links_manager.add_link(self._current_game.normalized_title, link)

        self.link_input.clear()
        self.link_input.hide()
        self.add_btn.show()

        if url:
            self.refresh()

    def refresh(self):
        """Refresh the links display."""
        self.clear()
        if not self._current_game or not self._links_manager:
            return

        links = self._links_manager.get_links(self._current_game.normalized_title)
        for i, link in enumerate(links):
            link_row = QHBoxLayout()
            link_row.setSpacing(4)

            # Clickable link label
            link_label = QLabel(
                f'<a href="{link.url}" style="color: {STEAM_TEXT};">{link.display_text}</a>'
            )
            link_label.setOpenExternalLinks(True)
            link_label.setStyleSheet("background: transparent;")
            link_row.addWidget(link_label)

            # Delete button
            delete_btn = QPushButton("×")
            delete_btn.setFixedSize(20, 20)
            delete_btn.setStyleSheet(f"""
                QPushButton {{
                    background-color: transparent;
                    color: {STEAM_TEXT_DIM};
                    border: none;
                    font-size: 14px;
                }}
                QPushButton:hover {{
                    color: #ff6666;
                }}
            """)
            delete_btn.clicked.connect(lambda checked, idx=i: self._on_delete_link(idx))
            link_row.addWidget(delete_btn)
            link_row.addStretch()

            # Create container widget
            row_widget = QWidget()
            row_widget.setStyleSheet("background: transparent;")
            row_widget.setLayout(link_row)
            self._link_widgets.append(row_widget)
            self.links_container.addWidget(row_widget)

    def _on_delete_link(self, index: int):
        """Delete a link at the given index."""
        if self._current_game and self._links_manager:
            self._links_manager.remove_link(self._current_game.normalized_title, index)
            self.refresh()

    def clear(self):
        """Clear all link widgets."""
        for widget in self._link_widgets:
            self.links_container.removeWidget(widget)
            widget.setParent(None)
            widget.deleteLater()
        self._link_widgets.clear()
        self.link_input.hide()
