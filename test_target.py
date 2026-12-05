# SPDX-License-Identifier: MIT
"""File-only checks for the public CLI's explicit device selection."""
import argparse
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import acorn_backup as backup


class TargetTests(unittest.TestCase):
    def test_only_accepts_full_pci_addresses(self):
        self.assertEqual(backup.pci_device("ABCD:09:1F.7"), Path("/sys/bus/pci/devices/abcd:09:1f.7"))
        for bdf in ("05:00.0", "../config", "0000:05:20.0", "0000:05:00.8", ""):
            with self.subTest(bdf=bdf), self.assertRaises(argparse.ArgumentTypeError):
                backup.pci_device(bdf)

    def test_capture_child_inherits_selected_device(self):
        dev = backup.pci_device("0000:09:01.0")
        with tempfile.TemporaryDirectory() as temp, patch.object(backup, "identity") as check:
            with patch.object(backup.subprocess, "run", side_effect=RuntimeError("stop before MMIO")) as run:
                with patch.object(backup, "note"), self.assertRaisesRegex(RuntimeError, "stop before MMIO"):
                    backup.backup(temp, dev)
            check.assert_called_once_with(dev)
            self.assertEqual(run.call_args.args[0][-3:], ["--capture", "--bdf", dev.name])
