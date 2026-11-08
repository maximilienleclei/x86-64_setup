"""Art picker dialog for selecting hero banners, icons, and logos."""

import hashlib

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QScrollArea, QWidget, QGridLayout, QFrame, QProgressBar, QTabWidget,
    QLineEdit,
)

from library import Game
from ...interface.image import icon_pixel_size, load_pixmap_from_data, pixmap_to_png_bytes
from save.session import atomic_write
from art.util import COVERS_DIR, ICONS_DIR, LOGOS_DIR, API_KEY, set_alias, get_alias
from ...theme import (
    BACKGROUND, BACKGROUND_LIGHT, BACKGROUND_HOVER,
    BACKGROUND_SELECTED, TEXT, TEXT_SECONDARY, ACCENT,
)


class ArtFetchThread(QThread):
    """Thread to fetch art options from SteamGridDB."""

    art_ready = pyqtSignal(list, int, str)  # list of (url, thumb_bytes), game_id, art_type
    error = pyqtSignal(str, str)  # error message, art_type

    def __init__(self, game_title: str, art_type: str, parent=None):
        super().__init__(parent)
        self.game_title = game_title
        self.art_type = art_type  # "heroes", "icons", or "logos"

    def run(self):
        import requests

        try:
            headers = {"Authorization": f"Bearer {API_KEY}"}

            # Search for game
            search_url = f"https://www.steamgriddb.com/api/v2/search/autocomplete/{self.game_title}"
            response = requests.get(search_url, headers=headers, timeout=10)

            if response.status_code != 200:
                self.error.emit(f"Search failed: {response.status_code}", self.art_type)
                return

            data = response.json()
            if not data.get("success") or not data.get("data"):
                self.error.emit("Game not found on SteamGridDB", self.art_type)
                return

            sgdb_game_id = data["data"][0]["id"]

            # Get art
            art_url = f"https://www.steamgriddb.com/api/v2/{self.art_type}/game/{sgdb_game_id}"
            params = {"types": "static,animated"}
            response = requests.get(art_url, headers=headers, params=params, timeout=10)

            if response.status_code != 200:
                self.error.emit(f"Failed to get {self.art_type}", self.art_type)
                return

            data = response.json()
            if not data.get("success") or not data.get("data"):
                self.error.emit(f"No {self.art_type} found", self.art_type)
                return

            # Fetch previews
            items = []
            for item in data["data"][:20]:
                url = item.get("url", "")
                preview_url = url if self.art_type in ("icons", "logos") else item.get("thumb", url)

                try:
                    preview_response = requests.get(preview_url, timeout=10)
                    if preview_response.status_code == 200:
                        items.append((url, preview_response.content))
                except Exception:
                    continue

            if items:
                self.art_ready.emit(items, sgdb_game_id, self.art_type)
            else:
                self.error.emit(f"No {self.art_type} found", self.art_type)

        except Exception as e:
            self.error.emit(str(e), self.art_type)


class ArtOption(QFrame):
    """Clickable art thumbnail."""

    clicked = pyqtSignal(str)

    def __init__(self, url: str, thumb_data: bytes, width: int, height: int, parent=None):
        super().__init__(parent)
        self.url = url
        self._selected = False

        self.setFixedSize(width + 8, height + 8)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._update_style()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)

        self.thumb_label = QLabel()
        self.thumb_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pixmap = load_pixmap_from_data(thumb_data)
        scaled = pixmap.scaled(
            width, height,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation
        )
        self.thumb_label.setPixmap(scaled)
        layout.addWidget(self.thumb_label)

    def _update_style(self):
        if self._selected:
            self.setStyleSheet(f"""
                ArtOption {{
                    background-color: {BACKGROUND_SELECTED};
                    border: 2px solid {ACCENT};
                    border-radius: 4px;
                }}
            """)
        else:
            self.setStyleSheet(f"""
                ArtOption {{
                    background-color: {BACKGROUND_LIGHT};
                    border: 2px solid transparent;
                    border-radius: 4px;
                }}
                ArtOption:hover {{
                    background-color: {BACKGROUND_HOVER};
                }}
            """)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.url)
        super().mousePressEvent(event)

    def set_selected(self, selected: bool):
        self._selected = selected
        self._update_style()


class ArtTab(QWidget):
    """Tab for a single art type."""

    art_confirmed = pyqtSignal(QPixmap, str, str)  # pixmap, art_type, search_term

    def __init__(self, game: Game, art_type: str, thumb_width: int, thumb_height: int, columns: int, parent=None):
        super().__init__(parent)
        self.game = game
        self.art_type = art_type
        self.thumb_width = thumb_width
        self.thumb_height = thumb_height
        self.columns = columns
        self.selected_url: str | None = None
        self.options: list[ArtOption] = []
        self._fetch_thread: ArtFetchThread | None = None
        self._current_search_term: str = game.title

        self._setup_ui()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        self.status_label = QLabel("Loading...")
        self.status_label.setStyleSheet(f"color: {TEXT_SECONDARY};")
        layout.addWidget(self.status_label)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setFixedHeight(4)
        layout.addWidget(self.progress_bar)

        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll_area.hide()

        self.grid_container = QWidget()
        self.grid_layout = QGridLayout(self.grid_container)
        self.grid_layout.setSpacing(8)
        self.grid_layout.setContentsMargins(0, 0, 0, 0)
        self.scroll_area.setWidget(self.grid_container)
        layout.addWidget(self.scroll_area)

        self.confirm_btn = QPushButton("Use Selected")
        self.confirm_btn.setEnabled(False)
        self.confirm_btn.clicked.connect(self._on_confirm)
        layout.addWidget(self.confirm_btn)

    def start_fetch(self, search_title: str | None = None):
        title = search_title or self.game.title
        self._current_search_term = title
        self._fetch_thread = ArtFetchThread(title, self.art_type)
        self._fetch_thread.art_ready.connect(self._on_art_ready)
        self._fetch_thread.error.connect(self._on_error)
        self._fetch_thread.start()

    def search_with_title(self, title: str):
        self.stop()
        for option in self.options:
            self.grid_layout.removeWidget(option)
            option.deleteLater()
        self.options.clear()
        self.selected_url = None
        self.confirm_btn.setEnabled(False)
        self.status_label.setText("Loading...")
        self.progress_bar.setRange(0, 0)
        self.progress_bar.show()
        self.scroll_area.hide()
        self._current_search_term = title
        self.start_fetch(title)

    def _on_art_ready(self, items: list, game_id: int, art_type: str):
        if art_type != self.art_type:
            return

        self.progress_bar.hide()
        self.status_label.setText(f"Found {len(items)} options")
        self.scroll_area.show()

        for i, (url, thumb_data) in enumerate(items):
            option = ArtOption(url, thumb_data, self.thumb_width, self.thumb_height)
            option.clicked.connect(self._on_option_clicked)
            self.options.append(option)
            row = i // self.columns
            col = i % self.columns
            self.grid_layout.addWidget(option, row, col)

    def _on_error(self, error: str, art_type: str):
        if art_type != self.art_type:
            return
        self.progress_bar.hide()
        self.status_label.setText(f"Error: {error}")

    def _on_option_clicked(self, url: str):
        self.selected_url = url
        for option in self.options:
            option.set_selected(option.url == url)
        self.confirm_btn.setEnabled(True)

    def _on_confirm(self):
        if not self.selected_url:
            return

        self.confirm_btn.setEnabled(False)
        self.confirm_btn.setText("Downloading...")

        import requests
        try:
            response = requests.get(self.selected_url, timeout=15)
            if response.status_code == 200:
                hash_name = hashlib.md5(self.game.normalized_title.encode()).hexdigest()
                if self.art_type == "heroes":
                    path = COVERS_DIR / f"{hash_name}.jpg"
                elif self.art_type == "icons":
                    path = ICONS_DIR / f"{hash_name}.png"
                else:
                    path = LOGOS_DIR / f"{hash_name}.png"
                path.parent.mkdir(parents=True, exist_ok=True)
                if self.art_type == "icons":
                    # Store only what the sidebar needs: one frame, downscaled to 48px (at 2x)
                    pixmap = load_pixmap_from_data(response.content, icon_pixel_size())
                    if pixmap.isNull():
                        raise ValueError("Could not decode icon")
                    atomic_write(path, pixmap_to_png_bytes(pixmap))
                else:
                    atomic_write(path, response.content)
                    pixmap = load_pixmap_from_data(response.content)
                self.art_confirmed.emit(pixmap, self.art_type, self._current_search_term)
            else:
                self.status_label.setText(f"Download failed: {response.status_code}")
                self.confirm_btn.setText("Use Selected")
                self.confirm_btn.setEnabled(True)
        except Exception as e:
            self.status_label.setText(f"Error: {e}")
            self.confirm_btn.setText("Use Selected")
            self.confirm_btn.setEnabled(True)

    def stop(self):
        if self._fetch_thread and self._fetch_thread.isRunning():
            self._fetch_thread.requestInterruption()
            if not self._fetch_thread.wait(2000):
                self._fetch_thread.terminate()
                self._fetch_thread.wait()


class ArtPickerDialog(QDialog):
    """Dialog for picking hero banner, icon, and logo."""

    hero_selected = pyqtSignal(QPixmap)
    icon_selected = pyqtSignal(QPixmap)
    logo_selected = pyqtSignal(QPixmap)

    def __init__(self, game: Game, parent=None):
        super().__init__(parent)
        self.game = game
        self._setup_ui()
        self._start_fetch()

    def _setup_ui(self):
        self.setWindowTitle(f"Choose Art - {self.game.title}")
        self.setMinimumSize(720, 550)
        self.resize(750, 600)
        self.setStyleSheet(f"""
            QDialog {{ background-color: {BACKGROUND}; }}
            QLabel {{ color: {TEXT}; }}
            QTabWidget::pane {{ border: none; }}
            QTabBar::tab {{
                background-color: {BACKGROUND_LIGHT};
                color: {TEXT};
                padding: 10px 20px;
                border: none;
            }}
            QTabBar::tab:selected {{
                background-color: {BACKGROUND_HOVER};
            }}
        """)

        layout = QVBoxLayout(self)
        layout.setSpacing(8)
        layout.setContentsMargins(8, 8, 8, 8)

        # Search bar
        search_row = QHBoxLayout()
        search_label = QLabel("Search:")
        search_row.addWidget(search_label)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Enter game name to search...")
        existing_alias = get_alias(self.game.normalized_title)
        self.search_input.setText(existing_alias if existing_alias else self.game.title)
        self.search_input.returnPressed.connect(self._on_search)
        search_row.addWidget(self.search_input, 1)

        search_btn = QPushButton("Search")
        search_btn.clicked.connect(self._on_search)
        search_row.addWidget(search_btn)
        layout.addLayout(search_row)

        # Tabs
        self.tabs = QTabWidget()

        self.hero_tab = ArtTab(self.game, "heroes", 300, 95, 2)
        self.hero_tab.art_confirmed.connect(self._on_art_confirmed)
        self.tabs.addTab(self.hero_tab, "Heroes (Banners)")

        self.icon_tab = ArtTab(self.game, "icons", 128, 128, 4)
        self.icon_tab.art_confirmed.connect(self._on_art_confirmed)
        self.tabs.addTab(self.icon_tab, "Icons")

        self.logo_tab = ArtTab(self.game, "logos", 200, 80, 3)
        self.logo_tab.art_confirmed.connect(self._on_art_confirmed)
        self.tabs.addTab(self.logo_tab, "Logos")

        layout.addWidget(self.tabs)

        close_btn = QPushButton("Close")
        close_btn.setAutoDefault(False)
        close_btn.clicked.connect(self.accept)
        layout.addWidget(close_btn, alignment=Qt.AlignmentFlag.AlignRight)

    def _start_fetch(self):
        existing_alias = get_alias(self.game.normalized_title)
        search_term = existing_alias if existing_alias else None
        self.hero_tab.start_fetch(search_term)
        self.icon_tab.start_fetch(search_term)
        self.logo_tab.start_fetch(search_term)

    def _on_search(self):
        search_term = self.search_input.text().strip()
        if not search_term:
            return
        self.hero_tab.search_with_title(search_term)
        self.icon_tab.search_with_title(search_term)
        self.logo_tab.search_with_title(search_term)

    def _on_art_confirmed(self, pixmap: QPixmap, art_type: str, search_term: str):
        # Save alias if search term differs from game title
        if search_term.lower() != self.game.title.lower():
            set_alias(self.game.normalized_title, search_term)

        if art_type == "heroes":
            self.hero_selected.emit(pixmap)
        elif art_type == "icons":
            self.icon_selected.emit(pixmap)
        else:
            self.logo_selected.emit(pixmap)

    def closeEvent(self, event):
        self.hero_tab.stop()
        self.icon_tab.stop()
        self.logo_tab.stop()
        super().closeEvent(event)
