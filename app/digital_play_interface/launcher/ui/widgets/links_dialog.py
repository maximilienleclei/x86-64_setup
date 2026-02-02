"""Dialog for managing game links."""

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QListWidget, QListWidgetItem,
    QPushButton, QLineEdit, QLabel, QWidget, QMessageBox,
)

from ...core.integrations import GameLink, GameLinksManager
from ..themes import STEAM_TEXT, STEAM_TEXT_DIM, STEAM_DARK_BG, STEAM_DARK_BG_LIGHT


class LinkEditWidget(QWidget):
    """Widget for editing a single link."""

    saved = pyqtSignal(str, str)  # title, url
    cancelled = pyqtSignal()

    def __init__(self, title: str = "", url: str = "", parent=None):
        super().__init__(parent)
        self._setup_ui(title, url)

    def _setup_ui(self, title: str, url: str):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        # Title input
        title_label = QLabel("Title:")
        title_label.setStyleSheet(f"color: {STEAM_TEXT}; font-size: 12px;")
        layout.addWidget(title_label)

        self.title_input = QLineEdit(title)
        self.title_input.setPlaceholderText("e.g., PCGamingWiki")
        self.title_input.setStyleSheet(f"""
            QLineEdit {{
                background-color: {STEAM_DARK_BG};
                color: {STEAM_TEXT};
                border: 1px solid #3a3a3a;
                border-radius: 4px;
                padding: 8px;
            }}
            QLineEdit:focus {{
                border-color: #66c0f4;
            }}
        """)
        layout.addWidget(self.title_input)

        # URL input
        url_label = QLabel("URL:")
        url_label.setStyleSheet(f"color: {STEAM_TEXT}; font-size: 12px;")
        layout.addWidget(url_label)

        self.url_input = QLineEdit(url)
        self.url_input.setPlaceholderText("https://...")
        self.url_input.setStyleSheet(self.title_input.styleSheet())
        layout.addWidget(self.url_input)

        # Buttons
        btn_row = QHBoxLayout()
        btn_row.addStretch()

        cancel_btn = QPushButton("Cancel")
        cancel_btn.setStyleSheet(f"""
            QPushButton {{
                background-color: #3a3a3a;
                color: {STEAM_TEXT};
                border: none;
                border-radius: 4px;
                padding: 8px 16px;
            }}
            QPushButton:hover {{
                background-color: #4a4a4a;
            }}
        """)
        cancel_btn.clicked.connect(self.cancelled.emit)
        btn_row.addWidget(cancel_btn)

        save_btn = QPushButton("Save")
        save_btn.setStyleSheet(f"""
            QPushButton {{
                background-color: #2e7d32;
                color: white;
                border: none;
                border-radius: 4px;
                padding: 8px 16px;
                font-weight: bold;
            }}
            QPushButton:hover {{
                background-color: #388e3c;
            }}
        """)
        save_btn.clicked.connect(self._on_save)
        btn_row.addWidget(save_btn)

        layout.addLayout(btn_row)

    def _on_save(self):
        title = self.title_input.text().strip()
        url = self.url_input.text().strip()

        if not title:
            self.title_input.setFocus()
            return
        if not url:
            self.url_input.setFocus()
            return

        # Auto-add https:// if missing
        if url and not url.startswith(("http://", "https://")):
            url = "https://" + url

        self.saved.emit(title, url)


class LinksDialog(QDialog):
    """Dialog for managing links for a game."""

    links_changed = pyqtSignal()  # Emitted when links are modified

    def __init__(self, game_title: str, normalized_title: str,
                 links_manager: GameLinksManager, parent=None):
        super().__init__(parent)
        self.game_title = game_title
        self.normalized_title = normalized_title
        self.links_manager = links_manager
        self._editing_index: int | None = None

        self.setWindowTitle(f"Links - {game_title}")
        self.setMinimumSize(450, 400)
        self.setStyleSheet(f"""
            QDialog {{
                background-color: {STEAM_DARK_BG_LIGHT};
            }}
        """)

        self._setup_ui()
        self._load_links()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        # Header
        header = QLabel("Game Links")
        header.setStyleSheet(f"""
            color: {STEAM_TEXT};
            font-size: 16px;
            font-weight: bold;
        """)
        layout.addWidget(header)

        subtitle = QLabel("Add links to wikis, guides, forums, and more.")
        subtitle.setStyleSheet(f"color: {STEAM_TEXT_DIM}; font-size: 12px;")
        layout.addWidget(subtitle)

        # Links list
        self.links_list = QListWidget()
        self.links_list.setStyleSheet(f"""
            QListWidget {{
                background-color: {STEAM_DARK_BG};
                border: 1px solid #3a3a3a;
                border-radius: 4px;
            }}
            QListWidget::item {{
                color: {STEAM_TEXT};
                padding: 8px;
                border-bottom: 1px solid #2a2a2a;
            }}
            QListWidget::item:selected {{
                background-color: rgba(102, 192, 244, 0.2);
            }}
            QListWidget::item:hover {{
                background-color: rgba(255, 255, 255, 0.05);
            }}
        """)
        self.links_list.itemDoubleClicked.connect(self._on_open_link)
        layout.addWidget(self.links_list, 1)

        # Action buttons row
        action_row = QHBoxLayout()

        self.open_btn = QPushButton("Open")
        self.open_btn.setEnabled(False)
        self.open_btn.setStyleSheet(f"""
            QPushButton {{
                background-color: #1565c0;
                color: white;
                border: none;
                border-radius: 4px;
                padding: 8px 16px;
            }}
            QPushButton:hover {{
                background-color: #1976d2;
            }}
            QPushButton:disabled {{
                background-color: #3a3a3a;
                color: #666;
            }}
        """)
        self.open_btn.clicked.connect(self._on_open_link)
        action_row.addWidget(self.open_btn)

        self.edit_btn = QPushButton("Edit")
        self.edit_btn.setEnabled(False)
        self.edit_btn.setStyleSheet(f"""
            QPushButton {{
                background-color: #3a3a3a;
                color: {STEAM_TEXT};
                border: none;
                border-radius: 4px;
                padding: 8px 16px;
            }}
            QPushButton:hover {{
                background-color: #4a4a4a;
            }}
            QPushButton:disabled {{
                background-color: #2a2a2a;
                color: #666;
            }}
        """)
        self.edit_btn.clicked.connect(self._on_edit_link)
        action_row.addWidget(self.edit_btn)

        self.delete_btn = QPushButton("Delete")
        self.delete_btn.setEnabled(False)
        self.delete_btn.setStyleSheet(f"""
            QPushButton {{
                background-color: #c62828;
                color: white;
                border: none;
                border-radius: 4px;
                padding: 8px 16px;
            }}
            QPushButton:hover {{
                background-color: #d32f2f;
            }}
            QPushButton:disabled {{
                background-color: #3a3a3a;
                color: #666;
            }}
        """)
        self.delete_btn.clicked.connect(self._on_delete_link)
        action_row.addWidget(self.delete_btn)

        action_row.addStretch()

        self.add_btn = QPushButton("+ Add Link")
        self.add_btn.setStyleSheet(f"""
            QPushButton {{
                background-color: #2e7d32;
                color: white;
                border: none;
                border-radius: 4px;
                padding: 8px 16px;
                font-weight: bold;
            }}
            QPushButton:hover {{
                background-color: #388e3c;
            }}
        """)
        self.add_btn.clicked.connect(self._on_add_link)
        action_row.addWidget(self.add_btn)

        layout.addLayout(action_row)

        # Edit widget (hidden by default)
        self.edit_widget = LinkEditWidget()
        self.edit_widget.hide()
        self.edit_widget.saved.connect(self._on_link_saved)
        self.edit_widget.cancelled.connect(self._on_edit_cancelled)
        layout.addWidget(self.edit_widget)

        # Close button
        close_row = QHBoxLayout()
        close_row.addStretch()
        close_btn = QPushButton("Close")
        close_btn.setStyleSheet(f"""
            QPushButton {{
                background-color: #3a3a3a;
                color: {STEAM_TEXT};
                border: none;
                border-radius: 4px;
                padding: 8px 24px;
            }}
            QPushButton:hover {{
                background-color: #4a4a4a;
            }}
        """)
        close_btn.clicked.connect(self.accept)
        close_row.addWidget(close_btn)
        layout.addLayout(close_row)

        # Connect selection change
        self.links_list.itemSelectionChanged.connect(self._on_selection_changed)

    def _load_links(self):
        """Load links from manager and populate list."""
        self.links_list.clear()
        links = self.links_manager.get_links(self.normalized_title)

        for link in links:
            item = QListWidgetItem(f"{link.title}\n{link.url}")
            item.setData(Qt.ItemDataRole.UserRole, link)
            self.links_list.addItem(item)

        self._on_selection_changed()

    def _on_selection_changed(self):
        """Update button states based on selection."""
        has_selection = bool(self.links_list.selectedItems())
        self.open_btn.setEnabled(has_selection)
        self.edit_btn.setEnabled(has_selection)
        self.delete_btn.setEnabled(has_selection)

    def _on_open_link(self):
        """Open the selected link in browser."""
        items = self.links_list.selectedItems()
        if items:
            link: GameLink = items[0].data(Qt.ItemDataRole.UserRole)
            link.open()

    def _on_add_link(self):
        """Show edit widget for adding a new link."""
        self._editing_index = None
        self.edit_widget.title_input.clear()
        self.edit_widget.url_input.clear()
        self.edit_widget.show()
        self.edit_widget.title_input.setFocus()
        self._set_list_enabled(False)

    def _on_edit_link(self):
        """Show edit widget for editing selected link."""
        items = self.links_list.selectedItems()
        if not items:
            return

        self._editing_index = self.links_list.row(items[0])
        link: GameLink = items[0].data(Qt.ItemDataRole.UserRole)

        self.edit_widget.title_input.setText(link.title)
        self.edit_widget.url_input.setText(link.url)
        self.edit_widget.show()
        self.edit_widget.title_input.setFocus()
        self._set_list_enabled(False)

    def _on_delete_link(self):
        """Delete the selected link."""
        items = self.links_list.selectedItems()
        if not items:
            return

        index = self.links_list.row(items[0])
        link: GameLink = items[0].data(Qt.ItemDataRole.UserRole)

        reply = QMessageBox.question(
            self,
            "Delete Link",
            f'Delete link "{link.title}"?',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No
        )

        if reply == QMessageBox.StandardButton.Yes:
            self.links_manager.remove_link(self.normalized_title, index)
            self._load_links()
            self.links_changed.emit()

    def _on_link_saved(self, title: str, url: str):
        """Handle link save from edit widget."""
        link = GameLink(title=title, url=url)

        if self._editing_index is not None:
            self.links_manager.update_link(self.normalized_title, self._editing_index, link)
        else:
            self.links_manager.add_link(self.normalized_title, link)

        self.edit_widget.hide()
        self._set_list_enabled(True)
        self._load_links()
        self.links_changed.emit()

    def _on_edit_cancelled(self):
        """Handle edit cancelled."""
        self.edit_widget.hide()
        self._set_list_enabled(True)

    def _set_list_enabled(self, enabled: bool):
        """Enable/disable list and action buttons."""
        self.links_list.setEnabled(enabled)
        self.add_btn.setEnabled(enabled)
        self.open_btn.setEnabled(enabled and bool(self.links_list.selectedItems()))
        self.edit_btn.setEnabled(enabled and bool(self.links_list.selectedItems()))
        self.delete_btn.setEnabled(enabled and bool(self.links_list.selectedItems()))
