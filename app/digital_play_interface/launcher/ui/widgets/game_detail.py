"""Game detail panel showing hero banner with logo and rankings."""

from PyQt6.QtCore import Qt, pyqtSignal, QRectF, QSize, QEvent
from PyQt6.QtGui import QPixmap, QPainter, QBrush, QColor, QLinearGradient, QIcon, QKeyEvent
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QLabel, QTableWidget, QTableWidgetItem,
    QHeaderView, QHBoxLayout, QPushButton, QScrollArea, QGraphicsScene,
    QGraphicsPixmapItem, QGraphicsBlurEffect, QStyle, QLineEdit,
)

from ...core.models import Game
from ...core.sources import get_source_name, get_source_color
from ...core.nextcloud import SyncStatus
from .nextcloud_status import NextcloudStatusIndicator
from ..themes import (
    STEAM_TEXT, STEAM_TEXT_DIM, STEAM_DARK_BG, STEAM_DARK_BG_LIGHT, STEAM_DARK_BG_HOVER,
)

# Button colors
PLAY_BUTTON_GREEN = "#2e7d32"
PLAY_BUTTON_GREEN_HOVER = "#388e3c"
SETUP_BUTTON_GREY = "#4a4a4a"
SETUP_BUTTON_GREY_HOVER = "#5a5a5a"

# Hero dimensions - taller to show more of the image
HERO_CLEAR_HEIGHT = 280  # Clear/visible portion (logo goes here)
HERO_BLUR_HEIGHT = 200   # Blurred portion (content overlays this)
HERO_TOTAL_HEIGHT = HERO_CLEAR_HEIGHT + HERO_BLUR_HEIGHT
BLUR_RADIUS = 30


def blur_pixmap(pixmap: QPixmap, radius: int = BLUR_RADIUS) -> QPixmap:
    """Create a blurred version of a pixmap using QGraphicsBlurEffect."""
    if pixmap.isNull():
        return pixmap

    scene = QGraphicsScene()
    item = QGraphicsPixmapItem(pixmap)
    effect = QGraphicsBlurEffect()
    effect.setBlurRadius(radius)
    effect.setBlurHints(QGraphicsBlurEffect.BlurHint.QualityHint)
    item.setGraphicsEffect(effect)
    scene.addItem(item)

    result = QPixmap(pixmap.size())
    result.fill(Qt.GlobalColor.transparent)
    painter = QPainter(result)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    scene.render(painter)
    painter.end()
    return result


class HeroBackgroundWidget(QWidget):
    """Widget that paints hero as background (clear top + blurred bottom) with content overlay."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._hero_pixmap: QPixmap | None = None
        self._hero_blurred: QPixmap | None = None
        self._logo_pixmap: QPixmap | None = None
        self._scaled_hero: QPixmap | None = None
        self._scaled_blurred: QPixmap | None = None
        self._last_width = 0
        self._last_dpr = 1.0

    def set_hero(self, pixmap: QPixmap | None):
        """Set the hero image."""
        self._hero_pixmap = pixmap
        if pixmap and not pixmap.isNull():
            self._hero_blurred = blur_pixmap(pixmap)
        else:
            self._hero_blurred = None
        self._scaled_hero = None
        self._scaled_blurred = None
        self._last_width = 0
        self._last_dpr = 1.0
        self.update()

    def set_logo(self, pixmap: QPixmap | None):
        """Set the logo image."""
        self._logo_pixmap = pixmap
        self.update()

    def clear(self):
        """Clear all images."""
        self._hero_pixmap = None
        self._hero_blurred = None
        self._logo_pixmap = None
        self._scaled_hero = None
        self._scaled_blurred = None
        self._last_dpr = 1.0
        self.update()

    def _prepare_scaled_images(self, width: int, dpr: float):
        """Prepare scaled versions of hero images for current width and device pixel ratio."""
        if not self._hero_pixmap or self._hero_pixmap.isNull():
            self._scaled_hero = None
            self._scaled_blurred = None
            return

        # Scale to physical pixels for sharp rendering on HiDPI displays
        physical_width = int(width * dpr)
        physical_height = int(HERO_TOTAL_HEIGHT * dpr)

        # Scale hero to fill width while maintaining aspect ratio
        scaled = self._hero_pixmap.scaledToWidth(
            physical_width, Qt.TransformationMode.SmoothTransformation
        )

        # If image is shorter than total height, scale to height instead
        if scaled.height() < physical_height:
            scaled = self._hero_pixmap.scaledToHeight(
                physical_height, Qt.TransformationMode.SmoothTransformation
            )

        # Set device pixel ratio so Qt knows this is a HiDPI image
        scaled.setDevicePixelRatio(dpr)
        self._scaled_hero = scaled

        # Scale blurred version the same way
        if self._hero_blurred and not self._hero_blurred.isNull():
            blurred = self._hero_blurred.scaledToWidth(
                physical_width, Qt.TransformationMode.SmoothTransformation
            )
            if blurred.height() < physical_height:
                blurred = self._hero_blurred.scaledToHeight(
                    physical_height, Qt.TransformationMode.SmoothTransformation
                )
            blurred.setDevicePixelRatio(dpr)
            self._scaled_blurred = blurred

    def paintEvent(self, event):
        """Draw the hero background with clear top and blurred bottom sections."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        width = self.width()
        height = self.height()

        # Fill entire background with dark color first
        painter.fillRect(0, 0, width, height, QColor(STEAM_DARK_BG))

        # Only draw hero in the hero zone (top HERO_TOTAL_HEIGHT pixels)
        hero_zone_height = min(HERO_TOTAL_HEIGHT, height)

        if not self._hero_pixmap or self._hero_pixmap.isNull():
            # Draw placeholder in hero zone
            painter.fillRect(0, 0, width, hero_zone_height, QColor(STEAM_DARK_BG_LIGHT))
            painter.setPen(QColor(STEAM_TEXT_DIM))
            painter.drawText(
                0, 0, width, hero_zone_height,
                Qt.AlignmentFlag.AlignCenter, "No hero image"
            )
        else:
            # Get device pixel ratio for HiDPI support
            dpr = self.devicePixelRatioF()

            # Prepare scaled images if width or DPR changed
            if width != self._last_width or dpr != self._last_dpr:
                self._prepare_scaled_images(width, dpr)
                self._last_width = width
                self._last_dpr = dpr

            if self._scaled_hero:
                # Calculate physical pixel dimensions for source rects
                physical_width = int(width * dpr)
                physical_total_height = int(HERO_TOTAL_HEIGHT * dpr)
                physical_clear_height = int(HERO_CLEAR_HEIGHT * dpr)

                # Calculate source rect (center crop) - all in physical pixels
                src_width = self._scaled_hero.width()
                src_height = self._scaled_hero.height()
                x_offset = max(0, (src_width - physical_width) // 2)
                y_offset = max(0, (src_height - physical_total_height) // 2)

                # Draw clear section (top)
                # Source rect in physical pixels, dest rect in logical pixels
                clear_height = min(HERO_CLEAR_HEIGHT, hero_zone_height)
                clear_src = QRectF(x_offset, y_offset, physical_width, int(clear_height * dpr))
                clear_dst = QRectF(0, 0, width, clear_height)
                painter.drawPixmap(clear_dst, self._scaled_hero, clear_src)

                # Draw blurred section (bottom of hero zone)
                if hero_zone_height > HERO_CLEAR_HEIGHT and self._scaled_blurred:
                    blur_height = min(HERO_BLUR_HEIGHT, hero_zone_height - HERO_CLEAR_HEIGHT)
                    blur_src = QRectF(x_offset, y_offset + physical_clear_height, physical_width, int(blur_height * dpr))
                    blur_dst = QRectF(0, HERO_CLEAR_HEIGHT, width, blur_height)
                    painter.drawPixmap(blur_dst, self._scaled_blurred, blur_src)

                    # Add darkening gradient over blurred section for better readability
                    gradient = QLinearGradient(0, HERO_CLEAR_HEIGHT, 0, HERO_TOTAL_HEIGHT)
                    gradient.setColorAt(0, QColor(0, 0, 0, 120))
                    gradient.setColorAt(1, QColor(0, 0, 0, 200))
                    painter.fillRect(0, HERO_CLEAR_HEIGHT, width, blur_height, QBrush(gradient))

        # Draw logo on clear section
        if self._logo_pixmap and not self._logo_pixmap.isNull():
            # Get device pixel ratio for HiDPI support
            dpr = self.devicePixelRatioF()

            # Scale logo to fit nicely (max 60% width, max 140px height)
            # Use physical pixels for sharp rendering
            max_logo_width = int(width * 0.6 * dpr)
            max_logo_height = int(140 * dpr)
            logo_scaled = self._logo_pixmap.scaled(
                max_logo_width, max_logo_height,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation
            )
            logo_scaled.setDevicePixelRatio(dpr)

            # Position logo in lower part of clear section (in logical coordinates)
            logo_x = (width - logo_scaled.width() / dpr) / 2
            logo_y = HERO_CLEAR_HEIGHT - logo_scaled.height() / dpr - 30
            if logo_y > 10:  # Make sure logo isn't too high
                painter.drawPixmap(int(logo_x), int(logo_y), logo_scaled)


class ContentOverlayWidget(QWidget):
    """Widget that paints a gradient background from transparent to semi-opaque."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        # Gradient from transparent at top to fully opaque by 20%
        # Using grey tones matching STEAM_DARK_BG (#1a1a1a = rgb(26, 26, 26))
        gradient = QLinearGradient(0, 0, 0, self.height())
        gradient.setColorAt(0, QColor(26, 26, 26, 0))       # Fully transparent at top
        gradient.setColorAt(0.2, QColor(26, 26, 26, 255))   # Fully opaque at 20%
        gradient.setColorAt(1, QColor(26, 26, 26, 255))     # Stay opaque

        painter.fillRect(self.rect(), QBrush(gradient))


class GameDetail(QScrollArea):
    """Right panel showing details for the selected game."""

    change_cover_requested = pyqtSignal(Game)
    play_requested = pyqtSignal(Game)
    setup_requested = pyqtSignal(Game)
    backup_requested = pyqtSignal(Game)
    restore_requested = pyqtSignal(Game)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("detail_frame")
        self.current_game: Game | None = None
        self._game_configured: bool = False
        self._focused_button_index: int = 0
        self._button_focus_active: bool = False  # True when controller focus is on buttons
        self._buttons: list[QPushButton] = []  # Will be populated after buttons are created
        self._game_links_manager = None  # Will be set by main window
        self._link_widgets: list[QWidget] = []  # Track link widgets for cleanup

        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        # Container with hero background
        self.container = HeroBackgroundWidget()
        self.setWidget(self.container)

        # Nextcloud status indicator (top-right of hero)
        self.nextcloud_indicator = NextcloudStatusIndicator(self.container)
        self.nextcloud_indicator.move(10, 10)  # Will be repositioned on resize
        self.nextcloud_indicator.raise_()

        # Main layout for positioning
        main_layout = QVBoxLayout(self.container)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # Spacer to push content to blur zone
        main_layout.addSpacing(HERO_CLEAR_HEIGHT)

        # Content overlay with gradient background
        self.content_overlay = ContentOverlayWidget()
        main_layout.addWidget(self.content_overlay, 1)  # stretch factor 1

        # Layout inside content overlay
        layout = QVBoxLayout(self.content_overlay)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        # Button row (play + setup + change art + links)
        btn_row = QHBoxLayout()

        # Play button (disabled when not configured, green when configured)
        self.play_btn = QPushButton("  Play")
        self.play_btn.setFixedWidth(100)
        self.play_btn.setIconSize(QSize(16, 16))
        self.play_btn.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_MediaPlay))
        self.play_btn.clicked.connect(self._on_play_clicked)
        self.play_btn.setEnabled(False)  # Start disabled
        self.play_btn.hide()
        btn_row.addWidget(self.play_btn)

        # Setup button (always visible, opens config dialog)
        self.setup_btn = QPushButton("  Setup")
        self.setup_btn.setFixedWidth(90)
        self.setup_btn.setIconSize(QSize(16, 16))
        self.setup_btn.setIcon(QIcon.fromTheme("configure"))
        self.setup_btn.clicked.connect(self._on_setup_clicked)
        self.setup_btn.hide()
        btn_row.addWidget(self.setup_btn)

        # Secondary button style for Change Art, Links, Setup
        self._secondary_btn_style = f"""
            QPushButton {{
                background-color: rgba(45, 45, 45, 0.8);
                color: {STEAM_TEXT};
                border: 2px solid transparent;
                border-radius: 4px;
                padding: 8px 16px;
                font-size: 12px;
            }}
            QPushButton:hover {{
                background-color: rgba(64, 64, 64, 0.9);
            }}
        """
        # Focused button style with glow effect
        self._secondary_btn_focused_style = f"""
            QPushButton {{
                background-color: rgba(64, 64, 64, 0.9);
                color: {STEAM_TEXT};
                border: 2px solid #4a9eff;
                border-radius: 4px;
                padding: 8px 16px;
                font-size: 12px;
            }}
        """
        self.setup_btn.setStyleSheet(self._secondary_btn_style)

        # Set initial disabled style for play button
        self._update_play_button_style(False)

        # Change art button
        self.change_cover_btn = QPushButton("  Change Art")
        self.change_cover_btn.setFixedWidth(120)
        self.change_cover_btn.setIconSize(QSize(16, 16))
        self.change_cover_btn.setIcon(QIcon.fromTheme("draw-brush"))
        self.change_cover_btn.setStyleSheet(self._secondary_btn_style)
        self.change_cover_btn.clicked.connect(self._on_change_cover_clicked)
        self.change_cover_btn.hide()
        btn_row.addWidget(self.change_cover_btn)

        # Backup button
        self.backup_btn = QPushButton("Backup")
        self.backup_btn.setFixedWidth(80)
        self.backup_btn.setStyleSheet(self._secondary_btn_style)
        self.backup_btn.clicked.connect(self._on_backup_clicked)
        self.backup_btn.hide()
        btn_row.addWidget(self.backup_btn)

        # Restore button
        self.restore_btn = QPushButton("Restore")
        self.restore_btn.setFixedWidth(80)
        self.restore_btn.setStyleSheet(self._secondary_btn_style)
        self.restore_btn.clicked.connect(self._on_restore_clicked)
        self.restore_btn.hide()
        btn_row.addWidget(self.restore_btn)

        btn_row.addStretch()
        layout.addLayout(btn_row)

        # Store buttons for controller navigation (order matters)
        self._buttons = [
            self.play_btn,
            self.setup_btn,
            self.change_cover_btn,
            self.backup_btn,
            self.restore_btn,
        ]

        # Links section header with + button
        links_header_row = QHBoxLayout()
        links_header_row.setSpacing(8)
        links_header = QLabel("Links")
        links_header.setStyleSheet(f"""
            color: {STEAM_TEXT};
            font-size: 16px;
            font-weight: bold;
            margin-top: 8px;
            background: transparent;
        """)
        links_header_row.addWidget(links_header)

        self.add_link_btn = QPushButton("+")
        self.add_link_btn.setFixedSize(24, 24)
        self.add_link_btn.setStyleSheet(f"""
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
        self.add_link_btn.clicked.connect(self._on_add_link_clicked)
        self.add_link_btn.hide()
        links_header_row.addWidget(self.add_link_btn)
        links_header_row.addStretch()
        layout.addLayout(links_header_row)

        # Links list container
        self.links_container = QVBoxLayout()
        self.links_container.setSpacing(4)
        layout.addLayout(self.links_container)

        # Link input field (hidden by default, shown when + clicked)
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

        # Rankings section header with source count
        rankings_header_row = QHBoxLayout()
        rankings_header_row.setSpacing(8)
        rankings_header = QLabel("Rankings")
        rankings_header.setStyleSheet(f"""
            color: {STEAM_TEXT};
            font-size: 16px;
            font-weight: bold;
            margin-top: 8px;
            background: transparent;
        """)
        rankings_header_row.addWidget(rankings_header)

        self.source_count_label = QLabel("")
        self.source_count_label.setStyleSheet(f"color: {STEAM_TEXT_DIM}; font-size: 12px; margin-top: 10px; background: transparent;")
        rankings_header_row.addWidget(self.source_count_label)
        rankings_header_row.addStretch()
        layout.addLayout(rankings_header_row)

        # Rankings table with transparent background
        self.rankings_table = QTableWidget()
        self.rankings_table.setColumnCount(2)
        self.rankings_table.setHorizontalHeaderLabels(["Rank", "Source"])
        self.rankings_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.rankings_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.rankings_table.setColumnWidth(0, 70)
        self.rankings_table.verticalHeader().setVisible(False)
        self.rankings_table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.rankings_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.rankings_table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        # Make table transparent
        self.rankings_table.setStyleSheet(f"""
            QTableWidget {{
                background-color: transparent;
                border: none;
            }}
            QTableWidget::item {{
                background-color: transparent;
                color: {STEAM_TEXT};
                padding: 4px;
            }}
            QHeaderView::section {{
                background-color: rgba(0, 0, 0, 0.3);
                color: {STEAM_TEXT};
                border: none;
                padding: 6px;
                font-weight: bold;
            }}
        """)
        self.rankings_table.viewport().setStyleSheet("background-color: transparent;")
        layout.addWidget(self.rankings_table)

        layout.addStretch()

    def set_game(self, game: Game | None):
        """Display details for a game."""
        self.current_game = game

        if not game:
            self._show_empty()
            return

        # Update source count
        self.source_count_label.setText(f"Appears in {game.source_count} ranking sources")

        # Clear hero and logo (will be set by main window)
        self.container.clear()

        # Show buttons
        self.play_btn.show()
        self.setup_btn.show()
        self.change_cover_btn.show()
        self.backup_btn.show()
        self.restore_btn.show()
        self.add_link_btn.show()

        # Update links section
        self._refresh_links()

        # Update rankings table
        self._populate_rankings(game)

    def _show_empty(self):
        """Show empty state."""
        self.source_count_label.setText("")
        self.container.clear()
        self.play_btn.hide()
        self.setup_btn.hide()
        self.change_cover_btn.hide()
        self.backup_btn.hide()
        self.restore_btn.hide()
        self.add_link_btn.hide()
        self.rankings_table.setRowCount(0)
        self._clear_links_section()

    def _on_change_cover_clicked(self):
        """Handle change art button click."""
        if self.current_game:
            self.change_cover_requested.emit(self.current_game)

    def _on_play_clicked(self):
        """Handle play button click."""
        if self.current_game and self._game_configured:
            self.play_requested.emit(self.current_game)

    def _on_setup_clicked(self):
        """Handle setup button click."""
        if self.current_game:
            self.setup_requested.emit(self.current_game)

    def _on_backup_clicked(self):
        """Handle backup button click."""
        if self.current_game:
            self.backup_requested.emit(self.current_game)

    def _on_restore_clicked(self):
        """Handle restore button click."""
        if self.current_game:
            self.restore_requested.emit(self.current_game)

    def set_game_configured(self, configured: bool):
        """Update the play button based on whether game has launch config."""
        self._game_configured = configured
        self.play_btn.setEnabled(configured)
        self._update_play_button_style(configured)

    def _update_play_button_style(self, configured: bool):
        """Update play button appearance based on config state."""
        # Check if play button is currently focused (controller navigation)
        visible = self._get_visible_buttons()
        is_focused = (self._button_focus_active and
                      visible and
                      0 <= self._focused_button_index < len(visible) and
                      visible[self._focused_button_index] == self.play_btn)

        if is_focused and configured:
            # Focused green play button
            self.play_btn.setStyleSheet(f"""
                QPushButton {{
                    background-color: {PLAY_BUTTON_GREEN};
                    color: white;
                    border: 2px solid #4a9eff;
                    border-radius: 4px;
                    padding: 8px 16px;
                    font-size: 12px;
                    font-weight: bold;
                    text-align: left;
                }}
            """)
        elif configured:
            # Green play button (enabled) - transparent border to keep size consistent
            self.play_btn.setStyleSheet(f"""
                QPushButton {{
                    background-color: {PLAY_BUTTON_GREEN};
                    color: white;
                    border: 2px solid transparent;
                    border-radius: 4px;
                    padding: 8px 16px;
                    font-size: 12px;
                    font-weight: bold;
                    text-align: left;
                }}
                QPushButton:hover {{
                    background-color: {PLAY_BUTTON_GREEN_HOVER};
                }}
            """)
        else:
            # Grey play button (disabled) - transparent border to keep size consistent
            self.play_btn.setStyleSheet(f"""
                QPushButton {{
                    background-color: {SETUP_BUTTON_GREY};
                    color: #666666;
                    border: 2px solid transparent;
                    border-radius: 4px;
                    padding: 8px 16px;
                    font-size: 12px;
                    font-weight: bold;
                    text-align: left;
                }}
                QPushButton:disabled {{
                    background-color: {SETUP_BUTTON_GREY};
                    color: #666666;
                }}
            """)

    def _populate_rankings(self, game: Game):
        """Populate the rankings table."""
        rankings = sorted(game.rankings, key=lambda r: r.rank)

        self.rankings_table.setRowCount(len(rankings))

        for row, ranking in enumerate(rankings):
            rank_item = QTableWidgetItem(f"#{ranking.rank}")
            rank_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.rankings_table.setItem(row, 0, rank_item)

            source_widget = self._create_source_cell(ranking.source_id)
            self.rankings_table.setCellWidget(row, 1, source_widget)

        self.rankings_table.resizeRowsToContents()

        # Size table to fit all rows
        total_height = self.rankings_table.horizontalHeader().height()
        for row in range(self.rankings_table.rowCount()):
            total_height += self.rankings_table.rowHeight(row)
        self.rankings_table.setFixedHeight(total_height + 2)

    def _create_source_cell(self, source_id: str) -> QWidget:
        """Create a cell widget with color dot and source name."""
        widget = QWidget()
        widget.setStyleSheet("background: transparent;")
        layout = QHBoxLayout(widget)
        layout.setContentsMargins(4, 2, 4, 2)
        layout.setSpacing(8)

        dot = QLabel()
        dot.setFixedSize(12, 12)
        color = get_source_color(source_id)
        dot.setStyleSheet(f"background-color: {color}; border-radius: 6px;")
        layout.addWidget(dot)

        name = QLabel(get_source_name(source_id))
        name.setStyleSheet(f"color: {STEAM_TEXT}; background: transparent;")
        layout.addWidget(name)
        layout.addStretch()

        return widget

    def set_hero(self, pixmap: QPixmap):
        """Set hero banner for current game."""
        self.container.set_hero(pixmap)

    def set_logo(self, pixmap: QPixmap):
        """Set logo for current game."""
        self.container.set_logo(pixmap)

    # --- Controller navigation methods ---

    def _get_visible_buttons(self) -> list[QPushButton]:
        """Get list of visible and enabled buttons for navigation."""
        return [btn for btn in self._buttons if btn.isVisible() and btn.isEnabled()]

    def set_button_focus(self, focused: bool):
        """Set or clear focus on buttons.

        When focused=True, highlights the first visible button.
        When focused=False, clears all button highlights.
        """
        self._button_focus_active = focused
        if focused:
            visible = self._get_visible_buttons()
            if visible:
                self._focused_button_index = 0
                self._apply_focus_style(visible[0])
        else:
            self._clear_all_focus_styles()

    def navigate_button(self, delta: int) -> bool:
        """Navigate between buttons.

        Args:
            delta: -1 for previous, +1 for next

        Returns:
            True if navigation occurred, False if at boundary (first/last button)
        """
        visible = self._get_visible_buttons()
        if not visible:
            return False

        old_index = self._focused_button_index

        # Check if we're at the boundary
        new_index = self._focused_button_index + delta
        if new_index < 0 or new_index >= len(visible):
            return False  # At boundary, can't navigate

        # Clear current focus
        if 0 <= old_index < len(visible):
            self._clear_focus_style(visible[old_index])

        # Move to next/prev button
        self._focused_button_index = new_index

        # Apply focus to new button
        self._apply_focus_style(visible[self._focused_button_index])
        return True

    def activate_focused_button(self):
        """Click the currently focused button."""
        visible = self._get_visible_buttons()
        if visible and 0 <= self._focused_button_index < len(visible):
            visible[self._focused_button_index].click()

    def _apply_focus_style(self, button: QPushButton):
        """Apply the focused/glow style to a button."""
        # Check if it's the play button (has special styling)
        if button == self.play_btn:
            if self._game_configured:
                button.setStyleSheet(f"""
                    QPushButton {{
                        background-color: {PLAY_BUTTON_GREEN};
                        color: white;
                        border: 2px solid #4a9eff;
                        border-radius: 4px;
                        padding: 8px 16px;
                        font-size: 12px;
                        font-weight: bold;
                        text-align: left;
                    }}
                """)
        else:
            button.setStyleSheet(self._secondary_btn_focused_style)

    def _clear_focus_style(self, button: QPushButton):
        """Clear the focused style from a button."""
        if button == self.play_btn:
            # Set non-focused style directly (don't call _update_play_button_style
            # as _focused_button_index may not be updated yet)
            if self._game_configured:
                self.play_btn.setStyleSheet(f"""
                    QPushButton {{
                        background-color: {PLAY_BUTTON_GREEN};
                        color: white;
                        border: 2px solid transparent;
                        border-radius: 4px;
                        padding: 8px 16px;
                        font-size: 12px;
                        font-weight: bold;
                        text-align: left;
                    }}
                    QPushButton:hover {{
                        background-color: {PLAY_BUTTON_GREEN_HOVER};
                    }}
                """)
            else:
                self.play_btn.setStyleSheet(f"""
                    QPushButton {{
                        background-color: {SETUP_BUTTON_GREY};
                        color: #666666;
                        border: 2px solid transparent;
                        border-radius: 4px;
                        padding: 8px 16px;
                        font-size: 12px;
                        font-weight: bold;
                        text-align: left;
                    }}
                    QPushButton:disabled {{
                        background-color: {SETUP_BUTTON_GREY};
                        color: #666666;
                    }}
                """)
        else:
            button.setStyleSheet(self._secondary_btn_style)

    def _clear_all_focus_styles(self):
        """Clear focus styles from all buttons."""
        for btn in self._buttons:
            self._clear_focus_style(btn)

    # --- Nextcloud status ---

    def set_nextcloud_status(self, status: SyncStatus):
        """Update Nextcloud sync status indicator."""
        self.nextcloud_indicator.set_status(status)

    def resizeEvent(self, event):
        """Handle resize to reposition Nextcloud indicator."""
        super().resizeEvent(event)
        # Position indicator in top-left of the visible area
        margin = 12
        self.nextcloud_indicator.move(margin, margin)
        self.nextcloud_indicator.raise_()

    # --- Links section methods ---

    def set_links_manager(self, manager):
        """Set the game links manager."""
        self._game_links_manager = manager

    def eventFilter(self, obj, event):
        """Handle escape key in link input."""
        if hasattr(self, 'link_input') and obj == self.link_input and event.type() == QEvent.Type.KeyPress:
            if event.key() == Qt.Key.Key_Escape:
                self._on_link_input_cancel()
                return True
        return super().eventFilter(obj, event)

    def _on_add_link_clicked(self):
        """Show the link input field, hiding the + button."""
        self.add_link_btn.hide()
        self.link_input.show()
        self.link_input.setFocus()
        self.link_input.clear()

    def _on_link_input_cancel(self):
        """Cancel link input and restore + button."""
        self.link_input.clear()
        self.link_input.hide()
        self.add_link_btn.show()

    def _on_link_submitted(self):
        """Handle link submission."""
        url = self.link_input.text().strip()
        if url and self.current_game and self._game_links_manager:
            from ...core.game_links import GameLink
            link = GameLink(url=url)
            self._game_links_manager.add_link(self.current_game.normalized_title, link)
        self.link_input.clear()
        self.link_input.hide()
        self.add_link_btn.show()
        if url:
            self._refresh_links()

    def _refresh_links(self):
        """Refresh the links display for current game."""
        self._clear_links_section()
        if not self.current_game or not self._game_links_manager:
            return

        links = self._game_links_manager.get_links(self.current_game.normalized_title)
        for i, link in enumerate(links):
            link_row = QHBoxLayout()
            link_row.setSpacing(4)

            # Clickable link label
            link_label = QLabel(f'<a href="{link.url}" style="color: {STEAM_TEXT};">{link.display_text}</a>')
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

            # Create container widget for the row
            row_widget = QWidget()
            row_widget.setStyleSheet("background: transparent;")
            row_widget.setLayout(link_row)
            self._link_widgets.append(row_widget)
            self.links_container.addWidget(row_widget)

    def _on_delete_link(self, index: int):
        """Delete a link at the given index."""
        if self.current_game and self._game_links_manager:
            self._game_links_manager.remove_link(self.current_game.normalized_title, index)
            self._refresh_links()

    def _clear_links_section(self):
        """Clear all link widgets."""
        for widget in self._link_widgets:
            widget.deleteLater()
        self._link_widgets.clear()
        self.link_input.hide()
