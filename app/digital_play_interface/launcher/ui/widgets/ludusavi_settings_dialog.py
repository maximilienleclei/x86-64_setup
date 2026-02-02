"""Settings dialog for Ludusavi configuration."""

import logging
from pathlib import Path

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QFileDialog, QCheckBox, QGroupBox, QFormLayout,
)

from ...core.data import Config
from ...core.integrations import LudusaviManager
from ..themes import STEAM_DARK_BG, STEAM_DARK_BG_LIGHT, STEAM_TEXT, STEAM_ACCENT

log = logging.getLogger("launcher.ludusavi_settings")


class LudusaviSettingsDialog(QDialog):
    """Dialog for configuring Ludusavi settings."""

    settings_changed = pyqtSignal()
    backup_all_requested = pyqtSignal()
    restore_all_requested = pyqtSignal()

    def __init__(self, config: Config, parent=None):
        super().__init__(parent)
        self.config = config
        self._ludusavi_available = LudusaviManager.is_available()

        self.setWindowTitle("Save Backup Settings")
        self.setMinimumWidth(500)
        self.setModal(True)

        self._setup_ui()
        self._apply_style()
        self._load_settings()

    def _setup_ui(self):
        """Set up the dialog UI."""
        layout = QVBoxLayout(self)
        layout.setSpacing(16)

        # Title
        title_label = QLabel("Ludusavi Save Backup")
        title_label.setStyleSheet(f"font-size: 18px; font-weight: bold; color: {STEAM_TEXT};")
        layout.addWidget(title_label)

        # Status indicator
        if self._ludusavi_available:
            status_text = "Ludusavi is installed and ready"
            status_color = "#4CAF50"
        else:
            status_text = "Ludusavi is not installed. Install with: paru -S ludusavi"
            status_color = "#f44336"

        status_label = QLabel(status_text)
        status_label.setStyleSheet(f"color: {status_color}; font-size: 12px;")
        layout.addWidget(status_label)

        # Backup path settings
        path_group = QGroupBox("Backup Location")
        path_layout = QFormLayout(path_group)

        path_row = QHBoxLayout()
        self.backup_path_edit = QLineEdit()
        self.backup_path_edit.setPlaceholderText("~/Nextcloud/video_games/backups")
        path_row.addWidget(self.backup_path_edit)

        self.browse_btn = QPushButton("Browse...")
        self.browse_btn.clicked.connect(self._browse_backup_path)
        path_row.addWidget(self.browse_btn)

        path_widget_container = QLabel()
        path_widget_container.setLayout(path_row)
        path_layout.addRow("Backup Path:", path_widget_container)

        layout.addWidget(path_group)

        # Automation settings
        auto_group = QGroupBox("Automation")
        auto_layout = QVBoxLayout(auto_group)

        self.auto_backup_check = QCheckBox("Automatically backup saves when a game closes")
        auto_layout.addWidget(self.auto_backup_check)

        self.restore_startup_check = QCheckBox("Restore saves from backup on launcher startup")
        auto_layout.addWidget(self.restore_startup_check)

        layout.addWidget(auto_group)

        # Manual operations
        manual_group = QGroupBox("Manual Operations")
        manual_layout = QHBoxLayout(manual_group)

        self.backup_all_btn = QPushButton("Backup All Saves")
        self.backup_all_btn.setEnabled(self._ludusavi_available)
        self.backup_all_btn.clicked.connect(self._on_backup_all)
        manual_layout.addWidget(self.backup_all_btn)

        self.restore_all_btn = QPushButton("Restore All Saves")
        self.restore_all_btn.setEnabled(self._ludusavi_available)
        self.restore_all_btn.clicked.connect(self._on_restore_all)
        manual_layout.addWidget(self.restore_all_btn)

        manual_layout.addStretch()

        layout.addWidget(manual_group)

        layout.addStretch()

        # Buttons
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()

        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setStyleSheet(f"""
            QPushButton {{
                background-color: {STEAM_DARK_BG_LIGHT};
                color: {STEAM_TEXT};
                border: none;
                border-radius: 4px;
                padding: 10px 20px;
            }}
            QPushButton:hover {{
                background-color: #3d3d3d;
            }}
        """)
        self.cancel_btn.clicked.connect(self.reject)
        btn_layout.addWidget(self.cancel_btn)

        self.save_btn = QPushButton("Save")
        self.save_btn.setStyleSheet(f"""
            QPushButton {{
                background-color: #2e7d32;
                color: white;
                border: none;
                border-radius: 4px;
                padding: 10px 20px;
                font-weight: bold;
            }}
            QPushButton:hover {{
                background-color: #388e3c;
            }}
        """)
        self.save_btn.clicked.connect(self._on_save)
        btn_layout.addWidget(self.save_btn)

        layout.addLayout(btn_layout)

    def _apply_style(self):
        """Apply dark theme styling."""
        self.setStyleSheet(f"""
            QDialog {{
                background-color: {STEAM_DARK_BG};
                color: {STEAM_TEXT};
            }}
            QGroupBox {{
                background-color: {STEAM_DARK_BG_LIGHT};
                border: 1px solid #3d3d3d;
                border-radius: 4px;
                margin-top: 12px;
                padding-top: 8px;
                color: {STEAM_TEXT};
            }}
            QGroupBox::title {{
                subcontrol-origin: margin;
                left: 10px;
                padding: 0 5px;
                color: {STEAM_TEXT};
            }}
            QLabel {{
                color: {STEAM_TEXT};
            }}
            QLineEdit {{
                background-color: {STEAM_DARK_BG};
                color: {STEAM_TEXT};
                border: 1px solid #3d3d3d;
                border-radius: 4px;
                padding: 8px;
            }}
            QLineEdit:focus {{
                border-color: {STEAM_ACCENT};
            }}
            QCheckBox {{
                color: {STEAM_TEXT};
                spacing: 8px;
            }}
            QCheckBox::indicator {{
                width: 18px;
                height: 18px;
                border-radius: 3px;
                border: 1px solid #3d3d3d;
                background-color: {STEAM_DARK_BG};
            }}
            QCheckBox::indicator:checked {{
                background-color: #4a9eff;
                border-color: #4a9eff;
            }}
            QPushButton {{
                background-color: {STEAM_DARK_BG_LIGHT};
                color: {STEAM_TEXT};
                border: none;
                border-radius: 4px;
                padding: 8px 16px;
            }}
            QPushButton:hover {{
                background-color: #3d3d3d;
            }}
            QPushButton:disabled {{
                color: #666666;
            }}
        """)

    def _load_settings(self):
        """Load current settings into the form."""
        self.backup_path_edit.setText(self.config.ludusavi_backup_path)
        self.auto_backup_check.setChecked(self.config.ludusavi_auto_backup)
        self.restore_startup_check.setChecked(self.config.ludusavi_restore_on_startup)

    def _browse_backup_path(self):
        """Open folder browser for backup path."""
        current = self.backup_path_edit.text() or str(Path.home())
        current = str(Path(current).expanduser())

        path = QFileDialog.getExistingDirectory(
            self,
            "Select Backup Folder",
            current,
        )
        if path:
            # Convert to ~ notation if in home directory
            home = str(Path.home())
            if path.startswith(home):
                path = "~" + path[len(home):]
            self.backup_path_edit.setText(path)

    def _on_backup_all(self):
        """Handle backup all button click."""
        self._save_settings()
        self.backup_all_requested.emit()

    def _on_restore_all(self):
        """Handle restore all button click."""
        self._save_settings()
        self.restore_all_requested.emit()

    def _save_settings(self):
        """Save settings to config."""
        self.config.ludusavi_backup_path = self.backup_path_edit.text()
        self.config.ludusavi_auto_backup = self.auto_backup_check.isChecked()
        self.config.ludusavi_restore_on_startup = self.restore_startup_check.isChecked()
        log.info("Ludusavi settings saved")

    def _on_save(self):
        """Save settings and close dialog."""
        self._save_settings()
        self.settings_changed.emit()
        self.accept()
