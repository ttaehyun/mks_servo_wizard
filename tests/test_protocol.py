"""
Unit tests verifying MKS SERVO42D/57D CAN Protocol V1.0.9 byte-level accuracy,
gear-ratio angle conversions, and single-motor / multi-motor simulator operations.
"""

from __future__ import annotations

import time
import unittest

from mks_can_driver import ENCODER_CPR, MksCanManager, MksProtocol


class TestMksCanProtocolV109(unittest.TestCase):
    def test_manual_crc_examples(self) -> None:
        # Manual p.14 example: 01 83 0C 80 -> CRC = 0x10 (3200mA)
        frame_ma = MksProtocol.cmd_set_working_current(0x01, 3200)
        self.assertEqual(frame_ma, bytes.fromhex("83 0C 80 10"))
        self.assertTrue(MksProtocol.verify_crc(0x01, frame_ma))

        # Manual p.25 example: 01 30 -> CRC = 0x31
        frame_enc = MksProtocol.cmd_read_simple(0x01, 0x30)
        self.assertEqual(frame_enc, bytes.fromhex("30 31"))

        # Manual p.61 example: 01 82 05 -> CRC = 0x88 (SR_vFOC)
        frame_mode = MksProtocol.cmd_set_work_mode(0x01, 0x05)
        self.assertEqual(frame_mode, bytes.fromhex("82 05 88"))

    def test_f4_relative_and_f5_absolute_coordinate_frames(self) -> None:
        # Manual p.86 example: ID=01, F4, speed=600(0x0258), acc=2, rel=+0x4000 -> CRC 0x91
        f4_pos = MksProtocol.cmd_move_rel_axis(0x01, speed_rpm=600, acc=2, rel_counts=0x4000)
        self.assertEqual(f4_pos, bytes.fromhex("F4 02 58 02 00 40 00 91"))

        # Negative relative motion (-0x4000 -> FF C0 00): 01+F4+02+58+02+FF+C0+00 = 0x310 -> 0x10
        f4_neg = MksProtocol.cmd_move_rel_axis(0x01, speed_rpm=600, acc=2, rel_counts=-0x4000)
        self.assertEqual(f4_neg, bytes.fromhex("F4 02 58 02 FF C0 00 10"))
        self.assertEqual(MksProtocol.unpack_int24(f4_neg[4:7]), -16384)

        # Manual p.90 example: ID=01, F5, speed=600(0x0258), acc=2, abs=+0x4000 -> CRC 0x92
        f5_pos = MksProtocol.cmd_move_abs_axis(0x01, speed_rpm=600, acc=2, abs_counts=0x4000)
        self.assertEqual(f5_pos, bytes.fromhex("F5 02 58 02 00 40 00 92"))

        # Manual p.90 example: ID=01, F5, speed=600(0x0258), acc=2, abs=-0x4000 -> FF C0 00, CRC 0x11
        f5_neg = MksProtocol.cmd_move_abs_axis(0x01, speed_rpm=600, acc=2, abs_counts=-0x4000)
        self.assertEqual(f5_neg, bytes.fromhex("F5 02 58 02 FF C0 00 11"))

    def test_int48_signed_encoder_unpack(self) -> None:
        # Manual p.27 example: 0xFFFFFFFFFFF0 == -16 counts
        raw_neg = bytes.fromhex("FF FF FF FF FF F0")
        self.assertEqual(MksProtocol.unpack_int48(raw_neg), -16)

        # Manual p.102 example: Return 01 31 FF FF FF 09 3C 96 0A
        rx_frame = bytes.fromhex("31 FF FF FF 09 3C 96 0A")
        self.assertTrue(MksProtocol.verify_crc(0x01, rx_frame))
        val = MksProtocol.unpack_int48(rx_frame[1:7])
        self.assertLess(val, 0)

    def test_gear_ratio_conversion(self) -> None:
        # Gear ratio 10.0: +90 deg on output joint == +900 deg on motor == 2.5 * 16384 = 40960 counts
        cnt = MksProtocol.deg_to_counts(90.0, gear_ratio=10.0, use_output_shaft=True)
        self.assertEqual(cnt, int(2.5 * ENCODER_CPR))
        out_deg = MksProtocol.counts_to_deg(cnt, gear_ratio=10.0, use_output_shaft=True)
        mot_deg = MksProtocol.counts_to_deg(cnt, gear_ratio=10.0, use_output_shaft=False)
        self.assertAlmostEqual(out_deg, 90.0, places=5)
        self.assertAlmostEqual(mot_deg, 900.0, places=5)

    def test_mock_bus_scan_and_motion(self) -> None:
        mgr = MksCanManager()
        self.assertTrue(mgr.connect_bus(interface="mock", channel=0, bitrate=500000))
        try:
            mgr.scan_motors_async(start_id=1, end_id=8, gear_ratios={1: 10.0})
            deadline = time.perf_counter() + 2.5
            while mgr._scanning and time.perf_counter() < deadline:
                time.sleep(0.02)
            self.assertEqual(sorted(mgr.motors.keys()), [1, 2, 3, 4, 5, 6])
            snap1 = mgr.get_motor_snapshot(1)
            self.assertIsNotNone(snap1)
            assert snap1 is not None
            self.assertEqual(snap1.model_name, "MKS SERVO57D")
            self.assertAlmostEqual(snap1.gear_ratio, 10.0)
        finally:
            mgr.disconnect_bus()


if __name__ == "__main__":
    unittest.main()
