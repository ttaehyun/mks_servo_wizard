"""
Custom QPainter Circular Angle Gauge Widget for MKS_Servo_Wizard.
Displays:
- 0~360° precision graduated bezel (12 o'clock = 0°)
- Bright Red primary needle for the active reference shaft (Output Joint or Motor Shaft)
- Cyan secondary dashed needle when Gear Ratio != 1.0 (showing raw Motor Shaft angle)
- Optional Green target angle marker on outer bezel
- Multi-turn angle, revolution count, and torque/stall halo status
"""

from __future__ import annotations

import math
from typing import Optional

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QConicalGradient,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PyQt6.QtWidgets import QSizePolicy, QWidget


class AngleDialWidget(QWidget):
    """High-DPI vector circular angle dial widget."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(195, 195)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        self._dark_mode: bool = True
        self._motor_deg: float = 0.0
        self._output_deg: float = 0.0
        self._gear_ratio: float = 1.0
        self._use_output_shaft: bool = True
        self._target_deg: Optional[float] = None
        self._enabled: bool = False
        self._stalled: bool = False
        self._online: bool = False

    def set_theme(self, dark: bool) -> None:
        self._dark_mode = dark
        self.update()

    def set_reference_mode(self, use_output_shaft: bool) -> None:
        self._use_output_shaft = use_output_shaft
        self.update()

    def set_target_angle(self, target_deg: Optional[float]) -> None:
        self._target_deg = target_deg
        self.update()

    def update_telemetry(
        self,
        motor_deg: float,
        output_deg: float,
        gear_ratio: float,
        enabled: bool,
        stalled: bool,
        online: bool = True,
    ) -> None:
        self._motor_deg = motor_deg
        self._output_deg = output_deg
        self._gear_ratio = max(0.001, gear_ratio)
        self._enabled = enabled
        self._stalled = stalled
        self._online = online
        self.update()

    @staticmethod
    def _deg_to_screen_rad(deg_12_cw: float) -> float:
        """Convert 0° at 12 o'clock (increasing clockwise visually) to math radians."""
        return math.radians(deg_12_cw - 90.0)

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        w = float(self.width())
        h = float(self.height())
        side = min(w, h)
        cx, cy = w * 0.5, h * 0.5
        outer_r = side * 0.46

        # Theme palette
        if self._dark_mode:
            bg_inner = QColor("#151B26")
            bg_outer = QColor("#0D1117")
            ring_base = QColor("#2D3748")
            tick_major = QColor("#E2E8F0")
            tick_minor = QColor("#64748B")
            label_col = QColor("#CBD5E1")
            sub_text = QColor("#94A3B8")
            hud_bg = QColor(15, 23, 42, 215)
            hud_border = QColor("#334155")
        else:
            bg_inner = QColor("#FFFFFF")
            bg_outer = QColor("#F1F5F9")
            ring_base = QColor("#CBD5E1")
            tick_major = QColor("#1E293B")
            tick_minor = QColor("#94A3B8")
            label_col = QColor("#334155")
            sub_text = QColor("#64748B")
            hud_bg = QColor(248, 250, 252, 230)
            hud_border = QColor("#CBD5E1")

        # Status halo color
        if not self._online:
            halo_col = QColor("#64748B")
        elif self._stalled:
            halo_col = QColor("#EF4444")
        elif self._enabled:
            halo_col = QColor("#10B981")
        else:
            halo_col = QColor("#3B82F6")

        # 1. Outer status ring & dial background
        halo_pen = QPen(halo_col, max(2.5, side * 0.014))
        painter.setPen(halo_pen)
        dial_grad = QRadialGradient(QPointF(cx, cy - outer_r * 0.25), outer_r * 1.25)
        dial_grad.setColorAt(0.0, bg_inner)
        dial_grad.setColorAt(1.0, bg_outer)
        painter.setBrush(QBrush(dial_grad))
        painter.drawEllipse(QPointF(cx, cy), outer_r, outer_r)

        # Inner track ring
        track_r = outer_r * 0.88
        painter.setPen(QPen(ring_base, max(1.5, side * 0.008)))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(QPointF(cx, cy), track_r, track_r)

        # Primary angle selection
        primary_deg = self._output_deg if self._use_output_shaft else self._motor_deg
        single_deg = primary_deg % 360.0
        turns = math.trunc(primary_deg / 360.0)

        # 2. Swept arc from 0° (12 o'clock) to current single_deg
        if self._online and abs(single_deg) > 0.2:
            arc_rect = QRectF(cx - track_r, cy - track_r, track_r * 2.0, track_r * 2.0)
            arc_col = QColor("#EF4444") if not self._stalled else QColor("#F97316")
            arc_col.setAlpha(150)
            arc_pen = QPen(arc_col, max(3.5, side * 0.018), Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap)
            painter.setPen(arc_pen)
            # Qt drawArc: 0 is 3 o'clock, positive is CCW, units in 1/16th deg
            start_angle_16 = 90 * 16
            span_angle_16 = int(-single_deg * 16)
            painter.drawArc(arc_rect, start_angle_16, span_angle_16)

        # 3. Degree ticks & labels (0° to 330°) — pixel-sized for DPI independence
        font_lbl = QFont("Segoe UI")
        font_lbl.setPixelSize(max(10, int(side * 0.044)))
        font_lbl.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font_lbl)

        for deg in range(0, 360, 5):
            rad = self._deg_to_screen_rad(float(deg))
            cos_a, sin_a = math.cos(rad), math.sin(rad)

            if deg % 30 == 0:
                r_out = outer_r * 0.86
                r_in = outer_r * 0.76
                is_cardinal = (deg % 90 == 0)
                pen_w = max(2.0, side * 0.009) if is_cardinal else max(1.4, side * 0.006)
                col = QColor("#EF4444") if deg == 0 else tick_major
                painter.setPen(QPen(col, pen_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                painter.drawLine(
                    QPointF(cx + cos_a * r_in, cy + sin_a * r_in),
                    QPointF(cx + cos_a * r_out, cy + sin_a * r_out),
                )

                # Degree text
                r_txt = outer_r * 0.64
                tx = cx + cos_a * r_txt
                ty = cy + sin_a * r_txt
                txt_rect = QRectF(tx - 22, ty - 11, 44, 22)
                painter.setPen(QColor("#EF4444") if deg == 0 else label_col)
                painter.drawText(txt_rect, Qt.AlignmentFlag.AlignCenter, f"{deg}°")
            elif deg % 10 == 0:
                r_out = outer_r * 0.86
                r_in = outer_r * 0.80
                painter.setPen(QPen(tick_minor, 1.2))
                painter.drawLine(
                    QPointF(cx + cos_a * r_in, cy + sin_a * r_in),
                    QPointF(cx + cos_a * r_out, cy + sin_a * r_out),
                )
            else:
                r_out = outer_r * 0.86
                r_in = outer_r * 0.825
                painter.setPen(QPen(tick_minor, 0.8))
                painter.drawLine(
                    QPointF(cx + cos_a * r_in, cy + sin_a * r_in),
                    QPointF(cx + cos_a * r_out, cy + sin_a * r_out),
                )

        # 4. Optional Target Angle Marker (Green triangle on outer track)
        if self._target_deg is not None:
            t_mod = self._target_deg % 360.0
            t_rad = self._deg_to_screen_rad(t_mod)
            tip_r = outer_r * 0.88
            base_r = outer_r * 0.96
            spread = 0.055
            p_tip = QPointF(cx + math.cos(t_rad) * tip_r, cy + math.sin(t_rad) * tip_r)
            p_l = QPointF(cx + math.cos(t_rad - spread) * base_r, cy + math.sin(t_rad - spread) * base_r)
            p_r = QPointF(cx + math.cos(t_rad + spread) * base_r, cy + math.sin(t_rad + spread) * base_r)
            tri = QPainterPath()
            tri.moveTo(p_tip)
            tri.lineTo(p_l)
            tri.lineTo(p_r)
            tri.closeSubpath()
            painter.setPen(QPen(QColor("#059669"), 1.0))
            painter.setBrush(QBrush(QColor("#10B981")))
            painter.drawPath(tri)

        # 5. Secondary Needle (Motor raw shaft when gear_ratio != 1.0)
        if abs(self._gear_ratio - 1.0) > 1e-3:
            sec_deg = (self._motor_deg if self._use_output_shaft else self._output_deg) % 360.0
            sec_rad = self._deg_to_screen_rad(sec_deg)
            sec_len = outer_r * 0.70
            sec_pen = QPen(QColor("#38BDF8"), max(1.8, side * 0.007), Qt.PenStyle.DashLine, Qt.PenCapStyle.RoundCap)
            painter.setPen(sec_pen)
            painter.drawLine(
                QPointF(cx, cy),
                QPointF(cx + math.cos(sec_rad) * sec_len, cy + math.sin(sec_rad) * sec_len),
            )

        # 6. Center HUD Readout Box (below center pivot, pixel-scaled for any DPI)
        hud_w = outer_r * 1.24
        hud_h = outer_r * 0.47
        hud_rect = QRectF(cx - hud_w * 0.5, cy + outer_r * 0.13, hud_w, hud_h)
        painter.setPen(QPen(hud_border, 1.0))
        painter.setBrush(QBrush(hud_bg))
        painter.drawRoundedRect(hud_rect, 8.0, 8.0)

        mode_title = "OUTPUT" if self._use_output_shaft else "MOTOR"
        f_small = QFont("Malgun Gothic")
        f_small.setPixelSize(max(9, int(hud_h * 0.22)))
        f_small.setWeight(QFont.Weight.DemiBold)

        f_val = QFont("Consolas")
        f_val.setPixelSize(max(12, int(hud_h * 0.34)))
        f_val.setWeight(QFont.Weight.Bold)

        painter.setFont(f_small)
        painter.setPen(sub_text)
        top_line = QRectF(hud_rect.left() + 4, hud_rect.top() + 2, hud_rect.width() - 8, hud_h * 0.30)
        painter.drawText(top_line, Qt.AlignmentFlag.AlignCenter, f"{mode_title}  |  1:{self._gear_ratio:g}")

        painter.setFont(f_val)
        painter.setPen(QColor("#F8FAFC") if self._dark_mode else QColor("#0F172A"))
        mid_line = QRectF(hud_rect.left() + 4, hud_rect.top() + hud_h * 0.28, hud_rect.width() - 8, hud_h * 0.42)
        painter.drawText(mid_line, Qt.AlignmentFlag.AlignCenter, f"{primary_deg:+.2f}°")

        painter.setFont(f_small)
        painter.setPen(QColor("#38BDF8") if self._dark_mode else QColor("#0284C7"))
        bot_line = QRectF(hud_rect.left() + 4, hud_rect.top() + hud_h * 0.68, hud_rect.width() - 8, hud_h * 0.29)
        other_txt = (
            f"Mot {self._motor_deg:+.1f}° | T{turns:+d}"
            if abs(self._gear_ratio - 1.0) > 1e-3
            else f"{single_deg:06.2f}° | T{turns:+d}"
        )
        painter.drawText(bot_line, Qt.AlignmentFlag.AlignCenter, other_txt)

        # 7. Primary Red Needle (drawn over HUD for realistic instrument feel)
        needle_rad = self._deg_to_screen_rad(single_deg)
        cos_n, sin_n = math.cos(needle_rad), math.sin(needle_rad)
        perp_x, perp_y = -sin_n, cos_n

        tip_len = outer_r * 0.82
        tail_len = outer_r * 0.16
        half_w = max(3.2, side * 0.015)

        p_tip = QPointF(cx + cos_n * tip_len, cy + sin_n * tip_len)
        p_left = QPointF(cx + perp_x * half_w, cy + perp_y * half_w)
        p_tail = QPointF(cx - cos_n * tail_len, cy - sin_n * tail_len)
        p_right = QPointF(cx - perp_x * half_w, cy - perp_y * half_w)

        needle_path = QPainterPath()
        needle_path.moveTo(p_tip)
        needle_path.lineTo(p_left)
        needle_path.lineTo(p_tail)
        needle_path.lineTo(p_right)
        needle_path.closeSubpath()

        needle_grad = QLinearGradient(p_tail, p_tip)
        needle_grad.setColorAt(0.0, QColor("#B91C1C"))
        needle_grad.setColorAt(0.5, QColor("#EF4444"))
        needle_grad.setColorAt(1.0, QColor("#FCA5A5"))

        painter.setPen(QPen(QColor("#7F1D1D"), 1.0))
        painter.setBrush(QBrush(needle_grad))
        painter.drawPath(needle_path)

        # Center hub cap
        cap_r = max(6.0, side * 0.032)
        cap_grad = QLinearGradient(cx - cap_r, cy - cap_r, cx + cap_r, cy + cap_r)
        cap_grad.setColorAt(0.0, QColor("#475569"))
        cap_grad.setColorAt(1.0, QColor("#1E293B"))
        painter.setPen(QPen(QColor("#EF4444"), 2.0))
        painter.setBrush(QBrush(cap_grad))
        painter.drawEllipse(QPointF(cx, cy), cap_r, cap_r)

        painter.end()
