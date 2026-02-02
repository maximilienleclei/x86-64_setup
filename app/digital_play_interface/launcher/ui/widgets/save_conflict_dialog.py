"""Dialog for resolving save game conflicts between machines."""

import logging
from datetime import datetime

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QFrame,
)

from ...core.save_sessions import ConflictInfo, SaveSession
from ..themes import STEAM_DARK_BG, STEAM_DARK_BG_LIGHT, STEAM_TEXT, STEAM_TEXT_DIM, STEAM_ACCENT

log = logging.getLogger("launcher.save_conflict_dialog")


def _format_relative_time(iso_timestamp: str) -> str:
    """Format an ISO timestamp as relative time (e.g., '2 hours ago')."""
    try:
        dt = datetime.fromisoformat(iso_timestamp)
        now = datetime.now()
        delta = now - dt

        seconds = delta.total_seconds()
        if seconds < 60:
            return "just now"
        elif seconds < 3600:
            minutes = int(seconds / 60)
            return f"{minutes}m ago"
        elif seconds < 86400:
            hours = int(seconds / 3600)
            return f"{hours}h ago"
        elif seconds < 604800:
            days = int(seconds / 86400)
            return f"{days}d ago"
        else:
            return dt.strftime("%b %d")
    except (ValueError, TypeError):
        return "unknown"


class SessionCard(QFrame):
    """Card displaying a session's info - clickable to select."""

    clicked = pyqtSignal()

    def __init__(self, session: SaveSession, label: str, is_newer: bool = False, parent=None):
        super().__init__(parent)
        self.session = session
        self._selected = False
        self._setup_ui(label, is_newer)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(120)

    def _setup_ui(self, label: str, is_newer: bool):
        """Set up the card UI."""
        self.setFrameStyle(QFrame.Shape.Box)
        self._update_style()

        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        layout.setContentsMargins(20, 20, 20, 20)

        # Header with label and "NEWER" badge
        header_layout = QHBoxLayout()

        title_label = QLabel(label)
        title_label.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        title_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        title_label.setStyleSheet(f"""
            font-size: 16px;
            font-weight: bold;
            color: {STEAM_TEXT};
            background: transparent;
            border: none;
        """)
        header_layout.addWidget(title_label)

        header_layout.addStretch()

        if is_newer:
            newer_badge = QLabel("NEWER")
            newer_badge.setObjectName("newer_badge")
            newer_badge.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            newer_badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            newer_badge.setStyleSheet("""
                QLabel#newer_badge {
                    background-color: #4a9eff;
                    color: white;
                    font-size: 10px;
                    font-weight: bold;
                    padding: 3px 8px;
                    border-radius: 3px;
                    border: none;
                }
            """)
            header_layout.addWidget(newer_badge)

        layout.addLayout(header_layout)

        # Machine info
        machine_label = QLabel(f"Machine: {self.session.machine_name}")
        machine_label.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        machine_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        machine_label.setStyleSheet(f"""
            font-size: 13px;
            color: {STEAM_TEXT_DIM};
            background: transparent;
            border: none;
        """)
        layout.addWidget(machine_label)

        # Time info
        relative_time = _format_relative_time(self.session.timestamp)
        time_label = QLabel(f"Saved: {relative_time}")
        time_label.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        time_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        time_label.setStyleSheet(f"""
            font-size: 13px;
            color: {STEAM_TEXT_DIM};
            background: transparent;
            border: none;
        """)
        layout.addWidget(time_label)

        layout.addStretch()

    def _update_style(self):
        """Update the card style based on selection state."""
        if self._selected:
            self.setStyleSheet(f"""
                SessionCard {{
                    background-color: {STEAM_DARK_BG_LIGHT};
                    border: 3px solid {STEAM_ACCENT};
                    border-radius: 8px;
                }}
            """)
        else:
            self.setStyleSheet(f"""
                SessionCard {{
                    background-color: {STEAM_DARK_BG_LIGHT};
                    border: 3px solid transparent;
                    border-radius: 8px;
                }}
                SessionCard:hover {{
                    border-color: #555;
                }}
            """)

    def mousePressEvent(self, event):
        """Handle click to select this card."""
        self.clicked.emit()
        super().mousePressEvent(event)

    def set_selected(self, selected: bool):
        """Set selection state."""
        self._selected = selected
        self._update_style()

    def is_selected(self) -> bool:
        """Get selection state."""
        return self._selected


class SaveConflictDialog(QDialog):
    """Modal dialog for resolving save game conflicts.

    Shows both branch tips and lets user choose which save to continue from.
    """

    # Emitted with (chosen_session_id, discarded_session_id)
    conflict_resolved = pyqtSignal(str, str)

    def __init__(self, game_title: str, conflict: ConflictInfo, parent=None):
        super().__init__(parent)
        self.game_title = game_title
        self.conflict = conflict
        self._chosen_session_id: str | None = None

        self.setWindowTitle("Save Conflict Detected")
        self.setModal(True)
        self.setMinimumWidth(500)
        self.setMinimumHeight(350)

        self._setup_ui()
        self._apply_style()

    def _setup_ui(self):
        """Set up the dialog UI."""
        layout = QVBoxLayout(self)
        layout.setSpacing(16)
        layout.setContentsMargins(24, 24, 24, 24)

        # Title
        title_label = QLabel(f"Save conflict detected for {self.game_title}")
        title_label.setStyleSheet(f"""
            font-size: 16px;
            font-weight: bold;
            color: {STEAM_TEXT};
        """)
        title_label.setWordWrap(True)
        layout.addWidget(title_label)

        # Common ancestor info (moved up from bottom)
        if self.conflict.common_ancestor:
            ancestor_label = QLabel(
                f"Last common ancestor: {_format_relative_time(self.conflict.common_ancestor.timestamp)}"
            )
            ancestor_label.setStyleSheet(f"""
                font-size: 12px;
                color: {STEAM_TEXT_DIM};
            """)
            layout.addWidget(ancestor_label)

        # Session cards side by side
        cards_layout = QHBoxLayout()
        cards_layout.setSpacing(16)

        # Determine which is newer
        local_is_newer = self.conflict.local_is_newer()

        # Local session card
        self.local_card = SessionCard(
            self.conflict.local_session,
            "Local Save",
            is_newer=local_is_newer,
        )
        self.local_card.clicked.connect(self._select_local)
        cards_layout.addWidget(self.local_card)

        # Backup session card
        self.backup_card = SessionCard(
            self.conflict.backup_session,
            "Backup Save",
            is_newer=not local_is_newer,
        )
        self.backup_card.clicked.connect(self._select_backup)
        cards_layout.addWidget(self.backup_card)

        layout.addLayout(cards_layout)

        # Pre-select the newer one
        if local_is_newer:
            self._select_local()
        else:
            self._select_backup()

        # Button row
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()

        self.cancel_btn = QPushButton("Resolve later")
        self.cancel_btn.setStyleSheet(f"""
            QPushButton {{
                background-color: {STEAM_DARK_BG_LIGHT};
                color: {STEAM_TEXT};
                border: none;
                border-radius: 4px;
                padding: 10px 24px;
                font-size: 13px;
            }}
            QPushButton:hover {{
                background-color: #3d3d3d;
            }}
        """)
        self.cancel_btn.clicked.connect(self.reject)
        btn_layout.addWidget(self.cancel_btn)

        self.confirm_btn = QPushButton("Select")
        self.confirm_btn.setStyleSheet(f"""
            QPushButton {{
                background-color: #4a9eff;
                color: white;
                border: none;
                border-radius: 4px;
                padding: 10px 24px;
                font-size: 13px;
                font-weight: bold;
            }}
            QPushButton:hover {{
                background-color: #5cb0ff;
            }}
        """)
        self.confirm_btn.clicked.connect(self._on_confirm)
        btn_layout.addWidget(self.confirm_btn)

        layout.addLayout(btn_layout)

    def _apply_style(self):
        """Apply dark theme styling."""
        self.setStyleSheet(f"""
            QDialog {{
                background-color: {STEAM_DARK_BG};
                color: {STEAM_TEXT};
            }}
        """)

    def _select_local(self):
        """Select the local save card."""
        self.local_card.set_selected(True)
        self.backup_card.set_selected(False)

    def _select_backup(self):
        """Select the backup save card."""
        self.local_card.set_selected(False)
        self.backup_card.set_selected(True)

    def _on_confirm(self):
        """Handle confirm button click."""
        if self.local_card.is_selected():
            chosen = self.conflict.local_session.session_id
            discarded = self.conflict.backup_session.session_id
        else:
            chosen = self.conflict.backup_session.session_id
            discarded = self.conflict.local_session.session_id

        self._chosen_session_id = chosen
        self.conflict_resolved.emit(chosen, discarded)
        self.accept()

    def get_chosen_session_id(self) -> str | None:
        """Get the session ID chosen by the user."""
        return self._chosen_session_id

    def chose_backup(self) -> bool:
        """Check if user chose the backup session (needs restore)."""
        if self._chosen_session_id is None:
            return False
        return self._chosen_session_id == self.conflict.backup_session.session_id
