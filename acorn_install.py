# SPDX-License-Identifier: MIT
"""Install the pinned fpgas.online image in the verified CLE-215+ Tribus slot."""
import argparse
import hashlib
import os
from pathlib import Path
import sys
import time

# Isolated Python excludes the script directory. Load our sibling after the standard library.
sys.path.append(str(Path(__file__).resolve().parent))
import acorn_backup as pci

SLOT = 0x680000
SECTOR = 0x10000
LIMIT = 0x8b0000
CHUNK = 128  # A divisor of the flash page and a multiple of the 16-byte ECC unit.
BLANK = b'\xff' * CHUNK
IMAGE = Path(__file__).with_name("acorn-cle-215p-sqrl_acorn_operational.bin")
FACTORY_HASH = "bcbb401e5c4e148bc4f9b3a598be4d72d15d8951427fb34eb0838191fd8dead6"
IMAGE_HASH = "9b3658b52d742772af718cc48f02c2fc21868205ab27f5063176127c65a6d971"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def load_plan(backup):
    factory = backup.read_bytes()
    image = IMAGE.read_bytes()
    pci.require(len(factory) == pci.SIZE and digest(factory) == FACTORY_HASH,
                "Original capture size or SHA-256 mismatch")
    pci.require(len(image) == 2281320 and digest(image) == IMAGE_HASH,
                "Operational image size or SHA-256 mismatch")
    end = SLOT + len(image)
    pci.require((end + SECTOR - 1) // SECTOR * SECTOR == LIMIT, "Unexpected sector extent")
    expected = factory[:SLOT] + image + factory[end:]
    return factory, expected


class Flash:
    def __init__(self, registers):
        self.regs = registers

    def read(self, start, length):
        data = bytearray()
        for addr in range(start, start + length, pci.BLOCK):
            header = b'\x13' + addr.to_bytes(4, "big")
            data.extend(pci.transaction(self.regs, header, min(pci.BLOCK, start + length - addr)))
        return data

    def status(self):
        return pci.transaction(self.regs, b'\x05', 1)[0]

    def latch(self, enable):
        pci.exchange(self.regs, b'\x06' if enable else b'\x04')
        status = self.status()
        pci.require(status == (2 if enable else 0), f"Unexpected write latch SR1={status:#04x}")

    def modify(self, addr, payload=None):
        # An erase has no payload. A program is exactly one aligned 128-byte piece.
        unit = SECTOR if payload is None else CHUNK
        pci.require(SLOT <= addr and addr + unit <= LIMIT and addr % unit == 0,
                    f"Mutation outside aligned slot sectors: {addr:#x}")
        if payload is None:
            frame = b'\xdc' + addr.to_bytes(4, "big")
        else:
            pci.require(len(payload) == CHUNK, "Invalid program length")
            frame = b'\x12' + addr.to_bytes(4, "big") + payload
        pci.require(self.status() == 0, "Flash not ready for a write")
        self.latch(True)
        pci.exchange(self.regs, frame)
        deadline = time.monotonic() + (10 if payload is None else 1)
        while True:
            status = self.status()
            pci.require(status & ~3 == 0, f"Flash error at {addr:#x}: SR1={status:#04x}")
            if not status & 1:
                pci.require(status == 0, f"Flash did not consume write enable at {addr:#x}")
                return
            pci.require(time.monotonic() < deadline, f"Flash busy timeout at {addr:#x}")
            time.sleep(0.001)


def install(flash, factory, expected):
    pci.note("Reading the full live flash before write enable")
    live = flash.read(0, pci.SIZE)
    if live == expected:
        pci.note(f"Already programmed. Verified full flash SHA-256 {digest(live)}")
        return
    # For a retry, admit completed sectors and interrupted aligned writes from this plan.
    pci.require(live[:SLOT] == factory[:SLOT] and live[LIMIT:] == factory[LIMIT:],
                "Live bytes outside the target sectors differ from the original capture")
    for addr in range(SLOT, LIMIT, SECTOR):
        stop = addr + SECTOR
        if live[addr:stop] == factory[addr:stop]:
            continue
        for pos in range(addr, stop, CHUNK):
            chunk = live[pos:pos + CHUNK]
            pci.require(chunk in (BLANK, expected[pos:pos + CHUNK]),
                        f"Unrecognized partial sector at {addr:#x}, stop before write enable")
    pci.note("Checking write-enable and write-disable before the first erase")
    flash.latch(True)
    flash.latch(False)
    # Withhold the sync word until the entire staged slot has passed readback.
    staged = bytearray(expected[SLOT:LIMIT])
    staged[:CHUNK] = BLANK
    for addr in range(SLOT, LIMIT, SECTOR):
        target = staged[addr - SLOT:addr - SLOT + SECTOR]
        if live[addr:addr + SECTOR] == target:
            continue
        pci.note(f"Erasing and verifying sector {addr:#010x}")
        flash.modify(addr)
        pci.require(flash.read(addr, SECTOR) == b'\xff' * SECTOR, f"Erase verification failed at {addr:#x}")
        for offset in range(0, SECTOR, CHUNK):
            chunk = target[offset:offset + CHUNK]
            if chunk != BLANK:
                flash.modify(addr + offset, chunk)
        pci.require(flash.read(addr, SECTOR) == target, f"Program verification failed at {addr:#x}")
    pci.note("Checking staged slot before committing the configuration header")
    pci.require(flash.read(SLOT, LIMIT - SLOT) == staged, "Staged slot verification failed")
    flash.modify(SLOT, expected[SLOT:SLOT + CHUNK])
    pci.note("Header committed. Verifying all 32 MiB against the expected image")
    result = flash.read(0, pci.SIZE)
    pci.require(result == expected, f"Final flash verification failed: SHA-256 {digest(result)}")
    pci.note(f"Programmed and verified full flash SHA-256 {digest(result)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bdf", type=pci.pci_device, metavar="BDF", help="Required for hardware programming")
    parser.add_argument("--backup", type=Path, required=True, help="Verified original 32 MiB capture")
    parser.add_argument("--program", action="store_true", help="Perform the persistent update; default is offline")
    args = parser.parse_args()
    factory, expected = load_plan(args.backup)
    pci.note(f"Operational slot {SLOT:#010x} through {LIMIT - 1:#010x}, "
             f"{(LIMIT - SLOT) // SECTOR} sectors. Expected full flash SHA-256 {digest(expected)}")
    if not args.program:
        return
    if args.bdf is None:
        parser.error("--program requires an explicit --bdf")
    pci.require(os.geteuid() == 0, "Run the programming entry point under sudo")

    def program(registers, ident, status, config):
        pci.require(ident[:8] == bytes.fromhex("0102194d01803230") and status == 0 and config == 2,
                    "Flash model, sector architecture, protection or QUAD state changed")
        install(Flash(registers), factory, expected)

    pci.privileged_capture(args.bdf, operation=program)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError) as exc:
        sys.exit(str(exc))
