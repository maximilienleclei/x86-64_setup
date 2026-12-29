"""Storage panel (detail page, under Previous/Next Title, its bottom level with the
tables'): where a game is, free space everywhere; a row picked says what Play does there.

A table like the rank and backup tables (without a title row), one row per location
for the game's platform folder (Windows, or e.g. PlayStation for an emulated game;
play.storage.game_platform()): every machine's Home and drives (play.devices.locations(), on
today's layout; this machine's only, play.storage.locations(), on the one before), in the same
order on every machine, those that can't hold the platform greyed out (space shown, never a
destination): every machine's Home first (a line under them), named after it, its space bar in that machine's
colour (theme.HOST_COLORS), then the drives, each once by its own name, whichever machine it is in,
their bar in the storage's colour (theme.STORAGE_COLORS; the sidebar's ovals use the
same colours), the space left, and the size of this game's copy there.
Every machine and every drive always has its row, in its place (one not heard from yet greyed out:
play.devices.locations()), so the rows never move nor change height while the machines answer.
The table fills the height under the series row, like the rank table. No buttons of its own: the detail page's
Play button acts on the selected row (none is selected when a page opens):
  none:                Play for a game on this machine, else Download (as below: to Proton Drive, else to
                       this machine's Home, else greyed out)
  a row with the game: Delete (pressed twice: Confirm; a folder of 3 games: Delete ×3); a copy Proton Drive has
                       (deleting it would delete it everywhere): taken off that machine only (unsynced)
  a row without it:    Download to that row (needs_install(), install_location(), download_sources()):
  - one in Proton Drive but not synced to this machine (play.proton_sync; the Proton Drive row
    shows Proton Drive's logo and its size there: install_source(), install_size()): to the
    selected row, downloaded straight from Proton Drive (a plain copy there); nothing or the
    Proton Drive row selected: Proton Drive syncs it to this machine again
  - a Steam one (sources.tsv "Steam (APPID, account)"): to the selected row, logging in to the game's
    own account first if needed.
  - a torrent (sources.tsv Source its infohash): to the selected row, by that machine's qBittorrent,
    laid out as in the qBittorrent that has it (play.qbittorrent.download()).
  - from a place that has it (another machine's, a drive), each a button of its own after the above
    (download_sources(): fastest first, from the disk's speed and the network's, play.devices.link_speed();
    start_download()): copied, then made what the download would have been. A Proton Drive game into a
    Home only from another Home (identical to Proton Drive's there: nothing waiting to upload, checked
    first), then kept by Proton Drive (it finds the files: nothing downloads); a torrent game onto the
    desktop: its qBittorrent takes it, checks and seeds it (not a pack: the desktop's qBittorrent has those).
    A game already on this machine: another machine's Home from its own Proton Drive (the game in it), Steam's
    or copied (a torrent's is only copied: a second download would
    take its torrent away from the first).
A selected row pressed (a second click, a second A / Enter) is opened (open_requested): the game list shows its place's games
only (Sidebar.toggle_place()), its row marked (set_open_place()) until it's pressed again or the filters are cleared.
A finished Download unselects the row (it holds the game now: Play, not Delete).
The table alone: a job's progress and Cancel are the Download button's (its game's page), never the
panel's. A job keeps running when another game is shown, and another game's can start meanwhile
(ui/interface/storage.py: it waits for its drives and its machine's internet if other jobs have them).

Controller / keyboard (GameDetail passes them on): Up/Down move along the rows.
A on a row goes to Play (what it does there: Download, Delete), A on it again (B from Play comes back to it) opens
it (activate()); Right goes to Play too; B leaves, no row selected (to Play if it plays, else the game list).
"""

import threading
import time
from dataclasses import dataclass
from pathlib import Path

from PyQt6 import sip
from PyQt6.QtCore import Qt, pyqtSignal, QObject, QRectF, QTimer
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PyQt6.QtWidgets import (
    QPushButton, QStyle, QStyledItemDelegate,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

import paths
from library import Game
from play import devices, launchers, proton_sync, qbittorrent, scan, size_sweep, storage
from play.config import games_at, get_install_locations
from save import proton_drive
from ..interface.storage import StorageService, Job
from ..input.input_mode import focus_shown, mode as input_mode
from ..theme import (
    HOME_LABELS, TEXT, TEXT_SECONDARY, STORAGE_COLORS, home_slot, host_color,
)
from .filter_bar import CHOSEN_BACKGROUND, CHOSEN_CURSOR_BACKGROUND
from .info_table import CORNER_RADIUS, FONT_PX, InfoTable

ROW_HEIGHT = 20  # Natural row height (the rows share whatever height the panel has)
BAR_HEIGHT = 6

# Selected row: like the sidebar's selection, lighter while the panel has the focus
_SELECTED = "rgb(50, 50, 50)"
_SELECTED_LIT = "rgb(62, 62, 62)"  # The buttons' hover / focus shade (rgba(64, 64, 64, 0.9) over the dark)
_HOVER = QColor(62, 62, 62)  # A hovered row: the same shade
_SEPARATOR = QColor(85, 85, 85)  # The line between the machines' Homes and the drives

class _SizeBridge(QObject):
    """Measured copy sizes, from worker threads to the main thread. Lives forever,
    so a thread finishing after its panel is gone emits into nothing."""

    ready = pyqtSignal()


_size_bridge: "_SizeBridge | None" = None
_proton_asked = -60.0  # time.monotonic() of the last fetch of Proton Drive's space


def _bridge() -> _SizeBridge:
    global _size_bridge
    if _size_bridge is None or sip.isdeleted(_size_bridge):  # (Gone with a QApplication: test)
        _size_bridge = _SizeBridge()
    return _size_bridge


class SpaceBar(QWidget):
    """How full a drive is, in its storage colour (empty: unplugged), never faded: a greyed-out row's text
    alone says it."""

    def __init__(self, color: str, parent=None):
        super().__init__(parent)
        self._color = QColor(color or TEXT_SECONDARY)
        self._fraction: float | None = None
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)  # Clicks select the row
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)  # The row's colour shows through

    def set_fraction(self, fraction: float | None):
        self._fraction = fraction
        self.update()

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setPen(Qt.PenStyle.NoPen)
            rect = QRectF(4, (self.height() - BAR_HEIGHT) / 2, self.width() - 8, BAR_HEIGHT)
            p.setBrush(QColor(255, 255, 255, 30))
            p.drawRoundedRect(rect, 3, 3)
            if self._fraction is not None:
                p.setBrush(self._color)
                rect.setWidth(max(BAR_HEIGHT, rect.width() * self._fraction))
                p.drawRoundedRect(rect, 3, 3)


class _RowDelegate(QStyledItemDelegate):
    """Paints the storage table's opened row, lit as the filter's chosen cells (more while selected or hovered), and
    its hovered row (unless it's the selected one) under their cells."""

    def paint(self, painter, option, index):
        table = self.parent()
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = index.row() == table._hover_row and not focus_shown()
        if index.row() == table.open_row:
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setClipRect(option.rect)  # This cell's part of the whole row
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(CHOSEN_CURSOR_BACKGROUND if selected or hovered else CHOSEN_BACKGROUND)
            painter.drawRoundedRect(QRectF(0, option.rect.y(), table.viewport().width(), option.rect.height()),
                                    CORNER_RADIUS, CORNER_RADIUS)
            painter.restore()
            option.state &= ~QStyle.StateFlag.State_Selected  # (Its own colour would cover this)
        elif hovered and not selected:
            painter.fillRect(option.rect, _HOVER)
        super().paint(painter, option, index)


class StorageTable(InfoTable):
    """The locations. Selection follows the panel's selected row."""

    HIGHLIGHT = False  # The table itself never lights up, only its rows
    FILL = True        # As tall whatever the number of locations: its rows share the panel's height
    NAME, BAR, FREE, SIZE = range(4)  # Columns: location, space bar, free space, this game's size

    FIXED_WIDTHS = [60, 62, 62]  # Bar, free space, size (the location takes the rest)
    TEXT_MARGIN = 3  # Qt's, each side of a cell's text

    def __init__(self, width: int, parent=None):
        widths = [0] + self.FIXED_WIDTHS
        widths[self.NAME] = width - sum(widths)  # Location takes the rest
        super().__init__(widths, parent)
        self._hover_row = -1
        self.open_row = -1  # Its games are the ones in the game list: lit (_RowDelegate); -1: none
        self.separator_row = -1  # A line over this row (the first drive, under the machines' Homes); -1: none
        self.setItemDelegate(_RowDelegate(self))
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)  # Moves without a button reach mouseMoveEvent
        self.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._row_height = ROW_HEIGHT
        self.verticalHeader().setDefaultSectionSize(ROW_HEIGHT)
        self.setAlternatingRowColors(False)
        self._update_height()

    def _style(self) -> str:
        selected = _SELECTED_LIT if self._focused else _SELECTED
        return (super()._style()
                + f"QTableWidget::item:selected {{ background-color: {selected}; }}")

    # The hovered row lights up as a whole (the style sheet's :hover is per cell).
    # Painted by _RowDelegate: an item's own background colour is ignored once
    # a style sheet styles the items (the theme's QTableWidget::item).

    def _set_hover_row(self, row: int):
        if row == self._hover_row:
            return
        for r in (self._hover_row, row):
            if r >= 0:
                self.viewport().update(0, self.rowViewportPosition(r), self.viewport().width(), self.rowHeight(r))
        self._hover_row = row

    def mouseMoveEvent(self, event):
        index = self.indexAt(event.position().toPoint())
        item = self.item(index.row(), 0) if index.isValid() else None
        self._set_hover_row(index.row() if item is not None and item.flags() & Qt.ItemFlag.ItemIsSelectable else -1)
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        self._set_hover_row(-1)
        super().leaveEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        if 0 < self.separator_row < self.rowCount():
            with QPainter(self.viewport()) as p:
                p.setPen(_SEPARATOR)
                y = self.rowViewportPosition(self.separator_row)
                p.drawLine(0, y, self.viewport().width(), y)


@dataclass(frozen=True)
class DownloadSource:
    """One of Download's buttons: Proton Drive / Steam / qBittorrent (kind), or a place that has the game
    ("copy": row, its colour)."""
    kind: str
    row: int = -1
    color: str = ""
    mbps: float = 0.0  # How fast it's thought to be (the order of the places)
    size: int | None = None


# What each source gives, roughly (MB/s): the internet's (through the VPN), a disk's reading (a copy: the slower
# of it and the network between the two machines, play.devices.link_speed())
SERVICE_MBPS = {"steam": 40.0, "proton": 30.0, "torrent": 15.0, "launcher": 40.0}
READ_MBPS = {"nvme": 2000.0, "proton": 1500.0, "main": 1500.0, "ssd480": 500.0, "ssd240": 500.0, "hdd": 180.0,
             "ehdd": 100.0, "essd": 800.0}


_SELECTABLE = Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled


class StoragePanel(QWidget):
    """See the module docstring. set_service() before use; set_game() per page."""

    actions_changed = pyqtSignal()  # Selected row / where the game is / job: what Play does may differ
    open_requested = pyqtSignal(str)  # A row pressed: its place, as the sidebar's ovals name it (_place())

    @staticmethod
    def needed_width() -> int:
        """As narrow as it can be: its table with the longest location name (a drive's, or Proton Drive)
        and its other columns."""
        font = QFont(QPushButton().font())
        font.setPixelSize(FONT_PX)
        metrics = QFontMetrics(font)
        names = [p.name for paths_ in scan.STORAGES.values() for p in paths_ if p.parent == paths.MNT]
        name = max(metrics.horizontalAdvance(f" {n}") for n in names + ["Proton Drive"]) + 2 * StorageTable.TEXT_MARGIN
        return name + sum(StorageTable.FIXED_WIDTHS)

    def __init__(self, width: int, parent=None):
        super().__init__(parent)
        input_mode.changed.connect(self._update_highlight)
        self.game: Game | None = None
        self.service: StorageService | None = None
        self._platform = scan.WINDOWS  # Platform folder of the game's locations
        # Drives are listed once (and again on reload_locations), not per game shown
        self._platforms = storage.platforms()
        self._locations_by_platform: dict[str, list] = {}
        self._locations = self._platform_locations(self._platform)
        self._copies: dict[int, Path] = {}  # Row -> this game's folder there
        self._confirming = False  # Delete pressed once: Play reads Confirm
        self._confirm_download: int | None = None  # Download's source pressed once, onto a hard drive left nearly full
        self._downloading: set[str] = set()  # The games a Download of this panel's runs for (normalized titles)
        self._proton_copy_known: tuple[bool, Path | None] = (False, None)  # _proton_copy(), asked once a refresh
        self._open_place: str | None = None  # The place whose games the game list shows
        self._just_selected = False  # A row was selected since the last click
        self._click_selected = False  # The last click only selected its row
        self._pad_pressed = False  # A pressed on the selected row once (it went to Play): the next A opens it
        self._focused = False
        self._message: tuple[str, bool] | None = None  # Last job's result for this game (text, ok; not shown)
        self._sizes: dict[Path, int] = {}
        self._width = width

        self.setFixedWidth(width)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.table = StorageTable(width)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        self.table.cellClicked.connect(self._on_cell_clicked)
        self.table.cellDoubleClicked.connect(self._on_cell_double_clicked)
        layout.addWidget(self.table, 1)

        _bridge().ready.connect(self._update_sizes)
        self._scroll_timer = QTimer(self)  # Owned: never fires after the panel is gone
        self._scroll_timer.setSingleShot(True)
        self._scroll_timer.setInterval(0)
        self._scroll_timer.timeout.connect(self._scroll_to_selected)
        self._build_rows()

    # --- setup ---

    def set_service(self, service: StorageService):
        self.service = service
        service.started.connect(self._on_job_started)
        service.finished.connect(self._on_job_finished)
        service.devices_changed.connect(self.reload_locations)

    def _build_rows(self):
        T = StorageTable
        self.table.setRowCount(len(self._locations))
        self._bars: list[SpaceBar] = []
        # A line between the machines' Homes and the drives
        self.table.separator_row = next((row for row, loc in enumerate(self._locations)
                                         if devices.drive_name(loc) is not None), -1)
        for row, loc in enumerate(self._locations):
            # Its bar in its colour: a machine's Home that machine's, a drive the storage's
            home = bool(loc.host) and devices.drive_name(loc) is None
            color = host_color(loc.host) if home else STORAGE_COLORS.get(loc.storage, "")
            name = QTableWidgetItem(f" {loc.name}")  # A space from the edge
            self.table.setItem(row, T.NAME, name)
            self.table.setItem(row, T.BAR, QTableWidgetItem())  # (Carries the row's colour under the bar)
            bar = SpaceBar(color)
            self.table.setCellWidget(row, T.BAR, bar)
            self._bars.append(bar)
            for col in (T.FREE, T.SIZE):
                item = QTableWidgetItem()
                item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.table.setItem(row, col, item)
        self._mark_open()
        self.table.rows_changed()

    def _platform_locations(self, platform: str) -> list:
        """Every machine's places for the platform (the layout before: this machine's only)."""
        if platform not in self._locations_by_platform:
            here = storage.locations(platform)
            self._locations_by_platform[platform] = (devices.locations(platform, here) if paths.HOME_IS_PROTON_DRIVE
                                                     else here)
        return self._locations_by_platform[platform]

    def _remote(self, row: int) -> bool:
        """Another machine's Home or drive."""
        return 0 <= row < len(self._locations) and isinstance(self._locations[row], devices.RemoteLocation)

    def _names(self) -> set[str]:
        """The names this game's folder (or file) has: here, in Proton Drive, as Download would make it,
        on the other machines (play.devices.matched_names())."""
        names = {c.name for r, c in self._copies.items() if not self._remote(r)}
        cloud = proton_sync.cloud_path(self.game.normalized_title)
        if cloud is not None:
            names.add(cloud.name)
        names.add(self.game.name.replace("/", "-"))
        return names | devices.matched_names().get(self.game.normalized_title, set())

    def reload_locations(self):
        """Drives plugged in / out, folders made: list the locations again."""
        self._platforms = storage.platforms()
        self._locations_by_platform.clear()
        locations = self._platform_locations(self._platform)
        if locations != self._locations:
            self._locations = locations
            self._build_rows()
        self.refresh()

    # --- state ---

    def set_game(self, game: Game | None):
        """game None, or one without a platform folder (Web Browser games, systems
        with none anywhere): self.game stays None, nothing to show."""
        platform = None
        if game is not None:
            platform = storage.game_platform(game.system, get_install_locations(game.normalized_title),
                                             self._platforms)
            cloud = proton_sync.cloud_path(game.normalized_title)
            if platform is None and cloud is not None:
                platform = cloud.parent.name  # Its platform is nowhere here: Proton Drive's folder of it
        if platform is None:
            game = None
        elif platform != self._platform:
            self._platform = platform
            self._locations = self._platform_locations(platform)
            self._build_rows()
        self.game = game
        self.table.clearSelection()  # No default row: nothing is picked until the user does
        self._confirming = False
        self._confirm_download = None
        self._message = None
        self.refresh()
        self.table.verticalScrollBar().setValue(0)

    def _here(self) -> bool:
        """The game is on this machine (a copy on another one doesn't count)."""
        return any(not self._remote(r) for r in self._copies)

    def _cloud_path(self) -> Path | None:
        """The game's folder in Proton Drive, if it's nowhere here and not synced to this machine."""
        return proton_sync.cloud_path(self.game.normalized_title) if self.game and not self._here() else None

    def _proton_game(self) -> bool:
        """The game is in Proton Drive: not synced to this machine (_cloud_path()), or synced to it (_proton_copy())."""
        return self._cloud_path() is not None or self._proton_copy() is not None

    def needs_install(self) -> bool:
        """Nowhere here, but in Proton Drive (not synced to this machine), a games.tsv
        "Steam (APPID, account)" Windows game, a torrent (Source its infohash), or on a place that can be
        reached (another machine's, a drive): Play reads Download. Never one that only runs in Windows."""
        return bool(self.game and not self.game.windows_only and not self._here()
                    and (self._service() or any(self._locations[r].available for r in self._copies)))

    def _service(self) -> str | None:
        """Where the game comes from but the machines: "proton", "steam", "torrent", "launcher" (its
        publisher's launcher: play/launchers.py; None: nowhere)."""
        if self._cloud_path() is not None:
            return "proton"
        if self._steam():
            return "steam"
        if self._torrent():
            return "torrent"
        return "launcher" if self.game and launchers.of(self.game.source) else None

    def _steam(self) -> bool:
        return bool(self.game and self.game.steam_download)

    def _torrent(self) -> bool:
        return bool(self.game and self.game.torrent_download)

    def install_location(self) -> "storage.Location | None":
        """Where Download puts the game: the selected row, if it can hold it and hasn't it (the game on this
        machine too: a copy there); none selected: Proton Drive for a game in it and nowhere here, else this
        machine's Home if it can get it there (Steam, a torrent, a copy), else nowhere (Download is greyed out)."""
        if self.game is None:
            return None
        row = self.selected_row()
        if row in self._copies:
            return None  # Already there: Play reads Delete
        if self._selectable(row) and self._sources_for(row):
            return self._locations[row]
        if not self.needs_install():
            return None
        if self._cloud_path() is not None:
            return next((loc for loc in self._locations if loc.storage == "proton"), None)
        if row >= 0:
            return None  # A row that can't have it picked: not elsewhere
        home = self._home_row()
        if home >= 0 and home not in self._copies and self._selectable(home) and self._sources_for(home):
            return self._locations[home]
        return None

    def _home_row(self) -> int:
        """This machine's Home's row (today's layout), -1: none."""
        if not paths.HOME_IS_PROTON_DRIVE:
            return -1
        return next((r for r, loc in enumerate(self._locations)
                     if loc.storage == "proton" and not isinstance(loc, devices.RemoteLocation)), -1)

    def downloads(self) -> bool:
        """Play reads Download: the game is nowhere here (needs_install()), or a row without it is selected."""
        row = self.selected_row()
        return self.needs_install() or (self.game is not None and row >= 0 and row not in self._copies)

    def deletes(self) -> bool:
        """Play reads Delete: a row with the game is selected."""
        return self.game is not None and self.selected_row() in self._copies

    def _remote_installs(self, row: int) -> bool:
        """Download can put the game there: a Steam game or a torrent anywhere (its steamcmd, its qBittorrent),
        one in Proton Drive in its Home only (its Proton Drive); a launcher's game on this machine only."""
        source = self._service()
        return source in ("steam", "torrent") or (source == "proton" and self._locations[row].drive is None)

    # --- Download's sources: where it can get the game from, each a button (detail page) ---

    def download_sources(self) -> list["DownloadSource"]:
        """Where Download can get the game for the selected row (install_location()): Proton Drive / Steam /
        qBittorrent first, then each place that has it, fastest first."""
        loc = self.install_location()
        return self._sources_for(self._locations.index(loc)) if loc is not None else []

    def _is_home(self, loc) -> bool:
        """A machine's Home: its library (today's layout), this machine's or another's."""
        if isinstance(loc, devices.RemoteLocation):
            return loc.drive is None
        return loc.storage == "proton" and paths.HOME_IS_PROTON_DRIVE

    def _sources_for(self, dest: int) -> list["DownloadSource"]:
        loc = self._locations[dest]
        out = []
        service = self._offered_service()
        if service and (not self._remote(dest) or self._remote_installs(dest)):
            out.append(DownloadSource(service, mbps=SERVICE_MBPS[service], size=self.install_size()))
        elif self._remote(dest) and loc.drive is None and self._proton_copy() is not None:
            # On this machine, and in Proton Drive: another machine's Home gets it from its own Proton Drive
            out.append(DownloadSource("proton", mbps=SERVICE_MBPS["proton"],
                                      size=proton_sync.cloud_size(self._proton_copy())))
        proton_game = self._proton_game()
        group = qbittorrent.group(self.game.torrent_hash) if self.game and self.game.torrent_hash else []
        copies = []
        for row, path in self._copies.items():
            src = self._locations[row]
            if row == dest or not src.available or not src.holds:
                continue
            # A Proton Drive game into a Home: from another Home only (identical to Proton Drive's there)
            if proton_game and self._is_home(loc) and not self._is_home(src):
                continue
            # A pack of torrents onto the desktop: qBittorrent's, whole (a copy brings one game of it)
            if len(group) > 1 and loc.host == qbittorrent.KEEPS_TORRENTS:
                continue
            read = READ_MBPS.get("proton" if src.storage == "remote" else src.storage, READ_MBPS["hdd"])
            link = devices.link_speed(src.host or storage.this_host(), loc.host or storage.this_host())
            size = src.size(path.name) if isinstance(src, devices.RemoteLocation) else self._sizes.get(path)
            copies.append(DownloadSource("copy", row, self._row_color(row), read if link is None else min(read, link), size))
        return out + sorted(copies, key=lambda s: -s.mbps)

    def download_preview(self) -> list["DownloadSource"]:
        """With no place picked: the sources there could be (shown greyed out)."""
        service = self._offered_service()
        out = [DownloadSource(service)] if service else []
        rows = sorted(r for r in self._copies if self._locations[r].available)
        return out + [DownloadSource("copy", r, self._row_color(r)) for r in rows]

    def _row_color(self, row: int) -> str:
        """A row's colour, as its name's: a Home its machine's, a drive its storage's."""
        loc = self._locations[row]
        if loc.host and devices.drive_name(loc) is None:
            return host_color(loc.host)
        return STORAGE_COLORS.get(loc.storage, TEXT)

    def download_size(self) -> int | None:
        """The size Download shows: Proton Drive's / Steam's / qBittorrent's, else a copy's."""
        sources = self.download_sources()
        return next((s.size for s in sources if s.size is not None), self.install_size())

    def leaves_too_little(self) -> int | None:
        """What Download would leave free on the hard drive it puts the game on, if that's under
        storage.KEEP_FREE of it (what it writes then comes out in small pieces); else None."""
        loc = self.install_location()
        if loc is None or loc.storage not in scan.HARD_DRIVES:
            return None
        space = loc.space() if isinstance(loc, devices.RemoteLocation) else storage.space(loc)
        return storage.left_too_little(space, self.download_size()) if space is not None and space.total else None

    def press_download(self, index: int):
        """One of download_sources() pressed: started, unless it fills a hard drive (leaves_too_little()):
        then the first press asks (download_confirm()) and the second one starts it."""
        sources = self.download_sources()
        if not 0 <= index < len(sources):
            return
        if self._confirm_download != index and self.leaves_too_little() is not None:
            self._confirm_download = index
            self._changed()
            return
        self._confirm_download = None
        self.start_download(sources[index])

    def download_confirm(self) -> tuple[int, int] | None:
        """Download asking (its source pressed once): (that source's index, what it would leave free)."""
        if self._confirm_download is None:
            return None
        left = self.leaves_too_little()
        return (self._confirm_download, left) if left is not None else None

    def start_download(self, source: "DownloadSource"):
        """Download from one of download_sources(): a service as install(), a place by copying from it, then
        what makes the copy what the download would have been (kept by Proton Drive in a Home; the desktop's
        qBittorrent seeding a torrent game)."""
        loc = self.install_location()
        if loc is None or self.service is None:
            return
        self._downloading.add(self.game.normalized_title)
        if source.kind == "proton" and self._cloud_path() is None:  # On this machine too: kept by that machine's
            self.service.remote_download(self.game, loc, self._proton_copy())
            return
        if source.kind != "copy":
            self.install()
            return
        src_loc, src = self._locations[source.row], self._copies[source.row]
        keep = self._proton_game() and self._is_home(loc)
        adopt = (qbittorrent.group(self.game.torrent_hash)
                 if self.game.torrent_hash and loc.host == qbittorrent.KEEPS_TORRENTS else None)
        self.service.copy_in(self.game, src_loc, src, loc, keep_in_proton=keep, adopt=adopt)

    def install(self):
        """Play reading Download: a game in Proton Drive straight onto the selected drive, or
        synced by Proton Drive to this machine again (Proton Drive row, or none, selected); a Steam
        one: steamcmd; a torrent: qBittorrent (that machine's)."""
        loc = self.install_location()
        if loc is None or self.service is None:
            return
        self._downloading.add(self.game.normalized_title)
        cloud = self._cloud_path()
        torrent = self.install_source() == "torrent"
        if isinstance(loc, devices.RemoteLocation):  # Another machine's: its Proton Drive (its Home), steamcmd, qBittorrent
            if torrent:
                self.service.remote_torrent(self.game, loc)
            elif cloud is not None:
                self.service.remote_download(self.game, loc, cloud)
            else:
                self.service.remote_install(self.game, loc)
        elif torrent:
            self.service.torrent_install(self.game, loc)
        elif cloud is not None and loc.storage == "proton":
            self.service.proton_download(self.game, cloud)
        elif cloud is not None:
            self.service.proton_download_to(self.game, cloud, loc)
        elif self.install_source() == "launcher":
            self.service.launcher_install(self.game, loc)
        else:
            self.service.install(self.game, loc)

    def selected_row(self) -> int:
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        return rows[0].row() if rows else -1  # -1: none (nothing is selected until the user picks a row)

    def _can_use(self, row: int) -> bool:
        """Usable for this game: none of the rows for games that only run in Windows
        (play/other_system.py): all greyed out, unhoverable and unselectable."""
        if self.game is not None and self.game.windows_only:
            return False
        loc = self._locations[row]
        # A publisher's launcher's game: on the USB SSD only (a copy elsewhere can still be deleted)
        if (self.game is not None and row not in self._copies
                and not launchers.may_hold(self.game.source, devices.drive_name(loc))):
            return False
        # Proton Drive (the layout before) is only ever copied/moved from: greyed out unless the game got
        # there by other means, or is there but not synced here (selected: Download syncs it here again).
        # Today's Home row is this disk: a game copied there stays on this machine.
        if loc.storage == "proton" and row not in self._copies and not paths.HOME_IS_PROTON_DRIVE:
            return self._cloud_path() is not None and loc.usable
        return loc.usable

    def _selectable(self, row: int) -> bool:
        return 0 <= row < len(self._locations) and self._can_use(row)

    def _select(self, row: int):
        if self._selectable(row):
            self.table.selectRow(row)
            self.table.scrollToItem(self.table.item(row, 0))
            # Again once the layout has settled (the table may just have been resized)
            self._scroll_timer.start()

    def _scroll_to_selected(self):
        if self.selected_row() >= 0:
            self.table.scrollToItem(self.table.item(self.selected_row(), 0))

    def refresh(self):
        """Where the game is, the drives' space, the buttons."""
        if self.game is None:
            return
        copies = [Path(p) for _, p in get_install_locations(self.game.normalized_title)]
        self._copies = {}
        self._proton_copy_known = (False, None)
        for row, loc in enumerate(self._locations):  # All of them first: rows' states depend on them
            copy = next((c for c in copies if loc.holds and c.parent == loc.path), None)
            if copy is not None and not self._remote(row):
                self._copies[row] = copy
        names = self._names()
        for row, loc in enumerate(self._locations):  # Another machine's: what it said it has
            if self._remote(row) and loc.holds:
                name = next((n for n in sorted(names) if loc.size(n) is not None), None)
                if name is not None:
                    self._copies[row] = loc.path / name
        for row, loc in enumerate(self._locations):
            copy = self._copies.get(row)
            if loc.storage == "proton" and loc.available and not paths.HOME_IS_PROTON_DRIVE:
                self._fetch_proton_space()
            space = loc.space() if self._remote(row) else storage.space(loc)
            self._show_space(row, loc, space)
            name = self.table.item(row, StorageTable.NAME)
            # Greyed out (name, bar, free space, size): unplugged, or (space shown only) can't hold this platform
            name.setForeground(QColor(TEXT if self._can_use(row) else TEXT_SECONDARY))
            # ...and neither clickable nor selectable
            for col in range(self.table.columnCount()):
                item = self.table.item(row, col)
                if item is not None:
                    item.setFlags(item.flags() | _SELECTABLE if self._can_use(row) else item.flags() & ~_SELECTABLE)
            size = self.table.item(row, StorageTable.SIZE)
            size.setText(self._row_size_text(row, copy) if copy is not None else "")
            size.setForeground(QColor(TEXT if self._can_use(row) else TEXT_SECONDARY))
        self._measure([c for r, c in self._copies.items() if c not in self._sizes and not self._remote(r)])
        self._changed()

    def _show_space(self, row: int, loc: "storage.Location", space: "storage.Space | None"):
        """The bar and free-space text of a row."""
        free = self.table.item(row, StorageTable.FREE)
        usable = self._can_use(row)
        unknown = (space is None and loc.storage == "proton" and loc.available  # Not fetched yet
                   and not paths.HOME_IS_PROTON_DRIVE)
        if space is None:
            self._bars[row].set_fraction(None)
            free.setText("?" if unknown else "")  # Unplugged: the empty bar and grey name say it
            free.setForeground(QColor(TEXT_SECONDARY))
        else:
            self._bars[row].set_fraction(space.used / space.total if space.total else None)
            free.setText(storage.format_size(space.free))
            free.setForeground(QColor(TEXT if usable else TEXT_SECONDARY))

    def _fetch_proton_space(self):
        """Proton Drive's account space, asked off the main thread, at most once a minute."""
        global _proton_asked
        if time.monotonic() - _proton_asked < 60:
            return
        _proton_asked = time.monotonic()

        def fetch():
            if storage.fetch_proton_space() is not None:
                _bridge().ready.emit()
        threading.Thread(target=fetch, daemon=True).start()

    def _size_text(self, copy: Path) -> str:
        size = self._sizes.get(copy)
        return storage.format_size(size) if size is not None else "..."

    def _row_size_text(self, row: int, copy: Path) -> str:
        if self._remote(row):  # As that machine said
            return storage.format_size(self._locations[row].size(copy.name))
        return self._size_text(copy)

    def install_source(self) -> str | None:
        """Where Download gets the game but the machines: "proton", "steam", "torrent" (None: from none)."""
        return self._offered_service() if self.downloads() else None

    def _proton_copy(self) -> Path | None:
        """This machine's copy in its library that Proton Drive has too (None: none; the game not on this
        machine: _cloud_path())."""
        if not self._proton_copy_known[0]:
            def in_cloud(copy: Path) -> bool:  # (Unknown: not offered)
                try:
                    return proton_drive.in_cloud(proton_drive.rel(copy))
                except proton_drive.ProtonDriveError:
                    return False
            copy = next((c for r, c in self._copies.items() if paths.HOME_IS_PROTON_DRIVE and not self._remote(r)
                         and c.is_relative_to(paths.CLOUD_CONTENT) and in_cloud(c)), None)
            self._proton_copy_known = (True, copy)
        return self._proton_copy_known[1]

    def _offered_service(self) -> str | None:
        """The service Download offers (_service()); the game already on this machine: Steam's only (a torrent's
        second copy would take its torrent away from the first; copied from here instead)."""
        service = self._service()
        return None if self._here() and service != "steam" else service

    def install_size(self) -> int | None:
        """The size of what Download gets (None: not known yet)."""
        source = self.install_source()
        if source == "proton":
            return proton_sync.cloud_size(self._cloud_path())
        if source == "steam":
            return storage.STEAM_SIZES.get(str(self.game.steam_app_id))
        if source == "torrent":
            return qbittorrent.size(qbittorrent.group(self.game.torrent_hash))
        return None

    def install_size_loading(self) -> bool:
        """Its size isn't known yet, and the sweep that finds it is running (play.size_sweep)."""
        source = self.install_source()
        # (A launcher's game has no size to wait for: the launcher fetches it)
        return source not in (None, "launcher") and self.install_size() is None and size_sweep.SWEEPING.is_set()

    def _measure(self, paths: list[Path]):
        """Size of each copy, measured off the main thread (HDDs are slow)."""
        if not paths:
            return

        def measure():
            for path in paths:
                self._sizes[path] = storage.folder_size(path)
            _bridge().ready.emit()
        threading.Thread(target=measure, daemon=True).start()

    def _update_sizes(self):
        for row, loc in enumerate(self._locations):
            if loc.storage == "proton" and loc.available:
                self._show_space(row, loc, storage.space(loc))
        for row, copy in self._copies.items():
            self.table.item(row, StorageTable.SIZE).setText(self._row_size_text(row, copy))
        self.actions_changed.emit()  # (Download shows the size of what it gets)

    # --- Delete (Play, on a row with the game) ---

    def _changed(self):
        self._update_highlight()
        self.actions_changed.emit()

    def delete_text(self) -> str:
        """Play's label on a row with the game: Delete, then Confirm (a folder of several games: Delete ×3)."""
        if not self._confirming:
            return "Delete"
        bundled = len(games_at(self._copies[self.selected_row()])) if self.deletes() else 1
        return f"Delete ×{bundled}" if bundled > 1 else "Confirm"

    def confirming(self) -> bool:
        return self._confirming

    def _unsyncs(self, row: int) -> bool:
        """Proton Drive has this copy: taken off that machine only (deleting it would delete it everywhere). A
        game a machine added to its Home (today's layout: never uploaded) is deleted as on any drive; another
        machine's Home is judged by where the game is in Proton Drive (its drives: deleted)."""
        loc = self._locations[row]
        return loc.storage in ("proton", "remote") and self._in_cloud(self._cloud_twin(row, self._copies[row]))

    def delete(self):
        """Play reading Delete pressed: the first time it asks again (Confirm), the second it deletes."""
        row = self.selected_row()
        if not self.deletes() or self.service is None or self.service.job_for(self.game.normalized_title) is not None:
            return
        if not self._confirming:
            self._confirming = True
            self._changed()
            return
        self._confirming = False
        loc, copy = self._locations[row], self._copies[row]
        unsync = self._unsyncs(row)
        if self._remote(row):
            self.service.remote_remove(self.game, loc, copy, unsync=unsync)
        elif unsync:
            self.service.unsync(self.game, copy)
        else:
            self.service.delete(self.game, copy)

    def reset_confirm(self):
        """Delete and Download ask again (Play lost the focus, another row...)."""
        if self._confirming or self._confirm_download is not None:
            self._confirming = False
            self._confirm_download = None
            self._changed()

    def _cloud_twin(self, row: int, copy: Path) -> Path:
        """Where a copy would be in this machine's Proton Drive folder (another machine's Home: the same
        path in the library here)."""
        return paths.CLOUD_CONTENT / copy.parent.name / copy.name if self._remote(row) else copy

    @staticmethod
    def _in_cloud(copy: Path) -> bool:
        """Whether Proton Drive has this copy (else it is this machine's own); unknown: taken as in it (only
        unsynced then, never deleted)."""
        try:
            return proton_drive.in_cloud(proton_drive.rel(copy))
        except proton_drive.ProtonDriveError:
            return True

    def _on_selection_changed(self):
        self._confirming = False
        self._confirm_download = None
        self._just_selected = True
        self._pad_pressed = False
        self._changed()

    def _on_cell_clicked(self, row: int, _col: int):
        """The first click on a row selects it (its press did), the second opens it."""
        if self._just_selected:
            self._just_selected = False
            self._click_selected = True
        elif row == self.selected_row():
            self._click_selected = False
            self.activate()

    def _on_cell_double_clicked(self, row: int, _col: int):
        """A quick second click (Qt says no click for it): opened, unless the first one did."""
        if self._click_selected and row == self.selected_row():
            self._click_selected = False
            self.activate()

    # --- the opened place ---

    def _place(self, row: int) -> str:
        """A row's place, as the sidebar's ovals name it (ui/theme.py HOME_SLOTS, DRIVE_SLOTS)."""
        loc = self._locations[row]
        if loc.storage in HOME_LABELS:
            return home_slot(storage.this_host())
        return home_slot(loc.host) if self._remote(row) and loc.drive is None else loc.storage

    def set_open_place(self, place: str | None):
        """The place whose games the game list shows (None: every place's)."""
        self._open_place = place
        self._mark_open()

    def _mark_open(self):
        self.table.open_row = next((r for r in range(len(self._locations)) if self._place(r) == self._open_place), -1)
        self.table.viewport().update()

    def unselect(self) -> bool:
        """No row selected: Play plays again (True: one was)."""
        if self.selected_row() < 0:
            return False
        self.table.clearSelection()
        return True

    def _on_job_started(self, job: Job):
        self._message = None
        self._confirming = False
        self._confirm_download = None
        self.refresh()

    def _on_job_finished(self, job: Job, ok: bool, message: str):
        for path in list(self._sizes):  # Copies changed: measure again
            del self._sizes[path]
        if self.game and job.game.normalized_title == self.game.normalized_title:
            self._message = (message, ok)
        downloaded = ok and job.game.normalized_title in self._downloading
        self._downloading.discard(job.game.normalized_title)
        self.reload_locations()  # A platform folder may have been made
        if downloaded and self.game and job.game.normalized_title == self.game.normalized_title:
            self.unselect()  # Its row has the game now: Play plays it, not Delete

    # --- controller / keyboard focus (driven by GameDetail) ---

    def is_active(self) -> bool:
        return self.isVisible() and self.game is not None

    def set_focused(self, focused: bool):
        arriving = focused and not self._focused
        self._focused = focused
        if arriving and self.selected_row() < 0:
            # Navigated in (nothing is picked by default): on the first usable row
            self._select(next((r for r in range(len(self._locations)) if self._selectable(r)), -1))
        self._update_highlight()

    def _update_highlight(self):
        self.table.set_focused(self._focused and focus_shown())  # The focus drawn: keys were the last input used

    def nav_up(self) -> bool:
        """False: at the top (leave the panel upwards)."""
        row = next((r for r in range(self.selected_row() - 1, -1, -1) if self._selectable(r)), None)
        if row is None:
            return False
        self._select(row)
        return True

    def nav_down(self) -> bool:
        row = next((r for r in range(self.selected_row() + 1, self.table.rowCount()) if self._selectable(r)), None)
        if row is not None:
            self._select(row)
        return True

    def nav_left(self) -> bool:
        """False: leave the panel (to the game list)."""
        return False

    def first_press(self) -> bool:
        """A / Enter on the selected row: True the first time (GameDetail goes to Play, which acts on it), False
        when it was pressed already (then it's opened: activate())."""
        if self.selected_row() < 0 or self._pad_pressed:
            return False
        self._pad_pressed = True
        return True

    def activate(self):
        """A / Enter pressed again, a second click: the selected row opened (open already: closed)."""
        if self.selected_row() >= 0:
            self.open_requested.emit(self._place(self.selected_row()))
