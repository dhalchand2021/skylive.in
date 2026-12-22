"""Desktop equivalents of FreefallClient/UI/Theme.swift in logical pixels."""

from PySide6.QtGui import QFont


class Theme:
    def __init__(self, dark: bool):
        self.surface = "#1d1f26" if dark else "#ffffff"
        self.card = "#15171c" if dark else "#f2f3f5"
        self.ink = "#f3f4f7" if dark else "#15171c"
        self.secondary = "#a4a9b5" if dark else "#5a606c"
        self.muted = "#6d7380" if dark else "#8c919c"
        self.edge = "#35373d" if dark else "#dcdee1"
        self.orange = "#ff7246" if dark else "#ff6233"
        self.tint = "#3b2623" if dark else "#f6e3de"
        self.hold = "#ffbb2e" if dark else "#f2a600"
        self.error = "#ff5577" if dark else "#e3365a"
        self.done = "#38c98b" if dark else "#1fa971"

    def status(self, label: str) -> str:
        if label in {"Ready", "Finished", "Done"}:
            return self.done
        if label in {"Paused", "Waiting for you", "Stopping"}:
            return self.hold
        if label in {"Failed", "Stopped"}:
            return self.error
        return self.orange


def font(size: int = 13, bold: bool = False, mono: bool = False) -> QFont:
    result = QFont("Cascadia Mono" if mono else "Segoe UI Variable Small")
    result.setPixelSize(size)
    result.setWeight(QFont.DemiBold if bold else QFont.Normal)
    if not mono:
        result.setLetterSpacing(QFont.AbsoluteSpacing, 0.12 if bold else 0.21)
    result.setStyleStrategy(QFont.NoSubpixelAntialias)
    result.setHintingPreference(QFont.PreferNoHinting)
    return result
