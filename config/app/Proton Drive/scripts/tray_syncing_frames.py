"""Make the tray's syncing animation: protondrive-tray-syncing-<n>.png, the syncing icon with its badge's arrow
turned clockwise by 360/FRAMES degrees a frame. Run again only if protondrive-tray-syncing.png changes:

    python3 scripts/tray_syncing_frames.py        (needs PyQt6)
"""

from pathlib import Path

from PyQt6.QtCore import QPointF
from PyQt6.QtGui import QImage, QPainter, QPainterPath

TRAY = Path(__file__).resolve().parent.parent / "assets/app-icon/tray"
FRAMES = 12  # Kept in step with SYNCING_FRAMES in linux/tray/proton_drive_tray.py
CENTRE = QPointF(45.75, 44.15)  # The badge's centre in the 64x64 icon
RADIUS = 12.5  # Its blue disc with the arrow, inside the dark ring (which stays as it is)


def frame(source: QImage, degrees: float) -> QImage:
    image = source.copy()
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    disc = QPainterPath()
    disc.addEllipse(CENTRE, RADIUS, RADIUS)
    painter.setClipPath(disc)
    painter.translate(CENTRE)
    painter.rotate(degrees)
    painter.translate(-CENTRE)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
    painter.drawImage(0, 0, source)
    painter.end()
    return image


def main():
    source = QImage(str(TRAY / "protondrive-tray-syncing.png")).convertToFormat(QImage.Format.Format_ARGB32)
    for n in range(FRAMES):
        frame(source, n * 360 / FRAMES).save(str(TRAY / f"protondrive-tray-syncing-{n}.png"))


if __name__ == "__main__":
    main()
