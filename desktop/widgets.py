"""Reusable Qt6 widgets and theme stylesheet for KCD2 Language Journal Desktop."""
from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QIcon, QPainter, QPen, QPixmap, QPolygon
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QPushButton,
    QSizePolicy,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))

DARK_QSS = """
QMainWindow, QWidget { background-color: #14110c; color: #f6ebd4; font-family: 'Segoe UI'; font-size: 14px; }
QTabWidget::pane { border: 1px solid #5c4b2d; background: #18140f; }
QTabBar::tab { background: #262018; color: #dcd0b8; padding: 8px 16px; border: 1px solid #52432b; margin-right: 2px; font-weight: 600; }
QTabBar::tab:selected { background: #5a431b; color: #fff8df; border-color: #f5d97e; font-weight: bold; }
QListWidget, QTextEdit, QLineEdit, QComboBox, QSpinBox {
    background-color: #1c1711; color: #fff6e0; border: 1px solid #635133; border-radius: 4px; padding: 5px;
}
QListWidget::item { padding: 7px; border-bottom: 1px solid #2e2618; }
QListWidget::item:selected { background-color: #54401c; color: #ffffff; font-weight: 600; }
QPushButton { background-color: #2e2618; color: #ffe699; border: 1px solid #856d3d; border-radius: 4px; padding: 6px 12px; font-weight: 600; }
QPushButton:hover { background-color: #453720; border-color: #f5d97e; }
QPushButton:checked { background-color: #6b5222; color: #ffffff; border-color: #ffe699; }
QPushButton:disabled { background-color: #1b1711; color: #6c6252; border-color: #3a3122; }
QSlider::groove:horizontal { height: 6px; background: #2b2419; border-radius: 3px; }
QSlider::handle:horizontal { background: #f5d97e; width: 14px; margin: -4px 0; border-radius: 7px; }
"""


class FlowLayout(QLayout):
    """Responsive layout that wraps child items onto new lines when horizontal space is tight."""

    def __init__(self, parent: QWidget | None = None, margin: int = 0, h_spacing: int = 6, v_spacing: int = 4) -> None:
        super().__init__(parent)
        self._items: list = []
        self._h_space = h_spacing
        self._v_space = v_spacing
        self.setContentsMargins(margin, margin, margin, margin)

    def addItem(self, item) -> None:
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int):
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def takeAt(self, index: int):
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None

    def expandingDirections(self) -> Qt.Orientation:
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._do_layout(QRect(0, 0, width, 0), test_only=True)

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._do_layout(rect, test_only=False)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        size = QSize()
        for item in self._items:
            w = item.widget()
            if w is not None and w.isHidden():
                continue
            size = size.expandedTo(item.minimumSize())
        m = self.contentsMargins()
        size += QSize(m.left() + m.right(), m.top() + m.bottom())
        return size

    def _do_layout(self, rect: QRect, *, test_only: bool) -> int:
        m = self.contentsMargins()
        effective = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        x = effective.x()
        y = effective.y()
        line_height = 0

        for item in self._items:
            w = item.widget()
            if w is not None and w.isHidden():
                continue
            hint = item.sizeHint()
            next_x = x + hint.width() + self._h_space
            if next_x - self._h_space > effective.right() + 1 and line_height > 0:
                x = effective.x()
                y = y + line_height + self._v_space
                next_x = x + hint.width() + self._h_space
                line_height = 0
            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), hint))
            x = next_x
            line_height = max(line_height, hint.height())

        return y + line_height - rect.y() + m.bottom()


class ABTimelineSlider(QWidget):
    """Interactive audio timeline with draggable A/B loop markers and zero overflow."""

    seek_started = Signal()
    seek_finished = Signal(float)
    ab_changed = Signal(float, float, bool)  # a_s, b_s, is_final

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(34)
        self.setMinimumWidth(220)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMouseTracking(True)
        self._value = 0
        self._maximum = 1000
        self._duration_s = 0.0
        self._ab_start_s = 0.0
        self._ab_end_s = 0.0
        self._ab_loop = False
        self._drag_mode: str | None = None  # 'a' | 'b' | 'seek' | None
        self._pad_x = 12

    def value(self) -> int:
        return self._value

    def setRange(self, _min: int, max_val: int) -> None:  # noqa: N802
        self._maximum = max(1, int(max_val))
        self.update()

    def setValue(self, val: int) -> None:  # noqa: N802
        self._value = max(0, min(self._maximum, int(val)))
        self.update()

    def set_state(self, duration_s: float, ab_start_s: float, ab_end_s: float, ab_loop: bool) -> None:
        self._duration_s = max(0.0, float(duration_s))
        self._ab_start_s = max(0.0, float(ab_start_s))
        self._ab_end_s = max(0.0, float(ab_end_s))
        self._ab_loop = bool(ab_loop)
        self.update()

    def _track_rect(self) -> QRect:
        w = max(20, self.width() - 2 * self._pad_x)
        cy = self.height() // 2 + 3
        return QRect(self._pad_x, cy - 3, w, 6)

    def _sec_to_x(self, sec: float) -> int:
        tr = self._track_rect()
        if self._duration_s <= 0:
            return tr.left()
        ratio = max(0.0, min(1.0, sec / self._duration_s))
        return int(round(tr.left() + ratio * tr.width()))

    def _x_to_ratio(self, x: int) -> float:
        tr = self._track_rect()
        if tr.width() <= 0:
            return 0.0
        return max(0.0, min(1.0, (x - tr.left()) / tr.width()))

    def _x_to_sec(self, x: int) -> float:
        return round(self._x_to_ratio(x) * self._duration_s, 2)

    def _hit_test_marker(self, x: int) -> str:
        if self._duration_s > 0:
            has_a = self._ab_start_s > 0.0 or self._ab_end_s > 0.0 or self._ab_loop
            has_b = self._ab_end_s > 0.0 or self._ab_loop
            ax = self._sec_to_x(self._ab_start_s)
            bx = self._sec_to_x(self._ab_end_s)
            da = abs(x - ax) if has_a else 999
            db = abs(x - bx) if has_b else 999
            if da <= 9 and da <= db:
                return "a"
            if db <= 9:
                return "b"
        return "seek"

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton:
            return
        x = int(event.position().x())
        mode = self._hit_test_marker(x)
        self._drag_mode = mode
        if mode == "seek":
            self.seek_started.emit()
            self.setValue(int(round(self._x_to_ratio(x) * self._maximum)))
        else:
            self._update_ab_drag(x, is_final=False)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        x = int(event.position().x())
        if self._drag_mode is None:
            hit = self._hit_test_marker(x)
            self.setCursor(Qt.CursorShape.SizeHorCursor if hit in ("a", "b") else Qt.CursorShape.PointingHandCursor)
            return
        if self._drag_mode == "seek":
            self.setValue(int(round(self._x_to_ratio(x) * self._maximum)))
        else:
            self._update_ab_drag(x, is_final=False)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton or self._drag_mode is None:
            return
        x = int(event.position().x())
        mode = self._drag_mode
        self._drag_mode = None
        if mode == "seek":
            ratio = self._x_to_ratio(x)
            self.setValue(int(round(ratio * self._maximum)))
            self.seek_finished.emit(ratio)
        else:
            self._update_ab_drag(x, is_final=True)

    def _update_ab_drag(self, x: int, is_final: bool) -> None:
        if self._duration_s <= 0:
            return
        sec = self._x_to_sec(x)
        if self._drag_mode == "a":
            upper = (self._ab_end_s - 0.1) if self._ab_end_s > 0.1 else self._duration_s
            self._ab_start_s = max(0.0, min(upper, sec))
        elif self._drag_mode == "b":
            lower = min(self._duration_s, self._ab_start_s + 0.1)
            self._ab_end_s = max(lower, min(self._duration_s, sec))
        self.update()
        self.ab_changed.emit(self._ab_start_s, self._ab_end_s, is_final)

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        tr = self._track_rect()
        cy = tr.center().y()

        # Background track
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(QColor("#2b2419")))
        p.drawRoundedRect(tr, 3, 3)

        # Played progress fill
        ratio = self._value / self._maximum if self._maximum > 0 else 0.0
        fill_w = max(0, int(round(ratio * tr.width())))
        if fill_w > 0:
            p.setBrush(QBrush(QColor("#8c6d32")))
            p.drawRoundedRect(QRect(tr.left(), tr.top(), fill_w, tr.height()), 3, 3)

        # A-B highlight & draggable markers
        if self._duration_s > 0 and (self._ab_start_s > 0.0 or self._ab_end_s > 0.0 or self._ab_loop):
            ax = self._sec_to_x(self._ab_start_s)
            bx = self._sec_to_x(self._ab_end_s) if self._ab_end_s > self._ab_start_s else ax
            if bx > ax:
                ab_color = QColor(245, 217, 126, 120 if self._ab_loop else 65)
                p.setBrush(QBrush(ab_color))
                p.drawRect(QRect(ax, tr.top() - 2, bx - ax, tr.height() + 4))

            # Marker A (teal/green)
            p.setPen(QPen(QColor("#4fd1a5"), 2))
            p.drawLine(ax, tr.top() - 8, ax, tr.bottom() + 6)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(QColor("#4fd1a5")))
            p.drawPolygon(QPolygon([QPoint(ax - 5, tr.top() - 12), QPoint(ax + 5, tr.top() - 12), QPoint(ax, tr.top() - 6)]))

            # Marker B (orange/amber)
            if self._ab_end_s > 0.0 or self._ab_loop:
                p.setPen(QPen(QColor("#f0a860"), 2))
                p.drawLine(bx, tr.top() - 8, bx, tr.bottom() + 6)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(QColor("#f0a860")))
                p.drawPolygon(QPolygon([QPoint(bx - 5, tr.top() - 12), QPoint(bx + 5, tr.top() - 12), QPoint(bx, tr.top() - 6)]))

        # Playhead knob (strictly clamped inside track bounds)
        kx = int(round(tr.left() + ratio * tr.width()))
        p.setPen(QPen(QColor("#14110c"), 1.5))
        p.setBrush(QBrush(QColor("#f5d97e")))
        p.drawEllipse(QPoint(kx, cy), 6, 6)


def get_kcd_app_icon() -> QIcon:
    """Resolve the sword-and-shield icon both in source mode and inside PyInstaller bundles."""
    candidates = [
        Path(__file__).resolve().parent / "assets" / "kcd2_journal_icon.png",
        Path(__file__).resolve().parent / "assets" / "kcd2_journal.ico",
        ROOT / "desktop" / "assets" / "kcd2_journal_icon.png",
        ROOT / "desktop" / "assets" / "kcd2_journal.ico",
    ]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        mp = Path(meipass)
        candidates = [
            mp / "desktop" / "assets" / "kcd2_journal_icon.png",
            mp / "desktop" / "assets" / "kcd2_journal.ico",
            mp / "assets" / "kcd2_journal_icon.png",
            mp / "assets" / "kcd2_journal.ico",
        ] + candidates
    for p in candidates:
        if p.is_file():
            ic = QIcon(str(p))
            if not ic.isNull():
                return ic
    return QIcon()


class CrossedSwordsWidget(QWidget):
    """Centered KCD-style crossed swords emblem with golden side filigree lines."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(44)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w = self.width()
        cy = self.height() / 2.0
        cx = w / 2.0

        # Side golden divider lines
        line_pen = QPen(QColor("#6e562b"), 1)
        p.setPen(line_pen)
        p.drawLine(18, int(cy), int(cx - 32), int(cy))
        p.drawLine(int(cx + 32), int(cy), w - 18, int(cy))

        def _draw_sword(angle_deg: float) -> None:
            p.save()
            p.translate(cx, cy)
            p.rotate(angle_deg)
            # Blade (steel + gold center ridge)
            p.setPen(QPen(QColor("#d8c8a8"), 1.2))
            p.setBrush(QBrush(QColor("#b9c2cc")))
            blade = QPolygon([
                QPoint(0, -18),
                QPoint(3, -12),
                QPoint(2, 6),
                QPoint(-2, 6),
                QPoint(-3, -12),
            ])
            p.drawPolygon(blade)
            p.setPen(QPen(QColor("#f5d97e"), 1))
            p.drawLine(0, -16, 0, 5)
            # Crossguard (gold)
            p.setPen(QPen(QColor("#f5d97e"), 1.2))
            p.setBrush(QBrush(QColor("#c8a458")))
            p.drawRoundedRect(-8, 5, 16, 3, 1.5, 1.5)
            # Grip & pommel
            p.setBrush(QBrush(QColor("#5a3e1f")))
            p.drawRect(-2, 8, 4, 7)
            p.setBrush(QBrush(QColor("#f5d97e")))
            p.drawEllipse(QPoint(0, 17), 3, 3)
            p.restore()

        _draw_sword(-42.0)
        _draw_sword(42.0)


class KcdModalDialog(QDialog):
    """KCD-styled modal dialog with golden border, header icon, and centered crossed swords."""

    def __init__(
        self,
        parent: QWidget | None,
        title: str,
        message: str,
        buttons: list[tuple[str, str, bool]],
    ) -> None:
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setModal(True)
        self.setMinimumWidth(480)
        self.setMaximumWidth(600)
        self.chosen_id: str | None = None
        self._drag_pos: QPoint | None = None

        icon = get_kcd_app_icon()
        if not icon.isNull():
            self.setWindowIcon(icon)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        frame = QFrame()
        frame.setStyleSheet(
            "QFrame#kcdModalFrame { background-color: #17120c; border: 2px solid #c8a458; border-radius: 8px; }"
        )
        frame.setObjectName("kcdModalFrame")
        outer.addWidget(frame)

        lay = QVBoxLayout(frame)
        lay.setContentsMargins(0, 0, 0, 14)
        lay.setSpacing(10)

        # Header bar with sword-and-shield icon + golden title + close button
        hdr = QFrame()
        hdr.setStyleSheet(
            "QFrame { background-color: #261e13; border-top-left-radius: 6px; border-top-right-radius: 6px; "
            "border-bottom: 1px solid #7a6030; }"
        )
        hdr_lay = QHBoxLayout(hdr)
        hdr_lay.setContentsMargins(12, 8, 10, 8)
        hdr_lay.setSpacing(8)

        if not icon.isNull():
            ic_lbl = QLabel()
            ic_lbl.setPixmap(icon.pixmap(22, 22))
            ic_lbl.setStyleSheet("border: none; background: transparent;")
            hdr_lay.addWidget(ic_lbl)

        title_lbl = QLabel(title)
        title_lbl.setStyleSheet("color: #f5d97e; font-weight: bold; font-size: 15px; border: none; background: transparent;")
        hdr_lay.addWidget(title_lbl, 1)

        btn_x = QPushButton("✕")
        btn_x.setFixedSize(26, 26)
        btn_x.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        btn_x.setStyleSheet(
            "QPushButton { background: transparent; color: #c8b898; border: 1px solid transparent; border-radius: 4px; padding: 0; }"
            "QPushButton:hover { background-color: #4a1e1e; color: #ffffff; border-color: #a84848; }"
        )
        btn_x.clicked.connect(self.reject)
        hdr_lay.addWidget(btn_x)
        lay.addWidget(hdr)

        body_lbl = QLabel(message)
        body_lbl.setWordWrap(True)
        body_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        body_lbl.setStyleSheet("color: #f6ebd4; font-size: 14px; padding: 8px 18px 2px 18px; border: none;")
        lay.addWidget(body_lbl)

        # Crossed swords emblem centered below text
        lay.addWidget(CrossedSwordsWidget())

        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(18, 2, 18, 0)
        btn_row.setSpacing(10)
        btn_row.addStretch(1)
        for bid, blbl, is_primary in buttons:
            b = QPushButton(blbl)
            b.setMinimumWidth(120)
            if is_primary:
                b.setStyleSheet(
                    "QPushButton { background-color: #4f3b18; color: #fff4cc; border: 1px solid #e6c15c; padding: 6px 16px; font-weight: bold; }"
                    "QPushButton:hover { background-color: #6b5020; border-color: #ffe899; }"
                )
            else:
                b.setStyleSheet(
                    "QPushButton { background-color: #2a2216; color: #d8c8a8; border: 1px solid #6e5832; padding: 6px 16px; }"
                    "QPushButton:hover { background-color: #3a2f1e; border-color: #b59454; }"
                )
            b.clicked.connect(lambda _=False, _id=bid: self._choose(_id))
            btn_row.addWidget(b)
        btn_row.addStretch(1)
        lay.addLayout(btn_row)

    def _choose(self, bid: str) -> None:
        self.chosen_id = bid
        self.accept()

    def mousePressEvent(self, ev) -> None:
        if ev.button() == Qt.MouseButton.LeftButton and ev.position().y() <= 44:
            self._drag_pos = ev.globalPosition().toPoint() - self.frameGeometry().topLeft()
            ev.accept()
        else:
            super().mousePressEvent(ev)

    def mouseMoveEvent(self, ev) -> None:
        if self._drag_pos is not None and (ev.buttons() & Qt.MouseButton.LeftButton):
            self.move(ev.globalPosition().toPoint() - self._drag_pos)
            ev.accept()
        else:
            super().mouseMoveEvent(ev)

    def mouseReleaseEvent(self, ev) -> None:
        self._drag_pos = None
        super().mouseReleaseEvent(ev)


class ConvTreeWidget(QTreeWidget):
    """Two-level character -> timed-dialogues tree exposing QListWidget-compatible row helpers."""

    currentRowChanged = Signal(int)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setHeaderHidden(True)
        self._flat_items: list[QTreeWidgetItem] = []
        self._just_expanded_item: QTreeWidgetItem | None = None
        self.currentItemChanged.connect(self._emit_row_changed)
        self.itemClicked.connect(self._on_item_clicked)

    def _on_item_clicked(self, item: QTreeWidgetItem, _col: int = 0) -> None:
        if item is not None and item.childCount() > 0:
            if item.data(0, Qt.ItemDataRole.UserRole + 4) == "conv_hdr":
                self._just_expanded_item = None
                self.currentRowChanged.emit(self.currentRow())
                return
            if self._just_expanded_item is item:
                self._just_expanded_item = None
                return
            item.setExpanded(not item.isExpanded())
            if item.data(0, Qt.ItemDataRole.UserRole + 4) != "choice_summary":
                self.currentRowChanged.emit(self.currentRow())

    def clear(self) -> None:
        self._flat_items.clear()
        super().clear()

    def register_leaf(self, item: QTreeWidgetItem) -> int:
        idx = len(self._flat_items)
        self._flat_items.append(item)
        return idx

    def count(self) -> int:
        return len(self._flat_items)

    def item(self, row: int) -> QTreeWidgetItem | None:
        if 0 <= row < len(self._flat_items):
            return self._flat_items[row]
        return None

    def currentRow(self) -> int:  # noqa: N802
        cur = self.currentItem()
        if cur is None:
            return -1
        if cur in self._flat_items:
            return self._flat_items.index(cur)
        if cur.data(0, Qt.ItemDataRole.UserRole + 4) in ("choice_summary", "choice_slice"):
            p = cur.parent()
            while p is not None:
                if p in self._flat_items:
                    return self._flat_items.index(p)
                p = p.parent()
        if cur.childCount() > 0:
            ch0 = cur.child(0)
            if ch0 in self._flat_items:
                return self._flat_items.index(ch0)
        return -1

    def setCurrentRow(self, row: int) -> None:  # noqa: N802
        if 0 <= row < len(self._flat_items):
            it = self._flat_items[row]
            if it.parent() is not None:
                it.parent().setExpanded(True)
            self.setCurrentItem(it)

    def _emit_row_changed(self, current: QTreeWidgetItem | None, _prev=None) -> None:
        if current is not None and current.childCount() > 0 and not current.isExpanded():
            current.setExpanded(True)
            self._just_expanded_item = current
        else:
            self._just_expanded_item = None
        self.currentRowChanged.emit(self.currentRow())
