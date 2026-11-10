"""Dialog for configuring game launch settings."""

from pathlib import Path

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
    QComboBox, QPushButton, QFileDialog, QFormLayout,
    QGroupBox, QWidget,
)

from library import Game
from play.config import (
    LaunchConfig, LaunchType, get_config, set_config, remove_config, get_install_locations,
)
from ...theme import BACKGROUND, BACKGROUND_LIGHT, TEXT, ACCENT, BORDER


def find_available_proton_versions() -> list[str]:
    """Scan system for available Proton versions."""
    versions = []
    steam_root = Path.home() / ".local" / "share" / "Steam"

    search_paths = [
        steam_root / "steamapps" / "common",
        steam_root / "compatibilitytools.d",
        Path("/usr/share/steam/compatibilitytools.d"),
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


PREFIXES_DIR = Path.home() / "local" / "proton_prefixes"


class SetupDialog(QDialog):
    """Dialog for configuring how to launch a game."""

    config_saved = pyqtSignal(str, object)  # normalized_title, config (or None if removed)

    def __init__(self, game: Game, parent=None):
        super().__init__(parent)
        self.game = game
        self._existing_config = get_config(game.normalized_title)

        self.setWindowTitle(f"Setup: {game.name}")
        # No title bar, like Change Art (the window behind is blurred while it's open)
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setMinimumWidth(500)
        self.setModal(True)

        self._setup_ui()
        self._apply_style()
        self._load_existing_config()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(16)

        title_label = QLabel(self.game.name)
        title_label.setStyleSheet(f"font-size: 18px; font-weight: bold; color: {TEXT};")
        layout.addWidget(title_label)

        # Launch type selector
        type_layout = QHBoxLayout()
        type_label = QLabel("Launch from:")
        type_layout.addWidget(type_label)

        self.type_combo = QComboBox()
        self.type_combo.addItem("Local Executable", LaunchType.EXECUTABLE)
        self.type_combo.addItem("Steam", LaunchType.STEAM)
        self.type_combo.addItem("Custom Command", LaunchType.CUSTOM)
        self.type_combo.currentIndexChanged.connect(self._on_type_changed)
        type_layout.addWidget(self.type_combo, 1)
        layout.addLayout(type_layout)

        self._setup_executable_options(layout)
        self._setup_steam_options(layout)
        self._setup_custom_options(layout)

        # Buttons
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()

        if self._existing_config:
            self.remove_btn = QPushButton("Remove Config")
            self.remove_btn.setStyleSheet("""
                QPushButton {
                    background-color: #8B0000;
                    color: white;
                    border: none;
                    border-radius: 4px;
                    padding: 10px 20px;
                    font-weight: bold;
                }
                QPushButton:hover { background-color: #A52A2A; }
            """)
            self.remove_btn.clicked.connect(self._on_remove)
            btn_layout.addWidget(self.remove_btn)

        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.clicked.connect(self.reject)
        btn_layout.addWidget(self.cancel_btn)

        self.save_btn = QPushButton("Save")
        self.save_btn.setStyleSheet("""
            QPushButton {
                background-color: #2e7d32;
                color: white;
                border: none;
                border-radius: 4px;
                padding: 10px 20px;
                font-weight: bold;
            }
            QPushButton:hover { background-color: #388e3c; }
        """)
        self.save_btn.clicked.connect(self._on_save)
        btn_layout.addWidget(self.save_btn)

        # Cancel the same size as Save (same padding and bold text, then equal widths)
        self.cancel_btn.setStyleSheet("""
            QPushButton {
                border: none;
                border-radius: 4px;
                padding: 10px 20px;
                font-weight: bold;
            }
        """)
        for btn in (self.cancel_btn, self.save_btn):
            btn.ensurePolished()
        width = max(self.cancel_btn.sizeHint().width(), self.save_btn.sizeHint().width())
        for btn in (self.cancel_btn, self.save_btn):
            btn.setFixedWidth(width)

        layout.addLayout(btn_layout)
        self._on_type_changed(0)

    def _setup_executable_options(self, layout):
        self.exe_group = QGroupBox("Executable Settings")
        exe_layout = QFormLayout(self.exe_group)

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

        self.proton_combo = QComboBox()
        self.proton_combo.addItem("None (Native Linux)", "")
        available_versions = find_available_proton_versions()
        default_index = 0
        for i, version in enumerate(available_versions):
            self.proton_combo.addItem(version, version)
            if "cachyos" in version.lower():
                default_index = i + 1
        self.proton_combo.setCurrentIndex(default_index)
        exe_layout.addRow("Proton:", self.proton_combo)

        prefix_path = f"~/local/proton_prefixes/{self.game.title}"
        self.prefix_label = QLabel(f"Prefix: {prefix_path}")
        self.prefix_label.setStyleSheet(f"color: {TEXT}; font-size: 11px;")
        self.prefix_label.setVisible(default_index > 0)
        exe_layout.addRow("", self.prefix_label)

        self.exe_steam_app_id = QLineEdit()
        self.exe_steam_app_id.setPlaceholderText("Optional - enables protonfixes (e.g., 292030)")
        self.exe_steam_app_id.setVisible(default_index > 0)
        exe_layout.addRow("Steam App ID:", self.exe_steam_app_id)

        self.proton_combo.currentIndexChanged.connect(self._on_proton_changed)
        layout.addWidget(self.exe_group)

    def _on_proton_changed(self, index):
        has_proton = bool(self.proton_combo.currentData())
        self.prefix_label.setVisible(has_proton)
        self.exe_steam_app_id.setVisible(has_proton)

    def _setup_steam_options(self, layout):
        self.steam_group = QGroupBox("Steam Settings")
        steam_layout = QFormLayout(self.steam_group)

        self.steam_app_id = QLineEdit()
        self.steam_app_id.setPlaceholderText("e.g., 730 for CS2")
        steam_layout.addRow("App ID:", self.steam_app_id)

        prefix_path = str(PREFIXES_DIR / self.game.title)
        self.steam_custom_prefix = QLineEdit()
        self.steam_custom_prefix.setText(prefix_path)
        steam_layout.addRow("Custom Prefix:", self.steam_custom_prefix)

        self.steam_launch_opts = QLineEdit()
        self.steam_launch_opts.setReadOnly(True)
        steam_layout.addRow("Launch Options:", self.steam_launch_opts)

        self.steam_custom_prefix.textChanged.connect(self._update_steam_launch_opts)
        self._update_steam_launch_opts()

        layout.addWidget(self.steam_group)

    def _setup_custom_options(self, layout):
        self.custom_group = QGroupBox("Custom Command")
        custom_layout = QFormLayout(self.custom_group)

        self.custom_command = QLineEdit()
        self.custom_command.setPlaceholderText("e.g., /path/to/Dolphin.sh /path/to/rom.iso")
        custom_layout.addRow("Command:", self.custom_command)

        layout.addWidget(self.custom_group)

    def _apply_style(self):
        self.setStyleSheet(f"""
            QDialog {{
                background-color: {BACKGROUND};
                color: {TEXT};
                border: 1px solid {BORDER};
            }}
            QGroupBox {{
                background-color: {BACKGROUND_LIGHT};
                border: 1px solid #3d3d3d;
                border-radius: 4px;
                margin-top: 12px;
                padding-top: 8px;
                color: {TEXT};
            }}
            QGroupBox::title {{
                subcontrol-origin: margin;
                left: 10px;
                padding: 0 5px;
                color: {TEXT};
            }}
            QLabel {{ color: {TEXT}; }}
            QLineEdit {{
                background-color: {BACKGROUND};
                color: {TEXT};
                border: 1px solid #3d3d3d;
                border-radius: 4px;
                padding: 8px;
            }}
            QLineEdit:focus {{ border-color: {ACCENT}; }}
            QComboBox {{
                background-color: {BACKGROUND};
                color: {TEXT};
                border: 1px solid #3d3d3d;
                border-radius: 4px;
                padding: 8px;
            }}
            QComboBox::drop-down {{ border: none; }}
            QComboBox QAbstractItemView {{
                background-color: {BACKGROUND};
                color: {TEXT};
                selection-background-color: {BACKGROUND_LIGHT};
            }}
            QPushButton {{
                background-color: {BACKGROUND_LIGHT};
                color: {TEXT};
                border: none;
                border-radius: 4px;
                padding: 6px 12px;
            }}
            QPushButton:hover {{ background-color: #3d3d3d; }}
        """)

    def _on_type_changed(self, index):
        launch_type = self.type_combo.currentData()
        self.exe_group.setVisible(launch_type == LaunchType.EXECUTABLE)
        self.steam_group.setVisible(launch_type == LaunchType.STEAM)
        self.custom_group.setVisible(launch_type == LaunchType.CUSTOM)
        self.adjustSize()

    def _update_steam_launch_opts(self):
        prefix = self.steam_custom_prefix.text().strip()
        if prefix:
            self.steam_launch_opts.setText(
                f'STEAM_COMPAT_DATA_PATH="{prefix}" %command%'
            )
        else:
            self.steam_launch_opts.setText("")

    def _browse_executable(self):
        # Start in the game's folder (e.g. just installed from Storage), if it has one
        copies = get_install_locations(self.game.normalized_title)
        start = copies[0][1] if copies else str(Path.home() / "local" / "storage")
        path, _ = QFileDialog.getOpenFileName(self, "Select Game Executable", start, "All Files (*)")
        if path:
            self.exe_path.setText(path)

    def _load_existing_config(self):
        if not self._existing_config:
            return

        config = self._existing_config

        for i in range(self.type_combo.count()):
            if self.type_combo.itemData(i) == config.launch_type:
                self.type_combo.setCurrentIndex(i)
                break

        if config.steam_app_id:
            self.steam_app_id.setText(str(config.steam_app_id))
            if config.launch_type == LaunchType.EXECUTABLE:
                self.exe_steam_app_id.setText(str(config.steam_app_id))
        if config.executable_path:
            self.exe_path.setText(config.executable_path)
        if config.proton_version:
            for i in range(self.proton_combo.count()):
                if self.proton_combo.itemData(i) == config.proton_version:
                    self.proton_combo.setCurrentIndex(i)
                    break
        if config.custom_command:
            self.custom_command.setText(config.custom_command)

    def _on_save(self):
        launch_type = self.type_combo.currentData()

        try:
            config = LaunchConfig(launch_type=launch_type)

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
                    prefix_path = PREFIXES_DIR / self.game.title
                    prefix_path.mkdir(parents=True, exist_ok=True)
                    config.proton_prefix = str(prefix_path)
                    config.proton_version = proton_ver
                    app_id_text = self.exe_steam_app_id.text().strip()
                    if app_id_text:
                        config.steam_app_id = int(app_id_text)

            elif launch_type == LaunchType.CUSTOM:
                command = self.custom_command.text().strip()
                if not command:
                    self._show_error("Please enter a command")
                    return
                config.custom_command = command

            set_config(self.game.normalized_title, config)
            self.config_saved.emit(self.game.normalized_title, config)
            self.accept()

        except ValueError as e:
            self._show_error(str(e))

    def _on_remove(self):
        remove_config(self.game.normalized_title)
        self.config_saved.emit(self.game.normalized_title, None)
        self.accept()

    def _show_error(self, message: str):
        self.setWindowTitle(f"Error: {message}")
