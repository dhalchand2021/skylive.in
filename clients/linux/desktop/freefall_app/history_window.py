"""History window: exact port of HistoryView.swift (780 x 520)."""

from __future__ import annotations

from datetime import datetime
from PyQt6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from .components import StepGlyph, format_duration, secondary_button
from .state import AppState, TaskRecord
from .theme import Palette, Radius, Typography, is_dark_mode


CLOCK_NAMES = ["See", "Send", "Think", "Act", "App", "Check"]


class HistoryWindow(QWidget):
    """Exact 780x520 History window with search, day groups, and 6-clock bars."""

    def __init__(self, state: AppState) -> None:
        super().__init__()
        self.state = state
        self.setWindowTitle("Freefall History")
        self.setFixedSize(780, 520)
        self._filtered: list[TaskRecord] = []
        self._build_ui()
        self.state.changed.connect(self._refresh_list)
        self._refresh_list()

    def _build_ui(self) -> None:
        dark = is_dark_mode()
        self.setStyleSheet(f"HistoryWindow {{ background: {Palette.surface.css(dark)}; }}")

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Sidebar (230px)
        side = QWidget()
        side.setFixedWidth(230)
        side.setStyleSheet(
            f"background: {Palette.surfaceSunken.css(dark)}; border-right: 1px solid {Palette.hairline.css(dark)};"
        )
        sl = QVBoxLayout(side)
        sl.setContentsMargins(10, 12, 10, 10)
        sl.setSpacing(8)

        self._search = QLineEdit()
        self._search.setPlaceholderText("Search tasks")
        self._search.setFixedHeight(28)
        self._search.setStyleSheet(
            f"QLineEdit {{ color: {Palette.ink.css(dark)}; background: {Palette.surface.css(dark)}; "
            f"border: 1px solid {Palette.hairline.css(dark)}; border-radius: 7px; padding: 0 8px; }}"
        )
        self._search.textChanged.connect(self._refresh_list)
        sl.addWidget(self._search)

        self._list = QListWidget()
        self._list.setStyleSheet(
            f"QListWidget {{ background: transparent; border: none; }}"
            f"QListWidget::item {{ padding: 6px 8px; border-radius: 7px; color: {Palette.ink.css(dark)}; }}"
            f"QListWidget::item:selected {{ background: {Palette.canopySoft.css(dark)}; }}"
        )
        self._list.currentRowChanged.connect(self._show_selected)
        sl.addWidget(self._list, 1)
        root.addWidget(side)

        # Detail
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._detail = QWidget()
        self._detail_lay = QVBoxLayout(self._detail)
        self._detail_lay.setContentsMargins(20, 20, 20, 20)
        self._detail_lay.setSpacing(14)
        scroll.setWidget(self._detail)
        root.addWidget(scroll, 1)

    def _refresh_list(self) -> None:
        term = self._search.text().strip().lower()
        self._filtered = [t for t in self.state.tasks if not term or term in t.title.lower()]
        self._list.clear()
        for t in self._filtered:
            dt = datetime.fromtimestamp(t.started).strftime("%H:%M")
            it = QListWidgetItem(f"{t.title}\n{dt} · {format_duration(t.duration)}")
            self._list.addItem(it)
        if self._filtered:
            self._list.setCurrentRow(0)
        else:
            self._show_selected(-1)

    def _show_selected(self, row: int) -> None:
        dark = is_dark_mode()
        while self._detail_lay.count():
            it = self._detail_lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
            elif it.layout():
                while it.layout().count():
                    c = it.layout().takeAt(0)
                    if c.widget():
                        c.widget().deleteLater()

        if row < 0 or row >= len(self._filtered):
            lbl = QLabel("No tasks yet" if not self._search.text().strip() else "No tasks match your search")
            lbl.setFont(Typography.body())
            lbl.setStyleSheet(f"color: {Palette.ink2.css(dark)};")
            self._detail_lay.addWidget(lbl)
            self._detail_lay.addStretch(1)
            return

        t = self._filtered[row]
        title = QLabel(t.title)
        title.setFont(Typography.title())
        title.setStyleSheet(f"color: {Palette.ink.css(dark)};")
        self._detail_lay.addWidget(title)

        dt_str = datetime.fromtimestamp(t.started).strftime("%b %d %H:%M")
        meta = QLabel(f"{dt_str} · {t.mode.capitalize()} · {len(t.steps)} actions · {t.duration:.1f} s")
        meta.setFont(Typography.caption())
        meta.setStyleSheet(f"color: {Palette.ink2.css(dark)};")
        self._detail_lay.addWidget(meta)

        if t.notes:
            note_box = QLabel(" ".join(t.notes))
            note_box.setWordWrap(True)
            note_box.setFont(Typography.body())
            note_box.setStyleSheet(
                f"color: {Palette.ink2.css(dark)}; background: {Palette.surfaceSunken.css(dark)}; "
                f"padding: 12px; border-radius: {Radius.card}px;"
            )
            self._detail_lay.addWidget(note_box)

        # 6-clock legend
        colors = [
            Palette.ink3.css(dark),
            Palette.ink3.css(dark),
            Palette.canopy.css(dark),
            Palette.canopyHi.css(dark),
            Palette.sky.css(dark),
            Palette.sky.css(dark),
        ]
        leg = QHBoxLayout()
        leg.setSpacing(12)
        for name, col in zip(CLOCK_NAMES, colors):
            dot = QLabel("■")
            dot.setStyleSheet(f"color: {col}; font-size: 10px;")
            lbl = QLabel(name)
            lbl.setFont(Typography.caption())
            lbl.setStyleSheet(f"color: {Palette.ink2.css(dark)};")
            leg.addWidget(dot)
            leg.addWidget(lbl)
        leg.addStretch(1)
        self._detail_lay.addLayout(leg)

        scale = max(1.0, max((s.total_ms for s in t.steps), default=1.0))
        for idx, s in enumerate(t.steps, start=1):
            r = QHBoxLayout()
            r.setSpacing(10)
            nl = QLabel(str(idx))
            nl.setFont(Typography.mono())
            nl.setFixedWidth(18)
            nl.setStyleSheet(f"color: {Palette.ink3.css(dark)};")
            r.addWidget(nl)

            col_w = QVBoxLayout()
            col_w.setSpacing(2)
            l1 = QLabel(s.line)
            l1.setFont(Typography.mono())
            l1.setStyleSheet(f"color: {Palette.ink.css(dark)};")
            l2 = QLabel(s.text)
            l2.setFont(Typography.caption())
            l2.setStyleSheet(f"color: {Palette.ink3.css(dark)};")
            col_w.addWidget(l1)
            col_w.addWidget(l2)
            r.addLayout(col_w, 1)

            r.addWidget(StepGlyph("todo" if s.via in ("preview", "dry-run") else "done" if s.ok else "failed"))

            # Stacked bar
            bar_wrap = QWidget()
            bar_wrap.setFixedWidth(200)
            bl = QHBoxLayout(bar_wrap)
            bl.setContentsMargins(0, 0, 0, 0)
            bl.setSpacing(1)
            vals = [s.see or 0.0, s.send or 0.0, s.think or 0.0, s.act or 0.0, s.app or 0.0, s.check or 0.0]
            for v, col in zip(vals, colors):
                bw = int(max(0.0, v / scale * 190.0))
                if bw > 0:
                    seg = QFrame()
                    seg.setFixedSize(bw, 8)
                    seg.setStyleSheet(f"background: {col}; border-radius: 2px;")
                    bl.addWidget(seg)
            bl.addStretch(1)
            r.addWidget(bar_wrap)

            tot = QLabel(f"{s.total_ms / 1000:.2f} s")
            tot.setFont(Typography.mono())
            tot.setStyleSheet(f"color: {Palette.ink3.css(dark)};")
            r.addWidget(tot)
            self._detail_lay.addLayout(r)

        btns = QHBoxLayout()
        btns.setSpacing(8)
        rep = secondary_button("Replay in Dry-run")
        rep.clicked.connect(lambda: self.state.ask(t.title))
        btns.addWidget(rep)
        cp = secondary_button("Copy log")
        cp.clicked.connect(lambda: self._copy_log(t))
        btns.addWidget(cp)
        btns.addStretch(1)
        self._detail_lay.addLayout(btns)
        self._detail_lay.addStretch(1)

    @staticmethod
    def _copy_log(t: TaskRecord) -> None:
        cb = QApplication.clipboard()
        if cb:
            log = "\n".join(f"{s.line}\t{s.total_ms / 1000:.2f} s" for s in t.steps)
            cb.setText(log)
