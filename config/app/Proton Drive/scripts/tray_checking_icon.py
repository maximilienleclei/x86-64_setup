"""Make the tray's checking icon, protondrive-tray-checking.png: the syncing icon with a magnifying glass on a slate
badge in place of the arrow on a blue one. Run again only if protondrive-tray-syncing.png changes:

    python3 scripts/tray_checking_icon.py        (needs PyQt6)
"""

from PyQt6.QtCore import QPointF, Qt
from PyQt6.QtGui import QColor, QImage, QPainter, QPen

from tray_syncing_frames import CENTRE, TRAY

RADIUS = 13.4  # The badge's disc up to its dark ring, the blue edge included
SLATE = QColor("#64748b")


def main():
    image = QImage(str(TRAY / "protondrive-tray-syncing.png")).convertToFormat(QImage.Format.Format_ARGB32)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(SLATE)
    painter.drawEllipse(CENTRE, RADIUS, RADIUS)
    painter.setPen(QPen(QColor("white"), 3.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawEllipse(CENTRE + QPointF(-1.8, -1.8), 5.4, 5.4)
    painter.drawLine(CENTRE + QPointF(2.6, 2.6), CENTRE + QPointF(7.2, 7.2))
    painter.end()
    image.save(str(TRAY / "protondrive-tray-checking.png"))


if __name__ == "__main__":
    main()
