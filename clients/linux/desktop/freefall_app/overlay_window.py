"""Full-screen transparent overlay window: exact port of Overlay.swift, BuddyViews.swift, DrawLayer.swift."""

from __future__ import annotations

import math
from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetricsF,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QTransform,
)
from PyQt6.QtWidgets import QApplication, QWidget

from .buddy_model import BuddyModel
from .draw_model import DrawItem, DrawingStore
from .theme import BuddyConfig, BuddyState, Palette, Radius, Typography, is_dark_mode
from .x11_native import get_pointer_pos, set_click_through_regions


def build_drop_path(size: float = 28.0) -> QPainterPath:
    """Exact port of DropShape in BuddyViews.swift: circle r=9 at (16,16), tangent tip at (3,3)."""
    k = size / 28.0
    path = QPainterPath()
    path.moveTo(3.0 * k, 3.0 * k)
    path.lineTo(18.43 * k, 7.34 * k)
    # Center (16, 16), radius 9. In Qt, arcTo uses bounding rect and CCW positive degrees.
    # Start angle: atan2(7.34 - 16, 18.43 - 16) = atan2(-8.66, 2.43) = -74.33 deg (in screen Y-down)
    # End angle: atan2(18.43 - 16, 7.34 - 16) = atan2(2.43, -8.66) = +164.33 deg (in screen Y-down)
    # Sweep clockwise (in Y-down, clockwise from -74.33 to +164.33 is +238.66 deg, which in Qt CCW-positive is -238.66 deg).
    a0 = math.degrees(math.atan2(7.34 - 16.0, 18.43 - 16.0))
    a1 = math.degrees(math.atan2(18.43 - 16.0, 7.34 - 16.0))
    # Qt arcTo angles: 0 is 3 o'clock, positive is CCW (upwards in screen coords)
    qt_start = -a0
    sweep = -((a1 - a0) % 360.0)
    rect = QRectF((16.0 - 9.0) * k, (16.0 - 9.0) * k, 18.0 * k, 18.0 * k)
    path.arcTo(rect, qt_start, sweep)
    path.closeSubpath()
    return path


def build_bubble_path(rect: QRectF, tail_on_left: bool) -> QPainterPath:
    """Exact port of BubbleShape in BuddyViews.swift."""
    tail = 8.0
    box = QRectF(
        rect.left() + tail if tail_on_left else rect.left(),
        rect.top(),
        rect.width() - tail,
        rect.height(),
    )
    r = min(float(Radius.bubble), box.height() / 2.0)
    p = QPainterPath()
    p.addRoundedRect(box, r, r)
    cy = rect.center().y()
    tail_path = QPainterPath()
    if tail_on_left:
        tail_path.moveTo(box.left() + 1.0, cy - 5.0)
        tail_path.quadTo(box.left() - 2.0, cy - 1.0, rect.left(), cy)
        tail_path.quadTo(box.left() - 2.0, cy + 1.0, box.left() + 1.0, cy + 5.0)
        tail_path.closeSubpath()
    else:
        tail_path.moveTo(box.right() - 1.0, cy - 5.0)
        tail_path.quadTo(box.right() + 2.0, cy - 1.0, rect.right(), cy)
        tail_path.quadTo(box.right() + 2.0, cy + 1.0, box.right() - 1.0, cy + 5.0)
        tail_path.closeSubpath()
    return p.united(tail_path)


class OverlayWindow(QWidget):
    """Full-screen transparent, click-through overlay stepped at 60 Hz."""

    def __init__(self, model: BuddyModel | None = None, drawing: DrawingStore | None = None) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
            | Qt.WindowType.WindowTransparentForInput,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setMouseTracking(True)

        self.model = model or BuddyModel(get_pointer_pos())
        self.drawing = drawing or DrawingStore()

        self._stop_btn_rect: QRectF | None = None
        self._cancel_btn_rect: QRectF | None = None
        self._now_btn_rect: QRectF | None = None
        self._pill_rect: QRectF | None = None
        self._last_shape_rects: list[tuple[int, int, int, int]] | None = None

        self._timer = QTimer(self)
        self._timer.setInterval(16)  # ~60 Hz
        self._timer.timeout.connect(self._step)

        self._fit_screen()

    def _fit_screen(self) -> None:
        app = QApplication.instance()
        if app and app.primaryScreen():
            geo = app.primaryScreen().virtualGeometry()
            self.setGeometry(geo)
        else:
            self.setGeometry(0, 0, 1920, 1080)

    def start(self) -> None:
        self._fit_screen()
        self.show()
        self._update_click_through([])
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()
        self.hide()

    def _update_click_through(self, rects: list[tuple[int, int, int, int]]) -> None:
        if rects != self._last_shape_rects:
            self._last_shape_rects = list(rects)
            set_click_through_regions(int(self.winId()), rects)

    def _step(self) -> None:
        px, py = get_pointer_pos()
        self.model.advance((px, py))
        t = self.model.pose.time
        self.drawing.tick(t)

        # Hover check for confirm pill & drawing close buttons
        if self._pill_rect is not None and self.model.confirm is not None:
            self.model.hover_confirm(self._pill_rect.contains(px, py))

        interactive: list[tuple[int, int, int, int]] = []
        if self._pill_rect is not None and (self.model.confirm is not None or self._stop_btn_rect is not None):
            r = self._pill_rect.adjusted(-2, -2, 2, 2)
            interactive.append((int(r.x()), int(r.y()), int(r.width()), int(r.height())))

        for it in self.drawing.items:
            if it.opacity(t) <= 0.3:
                continue
            if it.is_card:
                cf = self.drawing.card_frames.get(it.id)
                if cf:
                    interactive.append((int(cf.x()), int(cf.y()), int(cf.width()), int(cf.height())))
            else:
                cr = self.drawing.close_rect(it).adjusted(-3, -3, 3, 3)
                interactive.append((int(cr.x()), int(cr.y()), int(cr.width()), int(cr.height())))

        self._update_click_through(interactive)
        self.update()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        pt = event.position()
        if self._cancel_btn_rect and self._cancel_btn_rect.contains(pt):
            self.model.answer_confirm(False)
            return
        if self._now_btn_rect and self._now_btn_rect.contains(pt):
            self.model.answer_confirm(True)
            return
        if self._stop_btn_rect and self._stop_btn_rect.contains(pt):
            if self.model.on_stop:
                self.model.on_stop()
            return
        hit = self.drawing.hit_test(pt.x(), pt.y())
        if hit is not None:
            _, item_id = hit
            self.drawing.dismiss(item_id)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        dark = is_dark_mode()
        pose = self.model.pose
        t = pose.time
        ox, oy = float(self.x()), float(self.y())

        # 1. DrawOverlay items
        self._paint_drawings(p, ox, oy, t, dark)

        # 2. BuddyModel.ink (legacy/direct ink)
        self._paint_model_ink(p, ox, oy, t)

        # 3. Trail dots
        if pose.trail and not self.model.reduce_motion:
            for d in pose.trail:
                col = Palette.canopy.qcolor(dark)
                col.setAlphaF(d.alpha)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(col)
                lx, ly = d.point[0] - ox, d.point[1] - oy
                p.drawEllipse(QPointF(lx, ly), d.size / 2.0, d.size / 2.0)

        # 4. Click ripple
        if self.model.ripple is not None:
            rpt, rtime = self.model.ripple
            k = max(0.0, (t - rtime) / 0.6)
            col = Palette.canopy.qcolor(dark)
            col.setAlphaF(max(0.0, 0.7 * (1.0 - k)))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(col, 2.0))
            rad = 13.0 * (0.4 + 1.2 * k)
            p.drawEllipse(QPointF(rpt[0] - ox, rpt[1] - oy), rad, rad)

        # 5. Buddy, SpeechBubble, Pill
        self._pill_rect = None
        self._stop_btn_rect = None
        self._cancel_btn_rect = None
        self._now_btn_rect = None

        if self.model.visible:
            tip_x = pose.tip[0] - ox
            tip_y = pose.tip[1] - oy
            cx = tip_x + BuddyConfig.tipToCenter[0]
            cy = tip_y + BuddyConfig.tipToCenter[1]

            self._paint_buddy(p, tip_x, tip_y, pose, dark)

            if self.model.confirm is not None:
                self._paint_confirm_pill(p, cx, cy + BuddyConfig.pillGap + 15.0, t, dark)
            else:
                self._paint_progress(p, cx, cy, t)

    def _paint_progress(self, p, cx, cy, t):
        model = self.model
        label = model.progress_text(t)
        bubble = model.bubble
        content = bubble.text[: bubble.visible(t)] if bubble else ""
        if not label and not content:
            return
        p.save()
        font = Typography.bubble()
        font.setPixelSize(13)
        p.setFont(font)
        fm = QFontMetricsF(font)
        lines = []
        remaining = " ".join(content.split())
        while remaining and len(lines) < 3:
            if len(lines) == 2 or fm.horizontalAdvance(remaining) <= 248:
                lines.append(fm.elidedText(remaining, Qt.TextElideMode.ElideRight, 248))
                break
            n = 1
            while n < len(remaining) and fm.horizontalAdvance(remaining[: n + 1]) <= 248:
                n += 1
            cut = remaining.rfind(" ", 0, n + 1)
            n = cut if cut > 0 else n
            lines.append(remaining[:n])
            remaining = remaining[n:].strip()
        active = bool(label) and model.state not in (BuddyState.DONE, BuddyState.ERROR)
        width = max(
            220, min(286, max([fm.horizontalAdvance(label) + 74] + [fm.horizontalAdvance(line) + 32 for line in lines]))
        )
        height = (40 if label else 18) + 18 * len(lines) + (7 if label and lines else 0)
        x = cx + 20 if cx + width + 24 <= self.width() else cx - width - 20
        x = max(4, min(x, self.width() - width - 4))
        y = max(4, min(cy - height / 2, self.height() - height - 4))
        rect = QRectF(x, y, width, height)
        p.setPen(QPen(QColor(255, 255, 255, 50), 1.3))
        p.setBrush(QColor(31, 31, 34, 225))
        p.drawRoundedRect(rect, 17, 17)
        align = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
        if label:
            p.setPen(Qt.PenStyle.NoPen)
            color = model.state.dot_color(True)
            if active and not model.reduce_motion:
                color.setAlphaF(0.72 + 0.27 * math.sin(t * 5))
            p.setBrush(color)
            p.drawEllipse(QPointF(x + 16, y + 20), 3.5, 3.5)
            p.setPen(QColor("#e1e1e5"))
            p.drawText(
                QRectF(x + 28, y, width - 65, 40), align, fm.elidedText(label, Qt.TextElideMode.ElideRight, width - 66)
            )
            if active:
                btn = QRectF(rect.right() - 30, y + 10, 20, 20)
                self._stop_btn_rect = self._pill_rect = btn
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(255, 255, 255, 30))
                p.drawEllipse(btn)
                p.setBrush(QColor("#eeeeef"))
                p.drawRoundedRect(btn.adjusted(6, 6, -6, -6), 1.5, 1.5)
        p.setPen(QColor("#c4c6d0" if bubble and bubble.style == "transcript" else "#fafafa"))
        for i, line in enumerate(lines):
            p.drawText(QRectF(x + 16, y + (36 if label else 9) + 18 * i, width - 30, 18), align, line)
        p.restore()

    def _paint_buddy(self, p: QPainter, tip_x: float, tip_y: float, pose, dark: bool) -> None:
        t = pose.time
        s = self.model.state
        p.save()

        # Position Drop so tip (3,3) sits at (tip_x + shake, tip_y)
        base_x = tip_x - 3.0 + pose.shake
        base_y = tip_y - 3.0 - 1.5 * pose.breath

        # Transform around body center (16, 16) in 28x28 box
        total_scale = pose.scale * (1.0 + 0.035 * pose.breath)
        tr = QTransform()
        tr.translate(base_x + 16.0, base_y + 16.0)
        tr.rotate(pose.tilt)
        tr.scale(total_scale, total_scale)
        tr.translate(-16.0, -16.0)
        p.setTransform(tr, True)

        # Listening mic rings
        if s == BuddyState.LISTENING:
            lv = self.model.mic_level
            ring_col = Palette.canopy.qcolor(dark)
            ring_col.setAlphaF(0.55)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(ring_col, 1.6))
            r1 = 11.0 * (1.0 + lv * 0.9)
            p.drawEllipse(QPointF(16.0, 16.0), r1, r1)
            if not self.model.reduce_motion:
                ring_col2 = Palette.canopy.qcolor(dark)
                ring_col2.setAlphaF(0.22)
                p.setPen(QPen(ring_col2, 1.2))
                r2 = 11.0 * (1.3 + lv * 1.3)
                p.drawEllipse(QPointF(16.0, 16.0), r2, r2)

        # Done burst ring
        if self.model.burst_start is not None:
            b = t - self.model.burst_start
            if 0.0 <= b < 0.6:
                bc = Palette.landed.qcolor(dark)
                bc.setAlphaF(0.5 * (1.0 - b / 0.6))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(bc, 2.0))
                rb = 11.0 * (0.6 + 1.6 * (b / 0.6))
                p.drawEllipse(QPointF(16.0, 16.0), rb, rb)

        drop = build_drop_path(28.0)

        # Soft glow shadow behind DropShape
        glow_col = (
            Palette.hold.qcolor(dark)
            if s in (BuddyState.WAITING, BuddyState.PAUSED)
            else Palette.cutaway.qcolor(dark)
            if s == BuddyState.ERROR
            else Palette.canopy.qcolor(dark)
        )
        glow_col.setAlphaF(0.28)
        p.save()
        p.translate(0, 3)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(glow_col)
        p.drawPath(drop)
        p.restore()

        # Body gradient fill
        grad = QLinearGradient(0.0, 0.0, 28.0, 28.0)
        if s in (BuddyState.WAITING, BuddyState.PAUSED):
            cols = [Palette.hold.qcolor(dark), Palette.hold.qcolor(dark), Palette.holdDeep.qcolor(dark)]
        elif s == BuddyState.ERROR:
            cols = [Palette.cutaway.qcolor(dark), Palette.cutaway.qcolor(dark), Palette.cutaway.qcolor(dark)]
        else:
            cols = [Palette.canopyHi.qcolor(dark), Palette.canopy.qcolor(dark), Palette.canopyDeep.qcolor(dark)]
        grad.setColorAt(0.0, cols[0])
        grad.setColorAt(0.5, cols[1])
        grad.setColorAt(1.0, cols[2])
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(grad))
        p.drawPath(drop)

        # Thinking shimmer band clipped inside DropShape
        if s == BuddyState.THINKING and not self.model.reduce_motion:
            p.save()
            p.setClipPath(drop)
            phase = (t % 1.1) / 1.1
            sx = -24.0 + 48.0 * phase
            p.translate(14.0 + sx, 14.0)
            p.rotate(25.0)
            shimmer = QLinearGradient(-7.0, 0.0, 7.0, 0.0)
            shimmer.setColorAt(0.0, QColor(255, 255, 255, 0))
            shimmer.setColorAt(0.45, QColor(255, 255, 255, 200))
            sky_c = Palette.sky.qcolor(dark)
            sky_c.setAlphaF(0.5)
            shimmer.setColorAt(0.65, sky_c)
            shimmer.setColorAt(1.0, QColor(255, 255, 255, 0))
            p.fillRect(QRectF(-7.0, -24.0, 14.0, 48.0), QBrush(shimmer))
            p.restore()

        # Specular highlight ellipse 9x6 rotated -45 deg at (12.5, 12.5)
        p.save()
        p.translate(12.5, 12.5)
        p.rotate(-45.0)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, int(255 * 0.35)))
        p.drawEllipse(QPointF(0.0, 0.0), 4.5, 3.0)
        p.restore()

        # Crisp white border 1.6px
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, int(255 * 0.95)), 1.6))
        p.drawPath(drop)

        # Inner BuddyGlyph centered at (16, 16)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255))
        if s in (BuddyState.PAUSED, BuddyState.WAITING):
            p.drawRoundedRect(QRectF(16.0 - 3.3, 16.0 - 3.5, 2.2, 7.0), 0.8, 0.8)
            p.drawRoundedRect(QRectF(16.0 + 1.1, 16.0 - 3.5, 2.2, 7.0), 0.8, 0.8)
        elif s == BuddyState.ERROR:
            p.setPen(QColor(255, 255, 255))
            p.setFont(Typography.font(10, QFont.Weight.Black))
            p.drawText(QRectF(10.0, 10.0, 12.0, 12.0), Qt.AlignmentFlag.AlignCenter, "!")
        elif s == BuddyState.DONE:
            p.setPen(
                QPen(
                    QColor(255, 255, 255),
                    1.8,
                    Qt.PenStyle.SolidLine,
                    Qt.PenCapStyle.RoundCap,
                    Qt.PenJoinStyle.RoundJoin,
                )
            )
            p.drawLine(QPointF(12.8, 16.2), QPointF(15.0, 18.4))
            p.drawLine(QPointF(15.0, 18.4), QPointF(19.2, 13.6))

        p.restore()

    def _paint_bubble(self, p: QPainter, cx: float, cy: float, t: float, dark: bool) -> None:
        b = self.model.bubble
        if b is None:
            return
        alpha = b.opacity(t)
        if alpha <= 0.01:
            return
        shown = b.text[: b.visible(t)]
        if b.style == "transcript" and (t % 1.0) < 0.5:
            shown_draw = shown
            cursor = True
        else:
            shown_draw = shown
            cursor = False

        font = Typography.bubble()
        fm = QFontMetricsF(font)
        max_text_w = 216.0
        text_rect = fm.boundingRect(QRectF(0, 0, max_text_w, 120), Qt.TextFlag.TextWordWrap, shown_draw or " ")
        bw = min(240.0, max(44.0, text_rect.width() + 32.0))
        bh = min(120.0, max(34.0, text_rect.height() + 18.0))

        flip = (cx + 24.0 + 240.0) > self.width()
        bx = (cx - 16.0 - bw) if flip else (cx + 16.0)
        by = cy - bh / 2.0 - 4.0 * (1.0 - alpha)

        rect = QRectF(bx, by, bw, bh)
        path = build_bubble_path(rect, tail_on_left=not flip)

        p.save()
        p.setOpacity(alpha)
        # Shadow
        p.save()
        p.translate(0, 4)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 36))
        p.drawPath(path)
        p.restore()

        bg = Palette.materialTint.qcolor(dark)
        bg.setAlphaF(0.92)
        p.setBrush(bg)
        p.setPen(QPen(Palette.hairline.qcolor(dark), 0.75))
        p.drawPath(path)

        p.setFont(font)
        p.setPen(Palette.ink2.qcolor(dark) if b.style == "transcript" else Palette.ink.qcolor(dark))
        pad_left = 12.0 + (8.0 if not flip else 0.0)
        tr = QRectF(bx + pad_left, by + 9.0, bw - 20.0, bh - 18.0)
        p.drawText(tr, Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignVCenter, shown_draw)
        if cursor:
            w_line = min(tr.width(), fm.horizontalAdvance(shown_draw))
            p.fillRect(QRectF(tr.left() + w_line + 2.0, tr.center().y() - 7.5, 1.5, 15.0), Palette.canopy.qcolor(dark))
        p.restore()

    def _paint_floating_capsule(self, p: QPainter, rect: QRectF, dark: bool) -> None:
        # Soft drop shadow
        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 36))
        p.drawRoundedRect(rect.translated(0, 5), rect.height() / 2.0, rect.height() / 2.0)
        p.setBrush(QColor(0, 0, 0, 22))
        p.drawRoundedRect(rect.translated(0, 1), rect.height() / 2.0, rect.height() / 2.0)
        p.restore()

        bg = Palette.materialTint.qcolor(dark)
        bg.setAlphaF(0.92)
        p.setBrush(bg)
        p.setPen(QPen(Palette.hairline.qcolor(dark), 0.75))
        p.drawRoundedRect(rect, rect.height() / 2.0, rect.height() / 2.0)

    def _paint_label_pill(self, p: QPainter, cx: float, cy: float, t: float, dark: bool) -> None:
        s = self.model.state
        txt = self.model.label_text
        font = Typography.label()
        fm = QFontMetricsF(font)
        tw = fm.horizontalAdvance(txt)
        w = 10.0 + 6.0 + 7.0 + tw + 7.0 + 18.0 + 4.0
        h = 26.0
        rect = QRectF(cx - w / 2.0, cy - h / 2.0, w, h)
        self._pill_rect = rect

        self._paint_floating_capsule(p, rect, dark)

        # Dot
        dot_col = s.dot_color(dark)
        if s == BuddyState.LISTENING:
            dot_col.setAlphaF(0.55 + 0.45 * math.cos(2.0 * math.pi * t / 1.2))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(dot_col)
        p.drawEllipse(QPointF(rect.left() + 13.0, rect.center().y()), 3.0, 3.0)

        # Label text (with thinking shimmer)
        p.setFont(font)
        p.setPen(Palette.ink.qcolor(dark))
        text_rect = QRectF(rect.left() + 23.0, rect.top(), tw + 2.0, h)
        p.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, txt)

        # Stop button (18x18 circle + 7x7 square)
        btn = QRectF(rect.right() - 22.0, rect.center().y() - 9.0, 18.0, 18.0)
        self._stop_btn_rect = btn
        btn_bg = Palette.ink.qcolor(dark)
        btn_bg.setAlphaF(0.10)
        p.setBrush(btn_bg)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(btn)
        p.setBrush(Palette.ink.qcolor(dark))
        p.drawRoundedRect(QRectF(btn.center().x() - 3.5, btn.center().y() - 3.5, 7.0, 7.0), 1.5, 1.5)

    def _paint_confirm_pill(self, p: QPainter, cx: float, cy: float, t: float, dark: bool) -> None:
        c = self.model.confirm
        if c is None:
            return
        rem = c.remaining(t)
        secs = int(math.ceil(rem))
        hovering = c.hover_start is not None

        font_lbl = Typography.label()
        font_call = Typography.callout()
        fm_lbl = QFontMetricsF(font_lbl)
        fm_call = QFontMetricsF(font_call)

        sum_w = min(220.0, fm_lbl.horizontalAdvance(c.summary))
        in_txt = f"in {secs} s"
        in_w = fm_call.horizontalAdvance(in_txt)
        cancel_w = fm_lbl.horizontalAdvance("Cancel") + 18.0
        now_w = fm_lbl.horizontalAdvance("Now") + 18.0

        w = 6 + 22 + 8 + sum_w + 8 + in_w + 8 + 1 + 8 + cancel_w + 6 + now_w + 6
        h = 34.0
        rect = QRectF(cx - w / 2.0, cy - h / 2.0, w, h)
        self._pill_rect = rect

        self._paint_floating_capsule(p, rect, dark)

        # Countdown ring 22x22
        x = rect.left() + 6.0
        ring_r = QRectF(x, rect.center().y() - 11.0, 22.0, 22.0)
        track = Palette.hold.qcolor(dark) if hovering else Palette.ink.qcolor(dark)
        track.setAlphaF(0.20 if hovering else 0.12)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(track, 2.2))
        p.drawEllipse(ring_r)
        if c.total > 0:
            frac = max(0.0, min(1.0, rem / c.total))
            p.setPen(QPen(Palette.hold.qcolor(dark), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawArc(ring_r, 90 * 16, int(-360 * frac * 16))
        p.setFont(Typography.mono_strong())
        p.setPen(Palette.ink.qcolor(dark))
        p.drawText(ring_r, Qt.AlignmentFlag.AlignCenter, str(secs))

        x += 22.0 + 8.0
        p.setFont(font_lbl)
        p.drawText(QRectF(x, rect.top(), sum_w, h), Qt.AlignmentFlag.AlignVCenter, c.summary)
        x += sum_w + 8.0
        p.setFont(font_call)
        p.setPen(Palette.ink2.qcolor(dark))
        p.drawText(QRectF(x, rect.top(), in_w, h), Qt.AlignmentFlag.AlignVCenter, in_txt)
        x += in_w + 8.0

        # Divider
        p.fillRect(QRectF(x, rect.center().y() - 9.0, 0.75, 18.0), Palette.hairlineStrong.qcolor(dark))
        x += 9.0

        # Cancel button
        cancel_r = QRectF(x, rect.center().y() - 11.0, cancel_w, 22.0)
        self._cancel_btn_rect = cancel_r
        cbg = Palette.ink.qcolor(dark)
        cbg.setAlphaF(0.07)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(cbg)
        p.drawRoundedRect(cancel_r, 11.0, 11.0)
        p.setFont(font_lbl)
        p.setPen(Palette.ink.qcolor(dark))
        p.drawText(cancel_r, Qt.AlignmentFlag.AlignCenter, "Cancel")

        x += cancel_w + 6.0
        now_r = QRectF(x, rect.center().y() - 11.0, now_w, 22.0)
        self._now_btn_rect = now_r
        p.setPen(Palette.canopy.qcolor(dark))
        p.drawText(now_r, Qt.AlignmentFlag.AlignCenter, "Now")

    def _paint_drawings(self, p: QPainter, ox: float, oy: float, t: float, dark: bool) -> None:
        for it in self.drawing.items:
            op = it.opacity(t)
            if op <= 0.01:
                continue
            p.save()
            p.setOpacity(op)
            col = it.color
            if it.is_card:
                self._paint_draw_card(p, it, ox, oy, dark)
            elif it.shape == "step":
                ax, ay = it.anchor[0] - ox, it.anchor[1] - oy
                badge = QRectF(ax - 13.0, ay - 13.0, 26.0, 26.0)
                p.setPen(QPen(QColor(255, 255, 255, 230), 2.0))
                p.setBrush(col)
                p.drawEllipse(badge)
                p.setFont(Typography.label())
                p.setPen(QColor(255, 255, 255))
                p.drawText(badge, Qt.AlignmentFlag.AlignCenter, str(it.step or 1))
            elif it.shape == "label":
                self._paint_draw_label(p, it.text or "", it.anchor[0] - ox, it.anchor[1] - oy, col)
            elif it.shape == "text":
                ax, ay = it.anchor[0] - ox, it.anchor[1] - oy
                p.setFont(Typography.font(15, QFont.Weight.DemiBold))
                p.setPen(col)
                p.drawText(QRectF(ax - 150, ay - 20, 300, 40), Qt.AlignmentFlag.AlignCenter, it.text or "")
            else:
                path = it.build_path()
                if path is not None:
                    path.translate(-ox, -oy)
                    if it.shape == "highlight":
                        fill_c = QColor(col)
                        fill_c.setAlphaF(0.14)
                        p.fillPath(path, fill_c)
                    pen_c = QColor(col)
                    if it.shape == "marker":
                        pen_c.setAlphaF(0.38)
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    p.setPen(
                        QPen(
                            pen_c,
                            it.line_width,
                            Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap,
                            Qt.PenJoinStyle.RoundJoin,
                        )
                    )
                    p.drawPath(path)

                    if it.shape == "arrow" and len(it.points) >= 2:
                        ctrl = it.arrow_control()
                        b = it.points[-1]
                        from_pt = ctrl if ctrl else it.points[0]
                        ang = math.atan2(b[1] - from_pt[1], b[0] - from_pt[0])
                        head = 14.0
                        spread = math.pi / 7.0
                        tip = QPainterPath()
                        tip.moveTo(b[0] - ox, b[1] - oy)
                        tip.lineTo(b[0] - ox - math.cos(ang - spread) * head, b[1] - oy - math.sin(ang - spread) * head)
                        tip.lineTo(b[0] - ox - math.cos(ang + spread) * head, b[1] - oy - math.sin(ang + spread) * head)
                        tip.closeSubpath()
                        p.fillPath(tip, col)
            p.restore()

    def _paint_draw_label(self, p: QPainter, text: str, ax: float, ay: float, col: QColor) -> None:
        if not text:
            return
        font = Typography.font(12.5, QFont.Weight.DemiBold)
        fm = QFontMetricsF(font)
        tw = min(280.0, fm.horizontalAdvance(text))
        w = tw + 20.0 + 18.0
        h = 24.0
        box = QRectF(ax - w / 2.0, ay, w, h)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(col)
        p.drawRoundedRect(box, h / 2.0, h / 2.0)
        # Freefall "F" mark disc
        disc = QRectF(box.left() + 6.0, box.center().y() - 7.0, 14.0, 14.0)
        p.setBrush(QColor(255, 255, 255, 235))
        p.drawEllipse(disc)
        p.setPen(col)
        p.setFont(Typography.font(9, QFont.Weight.Bold))
        p.drawText(disc, Qt.AlignmentFlag.AlignCenter, "F")
        p.setPen(QColor(255, 255, 255))
        p.setFont(font)
        p.drawText(QRectF(box.left() + 24.0, box.top(), w - 30.0, h), Qt.AlignmentFlag.AlignVCenter, text)

    def _paint_draw_card(self, p: QPainter, it: DrawItem, ox: float, oy: float, dark: bool) -> None:
        text = it.text or ""
        w = 360.0 if it.shape == "answer" else 260.0
        font = Typography.body()
        fm = QFontMetricsF(font)
        br = fm.boundingRect(QRectF(0, 0, w - 28.0, 400.0), Qt.TextFlag.TextWordWrap, text)
        h = min(420.0, br.height() + 44.0)
        ax, ay = it.anchor[0] - ox, it.anchor[1] - oy
        if it.shape == "answer" and it.anchor == (0.0, 0.0):
            ax = (self.width() - w) / 2.0
            ay = 80.0
        rect = QRectF(
            max(12.0, min(self.width() - w - 12.0, ax)),
            max(12.0, min(self.height() - h - 12.0, ay)),
            w,
            h,
        )
        self.drawing.card_frames[it.id] = rect.translated(ox, oy)

        p.setPen(QPen(Palette.hairlineStrong.qcolor(dark), 1.0))
        p.setBrush(Palette.surface.qcolor(dark))
        p.drawRoundedRect(rect, Radius.card, Radius.card)

        p.setFont(Typography.caption())
        p.setPen(Palette.ink3.qcolor(dark))
        p.drawText(
            QRectF(rect.left() + 14.0, rect.top() + 8.0, w - 40.0, 18.0), Qt.AlignmentFlag.AlignVCenter, "Freefall"
        )

        p.setFont(font)
        p.setPen(Palette.ink.qcolor(dark))
        p.drawText(QRectF(rect.left() + 14.0, rect.top() + 28.0, w - 28.0, h - 38.0), Qt.TextFlag.TextWordWrap, text)

    def _paint_model_ink(self, p: QPainter, ox: float, oy: float, t: float) -> None:
        for ink in self.model.ink:
            op = ink.opacity(t)
            if op <= 0.01:
                continue
            p.save()
            p.setOpacity(op)
            r = ink.rect.translated(-ox, -oy)
            if ink.shape == "circle":
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(ink.color, 3.0))
                p.drawEllipse(r)
            elif ink.shape == "highlight":
                fill = QColor(ink.color)
                fill.setAlphaF(0.14)
                p.setBrush(fill)
                p.setPen(QPen(ink.color, 2.5))
                p.drawRoundedRect(r.adjusted(-3, -3, 3, 3), 6.0, 6.0)
            else:
                pen = QPen(ink.color, 2.0, Qt.PenStyle.DashLine)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(pen)
                p.drawRoundedRect(r, 6.0, 6.0)
            p.restore()
