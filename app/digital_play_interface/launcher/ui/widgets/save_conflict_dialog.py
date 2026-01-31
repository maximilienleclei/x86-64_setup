"""Dialog for resolving save game conflicts between machines."""

import logging
from datetime import datetime

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QFrame,
    QButtonGroup, QRadioButton, QWidget,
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
    """Card displaying a session's info with selection radio button."""

    selected_changed = pyqtSignal(bool)

    def __init__(self, session: SaveSession, label: str, is_newer: bool = False, parent=None):
        super().__init__(parent)
        self.session = session
        self._setup_ui(label, is_newer)

    def _setup_ui(self, label: str, is_newer: bool):
        """Set up the card UI."""
        self.setFrameStyle(QFrame.Shape.Box)
        self.setStyleSheet(f"""
            QFrame {{
                background-color: {STEAM_DARK_BG_LIGHT};
                border: 2px solid transparent;
                border-radius: 8px;
                padding: 4px;
            }}
            QFrame[selected="true"] {{
                border-color: {STEAM_ACCENT};
            }}
        """)

        layout = QVBoxLayout(self)
        layout.setSpacing(8)
        layout.setContentsMargins(16, 16, 16, 16)

        # Header with label and "NEWER" badge
        header_layout = QHBoxLayout()

        title_label = QLabel(label)
        title_label.setStyleSheet(f"""
            font-size: 14px;
            font-weight: bold;
            color: {STEAM_TEXT};
        """)
        header_layout.addWidget(title_label)

        header_layout.addStretch()

        if is_newer:
            newer_badge = QLabel("NEWER")
            newer_badge.setStyleSheet(f"""
                background-color: #4a9eff;
                color: white;
                font-size: 10px;
                font-weight: bold;
                padding: 2px 6px;
                border-radius: 3px;
            """)
            header_layout.addWidget(newer_badge)

        layout.addLayout(header_layout)

        # Machine info
        machine_layout = QHBoxLayout()
        machine_icon = QLabel("\U0001F4BB")  # Computer emoji
        machine_icon.setStyleSheet("font-size: 14px;")
        machine_layout.addWidget(machine_icon)

        machine_label = QLabel(f"Machine: {self.session.machine_name}")
        machine_label.setStyleSheet(f"""
            font-size: 12px;
            color: {STEAM_TEXT_DIM};
        """)
        machine_layout.addWidget(machine_label)
        machine_layout.addStretch()
        layout.addLayout(machine_layout)

        # Time info
        time_layout = QHBoxLayout()
        time_icon = QLabel("\U0001F552")  # Clock emoji
        time_icon.setStyleSheet("font-size: 14px;")
        time_layout.addWidget(time_icon)

        relative_time = _format_relative_time(self.session.timestamp)
        time_label = QLabel(f"Time: {relative_time}")
        time_label.setStyleSheet(f"""
            font-size: 12px;
            color: {STEAM_TEXT_DIM};
        """)
        time_layout.addWidget(time_label)
        time_layout.addStretch()
        layout.addLayout(time_layout)

        # Radio button for selection
        self.radio = QRadioButton("Select")
        self.radio.setStyleSheet(f"""
            QRadioButton {{
                font-size: 12px;
                color: {STEAM_TEXT};
                padding: 4px;
            }}
            QRadioButton::indicator {{
                width: 16px;
                height: 16px;
            }}
        """)
        self.radio.toggled.connect(self._on_toggled)
        layout.addWidget(self.radio, alignment=Qt.AlignmentFlag.AlignCenter)

    def _on_toggled(self, checked: bool):
        """Handle radio button toggle."""
        self.setProperty("selected", checked)
        self.style().unpolish(self)
        self.style().polish(self)
        self.selected_changed.emit(checked)

    def set_checked(self, checked: bool):
        """Set radio button state."""
        self.radio.setChecked(checked)

    def is_checked(self) -> bool:
        """Get radio button state."""
        return self.radio.isChecked()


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

        # Description
        desc_label = QLabel("Your saves have diverged. Choose which to keep.")
        desc_label.setStyleSheet(f"""
            font-size: 13px;
            color: {STEAM_TEXT_DIM};
        """)
        layout.addWidget(desc_label)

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
        cards_layout.addWidget(self.local_card)

        # Backup session card
        self.backup_card = SessionCard(
            self.conflict.backup_session,
            "Backup Save",
            is_newer=not local_is_newer,
        )
        cards_layout.addWidget(self.backup_card)

        layout.addLayout(cards_layout)

        # Link radio buttons in a group
        self.button_group = QButtonGroup(self)
        self.button_group.addButton(self.local_card.radio, 1)
        self.button_group.addButton(self.backup_card.radio, 2)

        # Pre-select the newer one
        if local_is_newer:
            self.local_card.set_checked(True)
        else:
            self.backup_card.set_checked(True)

        # Common ancestor info
        if self.conflict.common_ancestor:
            ancestor_label = QLabel(
                f"Common ancestor: {self.conflict.common_ancestor.machine_name}, "
                f"{_format_relative_time(self.conflict.common_ancestor.timestamp)}"
            )
            ancestor_label.setStyleSheet(f"""
                font-size: 11px;
                color: {STEAM_TEXT_DIM};
                padding: 8px;
                background-color: {STEAM_DARK_BG_LIGHT};
                border-radius: 4px;
            """)
            layout.addWidget(ancestor_label)

        # Button row
        layout.addStretch()
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()

        self.cancel_btn = QPushButton("Cancel")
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

        self.confirm_btn = QPushButton("Continue with Selected")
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

    def _on_confirm(self):
        """Handle confirm button click."""
        if self.local_card.is_checked():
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
