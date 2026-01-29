"""Dialog for configuring game launch settings."""

from pathlib import Path

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
    QComboBox, QPushButton, QFileDialog, QFormLayout, QWidget,
    QGroupBox, QCheckBox,
)

from ...core.models import Game
from ...core.game_config import GameLaunchConfig, LaunchType, GameConfigManager
from ..themes import STEAM_DARK_BG, STEAM_DARK_BG_LIGHT, STEAM_TEXT, STEAM_TEXT_DIM, STEAM_ACCENT


class GameSetupDialog(QDialog):
    """Dialog for configuring how to launch a game."""

    config_saved = pyqtSignal(str, GameLaunchConfig)  # normalized_title, config

    def __init__(self, game: Game, config_manager: GameConfigManager, parent=None):
        super().__init__(parent)
        self.game = game
        self.config_manager = config_manager
        self._existing_config = config_manager.get_config(game.normalized_title)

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
        self.type_combo.addItem("Steam", LaunchType.STEAM)
        self.type_combo.addItem("Flatpak", LaunchType.FLATPAK)
        self.type_combo.addItem("Local Executable", LaunchType.EXECUTABLE)
        self.type_combo.addItem("Custom Command", LaunchType.CUSTOM)
        self.type_combo.currentIndexChanged.connect(self._on_type_changed)
        type_layout.addWidget(self.type_combo, 1)
        layout.addLayout(type_layout)

        # Stacked options for each type
        self._setup_steam_options(layout)
        self._setup_flatpak_options(layout)
        self._setup_executable_options(layout)
        self._setup_custom_options(layout)

        # Gamescope options
        self._setup_gamescope_options(layout)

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

        # Show correct options for default type
        self._on_type_changed(0)

    def _setup_steam_options(self, layout):
        """Set up Steam-specific options."""
        self.steam_group = QGroupBox("Steam Settings")
        steam_layout = QFormLayout(self.steam_group)

        self.steam_app_id = QLineEdit()
        self.steam_app_id.setPlaceholderText("e.g., 730 for CS2")
        steam_layout.addRow("App ID:", self.steam_app_id)

        layout.addWidget(self.steam_group)

    def _setup_flatpak_options(self, layout):
        """Set up Flatpak-specific options."""
        self.flatpak_group = QGroupBox("Flatpak Settings")
        flatpak_layout = QFormLayout(self.flatpak_group)

        self.flatpak_app_id = QLineEdit()
        self.flatpak_app_id.setPlaceholderText("e.g., com.valvesoftware.Steam")
        flatpak_layout.addRow("App ID:", self.flatpak_app_id)

        layout.addWidget(self.flatpak_group)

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

        # Proton prefix
        prefix_row = QHBoxLayout()
        self.proton_prefix = QLineEdit()
        self.proton_prefix.setPlaceholderText("Leave empty for native Linux games")
        prefix_row.addWidget(self.proton_prefix)
        self.prefix_browse_btn = QPushButton("Browse...")
        self.prefix_browse_btn.clicked.connect(self._browse_prefix)
        prefix_row.addWidget(self.prefix_browse_btn)
        prefix_widget = QWidget()
        prefix_widget.setLayout(prefix_row)
        exe_layout.addRow("Proton Prefix:", prefix_widget)

        # Proton version
        self.proton_version = QLineEdit()
        self.proton_version.setPlaceholderText("e.g., Proton 8.0, GE-Proton8-25")
        exe_layout.addRow("Proton Version:", self.proton_version)

        # Working directory
        work_row = QHBoxLayout()
        self.working_dir = QLineEdit()
        self.working_dir.setPlaceholderText("Optional - defaults to executable's directory")
        work_row.addWidget(self.working_dir)
        self.work_browse_btn = QPushButton("Browse...")
        self.work_browse_btn.clicked.connect(self._browse_working_dir)
        work_row.addWidget(self.work_browse_btn)
        work_widget = QWidget()
        work_widget.setLayout(work_row)
        exe_layout.addRow("Working Dir:", work_widget)

        layout.addWidget(self.exe_group)

    def _setup_custom_options(self, layout):
        """Set up custom command options."""
        self.custom_group = QGroupBox("Custom Command")
        custom_layout = QFormLayout(self.custom_group)

        self.custom_command = QLineEdit()
        self.custom_command.setPlaceholderText("Full shell command to run")
        custom_layout.addRow("Command:", self.custom_command)

        layout.addWidget(self.custom_group)

    def _setup_gamescope_options(self, layout):
        """Set up gamescope options."""
        self.gamescope_group = QGroupBox("Gamescope (Steam Deck)")
        gamescope_layout = QFormLayout(self.gamescope_group)

        self.use_gamescope = QCheckBox("Launch with gamescope")
        gamescope_layout.addRow("", self.use_gamescope)

        self.gamescope_args = QLineEdit()
        self.gamescope_args.setPlaceholderText("-f -W 1920 -H 1080")
        gamescope_layout.addRow("Arguments:", self.gamescope_args)

        layout.addWidget(self.gamescope_group)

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
            QCheckBox {{
                color: {STEAM_TEXT};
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

        self.steam_group.setVisible(launch_type == LaunchType.STEAM)
        self.flatpak_group.setVisible(launch_type == LaunchType.FLATPAK)
        self.exe_group.setVisible(launch_type == LaunchType.EXECUTABLE)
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

    def _browse_prefix(self):
        """Open directory browser for Proton prefix."""
        path = QFileDialog.getExistingDirectory(
            self, "Select Proton Prefix Directory",
            str(Path.home() / ".steam" / "steam" / "steamapps" / "compatdata")
        )
        if path:
            self.proton_prefix.setText(path)

    def _browse_working_dir(self):
        """Open directory browser for working directory."""
        path = QFileDialog.getExistingDirectory(
            self, "Select Working Directory", str(Path.home())
        )
        if path:
            self.working_dir.setText(path)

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
        if config.flatpak_app_id:
            self.flatpak_app_id.setText(config.flatpak_app_id)
        if config.executable_path:
            self.exe_path.setText(config.executable_path)
        if config.proton_prefix:
            self.proton_prefix.setText(config.proton_prefix)
        if config.proton_version:
            self.proton_version.setText(config.proton_version)
        if config.working_directory:
            self.working_dir.setText(config.working_directory)
        if config.custom_command:
            self.custom_command.setText(config.custom_command)
        if config.use_gamescope:
            self.use_gamescope.setChecked(True)
        if config.gamescope_args:
            self.gamescope_args.setText(" ".join(config.gamescope_args))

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

            elif launch_type == LaunchType.FLATPAK:
                app_id = self.flatpak_app_id.text().strip()
                if not app_id:
                    self._show_error("Please enter a Flatpak App ID")
                    return
                config.flatpak_app_id = app_id

            elif launch_type == LaunchType.EXECUTABLE:
                exe_path = self.exe_path.text().strip()
                if not exe_path:
                    self._show_error("Please select an executable")
                    return
                config.executable_path = exe_path

                prefix = self.proton_prefix.text().strip()
                if prefix:
                    config.proton_prefix = prefix
                    config.proton_version = self.proton_version.text().strip() or None

                work_dir = self.working_dir.text().strip()
                if work_dir:
                    config.working_directory = work_dir

            elif launch_type == LaunchType.CUSTOM:
                command = self.custom_command.text().strip()
                if not command:
                    self._show_error("Please enter a command")
                    return
                config.custom_command = command

            # Gamescope settings
            config.use_gamescope = self.use_gamescope.isChecked()
            args_text = self.gamescope_args.text().strip()
            if args_text:
                config.gamescope_args = args_text.split()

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
