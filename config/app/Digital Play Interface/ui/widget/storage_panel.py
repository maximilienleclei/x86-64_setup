"""Storage panel (detail page, under Previous/Next Title, its bottom level with the
tables'): where a game is, free space everywhere, copy / move / delete.

A table like the rank and backup tables (without a title row), one row per location
for the game's platform folder (Windows, or e.g. PlayStation for an emulated game;
play.storage.game_platform()): every machine's Home and drives (play.devices.locations(), on
today's layout; this machine's only, play.storage.locations(), on the one before), in the same
order on every machine, those that can't hold the platform greyed out (space shown, never a
destination): every machine's Home first (a line under them), named after it, its name and space bar in that machine's
colour (theme.HOST_COLORS), then the drives, each once by its own name, whichever machine it is in,
their name and bar in the storage's colour (theme.STORAGE_COLORS; the sidebar's ovals use the
same colours), the space left, and the size of this game's copy there.
The panel fills the height under the series row, whatever the number of
locations (more drives: thinner rows), like the rank table. Under it, buttons
acting on the selected row:
  game there:     Copy To...  Move To...  Delete (pressed twice: Confirm Delete)
                  (on the Proton Drive row: Unsync, which takes it off this machine only)
A game that is nowhere here is downloaded from the detail page's Play button, which
reads Download then (needs_install(), install()):
  - one in Proton Drive but not synced to this machine (play.proton_sync; the Proton Drive row
    shows Proton Drive's logo and its size there: install_source(), install_size()): to the
    selected row, downloaded straight from Proton Drive (a plain copy there); nothing or the
    Proton Drive row selected: Proton Drive syncs it to this machine again
  - a Steam one (games.tsv "Steam (APPID, account)"): to the selected row
    (install_location()), logging in to the game's own account first if needed.
  - a torrent (games.tsv Source its infohash): to the selected row, by that machine's qBittorrent,
    laid out as in the qBittorrent that has it (play.qbittorrent.download()).
  - from a place that has it (another machine's, a drive), each a button of its own after the above
    (download_sources(): fastest first, from the disk's speed and the network's, play.devices.link_speed();
    start_download()): copied, then made what the download would have been. A Proton Drive game into a
    Home only from another Home (identical to Proton Drive's there: nothing waiting to upload, checked
    first), then kept by Proton Drive (it finds the files: nothing downloads); a torrent game onto the
    desktop: its qBittorrent takes it, checks and seeds it (not a pack: the desktop's qBittorrent has those).
On a row without the game, Copy To... / Move To... (the latter only when the game is in
one place) go there directly, from the fastest source. On a row with it, they ask for the destination: pick a row (A/Enter or
Copy Here / Move Here); B/Escape or Cancel goes back. A running job takes the
buttons' place (progress bar with what's going on written on it, Cancel Job), then
its result does for a few seconds: the panel never grows (it fits under the series
row of a 720p window). A job keeps running when another game is shown.

Controller / keyboard (GameDetail passes them on): Up/Down move along the rows,
then down to the buttons and Cancel Job; A on a row goes to its buttons (picks it
as the destination while choosing one); B backs out (buttons -> rows, picking ->
not picking).
"""

import threading
import time
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from PyQt6 import sip
from PyQt6.QtCore import Qt, pyqtSignal, QObject, QPointF, QRectF, QTimer
from PyQt6.QtGui import QColor, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import (
    QApplication, QHBoxLayout, QLabel, QProgressBar, QPushButton, QSizePolicy, QStyle, QStyledItemDelegate,
    QStyleOptionViewItem, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

import paths
from library import Game
from play import devices, proton_sync, qbittorrent, scan, size_sweep, storage
from play.config import games_at, get_install_locations
from save import proton_drive
from ..interface.storage import StorageService, Job
from ..theme import (
    TEXT, TEXT_SECONDARY, TEXT_INCOMPATIBLE, STORAGE_COLORS, NAME_OUTLINE, OUTLINED_NAMES, host_color,
    SECONDARY_BTN_STYLE, SECONDARY_BTN_STYLE_FOCUSED, set_style,
)
from .info_table import InfoTable

SPACING = 6        # Between the table, the buttons and the job line (= BUTTON_SPACING)
ROW_HEIGHT = 20  # Natural row height (the rows share whatever height the panel has)
MESSAGE_MS = 4000  # A finished job's result shows in the button row this long
BAR_HEIGHT = 6
DIMMED_BAR_OPACITY = 0.35  # A greyed-out row's space bar
DIMMED_NAME_OPACITY = 0.45  # A greyed-out row's name
NAME_COLOR_ROLE = Qt.ItemDataRole.UserRole + 1  # On a row's name: its colour (its bar's)

# Selected row: like the sidebar's selection, lighter while the panel has the focus
_SELECTED = "rgb(50, 50, 50)"
_SELECTED_LIT = "rgb(62, 62, 62)"  # The buttons' hover / focus shade (rgba(64, 64, 64, 0.9) over the dark)
_HOVER = QColor(62, 62, 62)  # A hovered row: the same shade
_SEPARATOR = QColor(85, 85, 85)  # The line between the machines' Homes and the drives

_DANGER_STYLE = """
    QPushButton {
        background-color: #8b0000; color: white; border: none; border-radius: 4px;
        padding: 6px 12px; font-size: 11px;
    }
"""

_JOB_BAR_STYLE = f"""
    QProgressBar {{
        background-color: rgba(45, 45, 45, 0.8); border: none; border-radius: 4px;
        color: {TEXT}; font-size: 11px; text-align: center;
    }}
    QProgressBar::chunk {{ background-color: #1e64b4; border-radius: 4px; }}
"""

_MESSAGE_STYLE = """
    QLabel {{
        background-color: rgba(45, 45, 45, 0.8); border-radius: 4px;
        color: {color}; padding: 0px 8px;
    }}
"""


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
    """How full a drive is, in its storage colour (empty: unplugged; faded: a greyed-out row)."""

    def __init__(self, color: str, parent=None):
        super().__init__(parent)
        self._color = QColor(color or TEXT_SECONDARY)
        self._fraction: float | None = None
        self._dimmed = False
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)  # Clicks select the row
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)  # The row's colour shows through

    def set_fraction(self, fraction: float | None):
        self._fraction = fraction
        self.update()

    def set_dimmed(self, dimmed: bool):
        if dimmed != self._dimmed:
            self._dimmed = dimmed
            self.update()

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setPen(Qt.PenStyle.NoPen)
            if self._dimmed:
                p.setOpacity(DIMMED_BAR_OPACITY)
            rect = QRectF(4, (self.height() - BAR_HEIGHT) / 2, self.width() - 8, BAR_HEIGHT)
            p.setBrush(QColor(255, 255, 255, 30))
            p.drawRoundedRect(rect, 3, 3)
            if self._fraction is not None:
                p.setBrush(self._color)
                rect.setWidth(max(BAR_HEIGHT, rect.width() * self._fraction))
                p.drawRoundedRect(rect, 3, 3)


class _HoverDelegate(QStyledItemDelegate):
    """Paints the storage table's hovered row (unless it's the selected one) under its cells, and a
    row's name in its bar's colour (faded on a greyed-out row)."""

    def paint(self, painter, option, index):
        table = self.parent()
        if index.row() == table._hover_row and not option.state & QStyle.StateFlag.State_Selected:
            painter.fillRect(option.rect, _HOVER)
        color = index.data(NAME_COLOR_ROLE)
        if not color:
            super().paint(painter, option, index)
            return
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text = opt.text
        opt.text = ""
        style = opt.widget.style() if opt.widget else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        rect = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, opt, opt.widget)
        margin = style.pixelMetric(QStyle.PixelMetric.PM_FocusFrameHMargin, None, opt.widget) + 1  # As Qt's own text
        rect = rect.adjusted(margin, 0, -margin, 0)
        painter.save()
        painter.setFont(opt.font)
        painter.setOpacity(DIMMED_NAME_OPACITY if not index.flags() & Qt.ItemFlag.ItemIsEnabled else 1.0)
        text = opt.fontMetrics.elidedText(text, Qt.TextElideMode.ElideRight, rect.width())
        if color in OUTLINED_NAMES:  # Too dark to read on the background: a very light outline round each letter
            baseline = rect.center().y() + (opt.fontMetrics.ascent() - opt.fontMetrics.descent()) / 2 + 0.5
            path = QPainterPath()
            path.addText(QPointF(rect.left(), baseline), opt.font, text)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.strokePath(path, QPen(QColor(NAME_OUTLINE), 0))  # (0: a screen pixel, whatever the scale)
            painter.fillPath(path, QColor(color))
        else:
            painter.setPen(QColor(color))
            painter.drawText(rect, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), text)
        painter.restore()


class StorageTable(InfoTable):
    """The locations. Selection follows the panel's selected row."""

    HIGHLIGHT = False  # The table itself never lights up, only its rows
    FILL = True        # As tall whatever the number of locations: its rows share the panel's height
    NAME, BAR, FREE, SIZE = range(4)  # Columns: location, space bar, free space, this game's size

    def __init__(self, width: int, parent=None):
        widths = [0, 60, 62, 62]
        widths[self.NAME] = width - sum(widths)  # Location takes the rest
        super().__init__(widths, parent)
        self._hover_row = -1
        self.separator_row = -1  # A line over this row (the first drive, under the machines' Homes); -1: none
        self.setItemDelegate(_HoverDelegate(self))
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
    # Painted by _HoverDelegate: an item's own background colour is ignored once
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


class _Nav(Enum):
    ROWS = 0
    ACTIONS = 1
    JOB = 2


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
SERVICE_MBPS = {"steam": 40.0, "proton": 30.0, "torrent": 15.0}
READ_MBPS = {"nvme": 2000.0, "proton": 1500.0, "main": 1500.0, "ssd480": 500.0, "ssd240": 500.0, "hdd": 180.0,
             "ehdd": 100.0}

# Storages from fastest to slowest to read from (the source of a copy with several to choose from)
READ_SPEED_ORDER = ["nvme", "main", "proton", "ssd480", "ssd240", "hdd", "ehdd"]


_SELECTABLE = Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled


class StoragePanel(QWidget):
    """See the module docstring. set_service() before use; set_game() per page."""

    actions_changed = pyqtSignal()  # Selected row / where the game is / job: install_location() may differ

    def __init__(self, width: int, parent=None):
        super().__init__(parent)
        self.game: Game | None = None
        self.service: StorageService | None = None
        self._platform = scan.WINDOWS  # Platform folder of the game's locations
        # Drives are listed once (and again on reload_locations), not per game shown
        self._platforms = storage.platforms()
        self._locations_by_platform: dict[str, list] = {}
        self._locations = self._platform_locations(self._platform)
        self._copies: dict[int, Path] = {}  # Row -> this game's folder there
        self._pick: tuple[str, Path] | None = None  # ("copy"/"move", source): choosing a destination
        self._confirm_delete: QPushButton | None = None
        self._buttons: list[QPushButton] = []
        self._nav = _Nav.ROWS
        self._button_index = 0
        self._focused = False
        self._message: tuple[str, bool] | None = None  # Last job's result for this game (text, ok)
        self._sizes: dict[Path, int] = {}
        self._width = width

        self.setFixedWidth(width)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING)

        self.table = StorageTable(width)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        self.table.cellClicked.connect(self._on_cell_clicked)
        layout.addWidget(self.table, 1)

        # One row under the table: the buttons, or (instead of them) the running
        # job / a finished job's result, so the panel never grows
        self._actions_widget = QWidget()
        self._actions_box = QHBoxLayout(self._actions_widget)
        self._actions_box.setContentsMargins(0, 0, 0, 0)
        self._actions_box.setSpacing(SPACING)
        layout.addWidget(self._actions_widget)

        self._job_box = QWidget()
        job_row = QHBoxLayout(self._job_box)
        job_row.setContentsMargins(0, 0, 0, 0)
        job_row.setSpacing(SPACING)
        self.job_bar = QProgressBar()  # Progress, with what's going on written on it
        self.job_bar.setStyleSheet(_JOB_BAR_STYLE)
        self.job_bar.setTextVisible(True)
        job_row.addWidget(self.job_bar, 1)
        self.job_label = QLabel()  # A finished job's result
        self.job_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        job_row.addWidget(self.job_label, 1)
        self.cancel_job_btn = QPushButton("Cancel Job")
        self.cancel_job_btn.setStyleSheet(SECONDARY_BTN_STYLE)
        self.cancel_job_btn.clicked.connect(self._cancel_job)
        job_row.addWidget(self.cancel_job_btn)
        layout.addWidget(self._job_box)
        self._job_box.hide()
        self.cancel_job_btn.ensurePolished()
        row_height = self.cancel_job_btn.sizeHint().height()
        for widget in (self._actions_widget, self._job_box):
            widget.setFixedHeight(row_height)

        self._message_timer = QTimer(self)
        self._message_timer.setSingleShot(True)
        self._message_timer.setInterval(MESSAGE_MS)
        self._message_timer.timeout.connect(self._clear_message)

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
        service.progress.connect(self._on_job_progress)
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
            # Its name and bar in its colour: a machine's Home that machine's, a drive the storage's (no oval)
            home = bool(loc.host) and devices.drive_name(loc) is None
            color = host_color(loc.host) if home else STORAGE_COLORS.get(loc.storage, "")
            name = QTableWidgetItem(f" {loc.name}")  # A space from the edge
            if color:
                name.setData(NAME_COLOR_ROLE, color)
            self.table.setItem(row, T.NAME, name)
            self.table.setItem(row, T.BAR, QTableWidgetItem())  # (Carries the row's colour under the bar)
            bar = SpaceBar(color)
            self.table.setCellWidget(row, T.BAR, bar)
            self._bars.append(bar)
            for col in (T.FREE, T.SIZE):
                item = QTableWidgetItem()
                item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.table.setItem(row, col, item)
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
        self._pick = None
        self._message = None
        self._message_timer.stop()
        self._nav = _Nav.ROWS
        self.refresh()
        self.table.verticalScrollBar().setValue(0)

    def _here(self) -> bool:
        """The game is on this machine (a copy on another one doesn't count)."""
        return any(not self._remote(r) for r in self._copies)

    def _cloud_path(self) -> Path | None:
        """The game's folder in Proton Drive, if it's nowhere here and not synced to this machine."""
        return proton_sync.cloud_path(self.game.normalized_title) if self.game and not self._here() else None

    def needs_install(self) -> bool:
        """Nowhere here, but in Proton Drive (not synced to this machine), a games.tsv
        "Steam (APPID, account)" Windows game, a torrent (Source its infohash), or on a place that can be
        reached (another machine's, a drive): Play reads Download."""
        return bool(self.game and not self._here()
                    and (self._service() or any(self._locations[r].available for r in self._copies)))

    def _service(self) -> str | None:
        """Where the game comes from but the machines: "proton", "steam", "torrent" (None: nowhere)."""
        if self._cloud_path() is not None:
            return "proton"
        if self._steam():
            return "steam"
        return "torrent" if self._torrent() else None

    def _steam(self) -> bool:
        return bool(self.game and self.game.steam_app_id is not None and self.game.steam_account
                    and self.game.system == "Windows")

    def _torrent(self) -> bool:
        return bool(self.game and self.game.torrent_hash and not self.game.windows_only)

    def install_location(self) -> "storage.Location | None":
        """Where Download puts the game: the selected row, if it can hold it and hasn't it (another
        machine's that has it: Download is greyed out); none selected: Proton Drive for a game in it, else
        nowhere (Download is greyed out)."""
        if not self.needs_install():
            return None
        row = self.selected_row()
        if row in self._copies:
            return None  # Already there (another machine's: Copy To... brings it here)
        if self._selectable(row) and self._sources_for(row):
            return self._locations[row]
        if self._cloud_path() is not None:
            return next((loc for loc in self._locations if loc.storage == "proton"), None)
        return None

    def _remote_installs(self, row: int) -> bool:
        """Download can put the game there: a Steam game or a torrent anywhere (its steamcmd, its qBittorrent),
        one in Proton Drive in its Home only (its Proton Drive)."""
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
        service = self._service()
        if service and (not self._remote(dest) or self._remote_installs(dest)):
            out.append(DownloadSource(service, mbps=SERVICE_MBPS[service], size=self.install_size()))
        proton_game = self._cloud_path() is not None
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
        out = [DownloadSource(self._service())] if self._service() else []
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

    def start_download(self, source: "DownloadSource"):
        """Download from one of download_sources(): a service as install(), a place by copying from it, then
        what makes the copy what the download would have been (kept by Proton Drive in a Home; the desktop's
        qBittorrent seeding a torrent game)."""
        loc = self.install_location()
        if loc is None or self.service is None:
            return
        if source.kind != "copy":
            self.install()
            return
        src_loc, src = self._locations[source.row], self._copies[source.row]
        keep = self._cloud_path() is not None and self._is_home(loc)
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
        else:
            self.service.install(self.game, loc)

    def selected_row(self) -> int:
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        return rows[0].row() if rows else -1  # -1: none (nothing is selected until the user picks a row)

    def _can_use(self, row: int) -> bool:
        """Usable for this game: none of the rows for games that don't run here (red in
        the sidebar): all greyed out, unhoverable and unselectable."""
        if self.game is not None and self.game.windows_only:
            return False
        loc = self._locations[row]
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
        self._rebuild_actions()
        self._show_job()

    def _show_space(self, row: int, loc: "storage.Location", space: "storage.Space | None"):
        """The bar and free-space text of a row."""
        free = self.table.item(row, StorageTable.FREE)
        usable = self._can_use(row)
        self._bars[row].set_dimmed(not usable)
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
        return self._service() if self.needs_install() else None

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
        return self.install_source() is not None and self.install_size() is None and size_sweep.SWEEPING.is_set()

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

    # --- buttons for the selected row ---

    def _rebuild_actions(self):
        busy = self.service is not None and self.service.job is not None
        row = self.selected_row()
        loc = self._locations[row] if 0 <= row < len(self._locations) else None
        copy = self._copies.get(row)
        specs: list[tuple[str, callable, bool]] = []
        if self._pick:
            op, src = self._pick
            valid = loc is not None and self._can_use(row) and copy is None
            specs = [("Copy Here" if op == "copy" else "Move Here", self._run_pick, valid),
                     ("Cancel", self._end_pick, True)]
        else:
            # Always there (greyed out on rows without the game), so nothing jumps
            there = copy is not None
            # In Proton Drive: off this machine only (deleting it here would delete it everywhere). A game this
            # machine added to its Home (today's layout: never uploaded) is deleted as on any drive. Another
            # machine's Home: the same, judged by where the game is in Proton Drive (its drives: deleted).
            unsync = there and loc.storage in ("proton", "remote") and self._in_cloud(self._cloud_twin(row, copy))
            # On a row without the game, copying (or moving, when it's in one place only)
            # takes it straight from where it is (copy: the fastest source). Between this machine and
            # another one: a copy only, one end here (never moved: deleting there is its own choice)
            remote = self._remote(row)
            free = (loc is not None and self._can_use(row) and not there and bool(self._copies)
                    and self._copy_source(row) is not None)
            movable = not remote and not any(self._remote(r) for r in self._copies)
            specs = [("Copy To...", self._copy_here if free else lambda: self._start_pick("copy"),
                      free),
                     ("Move To...", self._move_here if free else lambda: self._start_pick("move"),
                      movable and ((free and len(self._copies) == 1) or (there and len(self._copies) > 1))),
                     ("Unsync", self._unsync, there) if unsync or (loc is not None and loc.storage == "proton"
                                                                   and not there)
                     else ("Delete", self._delete, there)]

        for btn in self._buttons:
            self._actions_box.removeWidget(btn)
            btn.hide()
            btn.deleteLater()
        self._confirm_delete = None
        self._buttons = []
        width = (self._width - (len(specs) - 1) * SPACING) // len(specs) if specs else 0
        for i, (text, slot, enabled) in enumerate(specs):
            btn = QPushButton(text)
            btn.clicked.connect(lambda _=False, s=slot: s())
            btn.setEnabled(enabled and not busy)
            # Equal widths filling the table's width (the last takes what's left)
            last = i == len(specs) - 1
            btn.setFixedWidth(self._width - (len(specs) - 1) * (width + SPACING) if last else width)
            self._actions_box.addWidget(btn)
            self._buttons.append(btn)
        if self._nav == _Nav.ACTIONS and not self._enabled_buttons():
            self._nav = _Nav.ROWS
        self._button_index = min(self._button_index, max(0, len(self._enabled_buttons()) - 1))
        self._update_highlight()
        self.actions_changed.emit()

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

    def _enabled_buttons(self) -> list[QPushButton]:
        return [b for b in self._buttons if b.isEnabled()]

    def _on_selection_changed(self):
        self._rebuild_actions()

    def _on_cell_clicked(self, row: int, _col: int):
        self._select(row)

    # --- actions ---

    def _start_pick(self, op: str):
        self._pick = (op, self._copies[self.selected_row()])
        self._nav = _Nav.ROWS
        # Start on the first place it could go
        for row, loc in enumerate(self._locations):
            if self._can_use(row) and row not in self._copies:
                self._select(row)
                break
        self._rebuild_actions()

    def _copy_source(self, dest_row: int) -> int | None:
        """The row a copy to dest_row takes the game from: the fastest of this machine's; to this machine,
        another machine's if it has none (online). None: from nowhere it can (between two other machines)."""
        def speed(row: int) -> int:
            name = self._locations[row].storage
            return READ_SPEED_ORDER.index(name) if name in READ_SPEED_ORDER else len(READ_SPEED_ORDER)
        local = [r for r in self._copies if not self._remote(r)]
        if local:
            return min(local, key=speed)
        if self._remote(dest_row):
            return None
        return next((r for r in self._copies if self._locations[r].available), None)

    def _copy(self, src_row: int, dest_row: int):
        """A copy from a row to another, wherever each is (this machine, another)."""
        src, loc = self._copies[src_row], self._locations[dest_row]
        if self._remote(dest_row):
            self.service.copy_to_device(self.game, src, loc)
        elif self._remote(src_row):
            self.service.copy_from_device(self.game, self._locations[src_row], src.name, loc)
        else:
            self.service.copy(self.game, src, loc)

    def _direct(self, op: str, src_row: int):
        row = self.selected_row()
        if not self._selectable(row) or row in self._copies or self.service is None:
            return
        if op == "copy":
            self._copy(src_row, row)
        else:
            self.service.move(self.game, self._copies[src_row], self._locations[row])

    def _copy_here(self):
        source = self._copy_source(self.selected_row())
        if source is not None:
            self._direct("copy", source)

    def _move_here(self):
        if len(self._copies) == 1:
            self._direct("move", next(iter(self._copies)))

    def _end_pick(self):
        """Back to the Copy To... / Move To... that started picking."""
        op, src = self._pick
        self._pick = None
        row = next((r for r, c in self._copies.items() if c == src), 0)
        self._select(row)
        self._rebuild_actions()
        self._nav = _Nav.ACTIONS
        self._button_index = 0 if op == "copy" else 1
        self._update_highlight()

    def _run_pick(self):
        row = self.selected_row()
        if not self._pick or not self._selectable(row) or row in self._copies or self.service is None:
            return
        loc = self._locations[row]
        op, src = self._pick
        self._pick = None
        self._nav = _Nav.ROWS
        src_row = next(r for r, c in self._copies.items() if c == src)
        if op == "copy":
            if self._remote(src_row) and self._remote(row):
                return  # Between two other machines: not from here
            self._copy(src_row, row)
        else:
            self.service.move(self.game, src, loc)

    def _delete(self):
        btn = next((b for b in self._buttons if b.text().startswith(("Delete", "Confirm Delete"))), None)
        if btn is None:
            return
        if self._confirm_delete is not btn:
            self._confirm_delete = btn  # First press: ask again
            # A folder bundling several games ("DOOM, DOOM II, Final DOOM") goes as a whole
            bundled = len(games_at(self._copies[self.selected_row()]))
            btn.setText(f"Delete {bundled} Games" if bundled > 1 else "Confirm Delete")
            self._update_highlight()
            return
        self._confirm_delete = None
        row = self.selected_row()
        if self.service and self._remote(row):
            self.service.remote_remove(self.game, self._locations[row], self._copies[row], unsync=False)
        elif self.service:
            self.service.delete(self.game, self._copies[row])

    def _unsync(self):
        row = self.selected_row()
        if self.service and row in self._copies and self._remote(row):
            self.service.remote_remove(self.game, self._locations[row], self._copies[row], unsync=True)
        elif self.service and row in self._copies:
            self.service.unsync(self.game, self._copies[row])

    def _reset_confirm(self):
        if self._confirm_delete is not None:
            self._confirm_delete.setText("Delete")
            self._confirm_delete = None
            self._update_highlight()

    def _cancel_job(self):
        if self.service:
            self.service.cancel()

    # --- job line ---

    def _show_job(self):
        """The running job (or for MESSAGE_MS, the last one's result) takes the
        button row's place."""
        job = self.service.job if self.service else None
        running = job is not None
        if running:
            other = self.game is None or job.game.normalized_title != self.game.normalized_title
            text = f"{job.game.name}: {job.description}" if other else job.description
            if job.fraction is not None:
                text += f" ({int(job.fraction * 100)}%)"
            self.job_bar.setToolTip(f"{text}\n{job.text}" if job.text else text)  # Sizes, speed
            if job.fraction is None:
                self.job_bar.setRange(0, 0)  # Busy
            else:
                self.job_bar.setRange(0, 1000)
                self.job_bar.setValue(int(job.fraction * 1000))
            # Elided to the bar (QProgressBar would clip it)
            self.cancel_job_btn.ensurePolished()
            width = self._width - self.cancel_job_btn.sizeHint().width() - SPACING - 16
            self.job_bar.setFormat(self.job_bar.fontMetrics().elidedText(
                text, Qt.TextElideMode.ElideRight, width))  # (Only %p/%v/%m are placeholders)
        elif self._message:
            text, ok = self._message
            self.job_label.setStyleSheet(_MESSAGE_STYLE.format(color=TEXT if ok else TEXT_INCOMPATIBLE))
            self.job_label.setText(self.job_label.fontMetrics().elidedText(
                text, Qt.TextElideMode.ElideRight, self._width - 16))
        self.job_bar.setVisible(running)
        self.cancel_job_btn.setVisible(running)
        self.job_label.setVisible(not running and self._message is not None)
        showing = running or self._message is not None
        self._job_box.setVisible(showing)
        self._actions_widget.setVisible(not showing)
        if self._nav == _Nav.JOB and not running:
            self._nav = _Nav.ROWS
        if self._nav == _Nav.ACTIONS and showing:
            self._nav = _Nav.ROWS
        self._update_highlight()

    def _clear_message(self):
        self._message = None
        self._show_job()

    def _on_job_started(self, job: Job):
        self._message = None
        self.refresh()
        if self._focused:
            self._nav = _Nav.JOB  # Everything else waits for it
            self._update_highlight()

    def _on_job_progress(self, job: Job):
        self._show_job()

    def _on_job_finished(self, job: Job, ok: bool, message: str):
        for path in list(self._sizes):  # Copies changed: measure again
            del self._sizes[path]
        if self.game and job.game.normalized_title == self.game.normalized_title:
            self._message = (message, ok)
            self._message_timer.start()
        self.reload_locations()  # A platform folder may have been made
        if self._nav == _Nav.JOB:
            self._nav = _Nav.ROWS
            self._update_highlight()

    # --- controller / keyboard focus (driven by GameDetail) ---

    def is_active(self) -> bool:
        return self.isVisible() and self.game is not None

    def set_focused(self, focused: bool):
        arriving = focused and not self._focused
        self._focused = focused
        if arriving and self.selected_row() < 0 and self._nav == _Nav.ROWS:
            # Navigated in (nothing is picked by default): on the first usable row
            self._select(next((r for r in range(len(self._locations)) if self._selectable(r)), -1))
        if not focused:
            self._reset_confirm()
            self._nav = _Nav.ROWS
        self.table.set_focused(focused and self._nav == _Nav.ROWS)
        self._update_highlight()

    def _update_highlight(self):
        enabled = self._enabled_buttons()
        focused_btn = None
        if self._focused and self._nav == _Nav.ACTIONS and enabled:
            focused_btn = enabled[min(self._button_index, len(enabled) - 1)]
        elif self._focused and self._nav == _Nav.JOB:
            focused_btn = self.cancel_job_btn
        for btn in self._buttons + [self.cancel_job_btn]:
            if btn is self._confirm_delete:
                set_style(btn, _DANGER_STYLE)
            else:
                set_style(btn, SECONDARY_BTN_STYLE_FOCUSED if btn is focused_btn else SECONDARY_BTN_STYLE)
        self.table.set_focused(self._focused and self._nav == _Nav.ROWS)

    def _set_nav(self, nav: _Nav, index: int = 0):
        if self._nav == _Nav.ACTIONS and (nav != _Nav.ACTIONS or index != self._button_index):
            self._reset_confirm()
        self._nav = nav
        self._button_index = index
        self._update_highlight()

    def _job_focusable(self) -> bool:
        return not self.cancel_job_btn.isHidden() and not self._job_box.isHidden()

    def nav_up(self) -> bool:
        """False: at the top (leave the panel upwards)."""
        if self._nav == _Nav.JOB:
            self._set_nav(_Nav.ACTIONS if self._enabled_buttons() else _Nav.ROWS, self._button_index)
            return True
        if self._nav == _Nav.ACTIONS:
            self._set_nav(_Nav.ROWS)
            return True
        row = next((r for r in range(self.selected_row() - 1, -1, -1) if self._selectable(r)), None)
        if row is None:
            return False
        self._select(row)
        return True

    def nav_down(self) -> bool:
        if self._nav == _Nav.ROWS:
            row = next((r for r in range(self.selected_row() + 1, self.table.rowCount())
                        if self._selectable(r)), None)
            if row is not None:
                self._select(row)
            elif self._enabled_buttons():
                self._set_nav(_Nav.ACTIONS)
            elif self._job_focusable():
                self._set_nav(_Nav.JOB)
            return True
        if self._nav == _Nav.ACTIONS and self._job_focusable():
            self._set_nav(_Nav.JOB)
        return True

    def nav_left(self) -> bool:
        """False: leave the panel (to the game list)."""
        if self._nav == _Nav.ACTIONS and self._button_index > 0:
            self._set_nav(_Nav.ACTIONS, self._button_index - 1)
            return True
        return False

    def nav_right(self) -> bool:
        """False: leave the panel (to the tables)."""
        if self._nav == _Nav.ACTIONS and self._button_index < len(self._enabled_buttons()) - 1:
            self._set_nav(_Nav.ACTIONS, self._button_index + 1)
            return True
        return False

    def activate(self):
        if self._nav == _Nav.ROWS:
            if self._pick:
                self._run_pick()  # This row is the destination
            elif self._enabled_buttons():
                self._set_nav(_Nav.ACTIONS)
            return
        if self._nav == _Nav.ACTIONS:
            enabled = self._enabled_buttons()
            if enabled:
                enabled[min(self._button_index, len(enabled) - 1)].click()
            return
        if self._nav == _Nav.JOB:
            self._cancel_job()

    def back(self) -> bool:
        """B / Escape. False: nothing to back out of here."""
        if self._pick:
            self._end_pick()
            return True
        if self._nav != _Nav.ROWS:
            self._set_nav(_Nav.ROWS)
            return True
        return False
