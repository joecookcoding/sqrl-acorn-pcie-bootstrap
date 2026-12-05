# SPDX-License-Identifier: MIT
"""Offline tests for the bounded Tribus-slot update."""
import unittest
from unittest.mock import patch

import acorn_backup as pci
import acorn_install as updater


class MemoryFlash:
    def __init__(self, state):
        self.state = bytearray(state)
        self.writes = []
        self.interrupt = None

    def read(self, addr, length):
        return self.state[addr:addr + length]

    def latch(self, enable):
        self.writes.append(("latch", enable))

    def modify(self, addr, payload=None):
        if self.interrupt == len(self.writes):
            raise RuntimeError("simulated interruption")
        if payload is None:
            assert updater.SLOT <= addr <= updater.LIMIT - updater.SECTOR
            assert addr % updater.SECTOR == 0
            self.state[addr:addr + updater.SECTOR] = b'\xff' * updater.SECTOR
            self.writes.append(("erase", addr))
        else:
            assert updater.SLOT <= addr <= updater.LIMIT - updater.CHUNK
            assert addr % updater.CHUNK == 0 and len(payload) == updater.CHUNK
            assert self.state[addr:addr + updater.CHUNK] == updater.BLANK
            self.state[addr:addr + updater.CHUNK] = payload
            self.writes.append(("program", addr))


class InstallTests(unittest.TestCase):
    def setUp(self):
        for item in (patch.object(updater, "SLOT", 512), patch.object(updater, "SECTOR", 512),
                     patch.object(updater, "LIMIT", 1536), patch.object(pci, "SIZE", 2048),
                     patch.object(pci, "note")):
            item.start()
            self.addCleanup(item.stop)
        self.factory = b'\x31' * pci.SIZE
        self.expected = self.factory[:512] + b'\x71' * 750 + self.factory[1262:]
        self.flash = MemoryFlash(self.factory)

    def test_program_verify_resume_and_no_op(self):
        self.flash.interrupt = 5
        with self.assertRaisesRegex(RuntimeError, "interruption"):
            updater.install(self.flash, self.factory, self.expected)
        self.assertEqual(self.flash.state[512:640], updater.BLANK)
        self.flash.interrupt = None
        updater.install(self.flash, self.factory, self.expected)
        self.assertEqual(self.flash.writes[-1], ("program", 512))
        self.assertEqual(self.flash.state, self.expected)
        self.flash.writes.clear()
        updater.install(self.flash, self.factory, self.expected)
        self.assertEqual(self.flash.writes, [])

    def test_unrecognized_state_stops_before_latch(self):
        for addr in (0, 513, 1536):
            with self.subTest(addr=addr):
                flash = MemoryFlash(self.factory)
                flash.state[addr] = 0xcc
                with self.assertRaises(RuntimeError):
                    updater.install(flash, self.factory, self.expected)
                self.assertEqual(flash.writes, [])

    def test_bad_readback_never_commits_header(self):
        original = self.flash.read
        def read(addr, length):
            result = original(addr, length)
            if addr == updater.SLOT and length == updater.LIMIT - updater.SLOT:
                result[-1] ^= 1
            return result
        self.flash.read = read
        with self.assertRaisesRegex(RuntimeError, "Staged slot verification"):
            updater.install(self.flash, self.factory, self.expected)
        self.assertNotIn(("program", updater.SLOT), self.flash.writes)

    def test_low_level_bounds_and_wire_commands(self):
        flash = updater.Flash({})
        with patch.object(pci, "exchange") as wire, patch.object(flash, "status", side_effect=[0, 2, 1, 0]):
            for addr, payload in ((0, None), (513, None), (1536, updater.BLANK), (512, b'x')):
                with self.assertRaises(RuntimeError):
                    flash.modify(addr, payload)
            wire.assert_not_called()
            flash.modify(512, updater.BLANK)
            self.assertEqual([c.args[1] for c in wire.call_args_list],
                             [b'\x06', bytes.fromhex("1200000200") + updater.BLANK])
        with patch.object(pci, "exchange") as wire, patch.object(flash, "status", side_effect=[0, 2, 0x40]):
            with self.assertRaisesRegex(RuntimeError, "Flash error"):
                flash.modify(512)
            self.assertEqual(wire.call_args.args[1], bytes.fromhex("dc00000200"))


if __name__ == "__main__":
    unittest.main()
