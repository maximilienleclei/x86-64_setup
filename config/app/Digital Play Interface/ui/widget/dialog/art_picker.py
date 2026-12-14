"""Art picker dialog for selecting hero banners, icons, and logos.

Each tab offers the images in ~/Downloads first (newest first, marked
"Downloads"), then SteamGridDB's. Using one from Downloads copies the file into
the art folder (art/data), where SteamGridDB picks are saved too.
"""

import hashlib
from enum import Enum, auto
from pathlib import Path

from PyQt6.QtCore import Qt, QSize, pyqtSignal
from PyQt6.QtGui import QImage, QPixmap
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QScrollArea, QWidget, QGridLayout, QFrame, QProgressBar, QTabWidget,
    QLineEdit,
)

from library import Game
from ...input.gamepad import GamepadAction
from ..scaled_host import take_keys, focus_in_dialog
from ...interface.background import BackgroundWorker
from ...interface.image import icon_pixel_size, load_pixmap_from_data, open_reader
from art.util import COVERS_DIR, ICONS_DIR, LOGOS_DIR, api_key, set_alias, get_alias, search_url as art_search_url
from ...theme import (
    BACKGROUND, BACKGROUND_LIGHT, BACKGROUND_HOVER,
    BACKGROUND_SELECTED, TEXT, TEXT_SECONDARY, BORDER,
)

BACKGROUND_SELECTED_FOCUSED = "#6a6a6a"  # The chosen art under the controller's focus: lighter still (no outline)


DOWNLOADS_DIR = Path.home() / "Downloads"
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".ico", ".avif"}
MAX_DOWNLOADS = 24        # Newest images shown
THUMB_BOX = QSize(300, 128)  # Downloads thumbnails decoded at most this big (fits every tab)
LOCAL_PREFIX = "file://"  # ArtOption.url of a Downloads image


def downloads_images() -> list[Path]:
    """Image files directly in ~/Downloads, newest first."""
    try:
        files = [p for p in DOWNLOADS_DIR.iterdir()
                 if p.suffix.lower() in IMAGE_SUFFIXES and p.is_file()]
    except OSError:
        return []
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return files[:MAX_DOWNLOADS]


class DownloadsScanThread(BackgroundWorker):
    """Lists ~/Downloads' images and decodes small thumbnails of them."""

    ready = pyqtSignal(list)  # [(path, QImage)]

    def run(self):
        items = []
        for path in downloads_images():
            reader = open_reader(str(path))
            size = reader.size()
            if size.isValid() and (size.width() > THUMB_BOX.width() or size.height() > THUMB_BOX.height()):
                reader.setScaledSize(size.scaled(THUMB_BOX, Qt.AspectRatioMode.KeepAspectRatio))
            image = reader.read()
            if not image.isNull():
                items.append((path, image))
        self.ready.emit(items)


class ArtFetchThread(BackgroundWorker):
    """Fetches art options from SteamGridDB in the background."""

    art_ready = pyqtSignal(list, int, str)  # list of (url, thumb_bytes), game_id, art_type
    error = pyqtSignal(str, str)  # error message, art_type

    def __init__(self, game_title: str, art_type: str, parent=None):
        super().__init__(parent)
        self.game_title = game_title
        self.art_type = art_type  # "heroes", "icons", or "logos"

    def run(self):
        import requests

        try:
            headers = {"Authorization": f"Bearer {api_key()}"}

            # Search for game
            search_url = art_search_url(self.game_title)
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

    def __init__(self, url: str, thumb_data: bytes | QImage, width: int, height: int, parent=None):
        super().__init__(parent)
        self.url = url
        self._selected = False
        self._nav_focused = False  # Controller/keyboard cursor is on it

        self.setFixedSize(width + 8, height + 8)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._update_style()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)

        self.thumb_label = QLabel()
        self.thumb_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if isinstance(thumb_data, QImage):
            pixmap = QPixmap.fromImage(thumb_data)
        else:
            pixmap = load_pixmap_from_data(thumb_data)
        scaled = pixmap.scaled(
            width, height,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation
        )
        self.thumb_label.setPixmap(scaled)
        layout.addWidget(self.thumb_label)

        if url.startswith(LOCAL_PREFIX):  # From ~/Downloads: badge, file name as tooltip
            name = url[len(LOCAL_PREFIX):].rsplit("/", 1)[-1]
            self.setToolTip(name)
            badge = QLabel("Downloads", self)
            badge.setStyleSheet(
                "background-color: rgba(0, 0, 0, 170); color: white; font-size: 9px;"
                "padding: 1px 4px; border-radius: 3px;")
            badge.adjustSize()
            badge.move(6, 6)
            badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def _update_style(self):
        if self._nav_focused:
            background = BACKGROUND_SELECTED_FOCUSED if self._selected else BACKGROUND_HOVER  # (No outline)
            self.setStyleSheet(f"""
                ArtOption {{
                    background-color: {background};
                    border: 2px solid transparent;
                    border-radius: 4px;
                }}
            """)
        elif self._selected:
            self.setStyleSheet(f"""
                ArtOption {{
                    background-color: {BACKGROUND_SELECTED};
                    border: 2px solid transparent;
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

    def set_nav_focused(self, focused: bool):
        if focused != self._nav_focused:
            self._nav_focused = focused
            self._update_style()


class ArtTab(QWidget):
    """Tab for a single art type."""

    art_confirmed = pyqtSignal(QPixmap, str, str)  # pixmap, art_type, search_term
    options_changed = pyqtSignal()
    option_clicked = pyqtSignal()

    def __init__(self, game: Game, art_type: str, thumb_width: int, thumb_height: int, columns: int, parent=None):
        super().__init__(parent)
        self.game = game
        self.art_type = art_type
        self.thumb_width = thumb_width
        self.thumb_height = thumb_height
        self.columns = columns
        self.selected_url: str | None = None
        self.options: list[ArtOption] = []  # Downloads ones first, then SteamGridDB's
        self._downloads: list[tuple[Path, QImage]] = []
        self._remote: list[tuple[str, bytes]] = []
        self._remote_status = "Loading..."
        self.nav_index = 0  # Controller cursor in the grid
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
        self._remote = []
        self._remote_status = "Loading..."
        self.progress_bar.setRange(0, 0)
        self.progress_bar.show()
        self._current_search_term = title
        self._rebuild_grid()
        self.start_fetch(title)

    def set_downloads(self, items: list):
        """~/Downloads' images [(path, thumbnail QImage)], shown first."""
        self._downloads = list(items)
        self._rebuild_grid()

    def _rebuild_grid(self):
        """Downloads images, then SteamGridDB's; keeps the selection if it's still there."""
        for option in self.options:
            self.grid_layout.removeWidget(option)
            option.deleteLater()
        self.options.clear()
        entries = [(LOCAL_PREFIX + str(path), image) for path, image in self._downloads] + self._remote
        for i, (url, thumb) in enumerate(entries):
            option = ArtOption(url, thumb, self.thumb_width, self.thumb_height)
            option.clicked.connect(self._on_option_clicked)
            option.set_selected(url == self.selected_url)
            self.options.append(option)
            self.grid_layout.addWidget(option, i // self.columns, i % self.columns)
        if self.selected_url not in {o.url for o in self.options}:
            self.selected_url = None
            self.confirm_btn.setEnabled(False)
        status = self._remote_status
        if self._downloads:
            status = f"{len(self._downloads)} from Downloads, SteamGridDB: {status}"
        self.status_label.setText(status)
        self.scroll_area.setVisible(bool(self.options))
        self.options_changed.emit()

    def _on_art_ready(self, items: list, game_id: int, art_type: str):
        if art_type != self.art_type:
            return
        self.progress_bar.hide()
        self._remote = list(items)
        self._remote_status = f"Found {len(items)} options"
        self._rebuild_grid()

    def _on_error(self, error: str, art_type: str):
        if art_type != self.art_type:
            return
        self.progress_bar.hide()
        self._remote_status = f"Error: {error}"
        self._rebuild_grid()

    def _on_option_clicked(self, url: str):
        self.nav_index = next((i for i, o in enumerate(self.options) if o.url == url), self.nav_index)
        self.selected_url = url
        for option in self.options:
            option.set_selected(option.url == url)
        self.confirm_btn.setEnabled(True)
        self.option_clicked.emit()

    def _on_confirm(self):
        if not self.selected_url:
            return

        self.confirm_btn.setEnabled(False)
        local = self.selected_url.startswith(LOCAL_PREFIX)
        self.confirm_btn.setText("Copying..." if local else "Downloading...")

        import requests
        try:
            if local:  # A copy of the ~/Downloads file
                response = _LocalFile(Path(self.selected_url[len(LOCAL_PREFIX):]))
            else:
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
                path.write_bytes(response.content)

                min_size = icon_pixel_size(self.devicePixelRatioF()) if self.art_type == "icons" else 0
                pixmap = load_pixmap_from_data(response.content, min_size)
                self.confirm_btn.setText("Use Selected")
                self.confirm_btn.setEnabled(True)
                if pixmap.isNull():
                    self.status_label.setText("Not an image Qt can read")
                    return
                # A Downloads file isn't a search result: no alias from it
                self.art_confirmed.emit(pixmap, self.art_type, "" if local else self._current_search_term)
            else:
                self.status_label.setText(f"Download failed: {response.status_code}")
                self.confirm_btn.setText("Use Selected")
                self.confirm_btn.setEnabled(True)
        except Exception as e:
            self.status_label.setText(f"Error: {e}")
            self.confirm_btn.setText("Use Selected")
            self.confirm_btn.setEnabled(True)

    def stop(self):
        if self._fetch_thread:
            self._fetch_thread.abandon()  # Its results are dropped; never waited for


class _LocalFile:
    """A ~/Downloads file read like a requests response."""

    def __init__(self, path: Path):
        self.content = path.read_bytes()  # OSError: reported like a failed download
        self.status_code = 200


class Nav(Enum):
    """Where the controller/keyboard cursor is in the art picker, top to bottom."""
    SEARCH_INPUT = auto()
    SEARCH_BTN = auto()
    TABS = auto()
    GRID = auto()
    CONFIRM = auto()
    CLOSE = auto()


class ArtPickerDialog(QDialog):
    """Dialog for picking hero banner, icon, and logo.

    Controller/keyboard (routed here by NavigationManager.handle_nav_action):
    search row (input, Search) / tab bar (Left/Right switch tabs) / art grid /
    Use Selected + Close. A on the search box starts typing (A/Enter searches,
    B stops typing); A on art selects it and moves to Use Selected; shoulders
    switch tabs; B closes.
    """

    hero_selected = pyqtSignal(QPixmap)
    icon_selected = pyqtSignal(QPixmap)
    logo_selected = pyqtSignal(QPixmap)

    def __init__(self, game: Game, parent=None):
        super().__init__(parent)
        self.game = game
        self._nav = Nav.TABS
        self._setup_ui()
        self._start_fetch()
        self._downloads_thread = DownloadsScanThread()
        self._downloads_thread.ready.connect(self._on_downloads_ready)
        self._downloads_thread.start()
        self._update_nav()

    def _on_downloads_ready(self, items: list):
        for tab in self._tabs():
            tab.set_downloads(items)

    def _setup_ui(self):
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setMinimumSize(720, 550)
        self.resize(750, 600)
        self.setStyleSheet(f"""
            QDialog {{ background-color: {BACKGROUND}; border: 1px solid {BORDER}; }}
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
            QTabBar[navFocus="true"]::tab:selected {{
                background-color: {BACKGROUND_SELECTED};
                color: white;
            }}
            QPushButton {{
                border: none;
            }}
            QPushButton[navFocus="true"] {{
                background-color: {BACKGROUND_SELECTED};  /* As hovered, no outline */
            }}
            QLineEdit[navFocus="true"] {{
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

        self.search_btn = QPushButton("Search")
        self.search_btn.setAutoDefault(False)
        self.search_btn.clicked.connect(self._on_search)
        search_row.addWidget(self.search_btn)
        layout.addLayout(search_row)

        # Tabs
        self.tabs = QTabWidget()

        self.hero_tab = ArtTab(self.game, "heroes", 300, 95, 2)
        self.hero_tab.art_confirmed.connect(self._on_art_confirmed)
        self.tabs.addTab(self.hero_tab, "Heroes")

        self.icon_tab = ArtTab(self.game, "icons", 128, 128, 4)
        self.icon_tab.art_confirmed.connect(self._on_art_confirmed)
        self.tabs.addTab(self.icon_tab, "Icons")

        self.logo_tab = ArtTab(self.game, "logos", 200, 80, 3)
        self.logo_tab.art_confirmed.connect(self._on_art_confirmed)
        self.tabs.addTab(self.logo_tab, "Logos")

        layout.addWidget(self.tabs)
        for tab in self._tabs():
            tab.confirm_btn.setAutoDefault(False)
            tab.options_changed.connect(self._update_nav)
            tab.option_clicked.connect(self._on_option_clicked)
        self.tabs.currentChanged.connect(lambda _: self._update_nav())

        self.close_btn = QPushButton("Close")
        self.close_btn.setAutoDefault(False)
        self.close_btn.clicked.connect(self.accept)
        layout.addWidget(self.close_btn, alignment=Qt.AlignmentFlag.AlignRight)

        # Keys go to navigation, not a text field, until the search box is chosen
        for widget in (self.search_btn, self.tabs.tabBar(), self.close_btn,
                       *(tab.confirm_btn for tab in self._tabs())):
            widget.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFocus()

    def _tabs(self) -> list[ArtTab]:
        return [self.hero_tab, self.icon_tab, self.logo_tab]

    # --- controller / keyboard navigation ---

    def _current_tab(self) -> ArtTab:
        return self.tabs.currentWidget()

    def _typing(self) -> bool:
        return self.search_input.hasFocus()

    def handle_nav_action(self, action: GamepadAction):
        """Called by NavigationManager for d-pad/arrows, A/Enter, B/Escape, shoulders."""
        if self._typing():
            if action == GamepadAction.SELECT:
                self._stop_typing()
                self._on_search()
                self._set_nav(Nav.TABS)
                return
            if action == GamepadAction.BACK:
                self._stop_typing()
                return
            if action in (GamepadAction.UP, GamepadAction.DOWN):
                self._stop_typing()  # And move on below
            elif action == GamepadAction.RIGHT:
                self._stop_typing()
            elif action == GamepadAction.LEFT:
                return
        handler = {
            GamepadAction.UP: self._nav_up,
            GamepadAction.DOWN: self._nav_down,
            GamepadAction.LEFT: lambda: self._nav_horizontal(-1),
            GamepadAction.RIGHT: lambda: self._nav_horizontal(1),
            GamepadAction.SELECT: self._nav_select,
            GamepadAction.BACK: self.reject,
            GamepadAction.SHOULDER_L: lambda: self._switch_tab(-1),
            GamepadAction.SHOULDER_R: lambda: self._switch_tab(1),
        }.get(action)
        if handler:
            handler()

    def _stop_typing(self):
        self._nav = Nav.SEARCH_INPUT
        take_keys(self)
        self._update_nav()

    def _set_nav(self, nav: Nav):
        self._nav = nav
        self._update_nav()

    def _confirm_row_target(self) -> Nav:
        return Nav.CONFIRM if self._current_tab().confirm_btn.isEnabled() else Nav.CLOSE

    def _nav_up(self):
        tab = self._current_tab()
        if self._nav == Nav.TABS:
            self._set_nav(Nav.SEARCH_INPUT)
        elif self._nav == Nav.GRID:
            if tab.nav_index - tab.columns >= 0:
                tab.nav_index -= tab.columns
                self._update_nav()
            else:
                self._set_nav(Nav.TABS)
        elif self._nav in (Nav.CONFIRM, Nav.CLOSE):
            self._set_nav(Nav.GRID if tab.options else Nav.TABS)

    def _nav_down(self):
        tab = self._current_tab()
        if self._nav in (Nav.SEARCH_INPUT, Nav.SEARCH_BTN):
            self._set_nav(Nav.TABS)
        elif self._nav == Nav.TABS:
            self._set_nav(Nav.GRID if tab.options else self._confirm_row_target())
        elif self._nav == Nav.GRID:
            last_row = (len(tab.options) - 1) // tab.columns
            if tab.nav_index // tab.columns < last_row:
                tab.nav_index = min(tab.nav_index + tab.columns, len(tab.options) - 1)
                self._update_nav()
            else:
                self._set_nav(self._confirm_row_target())

    def _nav_horizontal(self, step: int):
        tab = self._current_tab()
        if self._nav in (Nav.SEARCH_INPUT, Nav.SEARCH_BTN):
            self._set_nav(Nav.SEARCH_BTN if step > 0 else Nav.SEARCH_INPUT)
        elif self._nav == Nav.TABS:
            self._switch_tab(step, wrap=False)
        elif self._nav == Nav.GRID:
            col = tab.nav_index % tab.columns
            target = tab.nav_index + step
            if 0 <= col + step < tab.columns and 0 <= target < len(tab.options):
                tab.nav_index = target
                self._update_nav()
        elif self._nav in (Nav.CONFIRM, Nav.CLOSE):
            if step > 0:
                self._set_nav(Nav.CLOSE)
            elif tab.confirm_btn.isEnabled():
                self._set_nav(Nav.CONFIRM)

    def _switch_tab(self, step: int, wrap: bool = True):
        count = self.tabs.count()
        index = self.tabs.currentIndex() + step
        index = index % count if wrap else max(0, min(count - 1, index))
        self.tabs.setCurrentIndex(index)

    def _nav_select(self):
        tab = self._current_tab()
        if self._nav == Nav.SEARCH_INPUT:
            focus_in_dialog(self, self.search_input)
            self.search_input.selectAll()
        elif self._nav == Nav.SEARCH_BTN:
            self._on_search()
        elif self._nav == Nav.GRID and tab.options:
            tab._on_option_clicked(tab.options[tab.nav_index].url)
            self._set_nav(Nav.CONFIRM)
        elif self._nav == Nav.CONFIRM and tab.confirm_btn.isEnabled():
            tab.confirm_btn.click()
        elif self._nav == Nav.CLOSE:
            self.close_btn.click()

    def _on_option_clicked(self):
        if self._nav != Nav.CONFIRM:
            self._set_nav(Nav.GRID)

    def _update_nav(self):
        """Show the cursor; fix it up if its target went away (tab switch, new search)."""
        tab = self._current_tab()
        if self._nav == Nav.GRID and not tab.options:
            self._nav = Nav.TABS
        if self._nav == Nav.CONFIRM and not tab.confirm_btn.isEnabled():
            self._nav = Nav.CLOSE
        if tab.options:
            tab.nav_index = max(0, min(tab.nav_index, len(tab.options) - 1))

        def mark(widget, on: bool):
            if widget.property("navFocus") != on:
                widget.setProperty("navFocus", on)
                widget.style().unpolish(widget)
                widget.style().polish(widget)

        mark(self.search_input, self._nav == Nav.SEARCH_INPUT)
        mark(self.search_btn, self._nav == Nav.SEARCH_BTN)
        mark(self.tabs.tabBar(), self._nav == Nav.TABS)
        mark(self.close_btn, self._nav == Nav.CLOSE)
        for t in self._tabs():
            mark(t.confirm_btn, t is tab and self._nav == Nav.CONFIRM)
            for i, option in enumerate(t.options):
                option.set_nav_focused(t is tab and self._nav == Nav.GRID and i == t.nav_index)
        if self._nav == Nav.GRID and tab.options:
            tab.scroll_area.ensureWidgetVisible(tab.options[tab.nav_index])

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
        # Save alias if search term differs from game title (none: from Downloads)
        if search_term and search_term.lower() != self.game.title.lower():
            set_alias(self.game.normalized_title, search_term)

        if art_type == "heroes":
            self.hero_selected.emit(pixmap)
        elif art_type == "icons":
            self.icon_selected.emit(pixmap)
        else:
            self.logo_selected.emit(pixmap)

    def done(self, result):
        # accept()/reject() (Close, B, Escape) don't go through closeEvent
        for tab in self._tabs():
            tab.stop()
        self._downloads_thread.abandon()
        super().done(result)

    def closeEvent(self, event):
        for tab in self._tabs():
            tab.stop()
        super().closeEvent(event)
