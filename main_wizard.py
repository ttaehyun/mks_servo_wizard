"""
MKS_Servo_Wizard — Main PyQt6 Windows Debugging & Motion Test GUI
Dynamixel Wizard 2.0-inspired 3-column layout for Makerbase MKS SERVO42D / 57D (CAN V1.0.9).
"""

from __future__ import annotations

import json
import math
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from PyQt6.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QKeySequence, QShortcut, QTextCursor
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from dial_widget import AngleDialWidget
from mks_can_driver import (
    BOOL_OPTIONS,
    CAN_BITRATES,
    DIR_POLARITIES,
    EN_ACTIVE_LEVELS,
    ENCODER_CPR,
    HOLD_RATIOS,
    CanPacketLog,
    MksCanManager,
    MksProtocol,
    MotorState,
    RUN_STATUS_TEXT,
    WORK_MODES,
)

APP_DIR = (
    Path(sys.executable).resolve().parent
    if getattr(sys, "frozen", False)
    else Path(__file__).resolve().parent
)
CONFIG_PATH = APP_DIR / "wizard_config.json"


def default_custom_macros() -> List[Dict[str, Any]]:
    """Built-in starter macros (fully editable/deletable by user)."""
    return [
        {
            "name": "🔁 360° 연속 회전",
            "repeat": 0,
            "use_panel_speed": True,
            "steps": [
                {"action": "rel", "deg": 360.0, "rpm": 300, "acc": 10, "dwell": 0.05},
            ],
        },
        {
            "name": "↔ +180° ↔ -180° 자동 왕복",
            "repeat": 0,
            "use_panel_speed": True,
            "steps": [
                {"action": "abs", "deg": 180.0, "rpm": 300, "acc": 10, "dwell": 0.35},
                {"action": "abs", "deg": -180.0, "rpm": 300, "acc": 10, "dwell": 0.35},
            ],
        },
        {
            "name": "🎯 ±90° → 0° 복귀 (5회)",
            "repeat": 5,
            "use_panel_speed": False,
            "steps": [
                {"action": "abs", "deg": 90.0, "rpm": 300, "acc": 10, "dwell": 0.40},
                {"action": "abs", "deg": -90.0, "rpm": 300, "acc": 10, "dwell": 0.40},
                {"action": "abs", "deg": 0.0, "rpm": 200, "acc": 10, "dwell": 0.60},
            ],
        },
    ]


def summarize_macro_steps(macro: Dict[str, Any]) -> str:
    steps = macro.get("steps", [])
    if not steps:
        return "(스텝 없음)"
    parts: List[str] = []
    for st in steps[:4]:
        act = st.get("action", "abs")
        deg = float(st.get("deg", 0.0))
        dw = float(st.get("dwell", 0.0))
        if act == "abs":
            parts.append(f"Abs {deg:+.1f}°")
        elif act == "rel":
            parts.append(f"Rel {deg:+.1f}°")
        elif act == "zero":
            parts.append("Zero(0°)")
        elif act == "wait":
            parts.append(f"대기 {dw:.1f}s")
    if len(steps) > 4:
        parts.append(f"...외 {len(steps) - 4}개")
    return " → ".join(parts)


class MacroEditorDialog(QDialog):
    """Interactive dialog allowing users to create or edit multi-step motion macros."""

    ACTION_LABELS = [
        ("절대 위치 이동 (Abs, 0xF5)", "abs"),
        ("상대 위치 이동 (Rel, 0xF4)", "rel"),
        ("현재 위치 영점화 (Zero, 0x92)", "zero"),
        ("시간 대기 (Wait)", "wait"),
    ]

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        initial_macro: Optional[Dict[str, Any]] = None,
        default_rpm: int = 300,
        default_acc: int = 10,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("매크로 설정 / 스텝 편집")
        self.resize(720, 480)
        self._default_rpm = default_rpm
        self._default_acc = default_acc

        data = initial_macro or {
            "name": "새 커스텀 매크로",
            "repeat": 0,
            "use_panel_speed": False,
            "steps": [
                {"action": "abs", "deg": 90.0, "rpm": default_rpm, "acc": default_acc, "dwell": 0.50},
                {"action": "abs", "deg": 0.0, "rpm": default_rpm, "acc": default_acc, "dwell": 0.50},
            ],
        }

        lyt = QVBoxLayout(self)
        lyt.setSpacing(8)

        # Header settings
        top_grid = QGridLayout()
        top_grid.setSpacing(6)
        top_grid.addWidget(QLabel("매크로 이름:"), 0, 0)
        self.edt_name = QLineEdit(str(data.get("name", "새 매크로")))
        self.edt_name.setPlaceholderText("예: ±45° 왕복 테스트, 60° 인덱싱 회전...")
        top_grid.addWidget(self.edt_name, 0, 1, 1, 3)

        top_grid.addWidget(QLabel("반복 횟수:"), 1, 0)
        self.spn_repeat = QSpinBox()
        self.spn_repeat.setRange(0, 99999)
        self.spn_repeat.setSpecialValueText("무한 반복 (정지할 때까지)")
        self.spn_repeat.setSuffix(" 회")
        self.spn_repeat.setValue(int(data.get("repeat", 0)))
        top_grid.addWidget(self.spn_repeat, 1, 1)

        self.chk_panel_spd = QCheckBox("실행 시 우측 화면의 속도(RPM)/가감속(ACC) 값으로 덮어쓰기")
        self.chk_panel_spd.setChecked(bool(data.get("use_panel_speed", False)))
        top_grid.addWidget(self.chk_panel_spd, 1, 2, 1, 2)
        lyt.addLayout(top_grid)

        # Quick Template Generator Bar
        tpl_frame = QFrame()
        tpl_frame.setObjectName("MetricCard")
        tpl_row = QHBoxLayout(tpl_frame)
        tpl_row.setContentsMargins(8, 5, 8, 5)
        tpl_row.setSpacing(6)
        tpl_row.addWidget(QLabel("⚡ 빠른 자동 채우기 각도:"))
        self.spn_tpl_deg = QDoubleSpinBox()
        self.spn_tpl_deg.setDecimals(1)
        self.spn_tpl_deg.setRange(1.0, 36000.0)
        self.spn_tpl_deg.setValue(90.0)
        self.spn_tpl_deg.setSuffix(" °")
        tpl_row.addWidget(self.spn_tpl_deg)

        btn_tpl_recip = QPushButton("↔ ±각도 왕복 스텝 생성")
        btn_tpl_recip.clicked.connect(self._fill_reciprocate_template)
        tpl_row.addWidget(btn_tpl_recip)

        btn_tpl_cont = QPushButton("🔁 +각도 연속 스텝 생성")
        btn_tpl_cont.clicked.connect(self._fill_continuous_template)
        tpl_row.addWidget(btn_tpl_cont)
        tpl_row.addStretch(1)
        lyt.addWidget(tpl_frame)

        # Steps Table
        self.tbl_steps = QTableWidget(0, 5, self)
        self.tbl_steps.setHorizontalHeaderLabels([
            "동작 종류 (Action)", "목표/증분 각도 (°)", "속도 (RPM)", "가감속 (ACC)", "완료 후 대기 (초)"
        ])
        self.tbl_steps.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tbl_steps.verticalHeader().setDefaultSectionSize(34)
        hh = self.tbl_steps.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for c in (1, 2, 3, 4):
            hh.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        lyt.addWidget(self.tbl_steps, 1)

        # Step Manipulation Toolbar
        s_btns = QHBoxLayout()
        btn_add = QPushButton("➕ 스텝 추가")
        btn_add.clicked.connect(lambda: self._append_step_row())
        s_btns.addWidget(btn_add)

        btn_dup = QPushButton("📋 선택 스텝 복제")
        btn_dup.clicked.connect(self._duplicate_selected_step)
        s_btns.addWidget(btn_dup)

        btn_up = QPushButton("▲ 위로")
        btn_up.clicked.connect(lambda: self._move_selected_step(-1))
        s_btns.addWidget(btn_up)

        btn_dn = QPushButton("▼ 아래로")
        btn_dn.clicked.connect(lambda: self._move_selected_step(1))
        s_btns.addWidget(btn_dn)

        btn_del = QPushButton("🗑️ 선택 스텝 삭제")
        btn_del.clicked.connect(self._delete_selected_step)
        s_btns.addWidget(btn_del)
        s_btns.addStretch(1)
        lyt.addLayout(s_btns)

        # Save / Cancel
        btm = QHBoxLayout()
        btm.addStretch(1)
        btn_save = QPushButton("💾 매크로 저장")
        btn_save.setMinimumHeight(34)
        btn_save.setStyleSheet(
            "QPushButton { background-color: #2563EB; color: white; border: none; padding: 6px 18px; font-weight: bold; }"
            "QPushButton:hover { background-color: #1D4ED8; }"
        )
        btn_save.clicked.connect(self._on_accept)
        btn_cancel = QPushButton("취소")
        btn_cancel.setMinimumHeight(34)
        btn_cancel.clicked.connect(self.reject)
        btm.addWidget(btn_save)
        btm.addWidget(btn_cancel)
        lyt.addLayout(btm)

        for st in data.get("steps", []):
            self._append_step_row(st)

    def _append_step_row(self, step: Optional[Dict[str, Any]] = None) -> None:
        st = step or {
            "action": "abs",
            "deg": 0.0,
            "rpm": self._default_rpm,
            "acc": self._default_acc,
            "dwell": 0.30,
        }
        r = self.tbl_steps.rowCount()
        self.tbl_steps.insertRow(r)

        cmb_act = QComboBox()
        for lbl, key in self.ACTION_LABELS:
            cmb_act.addItem(lbl, key)
        idx = cmb_act.findData(st.get("action", "abs"))
        if idx >= 0:
            cmb_act.setCurrentIndex(idx)

        spn_deg = QDoubleSpinBox()
        spn_deg.setDecimals(2)
        spn_deg.setRange(-360000.0, 360000.0)
        spn_deg.setSingleStep(15.0)
        spn_deg.setSuffix(" °")
        spn_deg.setMinimumWidth(105)
        spn_deg.setValue(float(st.get("deg", 0.0)))

        spn_rpm = QSpinBox()
        spn_rpm.setRange(1, 3000)
        spn_rpm.setSingleStep(50)
        spn_rpm.setSuffix(" RPM")
        spn_rpm.setMinimumWidth(95)
        spn_rpm.setValue(int(st.get("rpm", self._default_rpm)))

        spn_acc = QSpinBox()
        spn_acc.setRange(0, 255)
        spn_acc.setSingleStep(5)
        spn_acc.setMinimumWidth(75)
        spn_acc.setValue(int(st.get("acc", self._default_acc)))

        spn_dwell = QDoubleSpinBox()
        spn_dwell.setDecimals(2)
        spn_dwell.setRange(0.0, 3600.0)
        spn_dwell.setSingleStep(0.1)
        spn_dwell.setSuffix(" s")
        spn_dwell.setMinimumWidth(85)
        spn_dwell.setValue(float(st.get("dwell", 0.30)))

        def _toggle_fields() -> None:
            act_k = cmb_act.currentData()
            is_move = act_k in ("abs", "rel")
            spn_deg.setEnabled(is_move)
            spn_rpm.setEnabled(is_move)
            spn_acc.setEnabled(is_move)

        cmb_act.currentIndexChanged.connect(lambda *_: _toggle_fields())
        _toggle_fields()

        self.tbl_steps.setCellWidget(r, 0, cmb_act)
        self.tbl_steps.setCellWidget(r, 1, spn_deg)
        self.tbl_steps.setCellWidget(r, 2, spn_rpm)
        self.tbl_steps.setCellWidget(r, 3, spn_acc)
        self.tbl_steps.setCellWidget(r, 4, spn_dwell)
        self.tbl_steps.selectRow(r)

    def _read_row_dict(self, r: int) -> Dict[str, Any]:
        cmb = self.tbl_steps.cellWidget(r, 0)
        s_deg = self.tbl_steps.cellWidget(r, 1)
        s_rpm = self.tbl_steps.cellWidget(r, 2)
        s_acc = self.tbl_steps.cellWidget(r, 3)
        s_dw = self.tbl_steps.cellWidget(r, 4)
        return {
            "action": cmb.currentData() if isinstance(cmb, QComboBox) else "abs",
            "deg": s_deg.value() if isinstance(s_deg, QDoubleSpinBox) else 0.0,
            "rpm": s_rpm.value() if isinstance(s_rpm, QSpinBox) else self._default_rpm,
            "acc": s_acc.value() if isinstance(s_acc, QSpinBox) else self._default_acc,
            "dwell": s_dw.value() if isinstance(s_dw, QDoubleSpinBox) else 0.2,
        }

    def _duplicate_selected_step(self) -> None:
        r = self.tbl_steps.currentRow()
        if r >= 0:
            self._append_step_row(self._read_row_dict(r))

    def _delete_selected_step(self) -> None:
        r = self.tbl_steps.currentRow()
        if r >= 0:
            self.tbl_steps.removeRow(r)

    def _move_selected_step(self, delta: int) -> None:
        r = self.tbl_steps.currentRow()
        nr = r + delta
        if r < 0 or nr < 0 or nr >= self.tbl_steps.rowCount():
            return
        all_rows = [self._read_row_dict(i) for i in range(self.tbl_steps.rowCount())]
        all_rows[r], all_rows[nr] = all_rows[nr], all_rows[r]
        self.tbl_steps.setRowCount(0)
        for st in all_rows:
            self._append_step_row(st)
        self.tbl_steps.selectRow(nr)

    def _fill_reciprocate_template(self) -> None:
        d = self.spn_tpl_deg.value()
        self.tbl_steps.setRowCount(0)
        self._append_step_row({"action": "abs", "deg": d, "rpm": self._default_rpm, "acc": self._default_acc, "dwell": 0.40})
        self._append_step_row({"action": "abs", "deg": -d, "rpm": self._default_rpm, "acc": self._default_acc, "dwell": 0.40})
        if self.edt_name.text().strip() in ("", "새 커스텀 매크로"):
            self.edt_name.setText(f"↔ ±{d:g}° 자동 왕복")

    def _fill_continuous_template(self) -> None:
        d = self.spn_tpl_deg.value()
        self.tbl_steps.setRowCount(0)
        self._append_step_row({"action": "rel", "deg": d, "rpm": self._default_rpm, "acc": self._default_acc, "dwell": 0.05})
        if self.edt_name.text().strip() in ("", "새 커스텀 매크로"):
            self.edt_name.setText(f"🔁 +{d:g}° 연속 회전")

    def _on_accept(self) -> None:
        if not self.edt_name.text().strip():
            QMessageBox.warning(self, "이름 필요", "매크로 이름을 입력해 주세요.")
            return
        if self.tbl_steps.rowCount() == 0:
            QMessageBox.warning(self, "스텝 없음", "최소 1개 이상의 동작 스텝을 추가해 주세요.")
            return
        self.accept()

    def get_macro_data(self) -> Dict[str, Any]:
        return {
            "name": self.edt_name.text().strip(),
            "repeat": self.spn_repeat.value(),
            "use_panel_speed": self.chk_panel_spd.isChecked(),
            "steps": [self._read_row_dict(i) for i in range(self.tbl_steps.rowCount())],
        }


# ---------------------------------------------------------------------------
# Background Thread Motion Macro Worker (Non-blocking UI)
# ---------------------------------------------------------------------------
class MotionMacroWorker(QThread):
    """Executes continuous 360°, ±180° reciprocation, or backlash test sequences in background."""

    sig_status = pyqtSignal(str)
    sig_target_changed = pyqtSignal(object)  # float or None
    sig_backlash_measured = pyqtSignal(float, float)  # (output_delta_deg, motor_delta_deg)
    sig_finished_clean = pyqtSignal(str)

    MODE_CONTINUOUS_360 = "continuous_360"
    MODE_RECIPROCATE_180 = "reciprocate_180"
    MODE_BACKLASH_HYSTERESIS = "backlash_hysteresis"
    MODE_BACKLASH_TORQUE_LOCK = "backlash_torque_lock"
    MODE_CUSTOM_SEQUENCE = "custom_sequence"

    def __init__(
        self,
        manager: MksCanManager,
        can_id: int,
        mode: str,
        speed_rpm: int,
        acc: int,
        use_output_shaft: bool = True,
        dwell_sec: float = 0.35,
        approach_deg: float = 15.0,
        probe_ma: int = 350,
        custom_macro: Optional[Dict[str, Any]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._mgr = manager
        self._can_id = can_id
        self._mode = mode
        self._speed_rpm = max(5, min(3000, speed_rpm))
        self._acc = max(0, min(255, acc))
        self._use_output_shaft = use_output_shaft
        self._dwell_sec = max(0.05, dwell_sec)
        self._approach_deg = max(0.2, abs(approach_deg))
        self._probe_ma = max(100, min(1500, probe_ma))
        self._custom_macro = custom_macro or {}
        self._stop_evt = threading.Event()

    def request_stop(self) -> None:
        self._stop_evt.set()

    def _wait_until_reached(self, target_counts: int, step_counts: int, step_rpm: Optional[int] = None) -> bool:
        """Wait until encoder is close to target_counts or stop is requested."""
        eff_rpm = max(5, step_rpm if step_rpm is not None else self._speed_rpm)
        # Arrival tolerance: ~2.5 deg on motor shaft (scaled minimally)
        tol_counts = max(80, int(ENCODER_CPR * (2.5 / 360.0)))
        est_revs = abs(step_counts) / float(ENCODER_CPR)
        est_sec = (est_revs / max(0.5, eff_rpm / 60.0)) + 3.5
        deadline = time.perf_counter() + max(3.0, est_sec)

        while not self._stop_evt.is_set():
            if not self._mgr.is_connected:
                return False
            snap = self._mgr.get_motor_snapshot(self._can_id)
            if snap is None:
                return False
            if snap.stalled:
                self.sig_status.emit("⚠️ 스톨(구속) 감지로 매크로가 자동 중지되었습니다.")
                return False
            if not snap.enabled:
                self.sig_status.emit("⚠️ 토크 OFF 상태로 인해 매크로가 중지되었습니다.")
                return False
            if abs(snap.encoder_counts - target_counts) <= tol_counts:
                return True
            if time.perf_counter() > deadline:
                # Proceed even if slightly outside tolerance after timeout
                return True
            self._stop_evt.wait(0.025)
        return False

    def run(self) -> None:
        snap = self._mgr.get_motor_snapshot(self._can_id)
        if snap is None:
            self.sig_finished_clean.emit("선택된 모터 정보가 없습니다.")
            return

        # Auto-enable torque if disabled
        if not snap.enabled:
            self._mgr.set_torque(self._can_id, True)
            self._stop_evt.wait(0.12)

        cycle = 0
        if self._mode == self.MODE_CONTINUOUS_360:
            base_snap = self._mgr.get_motor_snapshot(self._can_id)
            next_target_counts = base_snap.encoder_counts if base_snap else 0
            while not self._stop_evt.is_set():
                cycle += 1
                cur_snap = self._mgr.get_motor_snapshot(self._can_id)
                ratio = cur_snap.safe_gear_ratio if cur_snap else 1.0
                step_counts = MksProtocol.deg_to_counts(360.0, ratio, self._use_output_shaft)
                next_target_counts += step_counts
                target_deg_disp = MksProtocol.counts_to_deg(next_target_counts, ratio, self._use_output_shaft)
                self.sig_target_changed.emit(target_deg_disp)
                self.sig_status.emit(
                    f"🔁 [360° 연속 회전] #{cycle}회전 실행 중 (속도 {self._speed_rpm} RPM, 감속비 1:{ratio:g})"
                )
                self._mgr.send_raw(
                    self._can_id,
                    MksProtocol.cmd_move_abs_axis(self._can_id, self._speed_rpm, self._acc, next_target_counts),
                    f"Macro 360° Cycle #{cycle} -> {next_target_counts} cnt",
                )
                if not self._wait_until_reached(next_target_counts, step_counts):
                    break

        elif self._mode == self.MODE_RECIPROCATE_180:
            targets_deg = [180.0, -180.0]
            idx = 0
            while not self._stop_evt.is_set():
                t_deg = targets_deg[idx % 2]
                idx += 1
                if idx % 2 == 1:
                    cycle += 1
                cur_snap = self._mgr.get_motor_snapshot(self._can_id)
                ratio = cur_snap.safe_gear_ratio if cur_snap else 1.0
                cur_counts = cur_snap.encoder_counts if cur_snap else 0
                target_counts = MksProtocol.deg_to_counts(t_deg, ratio, self._use_output_shaft)

                self.sig_target_changed.emit(t_deg)
                self.sig_status.emit(
                    f"↔ [±180° 왕복 #{cycle}] 목표 {t_deg:+.0f}° 이동 중... (1:{ratio:g})"
                )
                self._mgr.move_absolute_deg(
                    self._can_id,
                    t_deg,
                    self._speed_rpm,
                    self._acc,
                    use_output_shaft=self._use_output_shaft,
                )
                if not self._wait_until_reached(target_counts, abs(target_counts - cur_counts)):
                    break
                if self._stop_evt.wait(self._dwell_sec):
                    break

        elif self._mode == self.MODE_BACKLASH_HYSTERESIS:
            # Bidirectional approach to 0° for dial-indicator / laser inspection
            while not self._stop_evt.is_set():
                cycle += 1
                cur_snap = self._mgr.get_motor_snapshot(self._can_id)
                ratio = cur_snap.safe_gear_ratio if cur_snap else 1.0

                # 1) Move to -approach_deg, then approach 0° from negative (+) direction
                neg_c = MksProtocol.deg_to_counts(-self._approach_deg, ratio, True)
                self.sig_target_changed.emit(-self._approach_deg)
                self.sig_status.emit(f"🎯 [왕복 검침 #{cycle}] -{self._approach_deg:.1f}° 후퇴 중...")
                self._mgr.move_absolute_deg(self._can_id, -self._approach_deg, self._speed_rpm, self._acc, True)
                if not self._wait_until_reached(neg_c, abs(neg_c)):
                    break
                if self._stop_evt.wait(0.25):
                    break

                self.sig_target_changed.emit(0.0)
                self.sig_status.emit(f"📏 [정방향(+) → 0° 도달] 게이지 눈금 A 확인! ({self._dwell_sec:.1f}초 대기)")
                self._mgr.move_absolute_deg(self._can_id, 0.0, max(10, self._speed_rpm // 2), self._acc, True)
                if not self._wait_until_reached(0, abs(neg_c)):
                    break
                if self._stop_evt.wait(self._dwell_sec):
                    break

                # 2) Move to +approach_deg, then approach 0° from positive (-) direction
                pos_c = MksProtocol.deg_to_counts(self._approach_deg, ratio, True)
                self.sig_target_changed.emit(self._approach_deg)
                self.sig_status.emit(f"🎯 [왕복 검침 #{cycle}] +{self._approach_deg:.1f}° 전진 중...")
                self._mgr.move_absolute_deg(self._can_id, self._approach_deg, self._speed_rpm, self._acc, True)
                if not self._wait_until_reached(pos_c, abs(pos_c)):
                    break
                if self._stop_evt.wait(0.25):
                    break

                self.sig_target_changed.emit(0.0)
                self.sig_status.emit(f"📏 [역방향(-) → 0° 도달] 게이지 눈금 B 확인! ({self._dwell_sec:.1f}초 대기)")
                self._mgr.move_absolute_deg(self._can_id, 0.0, max(10, self._speed_rpm // 2), self._acc, True)
                if not self._wait_until_reached(0, abs(pos_c)):
                    break
                if self._stop_evt.wait(self._dwell_sec):
                    break

        elif self._mode == self.MODE_BACKLASH_TORQUE_LOCK:
            # Locked-output gentle tooth-contact probe
            orig_ma = max(800, snap.working_current_ma)
            orig_stall = snap.stall_protect
            ratio = snap.safe_gear_ratio
            # Scale motor RPM with gear ratio so output probes at ~1.5 deg/s
            probe_rpm = max(10, min(150, int(round(ratio * 1.5))))
            stroke_out_deg = self._approach_deg  # e.g. 2.0 deg output max search window
            wait_move_sec = max(1.0, (stroke_out_deg * ratio / 360.0) / (probe_rpm / 60.0) + 0.6)
            try:
                if orig_stall:
                    self._mgr.set_u8_config(self._can_id, 0x88, 0x00, "Temp Disable Stall Protect")
                    self._stop_evt.wait(0.08)
                self._mgr.send_raw(
                    self._can_id,
                    MksProtocol.cmd_set_working_current(self._can_id, self._probe_ma, save=False),
                    f"Backlash Probe Current = {self._probe_ma} mA (RAM)",
                )
                self._stop_evt.wait(0.12)

                # Push + direction to contact right tooth flank
                self.sig_status.emit(
                    f"🤖 [1/2] +방향 치면 밀착 중 ({self._probe_ma} mA, 최대 +{stroke_out_deg:.1f}° 탐색)..."
                )
                self._mgr.move_relative_deg(self._can_id, stroke_out_deg, probe_rpm, 10, use_output_shaft=True)
                if self._stop_evt.wait(wait_move_sec):
                    return
                self._mgr.send_raw(self._can_id, MksProtocol.cmd_stop_axis(self._can_id, 30, 0xF4), "Stop +Probe")
                self._stop_evt.wait(0.30)
                s_pos = self._mgr.get_motor_snapshot(self._can_id)
                if s_pos is None:
                    return
                pos_mot_deg = s_pos.motor_deg
                pos_out_deg = s_pos.output_deg

                # Push - direction (2x stroke) to cross backlash gap and contact left tooth flank
                full_rev_stroke = stroke_out_deg * 2.0
                self.sig_status.emit(
                    f"🤖 [2/2] -방향 반대편 치면 밀착 중 ({self._probe_ma} mA, 최대 -{full_rev_stroke:.1f}° 탐색)..."
                )
                self._mgr.move_relative_deg(self._can_id, -full_rev_stroke, probe_rpm, 10, use_output_shaft=True)
                if self._stop_evt.wait(wait_move_sec * 1.8):
                    return
                self._mgr.send_raw(self._can_id, MksProtocol.cmd_stop_axis(self._can_id, 30, 0xF4), "Stop -Probe")
                self._stop_evt.wait(0.35)
                s_neg = self._mgr.get_motor_snapshot(self._can_id)
                if s_neg is None:
                    return

                out_diff = abs(pos_out_deg - s_neg.output_deg)
                mot_diff = abs(pos_mot_deg - s_neg.motor_deg)
                self.sig_target_changed.emit(None)

                # If output moved >= 90% of the entire reverse search window, output shaft was NOT locked!
                if out_diff >= full_rev_stroke * 0.90:
                    self.sig_finished_clean.emit(
                        f"⚠️ 출력축 회전 감지됨 ({out_diff:.2f}° 이동)! 출력축을 완전히 고정한 뒤 다시 측정하세요."
                    )
                    return

                self.sig_backlash_measured.emit(out_diff, mot_diff)
                self.sig_finished_clean.emit(
                    f"✅ 약토크 측정 완료: 출력축 {out_diff:.4f}° ({out_diff * 60.0:.2f} arcmin)"
                )
                return
            finally:
                # Ensure motor is completely stopped before restoring EEPROM parameters (MKS rejects 0x83 while moving!)
                self._mgr.send_raw(self._can_id, MksProtocol.cmd_stop_axis(self._can_id, 40, 0xF4), "Ensure Stop F4")
                self._mgr.emergency_stop(self._can_id)
                time.sleep(0.25)
                self._mgr.set_working_current(self._can_id, orig_ma)
                if orig_stall:
                    time.sleep(0.08)
                    self._mgr.set_u8_config(self._can_id, 0x88, 0x01, "Restore Stall Protect")

        elif self._mode == self.MODE_CUSTOM_SEQUENCE:
            m_name = str(self._custom_macro.get("name", "커스텀 매크로"))
            repeat_max = int(self._custom_macro.get("repeat", 0))  # 0 = infinite
            use_panel_spd = bool(self._custom_macro.get("use_panel_speed", False))
            steps: List[Dict[str, Any]] = list(self._custom_macro.get("steps", []))
            if not steps:
                self.sig_finished_clean.emit("실행할 매크로 스텝이 없습니다.")
                return

            base_snap = self._mgr.get_motor_snapshot(self._can_id)
            virtual_rel_counts = base_snap.encoder_counts if base_snap else 0

            while not self._stop_evt.is_set():
                cycle += 1
                if repeat_max > 0 and cycle > repeat_max:
                    self.sig_target_changed.emit(None)
                    self.sig_finished_clean.emit(f"✅ [{m_name}] {repeat_max}회 반복 완료!")
                    return

                rep_str = f"{cycle}/{repeat_max}회" if repeat_max > 0 else f"#{cycle}회(무한)"
                for s_idx, st in enumerate(steps, start=1):
                    if self._stop_evt.is_set():
                        break
                    act = str(st.get("action", "abs"))
                    deg = float(st.get("deg", 0.0))
                    rpm = self._speed_rpm if use_panel_spd else max(1, min(3000, int(st.get("rpm", self._speed_rpm))))
                    acc = self._acc if use_panel_spd else max(0, min(255, int(st.get("acc", self._acc))))
                    dwell = max(0.0, float(st.get("dwell", 0.1)))

                    cur_snap = self._mgr.get_motor_snapshot(self._can_id)
                    ratio = cur_snap.safe_gear_ratio if cur_snap else 1.0
                    cur_counts = cur_snap.encoder_counts if cur_snap else 0

                    if act == "abs":
                        target_counts = MksProtocol.deg_to_counts(deg, ratio, self._use_output_shaft)
                        virtual_rel_counts = target_counts
                        self.sig_target_changed.emit(deg)
                        self.sig_status.emit(
                            f"▶️ [{m_name}] {rep_str} ({s_idx}/{len(steps)}) — 절대 {deg:+.1f}° ({rpm} RPM)"
                        )
                        self._mgr.move_absolute_deg(self._can_id, deg, rpm, acc, self._use_output_shaft)
                        if not self._wait_until_reached(target_counts, abs(target_counts - cur_counts), step_rpm=rpm):
                            self._stop_evt.set()
                            break
                    elif act == "rel":
                        step_counts = MksProtocol.deg_to_counts(deg, ratio, self._use_output_shaft)
                        virtual_rel_counts += step_counts
                        t_disp = MksProtocol.counts_to_deg(virtual_rel_counts, ratio, self._use_output_shaft)
                        self.sig_target_changed.emit(t_disp)
                        self.sig_status.emit(
                            f"▶️ [{m_name}] {rep_str} ({s_idx}/{len(steps)}) — 상대 {deg:+.1f}° ({rpm} RPM)"
                        )
                        self._mgr.send_raw(
                            self._can_id,
                            MksProtocol.cmd_move_abs_axis(self._can_id, rpm, acc, virtual_rel_counts),
                            f"Macro [{m_name}] Rel {deg:+.1f}° -> {virtual_rel_counts} cnt",
                        )
                        if not self._wait_until_reached(virtual_rel_counts, abs(step_counts), step_rpm=rpm):
                            self._stop_evt.set()
                            break
                    elif act == "zero":
                        virtual_rel_counts = 0
                        self.sig_target_changed.emit(0.0)
                        self.sig_status.emit(f"▶️ [{m_name}] {rep_str} ({s_idx}/{len(steps)}) — 영점 설정 (0x92)")
                        self._mgr.set_zero_position(self._can_id)
                        self._stop_evt.wait(0.10)
                    elif act == "wait":
                        self.sig_status.emit(
                            f"⏳ [{m_name}] {rep_str} ({s_idx}/{len(steps)}) — {dwell:.2f}초 대기 중..."
                        )

                    if dwell > 0.0 and not self._stop_evt.is_set():
                        if self._stop_evt.wait(dwell):
                            break

        # Deceleration stop when user stops macro
        if self._stop_evt.is_set() and self._mgr.is_connected:
            self._mgr.decel_stop(self._can_id, max(10, self._acc))
        self.sig_target_changed.emit(None)
        self.sig_finished_clean.emit("매크로 대기 중 (Idle)")


# ---------------------------------------------------------------------------
# Stylesheets (Modern Dark & Clean Light Themes)
# ---------------------------------------------------------------------------
def build_stylesheet(dark: bool) -> str:
    if dark:
        return """
        QMainWindow, QDialog, QWidget {
            background-color: #0F172A;
            color: #E2E8F0;
            font-family: 'Malgun Gothic', 'Noto Sans CJK KR', 'NanumGothic', 'Ubuntu', 'Segoe UI', sans-serif;
            font-size: 12px;
        }
        QGroupBox {
            background-color: #1E293B;
            border: 1px solid #334155;
            border-radius: 8px;
            margin-top: 10px;
            padding: 10px 8px 8px 8px;
            font-weight: bold;
            color: #F8FAFC;
        }
        QGroupBox::title {
            subcontrol-origin: margin;
            left: 10px;
            padding: 0 6px;
            color: #38BDF8;
        }
        QFrame#ToolbarFrame {
            background-color: #1E293B;
            border-bottom: 1px solid #334155;
        }
        QFrame#MetricCard {
            background-color: #0F172A;
            border: 1px solid #334155;
            border-radius: 6px;
            padding: 4px;
        }
        QPushButton {
            background-color: #334155;
            color: #F8FAFC;
            border: 1px solid #475569;
            border-radius: 6px;
            padding: 5px 10px;
            font-weight: 600;
        }
        QPushButton:hover {
            background-color: #475569;
            border-color: #64748B;
        }
        QPushButton:pressed {
            background-color: #1E293B;
        }
        QPushButton:disabled {
            background-color: #1E293B;
            color: #64748B;
            border-color: #334155;
        }
        QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {
            background-color: #0F172A;
            color: #F8FAFC;
            border: 1px solid #475569;
            border-radius: 5px;
            padding: 3px 6px;
            selection-background-color: #2563EB;
        }
        QTreeWidget, QTableWidget, QPlainTextEdit {
            background-color: #0B1120;
            alternate-background-color: #131C2E;
            color: #E2E8F0;
            border: 1px solid #334155;
            border-radius: 6px;
            gridline-color: #1E293B;
        }
        QHeaderView::section {
            background-color: #1E293B;
            color: #94A3B8;
            border: none;
            border-right: 1px solid #334155;
            border-bottom: 1px solid #334155;
            padding: 5px 6px;
            font-weight: bold;
        }
        QTreeWidget::item:selected, QTableWidget::item:selected {
            background-color: #1D4ED8;
            color: #FFFFFF;
        }
        QSplitter::handle {
            background-color: #334155;
        }
        QProgressBar {
            background-color: #0F172A;
            border: 1px solid #334155;
            border-radius: 5px;
            text-align: center;
            color: #F8FAFC;
        }
        QProgressBar::chunk {
            background-color: #3B82F6;
            border-radius: 4px;
        }
        QTabWidget::pane {
            background-color: #1E293B;
            border: 1px solid #334155;
            border-radius: 6px;
            top: -1px;
        }
        QTabBar::tab {
            background-color: #0F172A;
            color: #94A3B8;
            border: 1px solid #334155;
            padding: 6px 12px;
            border-top-left-radius: 6px;
            border-top-right-radius: 6px;
            margin-right: 3px;
            font-weight: bold;
        }
        QTabBar::tab:selected {
            background-color: #1E293B;
            color: #38BDF8;
            border-bottom-color: #1E293B;
        }
        """
    return """
    QMainWindow, QDialog, QWidget {
        background-color: #F1F5F9;
        color: #1E293B;
        font-family: 'Malgun Gothic', 'Noto Sans CJK KR', 'NanumGothic', 'Ubuntu', 'Segoe UI', sans-serif;
        font-size: 12px;
    }
    QGroupBox {
        background-color: #FFFFFF;
        border: 1px solid #CBD5E1;
        border-radius: 8px;
        margin-top: 10px;
        padding: 10px 8px 8px 8px;
        font-weight: bold;
        color: #0F172A;
    }
    QGroupBox::title {
        subcontrol-origin: margin;
        left: 10px;
        padding: 0 6px;
        color: #0284C7;
    }
    QFrame#ToolbarFrame {
        background-color: #FFFFFF;
        border-bottom: 1px solid #CBD5E1;
    }
    QFrame#MetricCard {
        background-color: #F8FAFC;
        border: 1px solid #CBD5E1;
        border-radius: 6px;
        padding: 4px;
    }
    QPushButton {
        background-color: #E2E8F0;
        color: #0F172A;
        border: 1px solid #94A3B8;
        border-radius: 6px;
        padding: 5px 10px;
        font-weight: 600;
    }
    QPushButton:hover {
        background-color: #CBD5E1;
    }
    QPushButton:disabled {
        background-color: #F1F5F9;
        color: #94A3B8;
        border-color: #E2E8F0;
    }
    QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {
        background-color: #FFFFFF;
        color: #0F172A;
        border: 1px solid #94A3B8;
        border-radius: 5px;
        padding: 3px 6px;
    }
    QTreeWidget, QTableWidget, QPlainTextEdit {
        background-color: #FFFFFF;
        alternate-background-color: #F8FAFC;
        color: #0F172A;
        border: 1px solid #CBD5E1;
        border-radius: 6px;
        gridline-color: #E2E8F0;
    }
    QHeaderView::section {
        background-color: #E2E8F0;
        color: #334155;
        border: none;
        border-right: 1px solid #CBD5E1;
        border-bottom: 1px solid #CBD5E1;
        padding: 5px 6px;
        font-weight: bold;
    }
    QTreeWidget::item:selected, QTableWidget::item:selected {
        background-color: #2563EB;
        color: #FFFFFF;
    }
    QSplitter::handle {
        background-color: #CBD5E1;
    }
    QTabWidget::pane {
        background-color: #FFFFFF;
        border: 1px solid #CBD5E1;
        border-radius: 6px;
        top: -1px;
    }
    QTabBar::tab {
        background-color: #E2E8F0;
        color: #475569;
        border: 1px solid #CBD5E1;
        padding: 6px 12px;
        border-top-left-radius: 6px;
        border-top-right-radius: 6px;
        margin-right: 3px;
        font-weight: bold;
    }
    QTabBar::tab:selected {
        background-color: #FFFFFF;
        color: #0284C7;
        border-bottom-color: #FFFFFF;
    }
    """


# ---------------------------------------------------------------------------
# Main Application Window
# ---------------------------------------------------------------------------
class MksServoWizardWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("MKS Servo Wizard — MKS SERVO42D / 57D CAN Debugger (V1.0.9)")
        self.setMinimumSize(1120, 680)
        scr = QApplication.primaryScreen()
        if scr is not None:
            avail = scr.availableGeometry()
            w = min(1680, int(avail.width() * 0.96))
            h = min(980, int(avail.height() * 0.94))
            self.resize(w, h)
        else:
            self.resize(1500, 880)

        self._dark_mode: bool = True
        self._saved_gear_ratios: Dict[int, float] = {}
        self._saved_aliases: Dict[int, str] = {}
        self._custom_macros: List[Dict[str, Any]] = default_custom_macros()
        self._load_local_config()

        self.can_mgr = MksCanManager(self)
        self._macro_worker: Optional[MotionMacroWorker] = None
        self._syncing_gear_ui: bool = False
        self._syncing_cfg_widgets: bool = False
        self._log_paused: bool = False
        self._hide_polling_logs: bool = True

        # Peak-to-peak backlash live tracker state
        self._bl_capturing: bool = False
        self._bl_min_mot_deg: Optional[float] = None
        self._bl_max_mot_deg: Optional[float] = None

        # Row index registry for Control Table
        self._row_map: Dict[int, int] = {}
        self._cfg_widgets: Dict[int, QWidget] = {}
        self._tree_items: Dict[int, QTreeWidgetItem] = {}

        self._build_ui()
        self._setup_safety_shortcuts()
        self._connect_signals()
        self._apply_theme(self._dark_mode)
        self._refresh_usb_hint()

        # 20Hz GUI render throttle timer so heavy CAN bursts never lag UI
        self._ui_timer = QTimer(self)
        self._ui_timer.setInterval(50)
        self._ui_timer.timeout.connect(self._periodic_ui_refresh)
        self._ui_timer.start()

    # -----------------------------------------------------------------------
    # Local Config Persistence (Per-ID Gear Ratio & Joint Alias)
    # -----------------------------------------------------------------------
    def _load_local_config(self) -> None:
        if not CONFIG_PATH.exists():
            return
        try:
            raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            for k, v in raw.get("gear_ratios", {}).items():
                self._saved_gear_ratios[int(k)] = max(0.001, float(v))
            for k, v in raw.get("aliases", {}).items():
                self._saved_aliases[int(k)] = str(v)
            if isinstance(raw.get("custom_macros"), list):
                self._custom_macros = list(raw["custom_macros"])
            self._dark_mode = bool(raw.get("dark_mode", True))
        except Exception:
            pass

    def _save_local_config(self) -> None:
        try:
            payload = {
                "dark_mode": self._dark_mode,
                "gear_ratios": {str(k): v for k, v in self._saved_gear_ratios.items()},
                "aliases": {str(k): v for k, v in self._saved_aliases.items()},
                "custom_macros": self._custom_macros,
            }
            CONFIG_PATH.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass

    # -----------------------------------------------------------------------
    # UI Construction (3-Column Splitter + Top Toolbar + Bottom Packet Log)
    # -----------------------------------------------------------------------
    def _build_ui(self) -> None:
        central = QWidget(self)
        self.setCentralWidget(central)
        root_vbox = QVBoxLayout(central)
        root_vbox.setContentsMargins(0, 0, 0, 0)
        root_vbox.setSpacing(0)

        # 1. Top Toolbar
        root_vbox.addWidget(self._create_top_toolbar())

        # Main Vertical Splitter: [3-Column Workspace] / [Bottom HEX Log]
        v_split = QSplitter(Qt.Orientation.Vertical, self)
        v_split.setChildrenCollapsible(False)

        # 3-Column Horizontal Splitter (User-resizable dynamic panels)
        self.h_split = QSplitter(Qt.Orientation.Horizontal, self)
        self.h_split.setChildrenCollapsible(False)
        self.h_split.setHandleWidth(5)
        self.h_split.addWidget(self._wrap_scroll(self._create_left_panel(), min_w=260))
        self.h_split.addWidget(self._create_center_panel())
        self.h_split.addWidget(self._wrap_scroll(self._create_right_panel(), min_w=360))
        self.h_split.setStretchFactor(0, 22)
        self.h_split.setStretchFactor(1, 42)
        self.h_split.setStretchFactor(2, 36)
        self.h_split.splitterMoved.connect(lambda *_: self._rebalance_control_table_columns())

        v_split.addWidget(self.h_split)
        v_split.addWidget(self._create_bottom_log_panel())
        v_split.setStretchFactor(0, 80)
        v_split.setStretchFactor(1, 20)
        v_split.setSizes([int(self.height() * 0.78), int(self.height() * 0.22)])
        self.h_split.setSizes([
            int(self.width() * 0.22),
            int(self.width() * 0.42),
            int(self.width() * 0.36),
        ])

        root_vbox.addWidget(v_split, 1)
        QTimer.singleShot(50, self._rebalance_control_table_columns)

    @staticmethod
    def _wrap_scroll(widget: QWidget, min_w: int = 240) -> QScrollArea:
        sa = QScrollArea()
        sa.setWidgetResizable(True)
        sa.setFrameShape(QFrame.Shape.NoFrame)
        sa.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        sa.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        sa.setMinimumWidth(min_w)
        widget.setMinimumWidth(0)
        widget.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        sa.setWidget(widget)
        return sa

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._rebalance_control_table_columns()

    def _setup_safety_shortcuts(self) -> None:
        """Bind global ESC and F12 keys so motor stops immediately regardless of focus."""
        self._sc_estop = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        self._sc_estop.setContext(Qt.ShortcutContext.ApplicationShortcut)
        self._sc_estop.activated.connect(self._on_all_estop_clicked)

        self._sc_free_stop = QShortcut(QKeySequence(Qt.Key.Key_F12), self)
        self._sc_free_stop.setContext(Qt.ShortcutContext.ApplicationShortcut)
        self._sc_free_stop.activated.connect(self._on_estop_and_free_clicked)

    def _create_top_toolbar(self) -> QFrame:
        bar = QFrame(self)
        bar.setObjectName("ToolbarFrame")
        bar_hbox = QHBoxLayout(bar)
        bar_hbox.setContentsMargins(12, 6, 12, 6)
        bar_hbox.setSpacing(12)

        outer = QVBoxLayout()
        outer.setSpacing(5)

        # Toolbar Row 1: Bus Connection & Theme
        r1 = QHBoxLayout()
        r1.setSpacing(8)

        title_lbl = QLabel("⚙️ MKS Servo Wizard")
        title_lbl.setFont(QFont("Segoe UI", 12, QFont.Weight.Bold))
        r1.addWidget(title_lbl)

        r1.addSpacing(6)
        r1.addWidget(QLabel("인터페이스:"))
        self.cmb_iface = QComboBox()
        self.cmb_iface.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        is_linux = sys.platform.startswith("linux")
        if is_linux:
            self.cmb_iface.addItem("SocketCAN (Ubuntu can0)", "socketcan")
            self.cmb_iface.addItem("candleLight (gs_usb)", "gs_usb")
        else:
            self.cmb_iface.addItem("candleLight (gs_usb)", "gs_usb")
            self.cmb_iface.addItem("SocketCAN (Linux can0)", "socketcan")
        self.cmb_iface.addItem("Mock 시뮬레이터 (6축)", "mock")
        self.cmb_iface.addItem("SLCAN (COM / ttyACM)", "slcan")
        self.cmb_iface.currentIndexChanged.connect(self._on_iface_changed)
        r1.addWidget(self.cmb_iface)

        r1.addWidget(QLabel("채널:"))
        self.edt_channel = QLineEdit("can0" if is_linux else "0")
        self.edt_channel.setMinimumWidth(56)
        self.edt_channel.setMaximumWidth(95)
        self.edt_channel.setToolTip("Windows gs_usb: 0 | Ubuntu SocketCAN: can0 | SLCAN: COM4 또는 /dev/ttyACM0")
        r1.addWidget(self.edt_channel)

        self.btn_usb_probe = QPushButton("🔎 장치확인")
        self.btn_usb_probe.setToolTip("연결된 candleLight (gs_usb) USB 장치 확인")
        self.btn_usb_probe.clicked.connect(self._on_probe_usb_clicked)
        r1.addWidget(self.btn_usb_probe)

        r1.addWidget(QLabel("속도:"))
        self.cmb_bitrate = QComboBox()
        self.cmb_bitrate.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.cmb_bitrate.addItem("500 Kbps", 500000)
        self.cmb_bitrate.addItem("1 Mbps", 1000000)
        self.cmb_bitrate.addItem("250 Kbps", 250000)
        self.cmb_bitrate.addItem("125 Kbps", 125000)
        r1.addWidget(self.cmb_bitrate)

        self.btn_connect = QPushButton("🔌 Connect")
        self.btn_connect.setMinimumWidth(115)
        self.btn_connect.setStyleSheet(
            "QPushButton { background-color: #2563EB; color: white; border: none; padding: 5px 14px; }"
            "QPushButton:hover { background-color: #1D4ED8; }"
        )
        self.btn_connect.clicked.connect(self._on_connect_clicked)
        r1.addWidget(self.btn_connect)

        self.lbl_conn_badge = QLabel("● Disconnected")
        self.lbl_conn_badge.setStyleSheet("color: #94A3B8; font-weight: bold; padding: 0 6px;")
        r1.addWidget(self.lbl_conn_badge, 1)

        self.btn_theme = QPushButton("☀️ Light")
        self.btn_theme.clicked.connect(self._on_toggle_theme)
        r1.addWidget(self.btn_theme)
        outer.addLayout(r1)

        # Toolbar Row 2: Motor Scan Range & Global Torque Controls
        r2 = QHBoxLayout()
        r2.setSpacing(8)

        r2.addWidget(QLabel("스캔 범위 (ID):"))
        self.spn_scan_start = QSpinBox()
        self.spn_scan_start.setRange(1, 2047)
        self.spn_scan_start.setValue(1)
        self.spn_scan_start.setMinimumWidth(72)
        r2.addWidget(self.spn_scan_start)
        r2.addWidget(QLabel("~"))
        self.spn_scan_end = QSpinBox()
        self.spn_scan_end.setRange(1, 2047)
        self.spn_scan_end.setValue(16)
        self.spn_scan_end.setMinimumWidth(72)
        r2.addWidget(self.spn_scan_end)

        self.btn_scan = QPushButton("🔍 Scan Motors")
        self.btn_scan.setEnabled(False)
        self.btn_scan.clicked.connect(self._on_scan_clicked)
        r2.addWidget(self.btn_scan)

        self.prg_scan = QProgressBar()
        self.prg_scan.setMinimumWidth(110)
        self.prg_scan.setMaximumWidth(160)
        self.prg_scan.setFixedHeight(18)
        self.prg_scan.setVisible(False)
        r2.addWidget(self.prg_scan)

        r2.addStretch(1)

        self.btn_all_enable = QPushButton("⚡ All Enable")
        self.btn_all_enable.setEnabled(False)
        self.btn_all_enable.setStyleSheet(
            "QPushButton:enabled { background-color: #059669; color: white; border: none; padding: 5px 12px; }"
            "QPushButton:hover:enabled { background-color: #047857; }"
        )
        self.btn_all_enable.clicked.connect(lambda: self.can_mgr.set_all_torque(True))
        r2.addWidget(self.btn_all_enable)

        self.btn_all_disable = QPushButton("🔓 All Disable")
        self.btn_all_disable.setEnabled(False)
        self.btn_all_disable.clicked.connect(lambda: self.can_mgr.set_all_torque(False))
        r2.addWidget(self.btn_all_disable)
        outer.addLayout(r2)

        bar_hbox.addLayout(outer, 1)

        # Oversized 2-Row Spanning Industrial Mushroom E-STOP Button
        self.btn_estop_all = QPushButton("🚨 EMERGENCY STOP\n전체 즉시 정지  [단축키: ESC]")
        self.btn_estop_all.setMinimumSize(255, 68)
        self.btn_estop_all.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_estop_all.setToolTip("키보드 [ESC] 키를 누르면 마우스 클릭 없이 언제든 즉시 정지합니다!")
        self.btn_estop_all.setStyleSheet(
            "QPushButton { background-color: #DC2626; color: #FFFFFF; border: 3px solid #FACC15;"
            " font-weight: 900; font-size: 15px; padding: 6px 18px; border-radius: 10px; }"
            "QPushButton:hover { background-color: #EF4444; border-color: #FEF08A; }"
            "QPushButton:pressed { background-color: #7F1D1D; }"
        )
        self.btn_estop_all.clicked.connect(self._on_all_estop_clicked)
        bar_hbox.addWidget(self.btn_estop_all)

        return bar

    # -----------------------------------------------------------------------
    # Left Panel: Device Tree + Per-Axis Gear Ratio Configuration
    # -----------------------------------------------------------------------
    def _create_left_panel(self) -> QWidget:
        panel = QWidget(self)
        vbox = QVBoxLayout(panel)
        vbox.setContentsMargins(8, 6, 4, 6)
        vbox.setSpacing(8)

        grp_tree = QGroupBox("스캔된 모터 목록 (Device Tree — 1축/다축 겸용)")
        t_lyt = QVBoxLayout(grp_tree)
        t_lyt.setSpacing(6)

        self.lbl_bus_summary = QLabel("연결 후 [Scan Motors]를 눌러 모터를 검색하세요.")
        self.lbl_bus_summary.setWordWrap(True)
        t_lyt.addWidget(self.lbl_bus_summary)

        self.tree_motors = QTreeWidget()
        self.tree_motors.setColumnCount(4)
        self.tree_motors.setHeaderLabels(["모터 (ID / 모델)", "감속비", "출력축", "상태"])
        self.tree_motors.setAlternatingRowColors(True)
        self.tree_motors.setRootIsDecorated(False)
        self.tree_motors.setMinimumHeight(140)
        hdr = self.tree_motors.header()
        hdr.setMinimumSectionSize(44)
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.tree_motors.itemSelectionChanged.connect(self._on_tree_selection_changed)
        t_lyt.addWidget(self.tree_motors, 1)

        # Manual quick-add ID row (useful when single motor has custom ID > 16)
        quick_id_row = QHBoxLayout()
        quick_id_row.addWidget(QLabel("직접 ID 조회:"))
        self.spn_direct_id = QSpinBox()
        self.spn_direct_id.setRange(1, 2047)
        self.spn_direct_id.setValue(1)
        quick_id_row.addWidget(self.spn_direct_id)
        self.btn_probe_single = QPushButton("단일 ID 추가/연결")
        self.btn_probe_single.setEnabled(False)
        self.btn_probe_single.clicked.connect(self._on_probe_single_id)
        quick_id_row.addWidget(self.btn_probe_single)
        t_lyt.addLayout(quick_id_row)

        vbox.addWidget(grp_tree, 1)

        # Per-Axis Gear Ratio & Joint Alias Settings Box
        grp_gear = QGroupBox("축별 기어 감속비 설정 (Gear Ratio — 실시간 반영)")
        g_lyt = QVBoxLayout(grp_gear)
        g_lyt.setSpacing(6)

        self.lbl_selected_motor_title = QLabel("선택된 모터: 없음")
        self.lbl_selected_motor_title.setWordWrap(True)
        self.lbl_selected_motor_title.setStyleSheet("font-weight: bold; color: #38BDF8;")
        g_lyt.addWidget(self.lbl_selected_motor_title)

        form_grid = QGridLayout()
        form_grid.addWidget(QLabel("축 이름 (Alias):"), 0, 0)
        self.edt_joint_alias = QLineEdit()
        self.edt_joint_alias.setPlaceholderText("예: J1, Base, Shoulder...")
        self.edt_joint_alias.editingFinished.connect(self._on_alias_edited)
        form_grid.addWidget(self.edt_joint_alias, 0, 1)

        form_grid.addWidget(QLabel("기어 감속비 (N : 1):"), 1, 0)
        self.spn_gear_left = QDoubleSpinBox()
        self.spn_gear_left.setDecimals(4)
        self.spn_gear_left.setRange(0.001, 10000.0)
        self.spn_gear_left.setSingleStep(1.0)
        self.spn_gear_left.setValue(1.0)
        self.spn_gear_left.setToolTip("감속비 입력 즉시 각도 표시 및 위치 이동 명령에 실시간 반영됩니다.")
        self.spn_gear_left.valueChanged.connect(self._on_gear_left_changed)
        form_grid.addWidget(self.spn_gear_left, 1, 1)
        g_lyt.addLayout(form_grid)

        # Preset buttons for convenience
        preset_row = QHBoxLayout()
        preset_row.setSpacing(3)
        for ratio_val in (1.0, 5.0, 10.0, 20.0, 50.0):
            b = QPushButton(f"{ratio_val:g}:1")
            b.setMinimumWidth(36)
            b.setStyleSheet("QPushButton { padding: 4px 4px; }")
            b.clicked.connect(lambda _checked=False, r=ratio_val: self.spn_gear_left.setValue(r))
            preset_row.addWidget(b)
        g_lyt.addLayout(preset_row)

        # Dual angle live comparison label
        self.lbl_dual_angle_info = QLabel("모터 원축: 0.00°  |  감속 출력축: 0.00°")
        self.lbl_dual_angle_info.setWordWrap(True)
        self.lbl_dual_angle_info.setMinimumHeight(26)
        self.lbl_dual_angle_info.setStyleSheet("font-family: Consolas; font-size: 12px;")
        g_lyt.addWidget(self.lbl_dual_angle_info)

        vbox.addWidget(grp_gear)
        return panel

    # -----------------------------------------------------------------------
    # Center Panel: Control Table (Real-Time R/W Register Inspector)
    # -----------------------------------------------------------------------
    def _create_center_panel(self) -> QWidget:
        panel = QWidget(self)
        vbox = QVBoxLayout(panel)
        vbox.setContentsMargins(4, 6, 4, 6)
        vbox.setSpacing(6)

        grp = QGroupBox("Control Table — 실시간 상태 레지스터 및 EEPROM 파라미터 (Manual V1.0.9)")
        c_lyt = QVBoxLayout(grp)
        c_lyt.setSpacing(6)

        top_bar = QHBoxLayout()
        self.lbl_ct_header = QLabel("모터를 선택하면 실시간 파라미터가 표시됩니다.")
        self.lbl_ct_header.setWordWrap(True)
        self.lbl_ct_header.setStyleSheet("font-weight: bold;")
        top_bar.addWidget(self.lbl_ct_header, 1)

        self.btn_refresh_cfg = QPushButton("🔄 설정값 다시 읽기 (0x00)")
        self.btn_refresh_cfg.clicked.connect(self._on_refresh_config_clicked)
        top_bar.addWidget(self.btn_refresh_cfg)
        c_lyt.addLayout(top_bar)

        self.tbl_control = QTableWidget()
        self.tbl_control.setColumnCount(6)
        self.tbl_control.setHorizontalHeaderLabels([
            "Cmd", "항목 (Parameter)", "접근", "Raw (Hex/Dec)", "실시간 환산 물리값", "설정 변경 / 전송"
        ])
        self.tbl_control.setAlternatingRowColors(True)
        self.tbl_control.setWordWrap(True)
        self.tbl_control.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tbl_control.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        vh = self.tbl_control.verticalHeader()
        vh.setVisible(False)
        vh.setMinimumSectionSize(36)
        vh.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)

        th = self.tbl_control.horizontalHeader()
        th.setMinimumSectionSize(44)
        th.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        th.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        th.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        th.setSectionResizeMode(3, QHeaderView.ResizeMode.Interactive)
        th.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        th.setSectionResizeMode(5, QHeaderView.ResizeMode.Interactive)

        self._populate_control_table_rows()
        c_lyt.addWidget(self.tbl_control, 1)

        vbox.addWidget(grp, 1)
        return panel

    def _rebalance_control_table_columns(self) -> None:
        """Dynamically fit all 6 Control Table columns inside viewport with zero horizontal overflow."""
        if not hasattr(self, "tbl_control"):
            return
        vw = self.tbl_control.viewport().width()
        if vw < 200:
            return
        self.tbl_control.resizeColumnToContents(0)
        self.tbl_control.resizeColumnToContents(2)
        fixed_used = self.tbl_control.columnWidth(0) + self.tbl_control.columnWidth(2)
        rem = max(300, vw - fixed_used - 4)
        self.tbl_control.setColumnWidth(1, int(rem * 0.22))
        self.tbl_control.setColumnWidth(3, int(rem * 0.19))
        self.tbl_control.setColumnWidth(5, max(165, int(rem * 0.31)))
        # Column 4 is Stretch, filling exact remaining ~28% width without horizontal scrollbar!

    def _populate_control_table_rows(self) -> None:
        rows_spec = [
            # Read-Only Telemetry
            (0x40, "하드웨어 / 펌웨어 / 캘리브레이션", "R"),
            (0x31, "누적 멀티턴 엔코더 (int48)", "R"),
            (0x32, "실시간 회전 속도 (RPM)", "R"),
            (0x38, "실시간 입력 전압 / 소비 전류", "R"),
            (0x39, "위치 추종 각도 오차", "R"),
            (0x3A, "모터 토크 활성화 상태 (Enable)", "R/W"),
            (0x3E, "스톨(구속) 보호 감지 상태", "R"),
            (0xF1, "버스 구동 상태 (Run State)", "R"),
            # R/W Config Parameters
            (0x82, "작업 모드 설정 (Work Mode)", "R/W"),
            (0x83, "구동 전류 설정 (Working mA)", "R/W"),
            (0x9B, "홀딩 전류 비율 (Holding %)", "R/W"),
            (0x84, "마이크로스텝 세분화 (MStep)", "R/W"),
            (0x85, "EN 핀 유효 레벨", "R/W"),
            (0x86, "펄스 모드 회전 방향 (Dir)", "R/W"),
            (0x87, "OLED 화면 자동 꺼짐 (AutoSDD)", "R/W"),
            (0x88, "스톨(구속) 보호 기능 (Protect)", "R/W"),
            (0x89, "내부 256 보간 (MPlyer)", "R/W"),
            (0x8A, "CAN 통신 속도 (CanRate)", "R/W"),
            (0x8B, "Slave CAN ID 변경", "W"),
            # Direct Maintenance Commands
            (0x92, "현재 위치를 영점(0°)으로 설정", "W"),
            (0x80, "엔코더 캘리브레이션 실행 (무부하)", "W"),
            (0x3D, "스톨 보호 잠금 해제", "W"),
            (0x41, "소프트웨어 리셋 / 재부팅", "W"),
        ]

        self.tbl_control.setRowCount(len(rows_spec))
        mono = QFont("Consolas", 10)

        for r_idx, (code, name, rw) in enumerate(rows_spec):
            self._row_map[code] = r_idx

            it_cmd = QTableWidgetItem(f"0x{code:02X}")
            it_cmd.setFont(mono)
            it_cmd.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.tbl_control.setItem(r_idx, 0, it_cmd)

            it_name = QTableWidgetItem(name)
            self.tbl_control.setItem(r_idx, 1, it_name)

            it_rw = QTableWidgetItem(rw)
            it_rw.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.tbl_control.setItem(r_idx, 2, it_rw)

            it_raw = QTableWidgetItem("-")
            it_raw.setFont(mono)
            self.tbl_control.setItem(r_idx, 3, it_raw)

            it_val = QTableWidgetItem("-")
            self.tbl_control.setItem(r_idx, 4, it_val)

            ctrl_w = self._build_row_editor_widget(code)
            if ctrl_w is not None:
                self.tbl_control.setCellWidget(r_idx, 5, ctrl_w)
            else:
                it_dash = QTableWidgetItem("실시간 자동 폴링 (20Hz)")
                it_dash.setForeground(QColor("#64748B"))
                it_dash.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.tbl_control.setItem(r_idx, 5, it_dash)

    def _build_row_editor_widget(self, code: int) -> Optional[QWidget]:
        wrap = QWidget()
        h = QHBoxLayout(wrap)
        h.setContentsMargins(3, 2, 3, 2)
        h.setSpacing(4)

        if code == 0x3A:
            b_on = QPushButton("ON")
            b_off = QPushButton("OFF")
            b_on.clicked.connect(lambda: self._with_active_id(lambda cid: self.can_mgr.set_torque(cid, True)))
            b_off.clicked.connect(lambda: self._with_active_id(lambda cid: self.can_mgr.set_torque(cid, False)))
            h.addWidget(b_on)
            h.addWidget(b_off)
            return wrap

        if code in (0x82, 0x9B, 0x85, 0x86, 0x87, 0x88, 0x89, 0x8A):
            cmb = QComboBox()
            cmb.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
            cmb.setMinimumWidth(85)
            cmb.view().setMinimumWidth(230)
            mapping = {
                0x82: WORK_MODES,
                0x9B: HOLD_RATIOS,
                0x85: EN_ACTIVE_LEVELS,
                0x86: DIR_POLARITIES,
                0x87: BOOL_OPTIONS,
                0x88: BOOL_OPTIONS,
                0x89: BOOL_OPTIONS,
                0x8A: CAN_BITRATES,
            }[code]
            for k, label in mapping.items():
                cmb.addItem(label, k)
            cmb.currentIndexChanged.connect(lambda *_, cb=cmb: cb.setToolTip(cb.currentText()))
            cmb.setToolTip(cmb.currentText())
            self._cfg_widgets[code] = cmb
            btn = QPushButton("전송")
            btn.setMinimumWidth(52)
            btn.clicked.connect(lambda _=False, c=code, cb=cmb: self._on_apply_combo_param(c, cb))
            h.addWidget(cmb, 1)
            h.addWidget(btn)
            return wrap

        if code == 0x83:
            spn = QSpinBox()
            spn.setRange(0, 5200)
            spn.setSingleStep(100)
            spn.setSuffix(" mA")
            spn.setValue(1600)
            spn.setMinimumWidth(85)
            self._cfg_widgets[code] = spn
            btn = QPushButton("전송")
            btn.setMinimumWidth(52)
            btn.clicked.connect(lambda: self._on_apply_current(spn.value()))
            h.addWidget(spn, 1)
            h.addWidget(btn)
            return wrap

        if code == 0x84:
            spn = QSpinBox()
            spn.setRange(1, 256)
            spn.setValue(16)
            spn.setMinimumWidth(85)
            self._cfg_widgets[code] = spn
            btn = QPushButton("전송")
            btn.setMinimumWidth(52)
            btn.clicked.connect(lambda: self._with_active_id(lambda cid: self.can_mgr.set_microsteps(cid, spn.value())))
            h.addWidget(spn, 1)
            h.addWidget(btn)
            return wrap

        if code == 0x8B:
            spn = QSpinBox()
            spn.setRange(1, 2047)
            spn.setPrefix("ID: ")
            spn.setValue(1)
            spn.setMinimumWidth(80)
            self._cfg_widgets[code] = spn
            btn = QPushButton("ID 변경")
            btn.setMinimumWidth(68)
            btn.clicked.connect(lambda: self._on_change_can_id(spn.value()))
            h.addWidget(spn, 1)
            h.addWidget(btn)
            return wrap

        if code in (0x92, 0x80, 0x3D, 0x41):
            labels = {
                0x92: ("🎯 영점 설정 (0x92)", self._on_set_zero_clicked),
                0x80: ("🧭 캘리브레이션 (0x80)", self._on_calibrate_clicked),
                0x3D: ("🛡️ 스톨 해제 (0x3D)", lambda: self._with_active_id(self.can_mgr.release_stall)),
                0x41: ("🔄 모터 재부팅 (0x41)", self._on_reboot_clicked),
            }
            txt, handler = labels[code]
            btn = QPushButton(txt)
            btn.clicked.connect(handler)
            h.addWidget(btn, 1)
            return wrap

        return None

    # -----------------------------------------------------------------------
    # Right Panel: Custom Dial Gauge + Telemetry + One-Click Motion & Macros
    # -----------------------------------------------------------------------
    def _create_right_panel(self) -> QWidget:
        panel = QWidget(self)
        vbox = QVBoxLayout(panel)
        vbox.setContentsMargins(4, 6, 8, 6)
        vbox.setSpacing(8)

        # Upper Group: Real-time Circular Gauge & Status
        grp_top = QGroupBox("실시간 각도 게이지 & 상태 제어")
        top_lyt = QHBoxLayout(grp_top)
        top_lyt.setSpacing(8)

        self.dial_widget = AngleDialWidget(self)
        top_lyt.addWidget(self.dial_widget, 10)

        right_col = QVBoxLayout()
        right_col.setSpacing(5)

        # 4 Telemetry Metric Cards
        self.lbl_card_voltage = self._make_metric_card(right_col, "입력 전압 (Bus V)", "--.-- V")
        self.lbl_card_current = self._make_metric_card(right_col, "전류 (실시간 / 설정)", "---- mA")
        self.lbl_card_speed = self._make_metric_card(right_col, "실시간 속도 (RPM)", "0 RPM")
        self.lbl_card_error = self._make_metric_card(right_col, "위치 각도 오차", "+0.00°")

        # Torque ON/OFF Toggle Button
        self.btn_torque_toggle = QPushButton("🔓 Torque OFF (0xF3)")
        self.btn_torque_toggle.setCheckable(True)
        self.btn_torque_toggle.setMinimumHeight(34)
        self.btn_torque_toggle.clicked.connect(self._on_torque_toggle_clicked)
        right_col.addWidget(self.btn_torque_toggle)

        # Quick Action 2x2 Grid
        qa_grid = QGridLayout()
        qa_grid.setSpacing(4)
        btn_zero = QPushButton("🎯 영점 (0x92)")
        btn_zero.clicked.connect(self._on_set_zero_clicked)
        btn_cal = QPushButton("🧭 보정 (0x80)")
        btn_cal.clicked.connect(self._on_calibrate_clicked)
        btn_stall = QPushButton("🛡️ 스톨해제")
        btn_stall.clicked.connect(lambda: self._with_active_id(self.can_mgr.release_stall))
        btn_rst = QPushButton("🔄 재부팅")
        btn_rst.clicked.connect(self._on_reboot_clicked)

        qa_grid.addWidget(btn_zero, 0, 0)
        qa_grid.addWidget(btn_cal, 0, 1)
        qa_grid.addWidget(btn_stall, 1, 0)
        qa_grid.addWidget(btn_rst, 1, 1)
        right_col.addLayout(qa_grid)

        top_lyt.addLayout(right_col, 11)
        vbox.addWidget(grp_top, 4)

        # Permanent High-Visibility Emergency Stop Bar right above Motion Tabs!
        estop_bar = QHBoxLayout()
        estop_bar.setSpacing(6)

        self.btn_right_estop = QPushButton("🚨 즉시 긴급 정지 (E-STOP / ESC)")
        self.btn_right_estop.setMinimumHeight(46)
        self.btn_right_estop.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_right_estop.setStyleSheet(
            "QPushButton { background-color: #DC2626; color: #FFFFFF; border: 3px solid #FACC15;"
            " font-weight: 900; font-size: 15px; border-radius: 8px; padding: 6px 10px; }"
            "QPushButton:hover { background-color: #EF4444; border-color: #FEF08A; }"
            "QPushButton:pressed { background-color: #7F1D1D; }"
        )
        self.btn_right_estop.clicked.connect(self._on_all_estop_clicked)
        estop_bar.addWidget(self.btn_right_estop, 7)

        self.btn_right_freestop = QPushButton("🔓 정지 + 힘 빼기\n(토크해제 / F12)")
        self.btn_right_freestop.setMinimumHeight(46)
        self.btn_right_freestop.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_right_freestop.setToolTip("긴급 정지(0xF7)와 동시에 모터 토크를 완전히 풀어(0xF3=0) 기어 끼임/부하를 즉시 해제합니다.")
        self.btn_right_freestop.setStyleSheet(
            "QPushButton { background-color: #B45309; color: #FFFFFF; border: 2px solid #FBBF24;"
            " font-weight: bold; font-size: 12px; border-radius: 8px; padding: 4px 8px; }"
            "QPushButton:hover { background-color: #D97706; }"
            "QPushButton:pressed { background-color: #78350F; }"
        )
        self.btn_right_freestop.clicked.connect(self._on_estop_and_free_clicked)
        estop_bar.addWidget(self.btn_right_freestop, 4)

        vbox.addLayout(estop_bar)

        # Lower Section: Tabbed [Position & Macro] / [Backlash Test Helper]
        self.right_tabs = QTabWidget(self)
        grp_motion = QWidget()
        m_lyt = QVBoxLayout(grp_motion)
        m_lyt.setContentsMargins(8, 8, 8, 8)
        m_lyt.setSpacing(7)

        # Row 1: Reference shaft + live synced Gear Ratio + Speed + ACC
        param_grid = QGridLayout()
        param_grid.setSpacing(6)

        param_grid.addWidget(QLabel("제어 기준축:"), 0, 0)
        self.cmb_ref_axis = QComboBox()
        self.cmb_ref_axis.addItem("출력축 기준 (Gear Ratio 적용)", True)
        self.cmb_ref_axis.addItem("모터 원축 기준 (1:1 직결)", False)
        self.cmb_ref_axis.currentIndexChanged.connect(self._on_ref_axis_changed)
        param_grid.addWidget(self.cmb_ref_axis, 0, 1)

        param_grid.addWidget(QLabel("기어 감속비:"), 0, 2)
        self.spn_gear_right = QDoubleSpinBox()
        self.spn_gear_right.setDecimals(4)
        self.spn_gear_right.setRange(0.001, 10000.0)
        self.spn_gear_right.setSingleStep(1.0)
        self.spn_gear_right.setValue(1.0)
        self.spn_gear_right.valueChanged.connect(self._on_gear_right_changed)
        param_grid.addWidget(self.spn_gear_right, 0, 3)

        param_grid.addWidget(QLabel("속도 (RPM):"), 1, 0)
        self.spn_speed = QSpinBox()
        self.spn_speed.setRange(1, 3000)
        self.spn_speed.setSingleStep(50)
        self.spn_speed.setValue(300)
        param_grid.addWidget(self.spn_speed, 1, 1)

        param_grid.addWidget(QLabel("가감속 (ACC):"), 1, 2)
        self.spn_acc = QSpinBox()
        self.spn_acc.setRange(0, 255)
        self.spn_acc.setSingleStep(5)
        self.spn_acc.setValue(10)
        param_grid.addWidget(self.spn_acc, 1, 3)

        m_lyt.addLayout(param_grid)

        # Row 2: One-Click Angle Shortcut Buttons
        sc_hdr = QHBoxLayout()
        sc_hdr.addWidget(QLabel("원클릭 위치 이동:"))
        sc_hdr.addStretch(1)
        self.chk_shortcut_abs = QCheckBox("단축버튼을 절대좌표(Abs)로 이동")
        self.chk_shortcut_abs.setToolTip("체크 해제 시 ±90°/±180°/+360°는 현재 위치에서 상대 이동(0xF4)하며, 0°는 항상 영점(0xF5)으로 복귀합니다.")
        sc_hdr.addWidget(self.chk_shortcut_abs)
        m_lyt.addLayout(sc_hdr)

        sc_grid = QGridLayout()
        sc_grid.setSpacing(5)
        shortcuts = [
            ("[-180°]", -180.0, False),
            ("[-90°]", -90.0, False),
            ("[0° 영점 복귀]", 0.0, True),
            ("[+90°]", 90.0, False),
            ("[+180°]", 180.0, False),
            ("[+360° 한 바퀴]", 360.0, False),
        ]
        for idx, (lbl, deg_val, force_abs) in enumerate(shortcuts):
            btn = QPushButton(lbl)
            btn.setMinimumHeight(32)
            if force_abs:
                btn.setStyleSheet(
                    "QPushButton { background-color: #0284C7; color: white; border: none; }"
                    "QPushButton:hover { background-color: #0369A1; }"
                )
            btn.clicked.connect(lambda _=False, d=deg_val, fa=force_abs: self._on_shortcut_move(d, fa))
            sc_grid.addWidget(btn, idx // 3, idx % 3)
        m_lyt.addLayout(sc_grid)

        # Row 3: Direct Target Deg Input
        direct_row = QHBoxLayout()
        direct_row.setSpacing(6)
        direct_row.addWidget(QLabel("Target Deg:"))
        self.spn_target_deg = QDoubleSpinBox()
        self.spn_target_deg.setDecimals(2)
        self.spn_target_deg.setRange(-360000.0, 360000.0)
        self.spn_target_deg.setSingleStep(15.0)
        self.spn_target_deg.setSuffix(" °")
        self.spn_target_deg.setValue(90.0)
        direct_row.addWidget(self.spn_target_deg, 1)

        btn_move_abs = QPushButton("Move Absolute (0xF5)")
        btn_move_abs.setStyleSheet(
            "QPushButton { background-color: #2563EB; color: white; border: none; padding: 6px 10px; }"
            "QPushButton:hover { background-color: #1D4ED8; }"
        )
        btn_move_abs.clicked.connect(lambda: self._on_direct_move(absolute=True))
        direct_row.addWidget(btn_move_abs)

        btn_move_rel = QPushButton("Move Relative (0xF4)")
        btn_move_rel.clicked.connect(lambda: self._on_direct_move(absolute=False))
        direct_row.addWidget(btn_move_rel)

        btn_decel = QPushButton("⏸ 감속정지")
        btn_decel.clicked.connect(lambda: self._with_active_id(lambda cid: self.can_mgr.decel_stop(cid, self.spn_acc.value())))
        direct_row.addWidget(btn_decel)
        m_lyt.addLayout(direct_row)

        # Row 4: Quick Custom Macro Launcher (synced with Macro Manager tab)
        macro_box = QFrame()
        macro_box.setObjectName("MetricCard")
        mb_lyt = QVBoxLayout(macro_box)
        mb_lyt.setContentsMargins(8, 6, 8, 6)
        mb_lyt.setSpacing(6)

        self.lbl_macro_status = QLabel("매크로 대기 중 (Idle)")
        self.lbl_macro_status.setWordWrap(True)
        self.lbl_macro_status.setStyleSheet("font-weight: bold; color: #38BDF8;")
        mb_lyt.addWidget(self.lbl_macro_status)

        m_btns = QHBoxLayout()
        m_btns.setSpacing(5)
        self.cmb_quick_macro = QComboBox()
        self.cmb_quick_macro.setMinimumWidth(140)
        m_btns.addWidget(self.cmb_quick_macro, 1)

        self.btn_macro_run_quick = QPushButton("▶️ 실행")
        self.btn_macro_run_quick.setMinimumHeight(30)
        self.btn_macro_run_quick.setStyleSheet(
            "QPushButton:enabled { background-color: #059669; color: white; border: none; padding: 4px 12px; }"
            "QPushButton:hover:enabled { background-color: #047857; }"
        )
        self.btn_macro_run_quick.clicked.connect(self._on_run_quick_macro)
        m_btns.addWidget(self.btn_macro_run_quick)

        self.btn_macro_stop = QPushButton("⏹ 정지")
        self.btn_macro_stop.setMinimumHeight(30)
        self.btn_macro_stop.setEnabled(False)
        self.btn_macro_stop.setStyleSheet(
            "QPushButton:enabled { background-color: #EA580C; color: white; border: none; padding: 4px 10px; }"
            "QPushButton:hover:enabled { background-color: #C2410C; }"
        )
        self.btn_macro_stop.clicked.connect(self._stop_macro)
        m_btns.addWidget(self.btn_macro_stop)

        btn_q_add = QPushButton("➕ 추가")
        btn_q_add.setMinimumHeight(30)
        btn_q_add.setToolTip("새 커스텀 매크로 만들기")
        btn_q_add.clicked.connect(self._on_add_custom_macro)
        m_btns.addWidget(btn_q_add)

        btn_q_mgr = QPushButton("⚙️ 관리")
        btn_q_mgr.setMinimumHeight(30)
        btn_q_mgr.setToolTip("매크로 설정 / 수정 / 삭제 탭 열기")
        btn_q_mgr.clicked.connect(lambda: self.right_tabs.setCurrentIndex(1))
        m_btns.addWidget(btn_q_mgr)
        mb_lyt.addLayout(m_btns)

        m_lyt.addWidget(macro_box)
        self.right_tabs.addTab(grp_motion, "🎮 포지션 제어")
        self.right_tabs.addTab(self._create_macro_manager_tab(), "🔁 매크로 설정/실행")
        self.right_tabs.addTab(self._create_backlash_tab(), "🔧 백래쉬 측정")
        self._refresh_macro_ui_list()
        vbox.addWidget(self.right_tabs, 6)

        return panel

    def _create_macro_manager_tab(self) -> QWidget:
        tab = QWidget()
        lyt = QVBoxLayout(tab)
        lyt.setContentsMargins(8, 6, 8, 6)
        lyt.setSpacing(5)

        self.lbl_mgr_macro_status = QLabel("매크로 대기 중 — [➕ 추가]로 직접 만들거나 더블클릭해 수정하세요.")
        self.lbl_mgr_macro_status.setWordWrap(True)
        self.lbl_mgr_macro_status.setStyleSheet("font-weight: bold; color: #38BDF8;")
        lyt.addWidget(self.lbl_mgr_macro_status)

        # Top Action Bar: Run / Stop + Add / Edit / Duplicate / Delete (Always immediately visible!)
        run_row = QHBoxLayout()
        run_row.setSpacing(5)
        self.btn_mgr_run = QPushButton("▶️ 선택 매크로 실행")
        self.btn_mgr_run.setMinimumHeight(32)
        self.btn_mgr_run.setStyleSheet(
            "QPushButton:enabled { background-color: #059669; color: white; border: none; font-weight: bold; }"
            "QPushButton:hover:enabled { background-color: #047857; }"
        )
        self.btn_mgr_run.clicked.connect(self._on_run_table_macro)
        run_row.addWidget(self.btn_mgr_run, 2)

        self.btn_mgr_stop = QPushButton("⏹ 매크로 정지")
        self.btn_mgr_stop.setMinimumHeight(32)
        self.btn_mgr_stop.setEnabled(False)
        self.btn_mgr_stop.setStyleSheet(
            "QPushButton:enabled { background-color: #EA580C; color: white; border: none; font-weight: bold; }"
            "QPushButton:hover:enabled { background-color: #C2410C; }"
        )
        self.btn_mgr_stop.clicked.connect(self._stop_macro)
        run_row.addWidget(self.btn_mgr_stop, 1)
        lyt.addLayout(run_row)

        crud_row = QHBoxLayout()
        crud_row.setSpacing(4)
        btn_add = QPushButton("➕ 추가")
        btn_add.clicked.connect(self._on_add_custom_macro)
        btn_edit = QPushButton("✏️ 수정")
        btn_edit.clicked.connect(self._on_edit_custom_macro)
        btn_dup = QPushButton("📋 복제")
        btn_dup.clicked.connect(self._on_duplicate_custom_macro)
        btn_del = QPushButton("🗑️ 삭제")
        btn_del.setStyleSheet(
            "QPushButton { background-color: #7F1D1D; color: #FECACA; border: 1px solid #B91C1C; }"
            "QPushButton:hover { background-color: #991B1B; }"
        )
        btn_del.clicked.connect(self._on_delete_custom_macro)
        btn_def = QPushButton("↺ 기본값")
        btn_def.setToolTip("기본 내장 매크로 프리셋을 다시 복원합니다.")
        btn_def.clicked.connect(self._on_restore_default_macros)

        for b in (btn_add, btn_edit, btn_dup, btn_del, btn_def):
            b.setMinimumHeight(28)
            crud_row.addWidget(b)
        lyt.addLayout(crud_row)

        self.tbl_macros = QTableWidget(0, 3, tab)
        self.tbl_macros.setHorizontalHeaderLabels(["매크로 이름", "동작 스텝 요약", "반복"])
        self.tbl_macros.setAlternatingRowColors(True)
        self.tbl_macros.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tbl_macros.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tbl_macros.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tbl_macros.setMinimumHeight(110)
        self.tbl_macros.verticalHeader().setVisible(False)
        self.tbl_macros.verticalHeader().setDefaultSectionSize(28)
        mh = self.tbl_macros.horizontalHeader()
        mh.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        mh.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        mh.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.tbl_macros.setColumnWidth(0, 155)
        self.tbl_macros.cellDoubleClicked.connect(lambda _r, _c: self._on_edit_custom_macro())
        self.tbl_macros.currentCellChanged.connect(self._on_macro_table_row_changed)
        lyt.addWidget(self.tbl_macros, 1)

        return tab

    def _create_backlash_tab(self) -> QWidget:
        tab = QWidget()
        lyt = QVBoxLayout(tab)
        lyt.setContentsMargins(8, 8, 8, 8)
        lyt.setSpacing(7)

        # Result Digital Readout Card
        res_card = QFrame()
        res_card.setObjectName("MetricCard")
        rc_lyt = QVBoxLayout(res_card)
        rc_lyt.setContentsMargins(10, 6, 10, 6)
        rc_lyt.setSpacing(2)

        hdr_row = QHBoxLayout()
        t_lbl = QLabel("📐 출력축 기준 측정 백래쉬 (1° = 60 arcmin)")
        t_lbl.setStyleSheet("color: #94A3B8; font-size: 11px;")
        hdr_row.addWidget(t_lbl)
        hdr_row.addStretch(1)
        self.lbl_bl_mode_badge = QLabel("대기 중")
        self.lbl_bl_mode_badge.setStyleSheet("color: #38BDF8; font-size: 11px; font-weight: bold;")
        hdr_row.addWidget(self.lbl_bl_mode_badge)
        rc_lyt.addLayout(hdr_row)

        self.lbl_bl_main_result = QLabel("0.0000°   ( 0.00 arcmin )")
        self.lbl_bl_main_result.setFont(QFont("Consolas", 14, QFont.Weight.Bold))
        self.lbl_bl_main_result.setStyleSheet("color: #10B981;")
        rc_lyt.addWidget(self.lbl_bl_main_result)

        self.lbl_bl_sub_result = QLabel("모터 원축 유격: 0.000° (0 cnt)  |  출력축 Min 0.000° ~ Max 0.000°")
        self.lbl_bl_sub_result.setWordWrap(True)
        self.lbl_bl_sub_result.setFont(QFont("Consolas", 10))
        self.lbl_bl_sub_result.setStyleSheet("color: #94A3B8;")
        rc_lyt.addWidget(self.lbl_bl_sub_result)
        lyt.addWidget(res_card)

        # Method 1: Locked-Output Peak-to-Peak & Auto Gentle-Torque Probe
        p1_grid = QGridLayout()
        p1_grid.setSpacing(5)

        self.btn_bl_peak = QPushButton("📏 [방법1-수동] 피크 측정 시작 (Torque OFF 흔들기)")
        self.btn_bl_peak.setCheckable(True)
        self.btn_bl_peak.setMinimumHeight(30)
        self.btn_bl_peak.setToolTip("출력축을 고정하고 버튼을 누른 뒤 모터 입력축을 좌우 끝까지 살살 흔들면 최대-최소 유격을 자동 계산합니다.")
        self.btn_bl_peak.toggled.connect(self._on_toggle_bl_peak)
        p1_grid.addWidget(self.btn_bl_peak, 0, 0, 1, 3)

        btn_bl_rst = QPushButton("↺ 리셋")
        btn_bl_rst.setMinimumHeight(30)
        btn_bl_rst.clicked.connect(self._on_reset_bl_peak)
        p1_grid.addWidget(btn_bl_rst, 0, 3)

        p1_grid.addWidget(QLabel("약토크 밀착전류:"), 1, 0)
        self.spn_bl_ma = QSpinBox()
        self.spn_bl_ma.setRange(150, 1500)
        self.spn_bl_ma.setSingleStep(50)
        self.spn_bl_ma.setSuffix(" mA")
        self.spn_bl_ma.setValue(250)
        p1_grid.addWidget(self.spn_bl_ma, 1, 1)

        self.btn_bl_auto_lock = QPushButton("🤖 [방법1-자동] 치면 밀착 측정")
        self.btn_bl_auto_lock.setMinimumHeight(30)
        self.btn_bl_auto_lock.setToolTip("출력축을 바이스/지그로 완전히 고정한 상태에서 약한 전류로 좌/우 기어 치면을 밀착시켜 자동 측정합니다.")
        self.btn_bl_auto_lock.clicked.connect(self._on_start_bl_auto_lock)
        p1_grid.addWidget(self.btn_bl_auto_lock, 1, 2, 1, 2)
        lyt.addLayout(p1_grid)

        # Method 2: Bidirectional 0° Hysteresis Loop (for Dial Gauge / Laser)
        p2_grid = QGridLayout()
        p2_grid.setSpacing(5)
        p2_grid.addWidget(QLabel("진입각(±):"), 0, 0)
        self.spn_bl_approach = QDoubleSpinBox()
        self.spn_bl_approach.setDecimals(1)
        self.spn_bl_approach.setRange(1.0, 180.0)
        self.spn_bl_approach.setSuffix(" °")
        self.spn_bl_approach.setValue(15.0)
        p2_grid.addWidget(self.spn_bl_approach, 0, 1)

        p2_grid.addWidget(QLabel("검침대기:"), 0, 2)
        self.spn_bl_dwell = QDoubleSpinBox()
        self.spn_bl_dwell.setDecimals(1)
        self.spn_bl_dwell.setRange(0.5, 15.0)
        self.spn_bl_dwell.setSuffix(" 초")
        self.spn_bl_dwell.setValue(3.0)
        p2_grid.addWidget(self.spn_bl_dwell, 0, 3)

        self.btn_bl_hyst = QPushButton("🎯 [방법2] 양방향 영점(0°) 진입 반복 시작")
        self.btn_bl_hyst.setMinimumHeight(30)
        self.btn_bl_hyst.setStyleSheet(
            "QPushButton { background-color: #2563EB; color: white; border: none; }"
            "QPushButton:hover { background-color: #1D4ED8; }"
        )
        self.btn_bl_hyst.clicked.connect(self._on_start_bl_hysteresis)
        p2_grid.addWidget(self.btn_bl_hyst, 1, 0, 1, 3)

        self.btn_bl_stop = QPushButton("⏹ 정지")
        self.btn_bl_stop.setMinimumHeight(30)
        self.btn_bl_stop.setEnabled(False)
        self.btn_bl_stop.setStyleSheet(
            "QPushButton:enabled { background-color: #EA580C; color: white; border: none; }"
        )
        self.btn_bl_stop.clicked.connect(self._stop_macro)
        p2_grid.addWidget(self.btn_bl_stop, 1, 3)
        lyt.addLayout(p2_grid)

        self.lbl_bl_macro_status = QLabel("시퀀스 대기 중 — 측정 방식을 선택하세요.")
        self.lbl_bl_macro_status.setWordWrap(True)
        self.lbl_bl_macro_status.setStyleSheet("color: #38BDF8; font-weight: bold;")
        lyt.addWidget(self.lbl_bl_macro_status)

        # Inline Dial-Indicator / Laser Displacement -> Angle Converter (2-row responsive grid)
        calc_box = QFrame()
        calc_box.setObjectName("MetricCard")
        cb_grid = QGridLayout(calc_box)
        cb_grid.setContentsMargins(8, 5, 8, 5)
        cb_grid.setSpacing(5)
        cb_grid.addWidget(QLabel("암 길이 L:"), 0, 0)
        self.spn_arm_len = QDoubleSpinBox()
        self.spn_arm_len.setDecimals(1)
        self.spn_arm_len.setRange(10.0, 5000.0)
        self.spn_arm_len.setSuffix(" mm")
        self.spn_arm_len.setValue(200.0)
        self.spn_arm_len.valueChanged.connect(self._update_bl_displacement_calc)
        cb_grid.addWidget(self.spn_arm_len, 0, 1)

        cb_grid.addWidget(QLabel("게이지 변위 Δx:"), 0, 2)
        self.spn_disp_dx = QDoubleSpinBox()
        self.spn_disp_dx.setDecimals(3)
        self.spn_disp_dx.setRange(0.0, 100.0)
        self.spn_disp_dx.setSingleStep(0.01)
        self.spn_disp_dx.setSuffix(" mm")
        self.spn_disp_dx.setValue(0.100)
        self.spn_disp_dx.valueChanged.connect(self._update_bl_displacement_calc)
        cb_grid.addWidget(self.spn_disp_dx, 0, 3)

        self.lbl_disp_calc = QLabel("다이얼게이지 환산 백래쉬  =  0.0286°  ( 1.72 arcmin )")
        self.lbl_disp_calc.setFont(QFont("Consolas", 10, QFont.Weight.Bold))
        self.lbl_disp_calc.setStyleSheet("color: #38BDF8;")
        cb_grid.addWidget(self.lbl_disp_calc, 1, 0, 1, 4)
        lyt.addWidget(calc_box)

        return tab

    def _make_metric_card(self, parent_layout: QVBoxLayout, title: str, init_val: str) -> QLabel:
        card = QFrame(self)
        card.setObjectName("MetricCard")
        v = QVBoxLayout(card)
        v.setContentsMargins(8, 4, 8, 4)
        v.setSpacing(1)
        t_lbl = QLabel(title)
        t_lbl.setStyleSheet("color: #94A3B8; font-size: 11px;")
        val_lbl = QLabel(init_val)
        val_lbl.setWordWrap(True)
        val_lbl.setFont(QFont("Consolas", 11, QFont.Weight.Bold))
        v.addWidget(t_lbl)
        v.addWidget(val_lbl)
        parent_layout.addWidget(card)
        return val_lbl

    # -----------------------------------------------------------------------
    # Bottom Panel: Real-Time TX/RX CAN 16-Hex Monitor
    # -----------------------------------------------------------------------
    def _create_bottom_log_panel(self) -> QWidget:
        panel = QWidget(self)
        vbox = QVBoxLayout(panel)
        vbox.setContentsMargins(8, 4, 8, 8)
        vbox.setSpacing(4)

        hdr = QHBoxLayout()
        lbl = QLabel("📡 실시간 TX / RX CAN 패킷 모니터 (11-bit ID, HEX + SUM-8 CRC)")
        lbl.setStyleSheet("font-weight: bold;")
        hdr.addWidget(lbl)

        self.lbl_usb_hint = QLabel("")
        self.lbl_usb_hint.setStyleSheet("color: #38BDF8; padding-left: 12px;")
        hdr.addWidget(self.lbl_usb_hint)
        hdr.addStretch(1)

        self.chk_hide_poll = QCheckBox("20Hz 주기 폴링 패킷 숨기기 (제어/설정 패킷만 표시)")
        self.chk_hide_poll.setChecked(True)
        self.chk_hide_poll.toggled.connect(self._on_hide_poll_toggled)
        hdr.addWidget(self.chk_hide_poll)

        self.btn_pause_log = QPushButton("⏸ 로그 일시정지")
        self.btn_pause_log.setCheckable(True)
        self.btn_pause_log.toggled.connect(self._on_pause_log_toggled)
        hdr.addWidget(self.btn_pause_log)

        btn_clear = QPushButton("🗑️ 지우기")
        btn_clear.clicked.connect(lambda: self.txt_packet_log.clear())
        hdr.addWidget(btn_clear)

        btn_save = QPushButton("💾 로그 저장")
        btn_save.clicked.connect(self._on_export_log)
        hdr.addWidget(btn_save)

        vbox.addLayout(hdr)

        self.txt_packet_log = QPlainTextEdit()
        self.txt_packet_log.setReadOnly(True)
        self.txt_packet_log.setMaximumBlockCount(1500)
        self.txt_packet_log.setFont(QFont("Consolas", 10))
        vbox.addWidget(self.txt_packet_log, 1)

        return panel

    # -----------------------------------------------------------------------
    # Signal Wiring & Event Handlers
    # -----------------------------------------------------------------------
    def _connect_signals(self) -> None:
        self.can_mgr.sig_connection_changed.connect(self._on_connection_changed)
        self.can_mgr.sig_scan_progress.connect(self._on_scan_progress)
        self.can_mgr.sig_scan_finished.connect(self._on_scan_finished)
        self.can_mgr.sig_config_updated.connect(self._on_config_updated)
        self.can_mgr.sig_command_ack.connect(self._on_command_ack)
        self.can_mgr.sig_packet_batch.connect(self._on_packet_batch)
        self.can_mgr.sig_error.connect(self._on_driver_error)

    def _refresh_usb_hint(self) -> None:
        devs = MksCanManager.list_gs_usb_devices()
        if devs:
            self.lbl_usb_hint.setText(f"감지된 candleLight: {', '.join(devs)}")
        else:
            self.lbl_usb_hint.setText("감지된 candleLight USB 없음 (장비 미연결 시 상단에서 'Mock 시뮬레이터' 선택 가능)")

    def _on_probe_usb_clicked(self) -> None:
        devs = MksCanManager.list_gs_usb_devices()
        self._refresh_usb_hint()
        if devs:
            QMessageBox.information(self, "candleLight 장치 감지됨", "감지된 gs_usb 어댑터 목록:\n\n" + "\n".join(devs))
        else:
            QMessageBox.information(
                self,
                "candleLight 장치 미감지",
                "현재 연결된 candleLight (gs_usb) 어댑터가 감지되지 않았습니다.\n\n"
                "• 실물 어댑터 연결 시: USB 연결 및 WinUSB 드라이버(Zadig)를 확인하세요.\n"
                "• 오프라인 UI 테스트 시: 인터페이스를 'Mock 시뮬레이터'로 선택 후 Connect 하세요.",
            )

    def _on_iface_changed(self) -> None:
        iface = self.cmb_iface.currentData()
        if iface == "socketcan":
            self.edt_channel.setText("can0")
        elif iface == "slcan":
            self.edt_channel.setText("/dev/ttyACM0" if sys.platform.startswith("linux") else "COM3")
        else:
            self.edt_channel.setText("0")

    def _on_connect_clicked(self) -> None:
        if self.can_mgr.is_connected:
            self._stop_macro()
            self.can_mgr.disconnect_bus()
            return

        iface = self.cmb_iface.currentData()
        ch = self.edt_channel.text().strip() or "0"
        bitrate = int(self.cmb_bitrate.currentData())
        ok = self.can_mgr.connect_bus(interface=iface, channel=ch, bitrate=bitrate)
        if ok:
            # Automatically trigger initial motor scan for instant usability
            QTimer.singleShot(120, self._on_scan_clicked)

    def _on_connection_changed(self, connected: bool, desc: str) -> None:
        self.btn_connect.setText("🔌 Disconnect" if connected else "🔌 Connect")
        if connected:
            self.btn_connect.setStyleSheet(
                "QPushButton { background-color: #DC2626; color: white; border: none; padding: 6px 14px; }"
                "QPushButton:hover { background-color: #B91C1C; }"
            )
            self.lbl_conn_badge.setText(f"● {desc}")
            self.lbl_conn_badge.setStyleSheet("color: #10B981; font-weight: bold; padding: 0 6px;")
        else:
            self.btn_connect.setStyleSheet(
                "QPushButton { background-color: #2563EB; color: white; border: none; padding: 6px 14px; }"
                "QPushButton:hover { background-color: #1D4ED8; }"
            )
            self.lbl_conn_badge.setText("● Disconnected")
            self.lbl_conn_badge.setStyleSheet("color: #94A3B8; font-weight: bold; padding: 0 6px;")
            self.dial_widget.update_telemetry(0.0, 0.0, 1.0, False, False, online=False)

        self.cmb_iface.setEnabled(not connected)
        self.edt_channel.setEnabled(not connected)
        self.cmb_bitrate.setEnabled(not connected)
        self.btn_scan.setEnabled(connected)
        self.btn_all_enable.setEnabled(connected)
        self.btn_all_disable.setEnabled(connected)
        self.btn_probe_single.setEnabled(connected)

    def _on_scan_clicked(self) -> None:
        if not self.can_mgr.is_connected:
            return
        s_id = self.spn_scan_start.value()
        e_id = max(s_id, self.spn_scan_end.value())
        self.spn_scan_end.setValue(e_id)
        self.prg_scan.setVisible(True)
        self.prg_scan.setRange(0, e_id - s_id + 1)
        self.prg_scan.setValue(0)
        self.btn_scan.setEnabled(False)
        self.can_mgr.scan_motors_async(start_id=s_id, end_id=e_id, gear_ratios=self._saved_gear_ratios)

    def _on_scan_progress(self, current: int, total: int, msg: str) -> None:
        self.prg_scan.setMaximum(total)
        self.prg_scan.setValue(current)
        self.lbl_bus_summary.setText(msg)

    def _on_scan_finished(self, discovered_ids: list) -> None:
        self.prg_scan.setVisible(False)
        self.btn_scan.setEnabled(self.can_mgr.is_connected)
        self.tree_motors.clear()
        self._tree_items.clear()

        if not discovered_ids:
            self.lbl_bus_summary.setText(
                "⚠️ 응답하는 모터가 없습니다. 전원(12~24V), CAN H/L 배선, Bitrate(500K)를 확인하세요."
            )
            return

        for cid in discovered_ids:
            snap = self.can_mgr.get_motor_snapshot(cid)
            if snap is None:
                continue
            if cid in self._saved_aliases:
                with self.can_mgr._state_lock:
                    self.can_mgr.motors[cid].joint_alias = self._saved_aliases[cid]
                snap = self.can_mgr.get_motor_snapshot(cid) or snap
            self._add_or_update_tree_item(snap)

        count = len(discovered_ids)
        mode_desc = "단독 1축 연결됨" if count == 1 else f"다축 {count}개 모터 연결됨"
        self.lbl_bus_summary.setText(f"✅ 스캔 완료: {mode_desc} (IDs: {', '.join(map(str, discovered_ids))})")

        # Select first discovered motor automatically
        first_item = self._tree_items.get(discovered_ids[0])
        if first_item is not None:
            self.tree_motors.setCurrentItem(first_item)

    def _on_probe_single_id(self) -> None:
        if not self.can_mgr.is_connected:
            return
        cid = self.spn_direct_id.value()
        self.can_mgr.scan_motors_async(start_id=cid, end_id=cid, gear_ratios=self._saved_gear_ratios)

    def _add_or_update_tree_item(self, snap: MotorState) -> None:
        item = self._tree_items.get(snap.can_id)
        alias_prefix = f"{snap.joint_alias} " if snap.joint_alias else ""
        title = f"{alias_prefix}[ID:{snap.can_id:02d}] {snap.model_name}"
        ratio_txt = f"{snap.safe_gear_ratio:g}:1"
        deg_txt = f"{snap.output_deg:+.1f}°"
        if snap.stalled:
            st_txt = "⚠️ STALL"
        elif snap.enabled:
            st_txt = "● ON"
        else:
            st_txt = "○ OFF"

        if item is None:
            item = QTreeWidgetItem([title, ratio_txt, deg_txt, st_txt])
            item.setData(0, Qt.ItemDataRole.UserRole, snap.can_id)
            item.setFont(2, QFont("Consolas", 10))
            self.tree_motors.addTopLevelItem(item)
            self._tree_items[snap.can_id] = item
        else:
            item.setText(0, title)
            item.setText(1, ratio_txt)
            item.setText(2, deg_txt)
            item.setText(3, st_txt)
        item.setToolTip(0, f"{title} | FW: {snap.fw_version} | Motor: {snap.motor_deg:+.2f}° | Output: {snap.output_deg:+.2f}°")

        if snap.stalled:
            item.setForeground(3, QColor("#EF4444"))
        elif snap.enabled:
            item.setForeground(3, QColor("#10B981"))
        else:
            item.setForeground(3, QColor("#94A3B8"))

    def _on_tree_selection_changed(self) -> None:
        items = self.tree_motors.selectedItems()
        if not items:
            return
        cid = int(items[0].data(0, Qt.ItemDataRole.UserRole))
        if self._macro_worker is not None and self._macro_worker.isRunning():
            self._stop_macro()
        self.can_mgr.set_active_motor(cid)
        snap = self.can_mgr.get_motor_snapshot(cid)
        if snap:
            self._sync_selected_motor_controls(snap)
            self._sync_config_widgets_from_state(snap)

    def _sync_selected_motor_controls(self, snap: MotorState) -> None:
        self._syncing_gear_ui = True
        try:
            alias_str = f" ({snap.joint_alias})" if snap.joint_alias else ""
            self.lbl_selected_motor_title.setText(
                f"선택된 모터: [ID:{snap.can_id:02d}] {snap.model_name}{alias_str} — {snap.fw_version}"
            )
            self.lbl_ct_header.setText(
                f"[ID:{snap.can_id:02d}] {snap.model_name}{alias_str} | 감속비 1 : {snap.safe_gear_ratio:g} | 최대허용전류 {snap.max_current_limit_ma} mA"
            )
            self.edt_joint_alias.setText(snap.joint_alias)
            self.spn_gear_left.setValue(snap.safe_gear_ratio)
            self.spn_gear_right.setValue(snap.safe_gear_ratio)

            spn_ma = self._cfg_widgets.get(0x83)
            if isinstance(spn_ma, QSpinBox):
                spn_ma.setMaximum(snap.max_current_limit_ma)
            spn_id = self._cfg_widgets.get(0x8B)
            if isinstance(spn_id, QSpinBox):
                spn_id.setValue(snap.can_id)
        finally:
            self._syncing_gear_ui = False

    def _sync_config_widgets_from_state(self, snap: MotorState) -> None:
        self._syncing_cfg_widgets = True
        try:
            val_map = {
                0x82: snap.work_mode,
                0x83: snap.working_current_ma,
                0x9B: snap.holding_ratio_idx,
                0x84: snap.microsteps,
                0x85: snap.en_active_level,
                0x86: snap.dir_polarity,
                0x87: snap.auto_sdd,
                0x88: snap.stall_protect,
                0x89: snap.mplyer,
                0x8A: snap.can_rate_idx,
            }
            for code, val in val_map.items():
                w = self._cfg_widgets.get(code)
                if isinstance(w, QComboBox):
                    idx = w.findData(val)
                    if idx >= 0:
                        w.setCurrentIndex(idx)
                elif isinstance(w, QSpinBox):
                    w.setValue(val)
        finally:
            self._syncing_cfg_widgets = False

    def _on_config_updated(self, can_id: int, _code: int) -> None:
        if can_id == self.can_mgr.active_motor_id:
            snap = self.can_mgr.get_motor_snapshot(can_id)
            if snap:
                self._sync_config_widgets_from_state(snap)

    # -----------------------------------------------------------------------
    # Gear Ratio & Alias Real-Time Sync
    # -----------------------------------------------------------------------
    def _apply_new_gear_ratio(self, value: float) -> None:
        if self._syncing_gear_ui:
            return
        self._syncing_gear_ui = True
        try:
            self.spn_gear_left.setValue(value)
            self.spn_gear_right.setValue(value)
            cid = self.can_mgr.active_motor_id
            if cid is not None:
                self._saved_gear_ratios[cid] = value
                self.can_mgr.set_gear_ratio(cid, value)
                self._save_local_config()
                snap = self.can_mgr.get_motor_snapshot(cid)
                if snap:
                    self._sync_selected_motor_controls(snap)
        finally:
            self._syncing_gear_ui = False

    def _on_gear_left_changed(self, value: float) -> None:
        self._apply_new_gear_ratio(value)

    def _on_gear_right_changed(self, value: float) -> None:
        self._apply_new_gear_ratio(value)

    def _on_alias_edited(self) -> None:
        cid = self.can_mgr.active_motor_id
        if cid is None:
            return
        alias = self.edt_joint_alias.text().strip()
        self._saved_aliases[cid] = alias
        with self.can_mgr._state_lock:
            if cid in self.can_mgr.motors:
                self.can_mgr.motors[cid].joint_alias = alias
        self._save_local_config()
        snap = self.can_mgr.get_motor_snapshot(cid)
        if snap:
            self._add_or_update_tree_item(snap)
            self._sync_selected_motor_controls(snap)

    def _on_ref_axis_changed(self) -> None:
        use_out = bool(self.cmb_ref_axis.currentData())
        self.dial_widget.set_reference_mode(use_out)

    # -----------------------------------------------------------------------
    # 20Hz Periodic UI Rendering (Dial, Metric Cards, Control Table, Tree)
    # -----------------------------------------------------------------------
    def _periodic_ui_refresh(self) -> None:
        if not self.can_mgr.is_connected:
            return

        # Update all scanned motors in Device Tree
        with self.can_mgr._state_lock:
            ids = list(self.can_mgr.motors.keys())
        for cid in ids:
            s = self.can_mgr.get_motor_snapshot(cid)
            if s:
                self._add_or_update_tree_item(s)

        active_id = self.can_mgr.active_motor_id
        if active_id is None:
            return
        snap = self.can_mgr.get_motor_snapshot(active_id)
        if snap is None:
            return

        # 1. Update Left Dual Angle Label
        self.lbl_dual_angle_info.setText(
            f"모터축: {snap.motor_deg:+.2f}°  |  출력축(÷{snap.safe_gear_ratio:g}): {snap.output_deg:+.2f}°"
        )

        # 2. Update Dial Gauge
        self.dial_widget.update_telemetry(
            motor_deg=snap.motor_deg,
            output_deg=snap.output_deg,
            gear_ratio=snap.safe_gear_ratio,
            enabled=snap.enabled,
            stalled=snap.stalled,
            online=snap.online,
        )

        # 3. Update Right Metric Cards & Torque Switch
        if snap.supports_0x38 is False:
            self.lbl_card_voltage.setText("N/A (0x38 미지원 FW)")
            self.lbl_card_current.setText(f"설정: {snap.working_current_ma} mA")
        elif snap.voltage_mv is not None and snap.current_ma is not None:
            self.lbl_card_voltage.setText(f"{snap.voltage_mv / 1000.0:.2f} V")
            self.lbl_card_current.setText(f"{snap.current_ma} mA  (설정 {snap.working_current_ma}mA)")
        else:
            self.lbl_card_voltage.setText("--.-- V")
            self.lbl_card_current.setText(f"설정: {snap.working_current_ma} mA")

        if abs(snap.safe_gear_ratio - 1.0) > 1e-3:
            self.lbl_card_speed.setText(f"출력 {snap.output_rpm:+.1f} RPM  (모터 {snap.speed_rpm:+d})")
            self.lbl_card_error.setText(f"출력 {snap.output_error_deg:+.2f}°  (모터 {snap.motor_error_deg:+.2f}°)")
        else:
            self.lbl_card_speed.setText(f"{snap.speed_rpm:+d} RPM")
            self.lbl_card_error.setText(f"{snap.motor_error_deg:+.2f}°")

        self.btn_torque_toggle.blockSignals(True)
        self.btn_torque_toggle.setChecked(snap.enabled)
        if snap.enabled:
            self.btn_torque_toggle.setText("⚡ Torque ON — 잠김 (0xF3)")
            self.btn_torque_toggle.setStyleSheet(
                "QPushButton { background-color: #059669; color: white; border: 1px solid #34D399; font-weight: bold; }"
                "QPushButton:hover { background-color: #047857; }"
            )
        else:
            self.btn_torque_toggle.setText("🔓 Torque OFF — 해제 (0xF3)")
            self.btn_torque_toggle.setStyleSheet("")
        self.btn_torque_toggle.blockSignals(False)

        # 4. Update Center Control Table Cells
        self._update_control_table_values(snap)

        # 5. Update Peak-to-Peak Backlash Tracker if active
        if self._bl_capturing:
            m_deg = snap.motor_deg
            if self._bl_min_mot_deg is None or m_deg < self._bl_min_mot_deg:
                self._bl_min_mot_deg = m_deg
            if self._bl_max_mot_deg is None or m_deg > self._bl_max_mot_deg:
                self._bl_max_mot_deg = m_deg
            mot_span = self._bl_max_mot_deg - self._bl_min_mot_deg
            out_span = mot_span / snap.safe_gear_ratio
            cnt_span = int(round((mot_span / 360.0) * ENCODER_CPR))
            out_min = self._bl_min_mot_deg / snap.safe_gear_ratio
            out_max = self._bl_max_mot_deg / snap.safe_gear_ratio
            self.lbl_bl_main_result.setText(f"{out_span:.4f}°   ( {out_span * 60.0:.2f} arcmin )")
            self.lbl_bl_sub_result.setText(
                f"모터 원축 유격: {mot_span:.3f}° ({cnt_span} cnt)  |  출력축 Min {out_min:+.3f}° ~ Max {out_max:+.3f}°"
            )

    def _set_table_row_text(self, code: int, raw_txt: str, phys_txt: str) -> None:
        r = self._row_map.get(code)
        if r is None:
            return
        it_raw = self.tbl_control.item(r, 3)
        it_val = self.tbl_control.item(r, 4)
        if it_raw and it_raw.text() != raw_txt:
            it_raw.setText(raw_txt)
            it_raw.setToolTip(raw_txt)
        if it_val and it_val.text() != phys_txt:
            it_val.setText(phys_txt)
            it_val.setToolTip(phys_txt)

    def _update_control_table_values(self, s: MotorState) -> None:
        hx = lambda b: b.hex(" ").upper() if b else "-"

        self._set_table_row_text(
            0x40,
            f"{hx(s.raw_version)} (HW={s.hw_type})",
            f"{s.model_name} | FW {s.fw_version} | Calibrated: {'YES' if s.calibrated else 'NO'}",
        )
        self._set_table_row_text(
            0x31,
            f"{hx(s.raw_encoder)} ({s.encoder_counts})",
            f"출력축: {s.output_deg:+.2f}° ({s.output_rad:+.3f} rad) | 모터축: {s.motor_deg:+.2f}°",
        )
        self._set_table_row_text(
            0x32,
            f"{hx(s.raw_speed)} ({s.speed_rpm})",
            f"모터: {s.speed_rpm:+d} RPM | 출력축: {s.output_rpm:+.2f} RPM ({'CCW' if s.speed_rpm > 0 else ('CW' if s.speed_rpm < 0 else '정지')})",
        )
        if s.supports_0x38 is False:
            self._set_table_row_text(0x38, "FF FF (미지원)", f"0x38 미지원 펌웨어 (설정 전류: {s.working_current_ma} mA)")
        elif s.voltage_mv is not None and s.current_ma is not None:
            self._set_table_row_text(
                0x38,
                f"{hx(s.raw_vi)} ({s.voltage_mv}, {s.current_ma})",
                f"{s.voltage_mv / 1000.0:.2f} V ({s.voltage_mv} mV)  /  {s.current_ma} mA",
            )
        self._set_table_row_text(
            0x39,
            f"{hx(s.raw_error)} ({s.angle_error_raw})",
            f"모터 오차: {s.motor_error_deg:+.3f}° | 출력축 오차: {s.output_error_deg:+.3f}°",
        )
        self._set_table_row_text(
            0x3A,
            f"0x{int(s.enabled):02X} ({int(s.enabled)})",
            "Torque ON (Shaft Locked)" if s.enabled else "Torque OFF (Free Shaft)",
        )
        self._set_table_row_text(
            0x3E,
            f"0x{int(s.stalled):02X} ({int(s.stalled)})",
            "⚠️ STALLED (구속 보호 작동!)" if s.stalled else "정상 (Normal)",
        )
        self._set_table_row_text(
            0xF1,
            f"0x{s.run_status:02X} ({s.run_status})",
            RUN_STATUS_TEXT.get(s.run_status, str(s.run_status)),
        )
        # Config values
        self._set_table_row_text(0x82, f"0x{s.work_mode:02X} ({s.work_mode})", WORK_MODES.get(s.work_mode, f"0x{s.work_mode:02X}"))
        self._set_table_row_text(0x83, f"0x{s.working_current_ma:04X} ({s.working_current_ma})", f"{s.working_current_ma} mA (최대 {s.max_current_limit_ma} mA)")
        hold_pct = (s.holding_ratio_idx + 1) * 10
        self._set_table_row_text(0x9B, f"0x{s.holding_ratio_idx:02X} ({s.holding_ratio_idx})", f"{hold_pct}% ({int(s.working_current_ma * hold_pct / 100)} mA 상당)")
        self._set_table_row_text(0x84, f"0x{(0 if s.microsteps == 256 else s.microsteps):02X} ({s.microsteps})", f"{s.microsteps} Microsteps")
        self._set_table_row_text(0x85, f"0x{s.en_active_level:02X}", EN_ACTIVE_LEVELS.get(s.en_active_level, "-"))
        self._set_table_row_text(0x86, f"0x{s.dir_polarity:02X}", DIR_POLARITIES.get(s.dir_polarity, "-"))
        self._set_table_row_text(0x87, f"0x{s.auto_sdd:02X}", BOOL_OPTIONS.get(s.auto_sdd, "-"))
        self._set_table_row_text(0x88, f"0x{s.stall_protect:02X}", BOOL_OPTIONS.get(s.stall_protect, "-"))
        self._set_table_row_text(0x89, f"0x{s.mplyer:02X}", BOOL_OPTIONS.get(s.mplyer, "-"))
        self._set_table_row_text(0x8A, f"0x{s.can_rate_idx:02X}", CAN_BITRATES.get(s.can_rate_idx, "-"))
        self._set_table_row_text(0x8B, f"0x{s.can_id:03X} ({s.can_id})", f"현재 ID = {s.can_id}")

    # -----------------------------------------------------------------------
    # Control Table & Motion Action Handlers
    # -----------------------------------------------------------------------
    def _with_active_id(self, fn) -> None:
        cid = self.can_mgr.active_motor_id
        if not self.can_mgr.is_connected or cid is None:
            QMessageBox.warning(self, "모터 미선택", "먼저 CAN 연결 후 제어할 모터를 스캔/선택하세요.")
            return
        fn(cid)

    def _on_refresh_config_clicked(self) -> None:
        self._with_active_id(self.can_mgr.request_full_config_refresh)

    def _on_apply_combo_param(self, code: int, cmb: QComboBox) -> None:
        val = int(cmb.currentData())

        def _do(cid: int) -> None:
            if code == 0x8A:
                ans = QMessageBox.question(
                    self,
                    "CAN 통신 속도 변경 주의",
                    f"모터(ID:{cid})의 CAN 속도를 '{cmb.currentText()}'로 변경하시겠습니까?\n"
                    "변경 후에는 상단 어댑터 Bitrate도 동일하게 맞춰야 통신됩니다.",
                )
                if ans != QMessageBox.StandardButton.Yes:
                    return
            if code == 0x82:
                self.can_mgr.set_work_mode(cid, val)
            elif code == 0x9B:
                self.can_mgr.set_holding_ratio(cid, val)
            else:
                self.can_mgr.set_u8_config(cid, code, val, f"Set 0x{code:02X} -> {cmb.currentText()}")

        self._with_active_id(_do)

    def _on_apply_current(self, ma: int) -> None:
        def _do(cid: int) -> None:
            snap = self.can_mgr.get_motor_snapshot(cid)
            limit = snap.max_current_limit_ma if snap else 3000
            if ma > limit:
                QMessageBox.warning(
                    self,
                    "전류 상한 초과",
                    f"현재 모터 모델의 최대 허용 전류는 {limit} mA입니다. {limit} mA로 제한하여 설정합니다.",
                )
            self.can_mgr.set_working_current(cid, min(ma, limit))

        self._with_active_id(_do)

    def _on_change_can_id(self, new_id: int) -> None:
        def _do(old_id: int) -> None:
            if old_id == new_id:
                QMessageBox.information(self, "동일 ID", f"이미 CAN ID가 {new_id}입니다.")
                return
            ans = QMessageBox.question(
                self,
                "Slave CAN ID 변경 확인",
                f"선택된 모터의 CAN ID를 [{old_id}] → [{new_id}](으)로 변경하시겠습니까?\n"
                "(버스에 동일한 새 ID를 가진 다른 모터가 없어야 합니다.)",
            )
            if ans != QMessageBox.StandardButton.Yes:
                return
            # Preserve gear ratio & alias under the new ID
            if old_id in self._saved_gear_ratios:
                self._saved_gear_ratios[new_id] = self._saved_gear_ratios[old_id]
            if old_id in self._saved_aliases:
                self._saved_aliases[new_id] = self._saved_aliases[old_id]
            self._save_local_config()
            self.can_mgr.change_slave_can_id(old_id, new_id)
            QTimer.singleShot(200, self._on_scan_clicked)

        self._with_active_id(_do)

    def _on_torque_toggle_clicked(self, checked: bool) -> None:
        self._with_active_id(lambda cid: self.can_mgr.set_torque(cid, checked))

    def _on_set_zero_clicked(self) -> None:
        def _do(cid: int) -> None:
            self._stop_macro()
            self.dial_widget.set_target_angle(0.0)
            self.can_mgr.set_zero_position(cid)

        self._with_active_id(_do)

    def _on_calibrate_clicked(self) -> None:
        def _do(cid: int) -> None:
            ans = QMessageBox.question(
                self,
                "엔코더 캘리브레이션 (0x80)",
                f"모터 [ID:{cid}] 엔코더 캘리브레이션을 실행하시겠습니까?\n\n"
                "⚠️ 주의: 반드시 모터 축에 부하가 연결되지 않은(무부하) 상태에서 실행하세요!",
            )
            if ans == QMessageBox.StandardButton.Yes:
                self._stop_macro()
                self.can_mgr.calibrate_encoder(cid)

        self._with_active_id(_do)

    def _on_reboot_clicked(self) -> None:
        def _do(cid: int) -> None:
            self._stop_macro()
            self.can_mgr.reboot_motor(cid)

        self._with_active_id(_do)

    def _ensure_bus_mode_and_torque(self, cid: int) -> bool:
        snap = self.can_mgr.get_motor_snapshot(cid)
        if snap is None:
            return False
        if snap.work_mode < 0x03:
            ans = QMessageBox.question(
                self,
                "펄스 모드 감지됨",
                f"현재 모터 작업 모드가 '{WORK_MODES.get(snap.work_mode)}'로 설정되어 있어 CAN 위치 명령이 무시될 수 있습니다.\n\n"
                "즉시 '05: SR_vFOC (CAN FOC)' 모드로 전환 후 이동할까요?",
            )
            if ans == QMessageBox.StandardButton.Yes:
                self.can_mgr.set_work_mode(cid, 0x05)
                time.sleep(0.03)
            else:
                return False
        if not snap.enabled:
            self.can_mgr.set_torque(cid, True)
            time.sleep(0.02)
        return True

    def _on_shortcut_move(self, deg_val: float, force_abs: bool) -> None:
        def _do(cid: int) -> None:
            self._stop_macro()
            if not self._ensure_bus_mode_and_torque(cid):
                return
            use_out = bool(self.cmb_ref_axis.currentData())
            spd = self.spn_speed.value()
            acc = self.spn_acc.value()
            is_abs = force_abs or self.chk_shortcut_abs.isChecked()
            if is_abs:
                self.dial_widget.set_target_angle(deg_val)
                self.can_mgr.move_absolute_deg(cid, deg_val, spd, acc, use_output_shaft=use_out)
            else:
                snap = self.can_mgr.get_motor_snapshot(cid)
                cur = (snap.output_deg if use_out else snap.motor_deg) if snap else 0.0
                self.dial_widget.set_target_angle(cur + deg_val)
                self.can_mgr.move_relative_deg(cid, deg_val, spd, acc, use_output_shaft=use_out)

        self._with_active_id(_do)

    def _on_direct_move(self, absolute: bool) -> None:
        def _do(cid: int) -> None:
            self._stop_macro()
            if not self._ensure_bus_mode_and_torque(cid):
                return
            use_out = bool(self.cmb_ref_axis.currentData())
            target = self.spn_target_deg.value()
            spd = self.spn_speed.value()
            acc = self.spn_acc.value()
            if absolute:
                self.dial_widget.set_target_angle(target)
                self.can_mgr.move_absolute_deg(cid, target, spd, acc, use_output_shaft=use_out)
            else:
                snap = self.can_mgr.get_motor_snapshot(cid)
                cur = (snap.output_deg if use_out else snap.motor_deg) if snap else 0.0
                self.dial_widget.set_target_angle(cur + target)
                self.can_mgr.move_relative_deg(cid, target, spd, acc, use_output_shaft=use_out)

        self._with_active_id(_do)

    # -----------------------------------------------------------------------
    # Custom Macro CRUD & Background Execution
    # -----------------------------------------------------------------------
    def _refresh_macro_ui_list(self, select_idx: Optional[int] = None) -> None:
        if not hasattr(self, "cmb_quick_macro") or not hasattr(self, "tbl_macros"):
            return
        cur_idx = select_idx if select_idx is not None else max(0, self.cmb_quick_macro.currentIndex())

        self.cmb_quick_macro.blockSignals(True)
        self.cmb_quick_macro.clear()
        for m in self._custom_macros:
            rep = int(m.get("repeat", 0))
            rep_tag = "∞" if rep == 0 else f"{rep}회"
            self.cmb_quick_macro.addItem(f"{m.get('name', '매크로')} [{rep_tag}]")
        if self._custom_macros:
            safe_idx = min(max(0, cur_idx), len(self._custom_macros) - 1)
            self.cmb_quick_macro.setCurrentIndex(safe_idx)
        self.cmb_quick_macro.blockSignals(False)

        self.tbl_macros.blockSignals(True)
        self.tbl_macros.setRowCount(len(self._custom_macros))
        for r, m in enumerate(self._custom_macros):
            name_txt = str(m.get("name", f"매크로 #{r + 1}"))
            summary_txt = summarize_macro_steps(m)
            rep = int(m.get("repeat", 0))
            rep_txt = "무한" if rep == 0 else f"{rep} 회"

            it_n = QTableWidgetItem(name_txt)
            it_n.setToolTip(name_txt)
            it_s = QTableWidgetItem(summary_txt)
            it_s.setToolTip(summary_txt)
            it_r = QTableWidgetItem(rep_txt)
            it_r.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

            self.tbl_macros.setItem(r, 0, it_n)
            self.tbl_macros.setItem(r, 1, it_s)
            self.tbl_macros.setItem(r, 2, it_r)
        if self._custom_macros:
            safe_idx = min(max(0, cur_idx), len(self._custom_macros) - 1)
            self.tbl_macros.selectRow(safe_idx)
        self.tbl_macros.blockSignals(False)

        has_any = len(self._custom_macros) > 0
        self.btn_macro_run_quick.setEnabled(has_any)
        self.btn_mgr_run.setEnabled(has_any)

    def _on_macro_table_row_changed(self, row: int, *_args) -> None:
        if 0 <= row < self.cmb_quick_macro.count():
            self.cmb_quick_macro.setCurrentIndex(row)

    def _on_add_custom_macro(self) -> None:
        dlg = MacroEditorDialog(
            parent=self,
            initial_macro=None,
            default_rpm=self.spn_speed.value(),
            default_acc=self.spn_acc.value(),
        )
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._custom_macros.append(dlg.get_macro_data())
            self._save_local_config()
            self._refresh_macro_ui_list(select_idx=len(self._custom_macros) - 1)

    def _on_edit_custom_macro(self) -> None:
        idx = self.tbl_macros.currentRow()
        if idx < 0:
            idx = self.cmb_quick_macro.currentIndex()
        if not (0 <= idx < len(self._custom_macros)):
            QMessageBox.information(self, "매크로 선택", "수정할 매크로를 먼저 선택해 주세요.")
            return
        dlg = MacroEditorDialog(
            parent=self,
            initial_macro=self._custom_macros[idx],
            default_rpm=self.spn_speed.value(),
            default_acc=self.spn_acc.value(),
        )
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._custom_macros[idx] = dlg.get_macro_data()
            self._save_local_config()
            self._refresh_macro_ui_list(select_idx=idx)

    def _on_duplicate_custom_macro(self) -> None:
        idx = self.tbl_macros.currentRow()
        if not (0 <= idx < len(self._custom_macros)):
            return
        copied = json.loads(json.dumps(self._custom_macros[idx]))
        copied["name"] = f"{copied.get('name', '매크로')} (복사본)"
        self._custom_macros.insert(idx + 1, copied)
        self._save_local_config()
        self._refresh_macro_ui_list(select_idx=idx + 1)

    def _on_delete_custom_macro(self) -> None:
        idx = self.tbl_macros.currentRow()
        if not (0 <= idx < len(self._custom_macros)):
            return
        name = self._custom_macros[idx].get("name", "매크로")
        ans = QMessageBox.question(
            self,
            "매크로 삭제 확인",
            f"선택한 매크로 '{name}'을(를) 삭제하시겠습니까?",
        )
        if ans == QMessageBox.StandardButton.Yes:
            self._custom_macros.pop(idx)
            self._save_local_config()
            self._refresh_macro_ui_list(select_idx=max(0, idx - 1))

    def _on_restore_default_macros(self) -> None:
        ans = QMessageBox.question(
            self,
            "기본 매크로 프리셋 추가",
            "기본 매크로 프리셋 3종(360° 연속 회전, ±180° 왕복, ±90° 복귀)을 목록에 복원할까요?",
        )
        if ans == QMessageBox.StandardButton.Yes:
            existing_names = {m.get("name") for m in self._custom_macros}
            for preset in default_custom_macros():
                if preset["name"] not in existing_names:
                    self._custom_macros.append(preset)
            self._save_local_config()
            self._refresh_macro_ui_list()

    def _on_run_quick_macro(self) -> None:
        idx = self.cmb_quick_macro.currentIndex()
        self._run_custom_macro_by_index(idx)

    def _on_run_table_macro(self) -> None:
        idx = self.tbl_macros.currentRow()
        if idx < 0:
            idx = self.cmb_quick_macro.currentIndex()
        self._run_custom_macro_by_index(idx)

    def _run_custom_macro_by_index(self, idx: int) -> None:
        if not (0 <= idx < len(self._custom_macros)):
            QMessageBox.warning(self, "매크로 없음", "실행할 매크로를 먼저 추가하거나 선택해 주세요.")
            return
        macro_def = json.loads(json.dumps(self._custom_macros[idx]))

        def _do(cid: int) -> None:
            if self._macro_worker is not None and self._macro_worker.isRunning():
                self._stop_macro()
            if not self._ensure_bus_mode_and_torque(cid):
                return

            use_out = bool(self.cmb_ref_axis.currentData())
            worker = MotionMacroWorker(
                manager=self.can_mgr,
                can_id=cid,
                mode=MotionMacroWorker.MODE_CUSTOM_SEQUENCE,
                speed_rpm=self.spn_speed.value(),
                acc=self.spn_acc.value(),
                use_output_shaft=use_out,
                custom_macro=macro_def,
                parent=self,
            )
            worker.sig_status.connect(self.lbl_macro_status.setText)
            worker.sig_status.connect(self.lbl_mgr_macro_status.setText)
            worker.sig_target_changed.connect(self.dial_widget.set_target_angle)
            worker.sig_finished_clean.connect(self._on_macro_finished)
            self._macro_worker = worker
            self._set_macro_buttons_running(True)
            worker.start()

        self._with_active_id(_do)

    def _set_macro_buttons_running(self, running: bool) -> None:
        self.btn_macro_stop.setEnabled(running)
        self.btn_mgr_stop.setEnabled(running)
        self.btn_bl_stop.setEnabled(running)
        has_any = len(self._custom_macros) > 0
        self.btn_macro_run_quick.setEnabled((not running) and has_any)
        self.btn_mgr_run.setEnabled((not running) and has_any)

    def _on_toggle_bl_peak(self, checked: bool) -> None:
        if checked:
            self._stop_macro()
            cid = self.can_mgr.active_motor_id
            if cid is not None and self.can_mgr.is_connected:
                # Release torque so user can freely rock the input coupling between gear teeth
                self.can_mgr.set_torque(cid, False)
            self._bl_min_mot_deg = None
            self._bl_max_mot_deg = None
            self._bl_capturing = True
            self.lbl_bl_mode_badge.setText("● 실시간 피크 측정 중 (Torque OFF)")
            self.btn_bl_peak.setText("⏹ 피크 측정 중지 (현재 값 홀드)")
            self.btn_bl_peak.setStyleSheet(
                "QPushButton { background-color: #059669; color: white; border: none; font-weight: bold; }"
            )
            self.lbl_bl_macro_status.setText("출력축을 고정한 상태에서 입력축을 좌우 끝까지 살살 흔들어 주세요.")
        else:
            self._bl_capturing = False
            self.lbl_bl_mode_badge.setText("측정값 홀드됨")
            self.btn_bl_peak.setText("📏 [방법1-수동] 피크 측정 시작 (Torque OFF 흔들기)")
            self.btn_bl_peak.setStyleSheet("")
            self.lbl_bl_macro_status.setText("피크 측정 홀드 완료.")

    def _on_reset_bl_peak(self) -> None:
        self._bl_min_mot_deg = None
        self._bl_max_mot_deg = None
        self.lbl_bl_main_result.setText("0.0000°   ( 0.00 arcmin )")
        self.lbl_bl_sub_result.setText("모터 원축 유격: 0.000° (0 cnt)  |  출력축 Min 0.000° ~ Max 0.000°")

    def _on_start_bl_auto_lock(self) -> None:
        def _do(cid: int) -> None:
            if self.btn_bl_peak.isChecked():
                self.btn_bl_peak.setChecked(False)
            if self._macro_worker is not None and self._macro_worker.isRunning():
                self._stop_macro()
                return
            ans = QMessageBox.question(
                self,
                "약토크 자동 치면 밀착 측정 확인",
                "감속기 [출력축]이 바이스나 지그에 단단히 고정되어 있습니까?\n\n"
                f"• 설정된 약토크 전류({self.spn_bl_ma.value()} mA)로 좌/우 기어 치면을 살살 밀어 유격을 자동 계측한 뒤 원래 전류로 복구합니다.",
            )
            if ans != QMessageBox.StandardButton.Yes:
                return
            if not self._ensure_bus_mode_and_torque(cid):
                return
            self.lbl_bl_mode_badge.setText("🤖 약토크 자동 계측 중...")
            worker = MotionMacroWorker(
                manager=self.can_mgr,
                can_id=cid,
                mode=MotionMacroWorker.MODE_BACKLASH_TORQUE_LOCK,
                speed_rpm=12,
                acc=5,
                use_output_shaft=True,
                dwell_sec=1.2,
                approach_deg=2.5,
                probe_ma=self.spn_bl_ma.value(),
                parent=self,
            )
            worker.sig_status.connect(self.lbl_bl_macro_status.setText)
            worker.sig_backlash_measured.connect(self._on_auto_backlash_measured)
            worker.sig_finished_clean.connect(self._on_macro_finished)
            self._macro_worker = worker
            self._set_macro_buttons_running(True)
            worker.start()

        self._with_active_id(_do)

    def _on_start_bl_hysteresis(self) -> None:
        def _do(cid: int) -> None:
            if self.btn_bl_peak.isChecked():
                self.btn_bl_peak.setChecked(False)
            if self._macro_worker is not None and self._macro_worker.isRunning():
                self._stop_macro()
                return
            if not self._ensure_bus_mode_and_torque(cid):
                return
            self.lbl_bl_mode_badge.setText("🎯 양방향 0° 반복 중")
            worker = MotionMacroWorker(
                manager=self.can_mgr,
                can_id=cid,
                mode=MotionMacroWorker.MODE_BACKLASH_HYSTERESIS,
                speed_rpm=self.spn_speed.value(),
                acc=self.spn_acc.value(),
                use_output_shaft=True,
                dwell_sec=self.spn_bl_dwell.value(),
                approach_deg=self.spn_bl_approach.value(),
                parent=self,
            )
            worker.sig_status.connect(self.lbl_bl_macro_status.setText)
            worker.sig_target_changed.connect(self.dial_widget.set_target_angle)
            worker.sig_finished_clean.connect(self._on_macro_finished)
            self._macro_worker = worker
            self._set_macro_buttons_running(True)
            worker.start()

        self._with_active_id(_do)

    def _on_auto_backlash_measured(self, out_diff_deg: float, mot_diff_deg: float) -> None:
        cnt_span = int(round((mot_diff_deg / 360.0) * ENCODER_CPR))
        self.lbl_bl_mode_badge.setText("✅ 자동 계측 완료")
        self.lbl_bl_main_result.setText(f"{out_diff_deg:.4f}°   ( {out_diff_deg * 60.0:.2f} arcmin )")
        self.lbl_bl_sub_result.setText(
            f"모터 원축 이동량: {mot_diff_deg:.3f}° ({cnt_span} cnt)  |  약토크({self.spn_bl_ma.value()} mA) 치면 밀착 기준"
        )

    def _update_bl_displacement_calc(self) -> None:
        arm_l = max(1.0, self.spn_arm_len.value())
        dx = self.spn_disp_dx.value()
        deg = (dx / arm_l) * (180.0 / math.pi)
        arcmin = deg * 60.0
        self.lbl_disp_calc.setText(f"다이얼게이지 환산 백래쉬  =  {deg:.4f}°  ( {arcmin:.2f} arcmin )")

    def _stop_macro(self) -> None:
        if self._macro_worker is not None and self._macro_worker.isRunning():
            self._macro_worker.request_stop()
            self._macro_worker.wait(600)
        self._macro_worker = None
        self._set_macro_buttons_running(False)
        self.lbl_macro_status.setText("매크로 대기 중 (Idle)")
        self.lbl_mgr_macro_status.setText("매크로 정지됨 (Idle)")
        self.lbl_bl_macro_status.setText("시퀀스 정지됨 (Idle)")

    def _on_macro_finished(self, msg: str) -> None:
        self._set_macro_buttons_running(False)
        self.lbl_macro_status.setText(msg)
        self.lbl_mgr_macro_status.setText(msg)
        self.lbl_bl_macro_status.setText(msg)

    def _on_all_estop_clicked(self) -> None:
        self._stop_macro()
        if self.can_mgr.is_connected:
            self.can_mgr.emergency_stop_all(disable_torque=False)
            self.lbl_macro_status.setText("🚨 긴급 정지(0xF7) 전송 완료! (ESC)")
            self.lbl_mgr_macro_status.setText("🚨 긴급 정지(0xF7) 전송 완료! (ESC)")
            self.lbl_bl_macro_status.setText("🚨 긴급 정지(0xF7) 전송 완료! (ESC)")
            self.statusBar().showMessage("🚨 EMERGENCY STOP (0xF7) 실행됨!", 5000)

    def _on_estop_and_free_clicked(self) -> None:
        self._stop_macro()
        if self.can_mgr.is_connected:
            self.can_mgr.emergency_stop_all(disable_torque=True)
            self.lbl_macro_status.setText("🔓 긴급 정지 + 전체 토크 해제(힘 빼기) 완료! (F12)")
            self.lbl_mgr_macro_status.setText("🔓 긴급 정지 + 전체 토크 해제(힘 빼기) 완료! (F12)")
            self.lbl_bl_macro_status.setText("🔓 긴급 정지 + 전체 토크 해제(힘 빼기) 완료! (F12)")
            self.statusBar().showMessage("🔓 긴급 정지 + 전체 토크 해제 완료!", 5000)

    def _on_command_ack(self, can_id: int, code: int, status: int, summary: str) -> None:
        if code in (0x80, 0x92, 0x3D, 0x41, 0x8B):
            self.statusBar().showMessage(f"[ID:{can_id:02d}] {summary}", 4000)

    def _on_driver_error(self, err_msg: str) -> None:
        QMessageBox.critical(self, "CAN 통신 오류", err_msg)

    # -----------------------------------------------------------------------
    # Bottom HEX Log Handling & Theme Toggle
    # -----------------------------------------------------------------------
    def _on_hide_poll_toggled(self, checked: bool) -> None:
        self._hide_polling_logs = checked

    def _on_pause_log_toggled(self, paused: bool) -> None:
        self._log_paused = paused
        self.btn_pause_log.setText("▶️ 로그 재개" if paused else "⏸ 로그 일시정지")

    def _on_packet_batch(self, batch: List[CanPacketLog]) -> None:
        if self._log_paused or not batch:
            return
        lines: List[str] = []
        for pkt in batch:
            if self._hide_polling_logs and pkt.is_polling:
                continue
            hex_str = " ".join(f"{b:02X}" for b in pkt.data)
            arrow = "TX ->" if pkt.direction == "TX" else "RX <-"
            lines.append(
                f"{pkt.timestamp}  [{arrow}]  ID:0x{pkt.can_id:03X}  DLC:{len(pkt.data)}  |  {hex_str:<24}  |  {pkt.summary}"
            )
        if lines:
            self.txt_packet_log.appendPlainText("\n".join(lines))
            self.txt_packet_log.moveCursor(QTextCursor.MoveOperation.End)

    def _on_export_log(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "CAN 패킷 로그 저장", "mks_can_log.txt", "Text Files (*.txt);;All Files (*)")
        if path:
            Path(path).write_text(self.txt_packet_log.toPlainText(), encoding="utf-8")

    def _on_toggle_theme(self) -> None:
        self._apply_theme(not self._dark_mode)
        self._save_local_config()

    def _apply_theme(self, dark: bool) -> None:
        self._dark_mode = dark
        self.setStyleSheet(build_stylesheet(dark))
        self.dial_widget.set_theme(dark)
        self.btn_theme.setText("☀️ Light" if dark else "🌙 Dark")

    def closeEvent(self, event) -> None:  # noqa: N802
        self._stop_macro()
        self.can_mgr.disconnect_bus()
        self._save_local_config()
        super().closeEvent(event)


def main() -> None:
    app = QApplication(sys.argv)
    app.setApplicationName("MKS_Servo_Wizard")
    win = MksServoWizardWindow()
    win.showMaximized()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
