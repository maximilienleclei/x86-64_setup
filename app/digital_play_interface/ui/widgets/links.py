"""External links section for game detail panel."""

from PyQt6.QtCore import Qt, pyqtSignal, QEvent
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QLineEdit,
)

from links.utils import get_links, add_link, remove_link, open_link
from ..theme import TEXT, TEXT_SECONDARY


class GameLinksSection(QWidget):
    """Section displaying and managing external links for a game."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._normalized_title: str | None = None
        self._setup_ui()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        # Header
        header = QLabel("Links")
        header.setStyleSheet(f"color: {TEXT}; font-weight: bold;")
        layout.addWidget(header)

        # Links container
        self._links_layout = QVBoxLayout()
        self._links_layout.setSpacing(4)
        layout.addLayout(self._links_layout)

        # Add button in header row (hidden by default, shows when game selected)
        self._add_btn = QPushButton("+")
        self._add_btn.setFixedSize(24, 24)
        self._add_btn.setStyleSheet(f"""
            QPushButton {{
                background-color: rgba(45, 45, 45, 0.8);
                color: {TEXT};
                border: none;
                border-radius: 4px;
                font-size: 16px;
                font-weight: bold;
            }}
            QPushButton:hover {{
                background-color: rgba(60, 60, 60, 0.9);
            }}
        """)
        self._add_btn.clicked.connect(self._show_input)
        self._add_btn.hide()
        layout.addWidget(self._add_btn)

        # Link input field (hidden by default)
        self._url_input = QLineEdit()
        self._url_input.setPlaceholderText("Paste link and press Enter...")
        self._url_input.setStyleSheet(f"""
            QLineEdit {{
                background-color: rgba(30, 30, 30, 0.8);
                color: {TEXT};
                border: 1px solid rgba(100, 100, 100, 0.5);
                border-radius: 4px;
                padding: 6px;
            }}
        """)
        self._url_input.returnPressed.connect(self._on_add_link)
        self._url_input.installEventFilter(self)
        self._url_input.hide()
        layout.addWidget(self._url_input)

    def eventFilter(self, obj, event):
        """Handle escape key in link input."""
        if obj == self._url_input and event.type() == QEvent.Type.KeyPress:
            if event.key() == Qt.Key.Key_Escape:
                self._url_input.clear()
                self._url_input.hide()
                self._add_btn.show()
                return True
        return super().eventFilter(obj, event)

    def set_game(self, normalized_title: str | None):
        self._normalized_title = normalized_title
        if normalized_title:
            self._add_btn.show()
        else:
            self._add_btn.hide()
        self._url_input.hide()
        self._refresh_links()

    def _show_input(self):
        """Show the link input field."""
        self._add_btn.hide()
        self._url_input.show()
        self._url_input.setFocus()
        self._url_input.clear()

    def _refresh_links(self):
        # Clear existing
        while self._links_layout.count():
            item = self._links_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        if not self._normalized_title:
            return

        links = get_links(self._normalized_title)
        for i, url in enumerate(links):
            row = self._create_link_row(i, url)
            self._links_layout.addWidget(row)

    def _create_link_row(self, index: int, url: str) -> QWidget:
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        # Truncate display URL
        display = url if len(url) < 50 else url[:47] + "..."
        link_btn = QPushButton(display)
        link_btn.setStyleSheet(f"""
            QPushButton {{
                background: transparent;
                color: #66c0f4;
                border: none;
                text-align: left;
                padding: 2px;
            }}
            QPushButton:hover {{
                color: #99d0f7;
                text-decoration: underline;
            }}
        """)
        link_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        link_btn.clicked.connect(lambda: open_link(url))
        layout.addWidget(link_btn, 1)

        remove_btn = QPushButton("✕")
        remove_btn.setFixedWidth(24)
        remove_btn.setStyleSheet(f"""
            QPushButton {{
                background: transparent;
                color: {TEXT_SECONDARY};
                border: none;
            }}
            QPushButton:hover {{
                color: #E74C3C;
            }}
        """)
        remove_btn.clicked.connect(lambda checked, idx=index: self._on_remove_link(idx))
        layout.addWidget(remove_btn)

        return row

    def _on_add_link(self):
        url = self._url_input.text().strip()
        if url and self._normalized_title:
            add_link(self._normalized_title, url)
        self._url_input.clear()
        self._url_input.hide()
        self._add_btn.show()
        if url:
            self._refresh_links()

    def _on_remove_link(self, index: int):
        if self._normalized_title:
            remove_link(self._normalized_title, index)
            self._refresh_links()
