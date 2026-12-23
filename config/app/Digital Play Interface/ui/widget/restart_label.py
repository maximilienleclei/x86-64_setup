"""Play's label for a game only Windows runs: "Play (Reboot into <Windows' logo>)".

Painted over the Play button (a child covering it, as download_label.DownloadLabel): a button's own icon
can't stand inside its text. The mouse goes through it, the button keeps its colours and its glow."""

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QPainter
from PyQt6.QtWidgets import QPushButton, QWidget

from .download_label import DISABLED_TEXT
from .icon import SVG_WINDOWS, svg_icon

BEFORE, AFTER = "Play (Reboot into ", ")"
LOGO_SIZE = 11  # As high as the text's capitals and a little more
LOGO_GAP = 1    # Between the logo and the closing parenthesis


class RestartLabel(QWidget):
    def __init__(self, button: QPushButton):
        super().__init__(button)
        self._button = button
        self._logos = {True: svg_icon(SVG_WINDOWS, "#ffffff"), False: svg_icon(SVG_WINDOWS, DISABLED_TEXT)}
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        button.installEventFilter(self)
        self.hide()

    def eventFilter(self, obj, event):
        if event.type() == event.Type.Resize:
            self.resize(self._button.size())
        return False

    def needed_width(self) -> int:
        fm = self._button.fontMetrics()
        return fm.horizontalAdvance(BEFORE) + LOGO_SIZE + LOGO_GAP + fm.horizontalAdvance(AFTER)

    def paintEvent(self, event):
        enabled = self._button.isEnabled()
        fm = self._button.fontMetrics()
        x = (self.width() - self.needed_width()) / 2
        with QPainter(self) as painter:
            painter.setFont(self._button.font())
            painter.setPen(QColor("white" if enabled else DISABLED_TEXT))
            for text in (BEFORE, AFTER):
                width = fm.horizontalAdvance(text)
                painter.drawText(QRectF(x, 0, width + 1, self.height()),
                                 Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)
                x += width
                if text == BEFORE:
                    logo = QRectF(x, (self.height() - LOGO_SIZE) / 2, LOGO_SIZE, LOGO_SIZE).toRect()
                    self._logos[enabled].paint(painter, logo)
                    x += LOGO_SIZE + LOGO_GAP
