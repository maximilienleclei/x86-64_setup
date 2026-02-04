"""Game card widget displaying cover art and source indicators."""

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPixmap, QFont, QAction
from PyQt6.QtWidgets import QFrame, QVBoxLayout, QLabel, QWidget, QMenu

from library.models import Game
from ..theme import (
    COVER_WIDTH, COVER_HEIGHT, CARD_DOT_SIZE, CARD_DOT_SPACING,
    BACKGROUND_LIGHT, BACKGROUND_HOVER, BACKGROUND_SELECTED,
    TEXT, get_source_color,
)


class SourceDotsWidget(QWidget):
    """Widget showing colored dots for each source a game appears in."""

    def __init__(self, source_ids: set[str], parent=None):
        super().__init__(parent)
        self.source_ids = sorted(source_ids)
        self.setFixedHeight(CARD_DOT_SIZE + 4)

        # Calculate width based on number of dots
        width = len(self.source_ids) * (CARD_DOT_SIZE + CARD_DOT_SPACING) - CARD_DOT_SPACING
        self.setFixedWidth(max(width, CARD_DOT_SIZE))

    def paintEvent(self, event):
        if not self.source_ids:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        x = 0
        for source_id in self.source_ids:
            color = QColor(get_source_color(source_id))
            painter.setBrush(color)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(x, 2, CARD_DOT_SIZE, CARD_DOT_SIZE)
            x += CARD_DOT_SIZE + CARD_DOT_SPACING

        painter.end()


class CoverWidget(QLabel):
    """Widget displaying game cover art with placeholder fallback."""

    def __init__(self, game: Game, parent=None):
        super().__init__(parent)
        self.game = game
        self.setFixedSize(COVER_WIDTH, COVER_HEIGHT)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._set_placeholder()

    def _set_placeholder(self):
        """Create a placeholder cover with game title."""
        pixmap = QPixmap(COVER_WIDTH, COVER_HEIGHT)
        pixmap.fill(QColor(BACKGROUND_LIGHT))

        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)

        # Draw title text
        painter.setPen(QColor(TEXT))
        font = QFont("Arial", 10)
        font.setWeight(QFont.Weight.Bold)
        painter.setFont(font)

        # Word wrap the title
        rect = pixmap.rect().adjusted(8, 8, -8, -8)
        painter.drawText(
            rect,
            Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
            self.game.title
        )

        painter.end()
        self.setPixmap(pixmap)

    def set_cover(self, pixmap: QPixmap):
        """Set actual cover art."""
        if pixmap and not pixmap.isNull():
            scaled = pixmap.scaled(
                COVER_WIDTH, COVER_HEIGHT,
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation
            )
            # Crop to exact size if needed
            if scaled.width() > COVER_WIDTH or scaled.height() > COVER_HEIGHT:
                x = (scaled.width() - COVER_WIDTH) // 2
                y = (scaled.height() - COVER_HEIGHT) // 2
                scaled = scaled.copy(x, y, COVER_WIDTH, COVER_HEIGHT)
            self.setPixmap(scaled)


class GameCard(QFrame):
    """Card widget for a single game in the grid."""

    clicked = pyqtSignal(Game)
    change_cover_requested = pyqtSignal(Game)

    def __init__(self, game: Game, parent=None):
        super().__init__(parent)
        self.game = game
        self._selected = False

        self.setFixedSize(COVER_WIDTH + 16, COVER_HEIGHT + 36)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._show_context_menu)
        self._update_style()

        # Layout
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 4)
        layout.setSpacing(4)

        # Cover art
        self.cover = CoverWidget(game)
        layout.addWidget(self.cover)

        # Source dots
        dots = SourceDotsWidget(game.source_ids)
        layout.addWidget(dots, alignment=Qt.AlignmentFlag.AlignCenter)

    def _update_style(self):
        """Update card background based on state."""
        if self._selected:
            self.setStyleSheet(
                f"background-color: {BACKGROUND_SELECTED}; border-radius: 4px;"
            )
        else:
            self.setStyleSheet("background-color: transparent; border-radius: 4px;")

    def enterEvent(self, event):
        if not self._selected:
            self.setStyleSheet(
                f"background-color: {BACKGROUND_HOVER}; border-radius: 4px;"
            )
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._update_style()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.game)
        super().mousePressEvent(event)

    def set_selected(self, selected: bool):
        """Set selected state."""
        self._selected = selected
        self._update_style()

    def set_cover(self, pixmap: QPixmap):
        """Set cover art from pixmap."""
        self.cover.set_cover(pixmap)

    def _show_context_menu(self, pos):
        """Show right-click context menu."""
        menu = QMenu(self)
        menu.setStyleSheet(f"""
            QMenu {{
                background-color: {BACKGROUND_LIGHT};
                color: {TEXT};
                border: 1px solid {BACKGROUND_HOVER};
                padding: 4px;
            }}
            QMenu::item {{
                padding: 6px 20px;
            }}
            QMenu::item:selected {{
                background-color: {BACKGROUND_HOVER};
            }}
        """)

        change_cover_action = QAction("Change Cover...", self)
        change_cover_action.triggered.connect(
            lambda: self.change_cover_requested.emit(self.game)
        )
        menu.addAction(change_cover_action)

        menu.exec(self.mapToGlobal(pos))
