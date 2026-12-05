# SPDX-License-Identifier: MIT
"""File/transaction tests. The tests never open a PCI device."""
import hashlib
import io
import struct
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import acorn_backup as backup
import tribus_image


class Register:
    def __init__(self, value=0):
        self.value = value


class OfflineTests(unittest.TestCase):
    def test_status_only_on_readonly_bars(self):
        ctrl, user, spi = bytearray(8192), bytearray(4096), bytearray(4096)
        struct.pack_into("<I", ctrl, 0, 0x1fc20006)
        struct.pack_into("<I", ctrl, 0x1000, 0x1fc30006)
        struct.pack_into("<I", user, 0, 0x3231352b)
        for offset, value in [(backup.CR, 0x180), (backup.SR, 0xa5), (backup.SS, 1)]:
            struct.pack_into("<I", spi, offset, value)
        with patch.object(backup, "read_flash", side_effect=AssertionError), patch.object(backup, "note") as log:
            backup.read_bar_child(tuple(bytes(bar) for bar in (ctrl, user, spi)), status_only=True)
        lines = [call.args[0] for call in log.call_args_list]
        self.assertIn("SR=0x000000a5", lines[-2])
        self.assertIn("RX_EMPTY, TX_EMPTY, SLAVE_MODE_SELECT, SLAVE_MODE_ERROR", lines[-1])

    def test_preflight_logs_failing_sample_before_any_write(self):
        class ReadOnce:
            def __init__(self, value):
                self.values = iter([value])

            @property
            def value(self):
                return next(self.values)

        regs = {k: ReadOnce(v) for k, v in [(backup.CR, 0x180), (backup.SR, 0x15),
                                             (backup.SS, 1), (0x1c, 0)]}
        with patch.object(backup, "note") as log, self.assertRaisesRegex(RuntimeError, "FIFOs"):
            backup.read_flash(regs, io.BytesIO())
        self.assertIn("MODE_FAULT", log.call_args.args[0])

    def test_backup_transaction_addresses(self):
        ident = bytearray(64)
        ident[:6] = bytes.fromhex("0102194d0180")
        ident[16:19] = b"QRY"
        ident[0x27] = 25
        addresses = []
        id_lengths = []
        def flash(registers, header, length):
            if header == b"\x9f":
                id_lengths.append(length)
                if length == 2:
                    return b"\xff\xff"
                return ident
            if header in (b"\x05", b"\x35"):
                return bytes(length)
            self.assertEqual(header[0], 0x13)
            addresses.append(int.from_bytes(header[1:], "big"))
            return bytes(length)

        regs = {k: Register() for k in (0x1c, backup.CR, backup.SR, backup.SS)}
        regs[backup.CR].value = 0x180
        regs[backup.SS].value = 1
        class MasterStatus:
            @property
            def value(self):
                return 0x25 if regs[backup.CR].value == 0x186 else 0xa5
        regs[backup.SR] = MasterStatus()
        with patch.object(backup, "transaction", flash), patch.object(backup, "note"):
            out = io.BytesIO()
            backup.read_flash(regs, out)
        self.assertEqual(len(out.getbuffer()), backup.SIZE)
        self.assertEqual(id_lengths, [2, 64])
        self.assertEqual(addresses, list(range(0, backup.SIZE, backup.BLOCK)))
        self.assertEqual((regs[backup.CR].value, regs[backup.SS].value), (0x180, 1))

    def test_no_flash_reads_follow_all_ones_after_startup(self):
        regs = {off: Register(value) for off, value in [
            (backup.CR, 0x180), (backup.SR, 0x25), (backup.SS, 1), (0x1c, 0)]}
        # Even a plausible warm-up response cannot authorize an array read.
        with patch.object(backup, "transaction", side_effect=[b"\x01\x02", b"\xff" * 64]) as transfer:
            with patch.object(backup, "note"), self.assertRaisesRegex(RuntimeError, "All 64 RDID bytes"):
                backup.read_flash(regs, io.BytesIO())
        self.assertEqual([call.args[1:] for call in transfer.call_args_list],
                         [(b"\x9f", 2), (b"\x9f", 64)])
        self.assertEqual((regs[backup.CR].value, regs[backup.SS].value), (0x180, 1))

        with patch.object(backup, "transaction", return_value=bytes(64)), patch.object(backup, "note"):
            with self.assertRaisesRegex(RuntimeError, "Unrecognized"):
                backup.read_flash(regs, io.BytesIO())
        self.assertEqual((regs[backup.CR].value, regs[backup.SS].value), (0x180, 1))

    def test_startup_and_master_failures_never_send_a_command(self):
        for control, status, ss, interrupts, reason in [
            (0x180, 0xa5, 1, 0, "master readback"),  # bit 7 persists after CR write
            (0x184, 0xa5, 1, 0, "FIFOs"),
            (0x180, 0xb5, 1, 0, "FIFOs"),
            (0x180, 0xa4, 1, 0, "FIFOs"),
            (0x180, 0x25, 1, 1, "interrupts enabled"),
            (0x180, 0xa5, 0, 0, "selected"),
        ]:
            with self.subTest(control=control, status=status, ss=ss, interrupts=interrupts):
                regs = {off: Register(value) for off, value in [
                    (backup.CR, control), (backup.SR, status), (backup.SS, ss), (0x1c, interrupts)]}
                with patch.object(backup, "transaction", side_effect=AssertionError), patch.object(backup, "note"):
                    with self.assertRaisesRegex(RuntimeError, reason):
                        backup.read_flash(regs, io.BytesIO())
                self.assertEqual((regs[backup.CR].value, regs[backup.SS].value), (control, ss))

    def test_wire_bytes_and_chip_select(self):
        events, transmitted = [], []
        class ModelRegister:
            def __init__(self, offset):
                self.offset = offset

            @property
            def value(self):
                if self.offset == backup.SR:
                    status = 0 if model["rx"] else backup.RX_EMPTY
                    if not model["tx"]:
                        status |= backup.TX_EMPTY
                    if len(model["tx"]) == model["capacity"]:
                        status |= backup.TX_FULL
                    return status
                if self.offset == backup.RX:
                    self.assert_active()
                    return model["rx"].pop(0)
                if self.offset == backup.SS:
                    return 1 if model.get("stuck_high") else model[self.offset] & 1
                return model[self.offset]

            def assert_active(self):
                assert model[backup.CR] == backup.CONTROL and model[backup.SS] & 1 == 0

            @value.setter
            def value(self, val):
                if self.offset == backup.TX:
                    assert model[backup.CR] == backup.CONTROL | backup.INHIBIT
                    assert model[backup.SS] & 1 and len(model["tx"]) < model["capacity"]
                    model["tx"].append(val)
                else:
                    model[self.offset] = val
                    events.append((self.offset, val))
                    if self.offset == backup.CR and val == backup.CONTROL:
                        self.assert_active()
                        transmitted.extend(model["tx"])
                        model["rx"] = list(range(1, 1 + len(model["tx"])))
                        model["tx"].clear()

        model = {"tx": [], "rx": [], "capacity": 8, backup.CR: backup.CONTROL | backup.INHIBIT, backup.SS: 1}
        regs = {off: ModelRegister(off) for off in (backup.CR, backup.SR, backup.SS, backup.TX, backup.RX)}
        reply = backup.transaction(regs, bytes.fromhex("1301000000"), 3)
        self.assertEqual(bytes(transmitted), bytes.fromhex("1301000000000000"))
        self.assertEqual(reply, bytes([6, 7, 8]))
        self.assertEqual(events, [(backup.SS, 0xfffffffe), (backup.CR, backup.CONTROL),
                                  (backup.CR, backup.CONTROL | backup.INHIBIT), (backup.SS, 0xffffffff)])
        events.clear()
        with self.assertRaisesRegex(RuntimeError, "transfer inhibited"):
            backup.transaction(regs, bytes.fromhex("1301000000"), 4)
        self.assertEqual(events, [])
        self.assertEqual(len(transmitted), 8)
        model["tx"].clear()
        with patch.object(backup, "note"):
            backup.transaction(regs, b"\x9f", 2)
            self.assertEqual(transmitted[-3:], [0x9f, 0, 0])
            self.assertEqual(regs[backup.SS].value, 1)
            events.clear()
            model["stuck_high"] = True
            with self.assertRaisesRegex(RuntimeError, "select readback failed before opcode 0x9f clocks"):
                backup.transaction(regs, b"\x9f", 2)
            self.assertNotIn((backup.CR, backup.CONTROL), events)

    def test_mutating_commands_rejected_before_mmio(self):
        for header in (b"\x06", b"\xc7", b"\x02\0\0\0", b"\x12\0\0\0\0", b"\x17", b"\x01"):
            with self.assertRaisesRegex(RuntimeError, "Unsupported"):
                backup.transaction({}, header, 1)

    def test_detect_alias_and_different_reads(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(backup, "SIZE", 32):
            a, b = (Path(tmp) / name for name in ("a", "b"))
            half = bytes.fromhex("aa995566") + bytes(12)
            a.write_bytes(half * 2)
            b.write_bytes(a.read_bytes())
            with self.assertRaisesRegex(RuntimeError, "aliasing"):
                backup.verify_copies(a, b)
            a.write_bytes(half + bytes(16))
            with self.assertRaisesRegex(RuntimeError, "differ"):
                backup.verify_copies(a, b)
            b.write_bytes(a.read_bytes())
            self.assertEqual(backup.verify_copies(a, b), (hashlib.sha256(a.read_bytes()).hexdigest(), 0))

    def test_part_header(self):
        data = bytearray(b"\xff" * 256)
        data[48:60] = bytes.fromhex("aa9955663001800103636093")
        tribus_image.check_raw_image(data)
        data[59] ^= 3
        with self.assertRaisesRegex(ValueError, "IDCODE"):
            tribus_image.check_raw_image(data)


if __name__ == "__main__":
    unittest.main()
