"""
MKS SERVO42D / 57D CAN Protocol Driver & Background Polling Manager
Based on Makerbase MKS SERVO42D/57D CAN User Manual V1.0.9.

Supports:
- Windows native candleLight USB-CAN adapter via python-can (`gs_usb` + `libusb-package`)
- Optional `slcan` serial adapter fallback
- Built-in 6-axis (J1~J6) hardware-accurate `mock` simulator for offline preview/testing
- 20Hz focused telemetry polling for the selected motor + round-robin bus health summary
"""

from __future__ import annotations

import math
import os
import queue
import struct
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, Dict, List, Optional, Sequence, Set, Tuple

from PyQt6.QtCore import QObject, pyqtSignal


# ---------------------------------------------------------------------------
# Windows libusb bootstrap for gs_usb (candleLight)
# ---------------------------------------------------------------------------
def ensure_libusb_backend() -> Optional[str]:
    """Ensure pyusb / gs_usb automatically finds libusb-1.0.dll on Windows."""
    dll_path: Optional[str] = None
    try:
        import libusb_package  # type: ignore
        import usb.backend.libusb1 as libusb1  # type: ignore

        dll_path = libusb_package.get_library_path()
        if dll_path:
            dll_dir = os.path.dirname(str(dll_path))
            if os.path.isdir(dll_dir):
                if hasattr(os, "add_dll_directory"):
                    try:
                        os.add_dll_directory(dll_dir)
                    except OSError:
                        pass
                current_path = os.environ.get("PATH", "")
                if dll_dir.lower() not in current_path.lower():
                    os.environ["PATH"] = dll_dir + os.pathsep + current_path

        orig_get_backend = libusb1.get_backend
        if not getattr(orig_get_backend, "_mks_patched", False):
            def _patched_get_backend(find_library=None):
                backend = orig_get_backend(find_library=find_library)
                if backend is None:
                    backend = orig_get_backend(find_library=libusb_package.find_library)
                return backend

            setattr(_patched_get_backend, "_mks_patched", True)
            libusb1.get_backend = _patched_get_backend
    except Exception:
        pass
    return str(dll_path) if dll_path else None


ensure_libusb_backend()


# ---------------------------------------------------------------------------
# Protocol Constants & Lookup Tables (Manual V1.0.9)
# ---------------------------------------------------------------------------
ENCODER_CPR: int = 16384          # 0x4000 counts = 360.0 deg
ERROR_CPR: int = 51200            # 51200 raw units = 360.0 deg (Manual p.29)
INT24_MAX: int = 8_388_607        # +0x7FFFFF
INT24_MIN: int = -8_388_607       # -0x7FFFFF (Manual p.86, p.90)

BOARD_TYPES: Dict[int, str] = {
    1: "MKS SERVO42D (485)",
    2: "MKS SERVO42D",
    3: "MKS SERVO57D (485)",
    4: "MKS SERVO57D",
    5: "MKS SERVO28D (485)",
    6: "MKS SERVO28D",
    7: "MKS SERVO35D (485)",
    8: "MKS SERVO35D",
}

WORK_MODES: Dict[int, str] = {
    0x00: "00: CR_OPEN (Pulse Open)",
    0x01: "01: CR_CLOSE (Pulse Close)",
    0x02: "02: CR_vFOC (Pulse FOC)",
    0x03: "03: SR_OPEN (CAN Open)",
    0x04: "04: SR_CLOSE (CAN Close)",
    0x05: "05: SR_vFOC (CAN FOC)",
}

HOLD_RATIOS: Dict[int, str] = {
    0x00: "10% (0x00)",
    0x01: "20% (0x01)",
    0x02: "30% (0x02)",
    0x03: "40% (0x03)",
    0x04: "50% (0x04)",
    0x05: "60% (0x05)",
    0x06: "70% (0x06)",
    0x07: "80% (0x07)",
    0x08: "90% (0x08)",
}

EN_ACTIVE_LEVELS: Dict[int, str] = {
    0x00: "00: Low (L)",
    0x01: "01: High (H)",
    0x02: "02: Hold (Always ON)",
}

DIR_POLARITIES: Dict[int, str] = {
    0x00: "00: CW",
    0x01: "01: CCW",
}

BOOL_OPTIONS: Dict[int, str] = {
    0x00: "00: Disable",
    0x01: "01: Enable",
}

CAN_BITRATES: Dict[int, str] = {
    0x00: "00: 125 Kbps",
    0x01: "01: 250 Kbps",
    0x02: "02: 500 Kbps",
    0x03: "03: 1 Mbps",
}

RUN_STATUS_TEXT: Dict[int, str] = {
    0: "Query Fail (0)",
    1: "Stop (1)",
    2: "Accelerating (2)",
    3: "Decelerating (3)",
    4: "Full Speed (4)",
    5: "Homing (5)",
    6: "Calibrating (6)",
}

CMD_NAMES: Dict[int, str] = {
    0x00: "Read Config Param",
    0x30: "Read Carry Encoder",
    0x31: "Read Cumulative Encoder",
    0x32: "Read Speed (RPM)",
    0x38: "Read Voltage/Current",
    0x39: "Read Angle Error",
    0x3A: "Read Enable Status",
    0x3D: "Release Stall",
    0x3E: "Read Stall Status",
    0x3F: "Factory Restore",
    0x40: "Read HW/FW Version",
    0x41: "Software Reboot",
    0x80: "Calibrate Encoder",
    0x82: "Set Work Mode",
    0x83: "Set Working Current",
    0x84: "Set Microsteps",
    0x85: "Set EN Pin Level",
    0x86: "Set Pulse Direction",
    0x87: "Set OLED AutoSDD",
    0x88: "Set Stall Protect",
    0x89: "Set 256 Interpolation",
    0x8A: "Set CAN Bitrate",
    0x8B: "Set Slave CAN ID",
    0x92: "Set Current Pos Zero",
    0x9B: "Set Holding Current %",
    0xF1: "Query Run Status",
    0xF3: "Set Torque Enable",
    0xF4: "Move Relative Coord",
    0xF5: "Move Absolute Coord",
    0xF6: "Speed Mode Control",
    0xF7: "EMERGENCY STOP",
}

POLLING_CODES: Set[int] = {0x30, 0x31, 0x32, 0x38, 0x39, 0x3A, 0x3E, 0xF1}
CONFIG_READABLE_CODES: Tuple[int, ...] = (
    0x82, 0x83, 0x9B, 0x84, 0x85, 0x86, 0x87, 0x88, 0x89, 0x8A
)


# ---------------------------------------------------------------------------
# Motor Telemetry & Configuration Dataclass
# ---------------------------------------------------------------------------
@dataclass
class MotorState:
    can_id: int
    online: bool = True
    hw_type: int = 2
    model_name: str = "MKS SERVO42D"
    calibrated: bool = True
    fw_version: str = "-"
    raw_version: bytes = b""

    # Real-time telemetry
    encoder_counts: int = 0
    raw_encoder: bytes = b""
    speed_rpm: int = 0
    raw_speed: bytes = b""
    voltage_mv: Optional[int] = None
    current_ma: Optional[int] = None
    raw_vi: bytes = b""
    supports_0x38: Optional[bool] = None
    miss_0x38_count: int = 0

    angle_error_raw: int = 0
    raw_error: bytes = b""
    enabled: bool = False
    raw_enable: bytes = b""
    stalled: bool = False
    raw_stall: bytes = b""
    run_status: int = 1
    last_motion_status: int = 0

    # Configuration parameters (read via 0x00 [code])
    work_mode: int = 0x05
    working_current_ma: int = 1600
    holding_ratio_idx: int = 0x04  # 50%
    microsteps: int = 16
    en_active_level: int = 0x00
    dir_polarity: int = 0x00
    auto_sdd: int = 0x00
    stall_protect: int = 0x00
    mplyer: int = 0x01
    can_rate_idx: int = 0x02

    # Host-side per-axis setting
    gear_ratio: float = 1.0
    joint_alias: str = ""
    last_rx_time: float = field(default_factory=time.monotonic)

    @property
    def max_current_limit_ma(self) -> int:
        return 5200 if self.hw_type in (3, 4) else 3000

    @property
    def safe_gear_ratio(self) -> float:
        return self.gear_ratio if self.gear_ratio > 1e-6 else 1.0

    @property
    def motor_deg(self) -> float:
        return (self.encoder_counts / float(ENCODER_CPR)) * 360.0

    @property
    def motor_rad(self) -> float:
        return (self.encoder_counts / float(ENCODER_CPR)) * (2.0 * math.pi)

    @property
    def output_deg(self) -> float:
        return self.motor_deg / self.safe_gear_ratio

    @property
    def output_rad(self) -> float:
        return self.motor_rad / self.safe_gear_ratio

    @property
    def motor_single_turn_deg(self) -> float:
        return self.motor_deg % 360.0

    @property
    def output_single_turn_deg(self) -> float:
        return self.output_deg % 360.0

    @property
    def output_rpm(self) -> float:
        return self.speed_rpm / self.safe_gear_ratio

    @property
    def motor_error_deg(self) -> float:
        return (self.angle_error_raw / float(ERROR_CPR)) * 360.0

    @property
    def output_error_deg(self) -> float:
        return self.motor_error_deg / self.safe_gear_ratio


@dataclass
class CanPacketLog:
    timestamp: str
    direction: str  # "TX" or "RX"
    can_id: int
    data: bytes
    summary: str
    is_polling: bool = False


# ---------------------------------------------------------------------------
# Pure MKS Protocol Codec (Stateless, Unit-Testable)
# ---------------------------------------------------------------------------
class MksProtocol:
    """Stateless builder and parser for MKS SERVO42D/57D CAN V1.0.9 frames."""

    @staticmethod
    def calc_crc(can_id: int, payload: Sequence[int] | bytes) -> int:
        return (can_id + sum(payload)) & 0xFF

    @classmethod
    def build_frame(cls, can_id: int, payload: Sequence[int] | bytes) -> bytes:
        raw = bytes(b & 0xFF for b in payload)
        if len(raw) > 7:
            raise ValueError(f"CAN payload before CRC cannot exceed 7 bytes (got {len(raw)})")
        crc = cls.calc_crc(can_id, raw)
        return raw + bytes([crc])

    @classmethod
    def verify_crc(cls, can_id: int, data: bytes) -> bool:
        if len(data) < 2:
            return False
        expected = cls.calc_crc(can_id, data[:-1])
        return expected == data[-1]

    @staticmethod
    def pack_int24(value: int) -> bytes:
        clamped = max(INT24_MIN, min(INT24_MAX, int(round(value))))
        return (clamped & 0xFFFFFF).to_bytes(3, byteorder="big", signed=False)

    @staticmethod
    def unpack_int24(raw3: bytes) -> int:
        if len(raw3) != 3:
            raise ValueError("int24 requires exactly 3 bytes")
        return int.from_bytes(raw3, byteorder="big", signed=True)

    @staticmethod
    def unpack_int48(raw6: bytes) -> int:
        if len(raw6) != 6:
            raise ValueError("int48 requires exactly 6 bytes")
        return int.from_bytes(raw6, byteorder="big", signed=True)

    @staticmethod
    def deg_to_counts(deg: float, gear_ratio: float = 1.0, use_output_shaft: bool = True) -> int:
        ratio = gear_ratio if (use_output_shaft and gear_ratio > 1e-6) else 1.0
        motor_deg = deg * ratio
        return int(round((motor_deg / 360.0) * ENCODER_CPR))

    @staticmethod
    def counts_to_deg(counts: int, gear_ratio: float = 1.0, use_output_shaft: bool = True) -> float:
        motor_deg = (counts / float(ENCODER_CPR)) * 360.0
        if use_output_shaft and gear_ratio > 1e-6:
            return motor_deg / gear_ratio
        return motor_deg

    # --- Read Command Builders ---
    @classmethod
    def cmd_read_simple(cls, can_id: int, code: int) -> bytes:
        return cls.build_frame(can_id, [code])

    @classmethod
    def cmd_read_encoder(cls, can_id: int) -> bytes:
        return cls.cmd_read_simple(can_id, 0x31)

    @classmethod
    def cmd_read_speed(cls, can_id: int) -> bytes:
        return cls.cmd_read_simple(can_id, 0x32)

    @classmethod
    def cmd_read_voltage_current(cls, can_id: int) -> bytes:
        return cls.cmd_read_simple(can_id, 0x38)

    @classmethod
    def cmd_read_angle_error(cls, can_id: int) -> bytes:
        return cls.cmd_read_simple(can_id, 0x39)

    @classmethod
    def cmd_read_enable_status(cls, can_id: int) -> bytes:
        return cls.cmd_read_simple(can_id, 0x3A)

    @classmethod
    def cmd_read_stall_status(cls, can_id: int) -> bytes:
        return cls.cmd_read_simple(can_id, 0x3E)

    @classmethod
    def cmd_read_version(cls, can_id: int) -> bytes:
        return cls.cmd_read_simple(can_id, 0x40)

    @classmethod
    def cmd_read_run_status(cls, can_id: int) -> bytes:
        return cls.cmd_read_simple(can_id, 0xF1)

    @classmethod
    def cmd_read_config_param(cls, can_id: int, param_code: int) -> bytes:
        """Manual 5.1.10 (p.32): [0x00, code, CRC]."""
        return cls.build_frame(can_id, [0x00, param_code & 0xFF])

    # --- Configuration & Control Command Builders ---
    @classmethod
    def cmd_calibrate(cls, can_id: int) -> bytes:
        """0x80 0x00: Calibrate encoder (unloaded)."""
        return cls.build_frame(can_id, [0x80, 0x00])

    @classmethod
    def cmd_set_work_mode(cls, can_id: int, mode: int) -> bytes:
        """0x82 [mode]: 0x00~0x05 (0x05=SR_vFOC)."""
        return cls.build_frame(can_id, [0x82, mode & 0xFF])

    @classmethod
    def cmd_set_working_current(cls, can_id: int, current_ma: int, save: bool = True) -> bytes:
        """0x83 [mA_hi] [mA_lo] (saved) or + [0x00] (unsaved, V1.0.7+)."""
        ma = max(0, min(5200, int(current_ma)))
        hi, lo = (ma >> 8) & 0xFF, ma & 0xFF
        if save:
            return cls.build_frame(can_id, [0x83, hi, lo])
        return cls.build_frame(can_id, [0x83, hi, lo, 0x00])

    @classmethod
    def cmd_set_holding_current_ratio(cls, can_id: int, ratio_idx: int) -> bytes:
        """0x9B [ratio]: 0x00(10%) ~ 0x08(90%)."""
        idx = max(0, min(8, int(ratio_idx)))
        return cls.build_frame(can_id, [0x9B, idx])

    @classmethod
    def cmd_set_microsteps(cls, can_id: int, microsteps: int) -> bytes:
        """0x84 [mstep]: 1~256 (256 encoded as 0x00 in uint8_t)."""
        ms = max(1, min(256, int(microsteps)))
        encoded = 0x00 if ms == 256 else (ms & 0xFF)
        return cls.build_frame(can_id, [0x84, encoded])

    @classmethod
    def cmd_set_u8_param(cls, can_id: int, code: int, value: int) -> bytes:
        return cls.build_frame(can_id, [code & 0xFF, value & 0xFF])

    @classmethod
    def cmd_set_can_id(cls, can_id: int, new_id: int) -> bytes:
        """0x8B [id_hi] [id_lo]: 1 ~ 2047 (0x7FF)."""
        nid = max(1, min(0x7FF, int(new_id)))
        return cls.build_frame(can_id, [0x8B, (nid >> 8) & 0xFF, nid & 0xFF])

    @classmethod
    def cmd_set_zero(cls, can_id: int) -> bytes:
        """0x92: Set current position as zero."""
        return cls.build_frame(can_id, [0x92])

    @classmethod
    def cmd_release_stall(cls, can_id: int) -> bytes:
        """0x3D: Clear stall protection state."""
        return cls.build_frame(can_id, [0x3D])

    @classmethod
    def cmd_factory_restore(cls, can_id: int) -> bytes:
        """0x3F: Restore factory parameters."""
        return cls.build_frame(can_id, [0x3F])

    @classmethod
    def cmd_reboot(cls, can_id: int) -> bytes:
        """0x41: Software reset and restart motor."""
        return cls.build_frame(can_id, [0x41])

    @classmethod
    def cmd_set_enable(cls, can_id: int, enable: bool) -> bytes:
        """0xF3 [0x01/0x00]: Torque ON / OFF."""
        return cls.build_frame(can_id, [0xF3, 0x01 if enable else 0x00])

    @classmethod
    def cmd_move_rel_axis(cls, can_id: int, speed_rpm: int, acc: int, rel_counts: int) -> bytes:
        """
        Manual 11.3.1 (p.86) 0xF4 Coordinate Relative Motion:
        [0xF4, speed_hi, speed_lo, acc, rel_b2, rel_b1, rel_b0, CRC]
        speed: uint16_t (0~3000 RPM)
        acc: uint8_t (0~255)
        rel_counts: signed int24_t (-8,388,607 ~ +8,388,607)
        """
        spd = max(0, min(3000, int(round(speed_rpm))))
        ac = max(0, min(255, int(round(acc))))
        rel_bytes = cls.pack_int24(rel_counts)
        payload = bytes([0xF4, (spd >> 8) & 0xFF, spd & 0xFF, ac]) + rel_bytes
        return cls.build_frame(can_id, payload)

    @classmethod
    def cmd_move_abs_axis(cls, can_id: int, speed_rpm: int, acc: int, abs_counts: int) -> bytes:
        """
        Manual 11.4.1 (p.90) 0xF5 Coordinate Absolute Motion:
        [0xF5, speed_hi, speed_lo, acc, abs_b2, abs_b1, abs_b0, CRC]
        """
        spd = max(0, min(3000, int(round(speed_rpm))))
        ac = max(0, min(255, int(round(acc))))
        abs_bytes = cls.pack_int24(abs_counts)
        payload = bytes([0xF5, (spd >> 8) & 0xFF, spd & 0xFF, ac]) + abs_bytes
        return cls.build_frame(can_id, payload)

    @classmethod
    def cmd_stop_axis(cls, can_id: int, acc: int = 10, cmd_code: int = 0xF5) -> bytes:
        """Manual 11.3.2 / 11.4.2: Deceleration stop matching active 0xF4 or 0xF5 command."""
        ac = max(0, min(255, int(round(acc))))
        code = 0xF4 if cmd_code == 0xF4 else 0xF5
        return cls.build_frame(can_id, [code, 0x00, 0x00, ac, 0x00, 0x00, 0x00])

    @classmethod
    def cmd_speed_mode(cls, can_id: int, speed_rpm: int, acc: int, cw: bool = False) -> bytes:
        """Manual 10.1 (p.72) 0xF6: b2 = (dir<<7) | ((speed>>8)&0x0F), b3 = speed&0xFF, b4 = acc."""
        spd = max(0, min(3000, int(round(abs(speed_rpm)))))
        ac = max(0, min(255, int(round(acc))))
        b2 = ((0x80 if cw else 0x00) | ((spd >> 8) & 0x0F)) & 0xFF
        b3 = spd & 0xFF
        return cls.build_frame(can_id, [0xF6, b2, b3, ac])

    @classmethod
    def cmd_estop(cls, can_id: int = 0x00) -> bytes:
        """0xF7: Immediate Emergency Stop (can_id=0x00 broadcasts to all motors)."""
        return cls.build_frame(can_id, [0xF7])

    @staticmethod
    def decode_fw_bytes(fw_bytes: bytes) -> str:
        if len(fw_bytes) >= 3:
            return f"V{fw_bytes[0]}.{fw_bytes[1]}.{fw_bytes[2]}"
        if len(fw_bytes) == 2:
            b0, b1 = fw_bytes[0], fw_bytes[1]
            val16 = (b0 << 8) | b1
            if 100 <= val16 <= 999:
                return f"V{val16 // 100}.{(val16 // 10) % 10}.{val16 % 10}"
            if b1 >= 0x10 and (b1 & 0x0F) <= 9 and (b1 >> 4) <= 9:
                return f"V{b0}.{b1 >> 4}.{b1 & 0x0F}"
            return f"V{b0}.0.{b1}"
        if len(fw_bytes) == 1:
            return f"V1.0.{fw_bytes[0]}"
        return "-"


# ---------------------------------------------------------------------------
# Offline 6-Axis Hardware-Accurate Simulator (Mock Backend)
# ---------------------------------------------------------------------------
@dataclass
class _SimMotor:
    can_id: int
    hw_type: int  # 2=42D, 4=57D
    counts: float = 0.0
    target_counts: float = 0.0
    moving: bool = False
    speed_cmd_rpm: int = 0
    current_rpm: float = 0.0
    acc: int = 10
    enabled: bool = True
    stalled: bool = False
    work_mode: int = 0x05
    working_ma: int = 1600
    hold_idx: int = 0x04
    microsteps: int = 16
    en_level: int = 0x00
    dir_pol: int = 0x00
    auto_sdd: int = 0x00
    stall_protect: int = 0x01
    mplyer: int = 0x01
    can_rate: int = 0x02


class MockCanBackend:
    """Simulates a 6-axis MKS CAN bus (J1~J3: 57D, J4~J6: 42D) with physics."""

    def __init__(self) -> None:
        self._rx_queue: "queue.Queue[Tuple[int, bytes]]" = queue.Queue()
        self._lock = threading.Lock()
        self._running = True
        self.motors: Dict[int, _SimMotor] = {
            1: _SimMotor(can_id=1, hw_type=4, working_ma=3200),
            2: _SimMotor(can_id=2, hw_type=4, working_ma=3200),
            3: _SimMotor(can_id=3, hw_type=4, working_ma=2800),
            4: _SimMotor(can_id=4, hw_type=2, working_ma=1600),
            5: _SimMotor(can_id=5, hw_type=2, working_ma=1600),
            6: _SimMotor(can_id=6, hw_type=2, working_ma=1400),
        }
        self._sim_thread = threading.Thread(target=self._physics_loop, daemon=True)
        self._sim_thread.start()

    def shutdown(self) -> None:
        self._running = False
        if self._sim_thread.is_alive():
            self._sim_thread.join(timeout=0.5)

    def _physics_loop(self) -> None:
        last = time.perf_counter()
        while self._running:
            time.sleep(0.01)
            now = time.perf_counter()
            dt = min(0.05, now - last)
            last = now
            with self._lock:
                for m in list(self.motors.values()):
                    if not m.enabled or m.stalled or not m.moving:
                        m.current_rpm = 0.0
                        continue
                    diff = m.target_counts - m.counts
                    if abs(diff) <= 4.0:
                        m.counts = m.target_counts
                        m.current_rpm = 0.0
                        m.moving = False
                        # Active completion frame (F5/F4 status=2)
                        self._enqueue(m.can_id, [0xF5, 0x02])
                    else:
                        sign = 1.0 if diff > 0 else -1.0
                        rpm = float(max(10, m.speed_cmd_rpm))
                        counts_per_sec = (rpm / 60.0) * ENCODER_CPR
                        step = counts_per_sec * dt
                        if abs(diff) <= step:
                            m.counts = m.target_counts
                            m.current_rpm = 0.0
                            m.moving = False
                            self._enqueue(m.can_id, [0xF5, 0x02])
                        else:
                            m.counts += sign * step
                            m.current_rpm = sign * rpm

    def _enqueue(self, can_id: int, payload: Sequence[int] | bytes) -> None:
        frame = MksProtocol.build_frame(can_id, payload)
        self._rx_queue.put((can_id, frame))

    def send(self, can_id: int, data: bytes) -> None:
        if not MksProtocol.verify_crc(can_id, data):
            return
        code = data[0]
        with self._lock:
            if can_id == 0x00:
                # Broadcast: execute without reply (Manual p.25)
                for m in list(self.motors.values()):
                    self._apply_broadcast(m, code, data)
                return

            m = self.motors.get(can_id)
            if m is None:
                return

            if code == 0x40:
                b2 = ((1 if True else 0) << 4) | (m.hw_type & 0x0F)
                self._enqueue(can_id, [0x40, b2, 1, 0, 9])
            elif code == 0x31:
                c_int = int(round(m.counts))
                b6 = c_int.to_bytes(6, byteorder="big", signed=True)
                self._enqueue(can_id, bytes([0x31]) + b6)
            elif code == 0x32:
                rpm_i = max(-3000, min(3000, int(round(m.current_rpm))))
                self._enqueue(can_id, bytes([0x32]) + rpm_i.to_bytes(2, "big", signed=True))
            elif code == 0x38:
                mv = 24100 + int(30 * math.sin(time.perf_counter() * 2.0))
                if not m.enabled:
                    ma = 45
                elif m.moving:
                    ma = min(m.working_ma, int(m.working_ma * 0.68))
                else:
                    ma = int(m.working_ma * ((m.hold_idx + 1) * 0.10) * 0.35)
                self._enqueue(can_id, struct.pack(">BHH", 0x38, mv, ma))
            elif code == 0x39:
                err_counts = int(round((m.target_counts - m.counts) * (ERROR_CPR / ENCODER_CPR))) if m.moving else 0
                err_counts = max(-50000, min(50000, err_counts))
                self._enqueue(can_id, bytes([0x39]) + err_counts.to_bytes(4, "big", signed=True))
            elif code == 0x3A:
                self._enqueue(can_id, [0x3A, 1 if m.enabled else 0])
            elif code == 0x3E:
                self._enqueue(can_id, [0x3E, 1 if m.stalled else 0])
            elif code == 0xF1:
                st = 4 if m.moving else 1
                self._enqueue(can_id, [0xF1, st])
            elif code == 0x00 and len(data) >= 3:
                pcode = data[1]
                self._handle_read_config(m, pcode)
            elif code == 0x80:
                self._enqueue(can_id, [0x80, 0x01])
            elif code == 0x82 and len(data) >= 3:
                m.work_mode = data[1]
                self._enqueue(can_id, [0x82, 0x01])
            elif code == 0x83 and len(data) >= 4:
                m.working_ma = (data[1] << 8) | data[2]
                self._enqueue(can_id, [0x83, 0x01])
            elif code == 0x9B and len(data) >= 3:
                m.hold_idx = data[1]
                self._enqueue(can_id, [0x9B, 0x01])
            elif code == 0x84 and len(data) >= 3:
                m.microsteps = 256 if data[1] == 0 else data[1]
                self._enqueue(can_id, [0x84, 0x01])
            elif code == 0x85 and len(data) >= 3:
                m.en_level = data[1]
                self._enqueue(can_id, [0x85, 0x01])
            elif code == 0x86 and len(data) >= 3:
                m.dir_pol = data[1]
                self._enqueue(can_id, [0x86, 0x01])
            elif code == 0x87 and len(data) >= 3:
                m.auto_sdd = data[1]
                self._enqueue(can_id, [0x87, 0x01])
            elif code == 0x88 and len(data) >= 3:
                m.stall_protect = data[1]
                self._enqueue(can_id, [0x88, 0x01])
            elif code == 0x89 and len(data) >= 3:
                m.mplyer = data[1]
                self._enqueue(can_id, [0x89, 0x01])
            elif code == 0x8A and len(data) >= 3:
                m.can_rate = data[1]
                self._enqueue(can_id, [0x8A, 0x01])
            elif code == 0x8B and len(data) >= 4:
                new_id = ((data[1] << 8) | data[2]) & 0x7FF
                if 1 <= new_id <= 2047 and new_id not in self.motors:
                    del self.motors[can_id]
                    m.can_id = new_id
                    self.motors[new_id] = m
                    self._enqueue(can_id, [0x8B, 0x01])
                else:
                    self._enqueue(can_id, [0x8B, 0x00])
            elif code == 0x92:
                m.counts = 0.0
                m.target_counts = 0.0
                m.moving = False
                self._enqueue(can_id, [0x92, 0x01])
            elif code == 0x3D:
                m.stalled = False
                self._enqueue(can_id, [0x3D, 0x01])
            elif code in (0x3F, 0x41):
                m.moving = False
                m.current_rpm = 0.0
                self._enqueue(can_id, [code, 0x01])
            elif code == 0xF3 and len(data) >= 3:
                m.enabled = bool(data[1])
                if not m.enabled:
                    m.moving = False
                    m.current_rpm = 0.0
                self._enqueue(can_id, [0xF3, 0x01])
            elif code == 0xF4 and len(data) == 8:
                spd = (data[1] << 8) | data[2]
                acc = data[3]
                rel = MksProtocol.unpack_int24(data[4:7])
                if spd == 0 and rel == 0:
                    m.moving = False
                    m.target_counts = m.counts
                    m.current_rpm = 0.0
                    self._enqueue(can_id, [0xF4, 0x02])
                elif not m.enabled:
                    self._enqueue(can_id, [0xF4, 0x00])
                else:
                    m.speed_cmd_rpm = spd
                    m.acc = acc
                    m.target_counts = m.counts + rel
                    m.moving = True
                    self._enqueue(can_id, [0xF4, 0x01])
            elif code == 0xF5 and len(data) == 8:
                spd = (data[1] << 8) | data[2]
                acc = data[3]
                abs_c = MksProtocol.unpack_int24(data[4:7])
                if spd == 0 and abs_c == 0:
                    m.moving = False
                    m.target_counts = m.counts
                    m.current_rpm = 0.0
                    self._enqueue(can_id, [0xF5, 0x02])
                elif not m.enabled:
                    self._enqueue(can_id, [0xF5, 0x00])
                else:
                    m.speed_cmd_rpm = spd
                    m.acc = acc
                    m.target_counts = float(abs_c)
                    m.moving = True
                    self._enqueue(can_id, [0xF5, 0x01])
            elif code == 0xF7:
                m.moving = False
                m.target_counts = m.counts
                m.current_rpm = 0.0
                self._enqueue(can_id, [0xF7, 0x01])

    def _apply_broadcast(self, m: _SimMotor, code: int, data: bytes) -> None:
        if code == 0xF7:
            m.moving = False
            m.target_counts = m.counts
            m.current_rpm = 0.0
        elif code == 0xF3 and len(data) >= 3:
            m.enabled = bool(data[1])
            if not m.enabled:
                m.moving = False
                m.current_rpm = 0.0

    def _handle_read_config(self, m: _SimMotor, pcode: int) -> None:
        cid = m.can_id
        if pcode == 0x82:
            self._enqueue(cid, [0x82, m.work_mode])
        elif pcode == 0x83:
            self._enqueue(cid, [0x83, (m.working_ma >> 8) & 0xFF, m.working_ma & 0xFF])
        elif pcode == 0x9B:
            self._enqueue(cid, [0x9B, m.hold_idx])
        elif pcode == 0x84:
            enc = 0 if m.microsteps == 256 else m.microsteps
            self._enqueue(cid, [0x84, enc])
        elif pcode == 0x85:
            self._enqueue(cid, [0x85, m.en_level])
        elif pcode == 0x86:
            self._enqueue(cid, [0x86, m.dir_pol])
        elif pcode == 0x87:
            self._enqueue(cid, [0x87, m.auto_sdd])
        elif pcode == 0x88:
            self._enqueue(cid, [0x88, m.stall_protect])
        elif pcode == 0x89:
            self._enqueue(cid, [0x89, m.mplyer])
        elif pcode == 0x8A:
            self._enqueue(cid, [0x8A, m.can_rate])
        else:
            self._enqueue(cid, [pcode, 0xFF, 0xFF])

    def recv(self, timeout: float = 0.02) -> Optional[Tuple[int, bytes]]:
        try:
            return self._rx_queue.get(timeout=timeout)
        except queue.Empty:
            return None


# ---------------------------------------------------------------------------
# Asynchronous Qt CAN Bus & 20Hz Polling Manager
# ---------------------------------------------------------------------------
class MksCanManager(QObject):
    """Thread-safe CAN manager emitting Qt signals for GUI updates."""

    sig_connection_changed = pyqtSignal(bool, str)
    sig_scan_progress = pyqtSignal(int, int, str)
    sig_scan_finished = pyqtSignal(list)               # List[int] discovered IDs
    sig_motor_updated = pyqtSignal(int)                # can_id updated
    sig_config_updated = pyqtSignal(int, int)          # (can_id, param_code)
    sig_command_ack = pyqtSignal(int, int, int, str)   # (can_id, cmd_code, status, message)
    sig_packet_batch = pyqtSignal(list)                # List[CanPacketLog]
    sig_error = pyqtSignal(str)

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._bus = None
        self._mock: Optional[MockCanBackend] = None
        self._interface_mode: str = "gs_usb"
        self._connected: bool = False

        self._tx_lock = threading.Lock()
        self._state_lock = threading.RLock()
        self.motors: Dict[int, MotorState] = {}
        self._active_id: Optional[int] = None
        self._polling_enabled: bool = True
        self._scanning: bool = False

        # Tracks (can_id, param_code) awaiting 0x00 [code] readback response
        self._pending_config_reads: Dict[Tuple[int, int], float] = {}
        # Tracks 0x38 pending timestamp per ID to detect unsupported FW
        self._pending_0x38: Set[int] = set()

        self._log_buffer: List[CanPacketLog] = []
        self._log_lock = threading.Lock()

        self._stop_event = threading.Event()
        self._rx_thread: Optional[threading.Thread] = None
        self._poll_thread: Optional[threading.Thread] = None

    @property
    def is_connected(self) -> bool:
        return self._connected

    @property
    def active_motor_id(self) -> Optional[int]:
        return self._active_id

    def set_active_motor(self, can_id: Optional[int]) -> None:
        self._active_id = can_id
        if can_id is not None and self._connected:
            self.request_full_config_refresh(can_id)

    def set_polling_enabled(self, enabled: bool) -> None:
        self._polling_enabled = enabled

    def get_motor_snapshot(self, can_id: int) -> Optional[MotorState]:
        with self._state_lock:
            m = self.motors.get(can_id)
            if m is None:
                return None
            # Shallow copy is safe since fields are immutable primitives/bytes
            return MotorState(**m.__dict__)

    def set_gear_ratio(self, can_id: int, ratio: float) -> None:
        with self._state_lock:
            if can_id in self.motors:
                self.motors[can_id].gear_ratio = max(0.001, float(ratio))
        self.sig_motor_updated.emit(can_id)

    @staticmethod
    def list_socketcan_interfaces() -> List[str]:
        """List Linux SocketCAN interfaces (can0, can1, vcan0...) and their UP/DOWN state."""
        if not sys.platform.startswith("linux"):
            return []
        net_dir = "/sys/class/net"
        if not os.path.isdir(net_dir):
            return []
        result: List[str] = []
        for name in sorted(os.listdir(net_dir)):
            if name.startswith(("can", "vcan", "slcan")):
                state = "unknown"
                try:
                    with open(os.path.join(net_dir, name, "operstate"), "r", encoding="utf-8") as f:
                        state = f.read().strip()
                except OSError:
                    pass
                badge = "✅ UP (통신 가능)" if state in ("up", "unknown") else f"⚠️ {state.upper()} (./setup_can0.sh 실행 필요)"
                result.append(f"SocketCAN {name} [{badge}]")
        return result

    @staticmethod
    def list_gs_usb_devices() -> List[str]:
        """Scan connected candleLight / SocketCAN devices and check driver readiness."""
        result: List[str] = []
        if sys.platform.startswith("linux"):
            result.extend(MksCanManager.list_socketcan_interfaces())
        ensure_libusb_backend()
        try:
            import usb.util  # type: ignore
            from gs_usb.gs_usb import GsUsb  # type: ignore

            devs = GsUsb.scan()
            for idx, d in enumerate(devs):
                drv_ok = False
                prod = "candleLight"
                raw_dev = getattr(d, "gs_usb", None)
                if raw_dev is not None:
                    try:
                        raw_dev._ctx.managed_open()
                        drv_ok = True
                        prod = getattr(raw_dev, "product", None) or "candleLight"
                    except Exception:
                        drv_ok = False
                    finally:
                        try:
                            usb.util.dispose_resources(raw_dev)
                        except Exception:
                            pass
                bus = getattr(d, "bus", "?")
                addr = getattr(d, "address", "?")
                if sys.platform.startswith("linux"):
                    drv_tag = "Linux 커널 gs_usb(SocketCAN 권장)" if not drv_ok else "libusb 열기 가능"
                else:
                    drv_tag = "✅ WinUSB 정상" if drv_ok else "⚠️ WinUSB 드라이버 미설치"
                result.append(f"Channel {idx}: {prod} (Bus {bus}, Addr {addr}) [{drv_tag}]")
            return result
        except Exception:
            return result

    def connect_bus(self, interface: str = "gs_usb", channel: int | str = 0, bitrate: int = 500000) -> bool:
        if self._connected:
            self.disconnect_bus()

        self._interface_mode = interface
        self._stop_event.clear()

        try:
            if interface == "mock":
                self._mock = MockCanBackend()
                desc = f"Mock Simulator (J1~J6 Virtual Bus @ {bitrate // 1000}Kbps)"
            elif interface == "socketcan":
                import can  # type: ignore

                ch_name = str(channel).strip() or "can0"
                if ch_name.isdigit():
                    ch_name = f"can{ch_name}"
                try:
                    self._bus = can.Bus(
                        interface="socketcan",
                        channel=ch_name,
                        receive_own_messages=False,
                    )
                except Exception as sc_exc:
                    raise RuntimeError(
                        f"Linux SocketCAN 인터페이스('{ch_name}')를 열 수 없습니다: {sc_exc}\n\n"
                        "[Ubuntu 해결 방법 — 터미널에서 1회 실행]\n"
                        f"  ./setup_can0.sh\n"
                        "또는 직접 입력:\n"
                        f"  sudo ip link set {ch_name} up type can bitrate {bitrate} txqueuelen 1000"
                    ) from sc_exc
                desc = f"SocketCAN ({ch_name})"
            elif interface == "gs_usb":
                ensure_libusb_backend()
                import can  # type: ignore
                from gs_usb.gs_usb import GsUsb  # type: ignore

                ch_idx = int(channel) if str(channel).isdigit() else 0
                devs = GsUsb.scan()
                if not devs:
                    raise RuntimeError(
                        "candleLight (gs_usb) USB-CAN 어댑터를 찾을 수 없습니다.\n\n"
                        "1) USB 케이블 연결 상태를 확인하세요.\n"
                        "2) CANable V2.0이 'candleLight' 펌웨어인지 확인하세요.\n"
                        "3) 장치관리자 또는 Zadig에서 드라이버가 'WinUSB'로 설정되어 있는지 확인하세요.\n"
                        "(장비 없이 UI를 먼저 테스트하려면 인터페이스를 'Mock'으로 선택하세요.)"
                    )
                if ch_idx >= len(devs):
                    raise RuntimeError(f"요청한 gs_usb 채널({ch_idx})이 감지된 장치 수({len(devs)})를 초과합니다.")
                dev = devs[ch_idx]
                try:
                    prod_name = getattr(getattr(dev, "gs_usb", None), "product", None) or "candleLight"
                except Exception:
                    prod_name = "candleLight"
                # Release temporary scan handles before GsUsbBus opens the device
                del dev, devs
                try:
                    self._bus = can.Bus(
                        interface="gs_usb",
                        channel=prod_name,
                        index=ch_idx,
                        bitrate=bitrate,
                    )
                except Exception as usb_exc:
                    err_txt = str(usb_exc)
                    if "Entity not found" in err_txt or "Errno 2" in err_txt:
                        raise RuntimeError(
                            "CANable V2.0 (canable2 gs_usb) 장치는 감지되었으나, Windows 'WinUSB' 드라이버가 아직 연결되지 않았습니다!\n\n"
                            "[30초 해결 방법 — 별도 프로그램 설치 불필요]\n"
                            "1) 윈도우 시작 버튼 우클릭 → '장치 관리자' 실행\n"
                            "2) 느낌표(⚠️)가 떠 있는 'canable2 gs_usb' 우클릭 → '드라이버 업데이트'\n"
                            "3) '내 컴퓨터에서 드라이버 찾아보기' → '컴퓨터의 사용 가능한 드라이버 목록에서 직접 선택'\n"
                            "4) 목록에서 '범용 직렬 버스 장치' 선택 → 'WinUSB 장치' / 'WinUSB 장치' 선택 후 설치!\n"
                            "(또는 Zadig 프로그램에서 'canable2 gs_usb (Interface 0)'를 WinUSB로 설치)"
                        ) from usb_exc
                    if "Access denied" in err_txt or "Errno 13" in err_txt:
                        raise RuntimeError(
                            "USB-CAN 어댑터가 다른 프로그램(Cangaroo 또는 이전 창)에서 이미 열려 있습니다.\n"
                            "다른 CAN 프로그램이나 중복 실행된 창을 닫고 다시 Connect 해주세요."
                        ) from usb_exc
                    raise
                desc = f"gs_usb Ch.{ch_idx} ({prod_name}, {bitrate // 1000}Kbps)"
            elif interface == "slcan":
                import can  # type: ignore

                self._bus = can.Bus(interface="slcan", channel=str(channel), bitrate=bitrate)
                desc = f"slcan ({channel} @ {bitrate // 1000}Kbps)"
            else:
                raise ValueError(f"지원하지 않는 인터페이스: {interface}")

            self._connected = True
            self._rx_thread = threading.Thread(target=self._rx_loop, name="MksCanRx", daemon=True)
            self._poll_thread = threading.Thread(target=self._poll_loop, name="MksCanPoll", daemon=True)
            self._rx_thread.start()
            self._poll_thread.start()
            self.sig_connection_changed.emit(True, desc)
            return True

        except Exception as exc:
            self._connected = False
            self._bus = None
            if self._mock:
                self._mock.shutdown()
                self._mock = None
            self.sig_error.emit(str(exc))
            self.sig_connection_changed.emit(False, "Disconnected")
            return False

    def disconnect_bus(self) -> None:
        self._stop_event.set()
        self._connected = False
        if self._rx_thread and self._rx_thread.is_alive():
            self._rx_thread.join(timeout=0.6)
        if self._poll_thread and self._poll_thread.is_alive():
            self._poll_thread.join(timeout=0.6)
        self._rx_thread = None
        self._poll_thread = None

        if self._bus is not None:
            try:
                self._bus.shutdown()
            except Exception:
                pass
            self._bus = None

        if self._mock is not None:
            self._mock.shutdown()
            self._mock = None

        self._flush_logs()
        self.sig_connection_changed.emit(False, "Disconnected")

    # -----------------------------------------------------------------------
    # Frame Transmission & Logging
    # -----------------------------------------------------------------------
    def send_raw(self, can_id: int, frame: bytes, summary: str = "", is_polling: bool = False) -> bool:
        if not self._connected:
            return False
        with self._tx_lock:
            try:
                if self._mock is not None:
                    self._mock.send(can_id, frame)
                elif self._bus is not None:
                    import can  # type: ignore

                    msg = can.Message(
                        arbitration_id=can_id & 0x7FF,
                        data=frame,
                        is_extended_id=False,
                    )
                    self._bus.send(msg, timeout=0.05)
                self._record_log("TX", can_id, frame, summary or self._describe_frame(frame, is_tx=True), is_polling)
                return True
            except Exception as exc:
                if not is_polling:
                    self.sig_error.emit(f"CAN 송신 오류 (ID 0x{can_id:03X}): {exc}")
                return False

    def _record_log(self, direction: str, can_id: int, data: bytes, summary: str, is_polling: bool) -> None:
        ts = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        entry = CanPacketLog(
            timestamp=ts,
            direction=direction,
            can_id=can_id,
            data=bytes(data),
            summary=summary,
            is_polling=is_polling,
        )
        with self._log_lock:
            self._log_buffer.append(entry)

    def _flush_logs(self) -> None:
        with self._log_lock:
            if not self._log_buffer:
                return
            batch = self._log_buffer[:]
            self._log_buffer.clear()
        self.sig_packet_batch.emit(batch)

    @staticmethod
    def _describe_frame(data: bytes, is_tx: bool) -> str:
        if not data:
            return "Empty"
        code = data[0]
        if is_tx and code == 0x00 and len(data) >= 3:
            sub = data[1]
            return f"Read Config (0x{sub:02X}: {CMD_NAMES.get(sub, 'Param')})"
        return CMD_NAMES.get(code, f"Cmd 0x{code:02X}")

    # -----------------------------------------------------------------------
    # Motor Scanning & High-Level Commands
    # -----------------------------------------------------------------------
    def scan_motors_async(
        self,
        start_id: int = 1,
        end_id: int = 16,
        gear_ratios: Optional[Dict[int, float]] = None,
    ) -> None:
        if not self._connected or self._scanning:
            return

        def _worker() -> None:
            self._scanning = True
            discovered: List[int] = []
            saved_ratios = dict(gear_ratios or {})
            with self._state_lock:
                for cid, m in self.motors.items():
                    saved_ratios.setdefault(cid, m.gear_ratio)
                self.motors.clear()

            total = max(1, end_id - start_id + 1)
            for idx, cid in enumerate(range(start_id, end_id + 1), start=1):
                if self._stop_event.is_set() or not self._connected:
                    break
                self.sig_scan_progress.emit(idx, total, f"Scanning ID {cid} (0x{cid:03X})...")
                # Probe with 0x40 (Read HW/FW Version) + fallback 0x3A (Enable status)
                self.send_raw(cid, MksProtocol.cmd_read_version(cid), f"Scan Probe 0x40 (ID:{cid})", is_polling=False)
                t_deadline = time.perf_counter() + 0.025
                found = False
                while time.perf_counter() < t_deadline:
                    with self._state_lock:
                        if cid in self.motors:
                            found = True
                            break
                    time.sleep(0.003)

                if not found:
                    # Secondary probe with 0x3A in case older FW (<1.0.6) doesn't support 0x40
                    self.send_raw(cid, MksProtocol.cmd_read_enable_status(cid), f"Scan Probe 0x3A (ID:{cid})", is_polling=True)
                    t_deadline2 = time.perf_counter() + 0.018
                    while time.perf_counter() < t_deadline2:
                        with self._state_lock:
                            if cid in self.motors:
                                found = True
                                break
                        time.sleep(0.003)

                if found:
                    with self._state_lock:
                        if cid in saved_ratios:
                            self.motors[cid].gear_ratio = saved_ratios[cid]
                        if 1 <= cid <= 6 and not self.motors[cid].joint_alias:
                            self.motors[cid].joint_alias = f"J{cid}"
                    discovered.append(cid)
                    self.request_full_config_refresh(cid)

            if discovered and (self._active_id not in discovered):
                self._active_id = discovered[0]
            elif not discovered:
                self._active_id = None

            self._scanning = False
            self.sig_scan_finished.emit(discovered)

        threading.Thread(target=_worker, name="MksScanWorker", daemon=True).start()

    def request_full_config_refresh(self, can_id: int) -> None:
        """Query all readable EEPROM config parameters via 0x00 [code]."""
        def _query() -> None:
            for code in CONFIG_READABLE_CODES:
                if not self._connected or self._stop_event.is_set():
                    return
                self._pending_config_reads[(can_id, code)] = time.monotonic()
                self.send_raw(can_id, MksProtocol.cmd_read_config_param(can_id, code), is_polling=True)
                time.sleep(0.006)

        threading.Thread(target=_query, daemon=True).start()

    # --- High-level Action Wrappers ---
    def set_torque(self, can_id: int, enable: bool) -> None:
        label = "Torque ON" if enable else "Torque OFF"
        self.send_raw(can_id, MksProtocol.cmd_set_enable(can_id, enable), f"{label} (0xF3)")

    def set_all_torque(self, enable: bool) -> None:
        with self._state_lock:
            ids = sorted(self.motors.keys())
        if not ids:
            self.send_raw(0x00, MksProtocol.cmd_set_enable(0x00, enable), f"Broadcast All Torque {'ON' if enable else 'OFF'}")
            return
        for cid in ids:
            self.set_torque(cid, enable)
            time.sleep(0.003)

    def emergency_stop_all(self, disable_torque: bool = False) -> None:
        """Send double-burst Broadcast 0x00 E-STOP + individual E-STOP (and optional Torque OFF)."""
        self.send_raw(0x00, MksProtocol.cmd_estop(0x00), "🚨 BROADCAST ALL E-STOP (0xF7)")
        time.sleep(0.002)
        self.send_raw(0x00, MksProtocol.cmd_estop(0x00), "🚨 BROADCAST ALL E-STOP #2 (0xF7)")
        if disable_torque:
            self.send_raw(0x00, MksProtocol.cmd_set_enable(0x00, False), "🔓 BROADCAST TORQUE OFF (0xF3)")
        with self._state_lock:
            ids = sorted(self.motors.keys())
        for cid in ids:
            self.send_raw(cid, MksProtocol.cmd_estop(cid), f"🚨 E-STOP ID:{cid} (0xF7)")
            if disable_torque:
                self.send_raw(cid, MksProtocol.cmd_set_enable(cid, False), f"🔓 Torque OFF ID:{cid} (0xF3)")

    def emergency_stop(self, can_id: int) -> None:
        self.send_raw(can_id, MksProtocol.cmd_estop(can_id), f"🚨 E-STOP (0xF7)")

    def decel_stop(self, can_id: int, acc: int = 20) -> None:
        # Send both F4 and F5 decel-stop frames so whichever mode is active stops cleanly
        self.send_raw(can_id, MksProtocol.cmd_stop_axis(can_id, acc, 0xF4), f"Decel Stop F4 (acc={acc})")
        self.send_raw(can_id, MksProtocol.cmd_stop_axis(can_id, acc, 0xF5), f"Decel Stop F5 (acc={acc})")

    def set_zero_position(self, can_id: int) -> None:
        self.send_raw(can_id, MksProtocol.cmd_set_zero(can_id), "Set Current Pos Zero (0x92)")

    def calibrate_encoder(self, can_id: int) -> None:
        self.send_raw(can_id, MksProtocol.cmd_calibrate(can_id), "Calibrate Encoder (0x80)")

    def release_stall(self, can_id: int) -> None:
        self.send_raw(can_id, MksProtocol.cmd_release_stall(can_id), "Release Stall (0x3D)")

    def reboot_motor(self, can_id: int) -> None:
        self.send_raw(can_id, MksProtocol.cmd_reboot(can_id), "Software Reboot (0x41)")

    def set_work_mode(self, can_id: int, mode: int) -> None:
        self.send_raw(can_id, MksProtocol.cmd_set_work_mode(can_id, mode), f"Set Mode = 0x{mode:02X}")
        self._schedule_single_config_read(can_id, 0x82)

    def set_working_current(self, can_id: int, current_ma: int) -> None:
        with self._state_lock:
            m = self.motors.get(can_id)
            limit = m.max_current_limit_ma if m else 5200
        clamped = max(0, min(limit, int(current_ma)))
        self.send_raw(can_id, MksProtocol.cmd_set_working_current(can_id, clamped), f"Set Current = {clamped} mA")
        self._schedule_single_config_read(can_id, 0x83)

    def set_holding_ratio(self, can_id: int, ratio_idx: int) -> None:
        pct = (max(0, min(8, ratio_idx)) + 1) * 10
        self.send_raw(can_id, MksProtocol.cmd_set_holding_current_ratio(can_id, ratio_idx), f"Set Hold Current = {pct}%")
        self._schedule_single_config_read(can_id, 0x9B)

    def set_microsteps(self, can_id: int, mstep: int) -> None:
        self.send_raw(can_id, MksProtocol.cmd_set_microsteps(can_id, mstep), f"Set Microsteps = {mstep}")
        self._schedule_single_config_read(can_id, 0x84)

    def set_u8_config(self, can_id: int, code: int, value: int, label: str = "") -> None:
        desc = label or f"Set 0x{code:02X} = 0x{value:02X}"
        self.send_raw(can_id, MksProtocol.cmd_set_u8_param(can_id, code, value), desc)
        self._schedule_single_config_read(can_id, code)

    def change_slave_can_id(self, old_id: int, new_id: int) -> None:
        self.send_raw(old_id, MksProtocol.cmd_set_can_id(old_id, new_id), f"Change CAN ID {old_id} -> {new_id}")

    def move_relative_deg(
        self,
        can_id: int,
        delta_deg: float,
        speed_rpm: int,
        acc: int,
        use_output_shaft: bool = True,
    ) -> int:
        with self._state_lock:
            m = self.motors.get(can_id)
            ratio = m.safe_gear_ratio if m else 1.0
        rel_counts = MksProtocol.deg_to_counts(delta_deg, ratio, use_output_shaft=use_output_shaft)
        axis_tag = "Out" if use_output_shaft else "Mot"
        frame = MksProtocol.cmd_move_rel_axis(can_id, speed_rpm, acc, rel_counts)
        self.send_raw(
            can_id,
            frame,
            f"Move Rel {delta_deg:+.2f}° [{axis_tag}] ({rel_counts:+d} cnt, {speed_rpm}RPM, acc={acc})",
        )
        return rel_counts

    def move_absolute_deg(
        self,
        can_id: int,
        target_deg: float,
        speed_rpm: int,
        acc: int,
        use_output_shaft: bool = True,
    ) -> int:
        with self._state_lock:
            m = self.motors.get(can_id)
            ratio = m.safe_gear_ratio if m else 1.0
        abs_counts = MksProtocol.deg_to_counts(target_deg, ratio, use_output_shaft=use_output_shaft)
        axis_tag = "Out" if use_output_shaft else "Mot"
        frame = MksProtocol.cmd_move_abs_axis(can_id, speed_rpm, acc, abs_counts)
        self.send_raw(
            can_id,
            frame,
            f"Move Abs {target_deg:+.2f}° [{axis_tag}] ({abs_counts:+d} cnt, {speed_rpm}RPM, acc={acc})",
        )
        return abs_counts

    def _schedule_single_config_read(self, can_id: int, code: int) -> None:
        def _delayed() -> None:
            time.sleep(0.025)
            if self._connected:
                self._pending_config_reads[(can_id, code)] = time.monotonic()
                self.send_raw(can_id, MksProtocol.cmd_read_config_param(can_id, code), is_polling=True)

        threading.Thread(target=_delayed, daemon=True).start()

    # -----------------------------------------------------------------------
    # Background RX Thread & Response Parser
    # -----------------------------------------------------------------------
    def _rx_loop(self) -> None:
        last_flush = time.perf_counter()
        while not self._stop_event.is_set() and self._connected:
            item: Optional[Tuple[int, bytes]] = None
            try:
                if self._mock is not None:
                    item = self._mock.recv(timeout=0.015)
                elif self._bus is not None:
                    msg = self._bus.recv(timeout=0.015)
                    # Filter out gs_usb hardware TX self-echo frames (msg.is_rx == False)
                    if (
                        msg is not None
                        and not msg.is_error_frame
                        and not msg.is_remote_frame
                        and getattr(msg, "is_rx", True)
                    ):
                        item = (int(msg.arbitration_id), bytes(msg.data))
            except Exception:
                time.sleep(0.02)

            if item is not None:
                cid, raw = item
                self._handle_rx_frame(cid, raw)

            now = time.perf_counter()
            if now - last_flush >= 0.05:
                self._flush_logs()
                last_flush = now

    def _handle_rx_frame(self, can_id: int, data: bytes) -> None:
        if not MksProtocol.verify_crc(can_id, data):
            self._record_log("RX", can_id, data, "CRC Error!", is_polling=False)
            return

        code = data[0]
        is_poll = code in POLLING_CODES

        with self._state_lock:
            motor = self.motors.get(can_id)
            if motor is None:
                motor = MotorState(
                    can_id=can_id,
                    joint_alias=f"J{can_id}" if 1 <= can_id <= 6 else "",
                )
                self.motors[can_id] = motor
            motor.online = True
            motor.last_rx_time = time.monotonic()

            # Check if this frame is a response to 0x00 [code] parameter read
            pending_key = (can_id, code)
            is_cfg_read = False
            if pending_key in self._pending_config_reads:
                ts_req = self._pending_config_reads.pop(pending_key)
                if time.monotonic() - ts_req < 1.0:
                    is_cfg_read = True

            summary = CMD_NAMES.get(code, f"0x{code:02X}")

            if code == 0x31 and len(data) == 8:
                motor.raw_encoder = data[1:7]
                motor.encoder_counts = MksProtocol.unpack_int48(data[1:7])
                summary = f"Enc = {motor.encoder_counts} ({motor.output_deg:+.2f}°)"
            elif code == 0x32 and len(data) == 4:
                motor.raw_speed = data[1:3]
                motor.speed_rpm = int.from_bytes(data[1:3], "big", signed=True)
                summary = f"Speed = {motor.speed_rpm} RPM"
            elif code == 0x38:
                self._pending_0x38.discard(can_id)
                if len(data) == 6:
                    mv, ma = struct.unpack(">HH", data[1:5])
                    motor.voltage_mv = mv
                    motor.current_ma = ma
                    motor.raw_vi = data[1:5]
                    motor.supports_0x38 = True
                    motor.miss_0x38_count = 0
                    summary = f"V={mv / 1000.0:.2f}V, I={ma}mA"
                elif len(data) == 4 and data[1:3] == b"\xff\xff":
                    motor.supports_0x38 = False
                    summary = "0x38 Unsupported by FW"
            elif code == 0x39 and len(data) in (4, 6):
                raw_err = data[1:-1]
                motor.raw_error = raw_err
                motor.angle_error_raw = int.from_bytes(raw_err, "big", signed=True)
                summary = f"Err = {motor.motor_error_deg:+.2f}°"
            elif code == 0x3A and len(data) == 3:
                motor.raw_enable = data[1:2]
                motor.enabled = bool(data[1])
                summary = f"Torque = {'ON' if motor.enabled else 'OFF'}"
            elif code == 0x3E and len(data) == 3:
                motor.raw_stall = data[1:2]
                motor.stalled = bool(data[1])
                summary = f"Stall = {'STALLED!' if motor.stalled else 'Normal'}"
            elif code == 0x40 and len(data) >= 4:
                motor.raw_version = data[1:-1]
                b2 = data[1]
                motor.calibrated = bool((b2 >> 4) & 0x0F)
                motor.hw_type = b2 & 0x0F
                motor.model_name = BOARD_TYPES.get(motor.hw_type, f"MKS Unknown({motor.hw_type})")
                motor.fw_version = MksProtocol.decode_fw_bytes(data[2:-1])
                summary = f"{motor.model_name} ({motor.fw_version}, Cal={'OK' if motor.calibrated else 'NO'})"
            elif code == 0xF1 and len(data) == 3:
                motor.run_status = data[1]
                summary = f"RunStatus = {RUN_STATUS_TEXT.get(data[1], str(data[1]))}"
            elif code == 0x83 and len(data) == 4 and data[1:3] != b"\xff\xff":
                # 0x00 0x83 read response (2-byte uint16 mA)
                motor.working_current_ma = (data[1] << 8) | data[2]
                is_poll = True
                summary = f"Cfg Current = {motor.working_current_ma} mA"
                self.sig_config_updated.emit(can_id, code)
            elif is_cfg_read and len(data) >= 3:
                is_poll = True
                if len(data) == 4 and data[1:3] == b"\xff\xff":
                    summary = f"Cfg 0x{code:02X} Unsupported"
                else:
                    val = data[1]
                    self._apply_config_value(motor, code, val)
                    summary = f"Cfg 0x{code:02X} = 0x{val:02X} ({val})"
                    self.sig_config_updated.emit(can_id, code)
            elif code in (0xF4, 0xF5, 0xF6, 0xFD, 0xFE) and len(data) == 3:
                st = data[1]
                motor.last_motion_status = st
                st_map = {0: "Fail(0)", 1: "Started(1)", 2: "Completed(2)", 3: "EndLimit(3)", 5: "SyncReady(5)"}
                summary = f"{CMD_NAMES.get(code, 'Motion')} -> {st_map.get(st, str(st))}"
                self.sig_command_ack.emit(can_id, code, st, summary)
            elif len(data) == 3:
                st = data[1]
                if code == 0xF3 and st == 1:
                    # Refresh enable state promptly
                    pass
                summary = f"{CMD_NAMES.get(code, f'0x{code:02X}')} ACK={st}"
                self.sig_command_ack.emit(can_id, code, st, summary)

        self._record_log("RX", can_id, data, summary, is_polling=is_poll)
        self.sig_motor_updated.emit(can_id)

    @staticmethod
    def _apply_config_value(motor: MotorState, code: int, val: int) -> None:
        if code == 0x82:
            motor.work_mode = val
        elif code == 0x9B:
            motor.holding_ratio_idx = max(0, min(8, val))
        elif code == 0x84:
            motor.microsteps = 256 if val == 0 else val
        elif code == 0x85:
            motor.en_active_level = val
        elif code == 0x86:
            motor.dir_polarity = val
        elif code == 0x87:
            motor.auto_sdd = val
        elif code == 0x88:
            motor.stall_protect = val
        elif code == 0x89:
            motor.mplyer = val
        elif code == 0x8A:
            motor.can_rate_idx = val

    # -----------------------------------------------------------------------
    # 20Hz Smart Polling Loop (Active Motor Focused + Secondary Round-Robin)
    # -----------------------------------------------------------------------
    def _poll_loop(self) -> None:
        cycle = 0
        bg_rr_idx = 0
        while not self._stop_event.is_set() and self._connected:
            t0 = time.perf_counter()
            if self._polling_enabled and not self._scanning:
                with self._state_lock:
                    active_id = self._active_id
                    all_ids = sorted(self.motors.keys())

                if active_id is not None and active_id in all_ids:
                    # Every cycle (20Hz = 50ms): high-priority position & speed
                    self.send_raw(active_id, MksProtocol.cmd_read_encoder(active_id), is_polling=True)
                    time.sleep(0.0015)
                    self.send_raw(active_id, MksProtocol.cmd_read_speed(active_id), is_polling=True)
                    time.sleep(0.0015)
                    self.send_raw(active_id, MksProtocol.cmd_read_angle_error(active_id), is_polling=True)

                    # Interleave secondary status registers across 20Hz sub-slots (5~10Hz effective)
                    slot = cycle % 4
                    if slot == 0:
                        self.send_raw(active_id, MksProtocol.cmd_read_enable_status(active_id), is_polling=True)
                    elif slot == 1:
                        self.send_raw(active_id, MksProtocol.cmd_read_stall_status(active_id), is_polling=True)
                    elif slot == 2:
                        self._poll_0x38_safely(active_id)
                    elif slot == 3:
                        self.send_raw(active_id, MksProtocol.cmd_read_run_status(active_id), is_polling=True)

                # Round-robin summary poll for other connected axes (when 2~16 motors connected)
                other_ids = [i for i in all_ids if i != active_id]
                if other_ids and (cycle % 2 == 0):
                    bg_id = other_ids[bg_rr_idx % len(other_ids)]
                    bg_rr_idx += 1
                    self.send_raw(bg_id, MksProtocol.cmd_read_encoder(bg_id), is_polling=True)
                    time.sleep(0.0015)
                    if (bg_rr_idx % 2) == 0:
                        self.send_raw(bg_id, MksProtocol.cmd_read_enable_status(bg_id), is_polling=True)
                    else:
                        self.send_raw(bg_id, MksProtocol.cmd_read_stall_status(bg_id), is_polling=True)

                cycle += 1

            elapsed = time.perf_counter() - t0
            sleep_rem = max(0.005, 0.050 - elapsed)  # 20Hz period (50ms)
            self._stop_event.wait(sleep_rem)

    def _poll_0x38_safely(self, can_id: int) -> None:
        with self._state_lock:
            m = self.motors.get(can_id)
            if m is None or m.supports_0x38 is False:
                return
            if can_id in self._pending_0x38:
                m.miss_0x38_count += 1
                if m.miss_0x38_count >= 3:
                    m.supports_0x38 = False
                    self._pending_0x38.discard(can_id)
                    return
            self._pending_0x38.add(can_id)
        self.send_raw(can_id, MksProtocol.cmd_read_voltage_current(can_id), is_polling=True)
