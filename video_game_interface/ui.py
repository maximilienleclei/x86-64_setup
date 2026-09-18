"""Minimal read-only UI for browsing the game catalog."""

from __future__ import annotations

import sys
from pathlib import Path

from PyQt6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt
from PyQt6.QtWidgets import (
    QApplication,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from .catalog import COLUMNS, Game, load_games


class GameTableModel(QAbstractTableModel):
    """Qt table model backed by the catalog rows."""

    def __init__(self, games: tuple[Game, ...]) -> None:
        super().__init__()
        self._games = games

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        if parent.isValid():
            return 0
        return len(self._games)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        if parent.isValid():
            return 0
        return len(COLUMNS)

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            return self._games[index.row()].values()[index.column()]
        return None

    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ):
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        if orientation == Qt.Orientation.Horizontal:
            return COLUMNS[section]
        return section + 1


class MainWindow(QMainWindow):
    """Read-only game library window."""

    def __init__(self, games: tuple[Game, ...]) -> None:
        super().__init__()
        self.setWindowTitle("Video Game Interface")
        self.resize(1000, 700)

        self._proxy = QSortFilterProxyModel(self)
        self._proxy.setSourceModel(GameTableModel(games))
        self._proxy.setFilterCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self._proxy.setFilterKeyColumn(-1)
        self._proxy.setSortCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)

        self._search = QLineEdit()
        self._search.setPlaceholderText("Search games")
        self._search.textChanged.connect(self._proxy.setFilterFixedString)

        self._count = QLabel()
        self._update_count()

        table = QTableView()
        table.setModel(self._proxy)
        table.setSortingEnabled(True)
        table.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QTableView.SelectionMode.SingleSelection)
        table.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)
        table.setAlternatingRowColors(True)
        table.verticalHeader().setVisible(False)

        header = table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in range(1, len(COLUMNS)):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)

        self._proxy.rowsInserted.connect(self._update_count)
        self._proxy.rowsRemoved.connect(self._update_count)
        self._proxy.modelReset.connect(self._update_count)

        content = QWidget()
        layout = QVBoxLayout(content)
        layout.addWidget(self._search)
        layout.addWidget(self._count)
        layout.addWidget(table)
        self.setCentralWidget(content)

    def _update_count(self, *_args: object) -> None:
        self._count.setText(f"{self._proxy.rowCount()} games")


def main() -> int:
    app = QApplication(sys.argv)
    catalog_path = Path(__file__).with_name("list.tsv")
    try:
        games = load_games(catalog_path)
    except (OSError, ValueError) as error:
        QMessageBox.critical(None, "Unable to load library", str(error))
        return 1

    window = MainWindow(games)
    window.show()
    return app.exec()
