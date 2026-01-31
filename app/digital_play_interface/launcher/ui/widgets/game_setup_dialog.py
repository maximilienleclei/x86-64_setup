"""Dialog for configuring game launch settings."""

import re
from pathlib import Path

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
    QComboBox, QPushButton, QFileDialog, QFormLayout,
    QGroupBox, QWidget,
)

from ...core.models import Game
from ...core.game_config import GameLaunchConfig, LaunchType, GameConfigManager
from ..themes import STEAM_DARK_BG, STEAM_DARK_BG_LIGHT, STEAM_TEXT, STEAM_ACCENT


def find_available_proton_versions() -> list[str]:
    """Scan system for available Proton versions."""
    versions = []
    steam_root = Path.home() / ".steam" / "steam"

    search_paths = [
        steam_root / "steamapps" / "common",
        steam_root / "compatibilitytools.d",
        Path.home() / ".steam" / "root" / "compatibilitytools.d",
        Path("/usr/share/steam/compatibilitytools.d"),  # System-wide (e.g., CachyOS)
    ]

    seen = set()
    for base_path in search_paths:
        if not base_path.exists():
            continue
        for item in base_path.iterdir():
            if item.is_dir():
                proton_exe = item / "proton"
                if proton_exe.exists() and item.name not in seen:
                    versions.append(item.name)
                    seen.add(item.name)

    # Sort: GE-Proton and proton-cachyos first, then official Proton versions
    def sort_key(name):
        name_lower = name.lower()
        if 'cachyos' in name_lower:
            return (0, name_lower)
        elif 'ge-proton' in name_lower:
            return (1, name_lower)
        elif name_lower.startswith('proton'):
            return (2, name_lower)
        return (3, name_lower)

    return sorted(versions, key=sort_key)


def sanitize_for_path(normalized_title: str) -> str:
    """Convert normalized title to filesystem-safe directory name.

    'the witcher 3: wild hunt' -> 'the_witcher_3_wild_hunt'
    """
    # Replace spaces and colons with underscores
    result = re.sub(r'[\s:]+', '_', normalized_title)
    # Remove any other non-alphanumeric chars except underscores
    result = re.sub(r'[^\w]', '', result)
    # Collapse multiple underscores
    result = re.sub(r'_+', '_', result)
    return result.strip('_')


class GameSetupDialog(QDialog):
    """Dialog for configuring how to launch a game."""

    config_saved = pyqtSignal(str, GameLaunchConfig)  # normalized_title, config

    def __init__(self, game: Game, config_manager: GameConfigManager, parent=None):
        super().__init__(parent)
        self.game = game
        self.config_manager = config_manager
        self._existing_config = config_manager.get_config(game.normalized_title)
        self._prefix_dir_name = sanitize_for_path(game.normalized_title)

        self.setWindowTitle(f"Setup: {game.title}")
        self.setMinimumWidth(500)
        self.setModal(True)

        self._setup_ui()
        self._apply_style()
        self._load_existing_config()

    def _setup_ui(self):
        """Set up the dialog UI."""
        layout = QVBoxLayout(self)
        layout.setSpacing(16)

        # Game title
        title_label = QLabel(self.game.title)
        title_label.setStyleSheet(f"font-size: 18px; font-weight: bold; color: {STEAM_TEXT};")
        layout.addWidget(title_label)

        # Launch type selector
        type_layout = QHBoxLayout()
        type_label = QLabel("Launch from:")
        type_label.setStyleSheet(f"color: {STEAM_TEXT};")
        type_layout.addWidget(type_label)

        self.type_combo = QComboBox()
        self.type_combo.addItem("Local Executable", LaunchType.EXECUTABLE)
        self.type_combo.addItem("Steam", LaunchType.STEAM)
        self.type_combo.addItem("Custom Command", LaunchType.CUSTOM)
        self.type_combo.currentIndexChanged.connect(self._on_type_changed)
        type_layout.addWidget(self.type_combo, 1)
        layout.addLayout(type_layout)

        # Stacked options for each type
        self._setup_executable_options(layout)
        self._setup_steam_options(layout)
        self._setup_custom_options(layout)

        # Buttons
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()

        if self._existing_config:
            self.remove_btn = QPushButton("Remove Config")
            self.remove_btn.setStyleSheet(f"""
                QPushButton {{
                    background-color: #8B0000;
                    color: white;
                    border: none;
                    border-radius: 4px;
                    padding: 10px 20px;
                    font-weight: bold;
                }}
                QPushButton:hover {{
                    background-color: #A52A2A;
                }}
            """)
            self.remove_btn.clicked.connect(self._on_remove)
            btn_layout.addWidget(self.remove_btn)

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

        # Show correct options for default type (Executable)
        self._on_type_changed(0)

    def _setup_executable_options(self, layout):
        """Set up executable-specific options."""
        self.exe_group = QGroupBox("Executable Settings")
        exe_layout = QFormLayout(self.exe_group)

        # Executable path
        exe_row = QHBoxLayout()
        self.exe_path = QLineEdit()
        self.exe_path.setPlaceholderText("/path/to/game.exe or /path/to/game")
        exe_row.addWidget(self.exe_path)
        self.exe_browse_btn = QPushButton("Browse...")
        self.exe_browse_btn.clicked.connect(self._browse_executable)
        exe_row.addWidget(self.exe_browse_btn)
        exe_widget = QWidget()
        exe_widget.setLayout(exe_row)
        exe_layout.addRow("Executable:", exe_widget)

        # Proton version dropdown
        self.proton_combo = QComboBox()
        self.proton_combo.addItem("None (Native Linux)", "")
        available_versions = find_available_proton_versions()
        default_index = 0
        for i, version in enumerate(available_versions):
            self.proton_combo.addItem(version, version)
            # Default to proton-cachyos-slr if available
            if "cachyos" in version.lower():
                default_index = i + 1  # +1 because "None" is at index 0
        self.proton_combo.setCurrentIndex(default_index)
        exe_layout.addRow("Proton:", self.proton_combo)

        # Show where prefix will be stored
        prefix_path = f"~/.proton_prefixes/{self._prefix_dir_name}"
        self.prefix_label = QLabel(f"Prefix: {prefix_path}")
        self.prefix_label.setStyleSheet(f"color: {STEAM_TEXT}; font-size: 11px;")
        self.prefix_label.setVisible(default_index > 0)  # Visible if Proton selected
        exe_layout.addRow("", self.prefix_label)

        # Show/hide prefix label based on proton selection
        self.proton_combo.currentIndexChanged.connect(self._on_proton_changed)

        layout.addWidget(self.exe_group)

    def _on_proton_changed(self, index):
        """Show/hide prefix path based on Proton selection."""
        has_proton = bool(self.proton_combo.currentData())
        self.prefix_label.setVisible(has_proton)

    def _setup_steam_options(self, layout):
        """Set up Steam-specific options."""
        self.steam_group = QGroupBox("Steam Settings")
        steam_layout = QFormLayout(self.steam_group)

        self.steam_app_id = QLineEdit()
        self.steam_app_id.setPlaceholderText("e.g., 730 for CS2")
        steam_layout.addRow("App ID:", self.steam_app_id)

        layout.addWidget(self.steam_group)

    def _setup_custom_options(self, layout):
        """Set up custom command options."""
        self.custom_group = QGroupBox("Custom Command")
        custom_layout = QFormLayout(self.custom_group)

        self.custom_command = QLineEdit()
        self.custom_command.setPlaceholderText("Full shell command to run")
        custom_layout.addRow("Command:", self.custom_command)

        layout.addWidget(self.custom_group)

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
            QComboBox {{
                background-color: {STEAM_DARK_BG};
                color: {STEAM_TEXT};
                border: 1px solid #3d3d3d;
                border-radius: 4px;
                padding: 8px;
            }}
            QComboBox::drop-down {{
                border: none;
            }}
            QComboBox QAbstractItemView {{
                background-color: {STEAM_DARK_BG};
                color: {STEAM_TEXT};
                selection-background-color: {STEAM_DARK_BG_LIGHT};
            }}
            QPushButton {{
                background-color: {STEAM_DARK_BG_LIGHT};
                color: {STEAM_TEXT};
                border: none;
                border-radius: 4px;
                padding: 6px 12px;
            }}
            QPushButton:hover {{
                background-color: #3d3d3d;
            }}
        """)

    def _on_type_changed(self, index):
        """Show/hide options based on selected type."""
        launch_type = self.type_combo.currentData()

        self.exe_group.setVisible(launch_type == LaunchType.EXECUTABLE)
        self.steam_group.setVisible(launch_type == LaunchType.STEAM)
        self.custom_group.setVisible(launch_type == LaunchType.CUSTOM)

        self.adjustSize()

    def _browse_executable(self):
        """Open file browser for executable."""
        path, _ = QFileDialog.getOpenFileName(
            self, "Select Game Executable", str(Path.home()),
            "All Files (*)"
        )
        if path:
            self.exe_path.setText(path)

    def _load_existing_config(self):
        """Load existing config into the form."""
        if not self._existing_config:
            return

        config = self._existing_config

        # Set launch type
        for i in range(self.type_combo.count()):
            if self.type_combo.itemData(i) == config.launch_type:
                self.type_combo.setCurrentIndex(i)
                break

        # Fill in type-specific fields
        if config.steam_app_id:
            self.steam_app_id.setText(str(config.steam_app_id))
        if config.executable_path:
            self.exe_path.setText(config.executable_path)
        if config.proton_version:
            # Find and select the proton version in combo
            for i in range(self.proton_combo.count()):
                if self.proton_combo.itemData(i) == config.proton_version:
                    self.proton_combo.setCurrentIndex(i)
                    break
        if config.custom_command:
            self.custom_command.setText(config.custom_command)

    def _on_save(self):
        """Save the configuration."""
        launch_type = self.type_combo.currentData()

        try:
            config = GameLaunchConfig(launch_type=launch_type)

            if launch_type == LaunchType.STEAM:
                app_id_text = self.steam_app_id.text().strip()
                if not app_id_text:
                    self._show_error("Please enter a Steam App ID")
                    return
                config.steam_app_id = int(app_id_text)

            elif launch_type == LaunchType.EXECUTABLE:
                exe_path = self.exe_path.text().strip()
                if not exe_path:
                    self._show_error("Please select an executable")
                    return
                config.executable_path = exe_path

                proton_ver = self.proton_combo.currentData()
                if proton_ver:
                    # Auto-generate prefix path
                    prefix_path = Path.home() / ".proton_prefixes" / self._prefix_dir_name
                    prefix_path.mkdir(parents=True, exist_ok=True)
                    config.proton_prefix = str(prefix_path)
                    config.proton_version = proton_ver

            elif launch_type == LaunchType.CUSTOM:
                command = self.custom_command.text().strip()
                if not command:
                    self._show_error("Please enter a command")
                    return
                config.custom_command = command

            # Save and emit
            self.config_manager.set_config(self.game.normalized_title, config)
            self.config_saved.emit(self.game.normalized_title, config)
            self.accept()

        except ValueError as e:
            self._show_error(str(e))

    def _on_remove(self):
        """Remove the configuration."""
        self.config_manager.remove_config(self.game.normalized_title)
        self.config_saved.emit(self.game.normalized_title, None)
        self.accept()

    def _show_error(self, message: str):
        """Show error message (simple version - just in title for now)."""
        self.setWindowTitle(f"Error: {message}")
