"""
PySide6 Anti-Aliased Per-Pixel Alpha Prototype for Mochi Desktop Pet.

Demonstrates true per-pixel alpha compositing using Qt.FramelessWindowHint and
Qt.WA_TranslucentBackground with QPainter.Antialiasing, eliminating the jagged
chromakey halo inherent to Tkinter's -transparentcolor attribute.

Run standalone comparison:
    python -m ui.qt_renderer
"""
import math
import random
import sys
from typing import Optional

from core.fsm import State
from ui.canvas_renderer import (
    BELLY_COLOR,
    BLUSH_COLOR,
    INNER_EAR_COLOR,
    MOOD_TINTS,
    NOSE_COLOR,
    OUTLINE_COLOR,
    PUPIL_COLOR,
    blend_hex_color,
)

try:
    from PySide6.QtCore import QPointF, QRectF, QTimer, Qt
    from PySide6.QtGui import QBrush, QColor, QPainter, QPainterPath, QPen, QPolygonF
    from PySide6.QtWidgets import QApplication, QWidget

    PYSIDE6_AVAILABLE = True
except ImportError:
    PYSIDE6_AVAILABLE = False


def get_qt_mood_color(base_color: str, state: State) -> str:
    """Computes mood-tinted fur color (<= 15% blend) for the Qt prototype."""
    tint = MOOD_TINTS.get(state)
    if not tint:
        return base_color
    tint_hex, alpha = tint
    return blend_hex_color(base_color, tint_hex, min(0.15, alpha))


if PYSIDE6_AVAILABLE:

    class QtMochiWindow(QWidget):
        """Translucent, frameless, anti-aliased PySide6 prototype window for Mochi."""

        def __init__(self, width: int = 160, height: int = 160, base_color: str = "#FFB6C1"):
            super().__init__()
            self.pet_width = width
            self.pet_height = height
            self.base_color = base_color
            self.state = State.IDLE
            self.anim_tick = 0
            self.is_blinking = False
            self.blink_timer = 0
            self._drag_offset: Optional[QPointF] = None

            self.setWindowFlags(
                Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
            )
            self.setAttribute(Qt.WA_TranslucentBackground, True)
            self.resize(self.pet_width, self.pet_height)

            self._timer = QTimer(self)
            self._timer.timeout.connect(self._on_tick)
            self._timer.start(50)  # 20 FPS

        def _on_tick(self) -> None:
            self.anim_tick += 1
            self.blink_timer += 1
            if self.blink_timer > 85 and not self.is_blinking:
                if random.random() < 0.09:
                    self.is_blinking = True
                    self.blink_timer = 0
            elif self.is_blinking and self.blink_timer > 3:
                self.is_blinking = False
                self.blink_timer = 0
            self.update()

        def mousePressEvent(self, event) -> None:
            if event.button() == Qt.LeftButton:
                self._drag_offset = event.globalPosition() - QPointF(self.pos())
                event.accept()

        def mouseMoveEvent(self, event) -> None:
            if self._drag_offset is not None and (event.buttons() & Qt.LeftButton):
                new_pos = event.globalPosition() - self._drag_offset
                self.move(int(new_pos.x()), int(new_pos.y()))
                event.accept()

        def mouseReleaseEvent(self, event) -> None:
            self._drag_offset = None
            event.accept()

        def paintEvent(self, event) -> None:
            painter = QPainter(self)
            painter.setRenderHint(QPainter.Antialiasing, True)
            painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

            s = max(0.4, min(self.pet_width / 140.0, self.pet_height / 140.0))
            breath = math.sin(self.anim_tick * 0.085) * 1.2
            cx = self.pet_width / 2.0
            cy = self.pet_height / 2.0 + (11.0 - breath * 0.5) * s
            rx = (39.0 - breath * 0.4) * s
            ry = (37.0 + breath) * s

            body_hex = get_qt_mood_color(self.base_color, self.state)
            body_color = QColor(body_hex)
            outline_color = QColor(OUTLINE_COLOR)
            outline_pen = QPen(outline_color, max(1.5, 2.0 * s), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)

            # 1. Puffball Tail
            tail_wag = math.sin(self.anim_tick * 0.28) * 2.5 * s
            tail_cx = cx - rx * 0.82
            tail_cy = cy + ry * 0.32 + tail_wag
            tail_r = 11.5 * s
            painter.setPen(outline_pen)
            painter.setBrush(QBrush(QColor("#FFFFFF")))
            painter.drawEllipse(QPointF(tail_cx, tail_cy), tail_r, tail_r)

            # 2. Floppy Ears
            ear_sway = math.sin(self.anim_tick * 0.12) * 3.5
            self._draw_ear(painter, cx - 14.5 * s, cy - ry * 0.72, -15.0 + ear_sway, -1.0, s, body_color, outline_pen)
            self._draw_ear(painter, cx + 14.5 * s, cy - ry * 0.72, 15.0 - ear_sway, 1.0, s, body_color, outline_pen)

            # 3. Chubby Body
            painter.setPen(outline_pen)
            painter.setBrush(QBrush(body_color))
            painter.drawEllipse(QPointF(cx, cy), rx, ry)

            # 4. Creamy Belly Patch
            painter.setPen(Qt.NoPen)
            painter.setBrush(QBrush(QColor(BELLY_COLOR)))
            painter.drawEllipse(QPointF(cx, cy + ry * 0.28), rx * 0.54, ry * 0.52)

            # 5. Paws
            painter.setPen(outline_pen)
            painter.setBrush(QBrush(body_color))
            foot_y = cy + ry - 4.0 * s
            painter.drawEllipse(QPointF(cx - 22.0 * s, foot_y), 12.0 * s, 7.5 * s)
            painter.drawEllipse(QPointF(cx + 22.0 * s, foot_y), 12.0 * s, 7.5 * s)

            # 6. Cheek Blush
            painter.setPen(Qt.NoPen)
            painter.setBrush(QBrush(QColor(BLUSH_COLOR)))
            painter.drawEllipse(QPointF(cx - rx * 0.68, cy + 3.0 * s), 8.0 * s, 4.5 * s)
            painter.drawEllipse(QPointF(cx + rx * 0.68, cy + 3.0 * s), 8.0 * s, 4.5 * s)

            # 7. Anime Eyes
            eye_lx = cx - 13.0 * s
            eye_rx = cx + 13.0 * s
            eye_y = cy - 6.5 * s
            if self.is_blinking:
                painter.setPen(outline_pen)
                painter.drawLine(QPointF(eye_lx - 7.5 * s, eye_y), QPointF(eye_lx + 7.5 * s, eye_y))
                painter.drawLine(QPointF(eye_rx - 7.5 * s, eye_y), QPointF(eye_rx + 7.5 * s, eye_y))
            else:
                for ex in (eye_lx, eye_rx):
                    painter.setPen(outline_pen)
                    painter.setBrush(QBrush(QColor("#FFFFFF")))
                    painter.drawEllipse(QPointF(ex, eye_y), 8.0 * s, 10.5 * s)
                    painter.setPen(Qt.NoPen)
                    painter.setBrush(QBrush(QColor(PUPIL_COLOR)))
                    painter.drawEllipse(QPointF(ex, eye_y), 5.0 * s, 6.0 * s)
                    painter.setBrush(QBrush(QColor("#FFFFFF")))
                    painter.drawEllipse(QPointF(ex - 2.2 * s, eye_y - 2.8 * s), 1.8 * s, 1.8 * s)

            # 8. Nose & Split Lip (:3)
            nose_y = cy + 2.0 * s
            painter.setPen(Qt.NoPen)
            painter.setBrush(QBrush(QColor(NOSE_COLOR)))
            nose_poly = QPolygonF([
                QPointF(cx - 3.2 * s, nose_y),
                QPointF(cx + 3.2 * s, nose_y),
                QPointF(cx, nose_y + 3.2 * s),
            ])
            painter.drawPolygon(nose_poly)

            painter.setPen(QPen(outline_color, max(1.2, 1.4 * s), Qt.SolidLine, Qt.RoundCap))
            painter.setBrush(Qt.NoBrush)
            painter.drawLine(QPointF(cx, nose_y + 3.2 * s), QPointF(cx, nose_y + 6.0 * s))
            painter.drawArc(QRectF(cx - 7.5 * s, nose_y + 2.0 * s, 7.5 * s, 6.8 * s), 200 * 16, 140 * 16)
            painter.drawArc(QRectF(cx, nose_y + 2.0 * s, 7.5 * s, 6.8 * s), 200 * 16, 140 * 16)

        def _draw_ear(
            self,
            painter: "QPainter",
            base_x: float,
            base_y: float,
            angle_deg: float,
            ear_sign: float,
            s: float,
            body_color: "QColor",
            outline_pen: "QPen",
        ) -> None:
            ear_len = 46.0 * s
            rad = math.radians(angle_deg)
            tip_x = base_x + math.sin(rad) * ear_len
            tip_y = base_y - math.cos(rad) * ear_len
            mid_rad = math.radians(angle_deg * 0.7)
            mid_x = base_x + math.sin(mid_rad) * (ear_len * 0.55) + (ear_sign * 8.0 * s)
            mid_y = base_y - math.cos(mid_rad) * (ear_len * 0.55)

            outer_path = QPainterPath()
            outer_path.moveTo(base_x - 6.0 * s, base_y)
            outer_path.quadTo(mid_x - 7.0 * s * ear_sign, mid_y, tip_x, tip_y)
            outer_path.quadTo(mid_x + 7.0 * s * ear_sign, mid_y, base_x + 6.0 * s, base_y)
            outer_path.closeSubpath()

            painter.setPen(outline_pen)
            painter.setBrush(QBrush(body_color))
            painter.drawPath(outer_path)

            inner_path = QPainterPath()
            inner_path.moveTo(base_x - 2.5 * s, base_y - 3.5 * s)
            inner_path.quadTo(
                mid_x - 3.5 * s * ear_sign,
                mid_y,
                tip_x * 0.92 + base_x * 0.08,
                tip_y * 0.92 + base_y * 0.08,
            )
            inner_path.quadTo(mid_x + 3.5 * s * ear_sign, mid_y, base_x + 2.5 * s, base_y - 3.5 * s)
            inner_path.closeSubpath()

            painter.setPen(Qt.NoPen)
            painter.setBrush(QBrush(QColor(INNER_EAR_COLOR)))
            painter.drawPath(inner_path)


def main() -> int:
    if not PYSIDE6_AVAILABLE:
        print(
            "PySide6 is not installed in this environment.\n"
            "To launch the anti-aliased per-pixel alpha prototype, install it via:\n"
            "    pip install PySide6\n"
            "and re-run: python -m ui.qt_renderer"
        )
        return 1

    app = QApplication(sys.argv)
    window = QtMochiWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
