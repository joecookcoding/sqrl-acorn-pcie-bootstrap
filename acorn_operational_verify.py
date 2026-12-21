# SPDX-License-Identifier: MIT
"""Read back the pinned CLE-215+ operational image through its LiteX SPI master."""
import argparse
import contextlib
import ctypes
import fcntl
import hashlib
import mmap
import os
from pathlib import Path
import signal
import sys
import time
import tempfile

sys.path.append(str(Path(__file__).resolve().parent))
import acorn_backup as pci

BUILD = "fpgas-online acorn pcie soc cle-215+ 2026-10-01 15:34:49"
IMAGE = Path(__file__).with_name("acorn-cle-215p-sqrl_acorn_operational.bin")
DIGEST = "9b3658b52d742772af718cc48f02c2fc21868205ab27f5063176127c65a6d971"
SLOT = 0x680000
CONTROL, STATUS, MOSI_HI, MOSI_LO, MISO_HI, MISO_LO, CS = (0x3800, 0x3804, 0x3808, 0x380c,
                                                            0x3810, 0x3814, 0x4000)


def identity(dev):
    for name, value in (("vendor", 0x10ee), ("device", 0x7021), ("class", 0x058000),
                        ("subsystem_vendor", 0x1e24), ("subsystem_device", 0x021f)):
        pci.require(int((dev / name).read_text(), 16) == value, f"Unexpected {name}")
    first = (dev / "resource").read_text().splitlines()[0]
    start, end, flags = (int(v, 16) for v in first.split())
    pci.require(start and end - start + 1 == 0x100000 and flags & 0x200, "Unexpected BAR0")
    pci.require(not (dev / "driver").is_symlink(), "A driver owns this endpoint")


def compare(bar, expected, capture_fd=None):
    def reg(off):
        return ctypes.c_uint32.from_buffer(bar, off)

    ident = bytearray()
    for i in range(128):
        ch = reg(0x800 + 4 * i).value & 255
        if not ch:
            break
        ident.append(ch)
    pci.note(f"Running build: {ident.decode('ascii', 'backslashreplace')}")
    pci.require(ident.lower() == BUILD.encode(), "Build identifier differs from the pinned operational release")
    control, status, hi, lo, rxhi, rxlo, cs = map(reg, (CONTROL, STATUS, MOSI_HI, MOSI_LO, MISO_HI, MISO_LO, CS))
    initial_status = status.value
    pci.require(initial_status != 0xffffffff and initial_status & 1, "SPI controller is not idle")

    def shift(data):
        bits = 8 * len(data)
        val = int.from_bytes(data, 'big') << (40 - bits)
        hi.value = val >> 32
        lo.value = val & 0xffffffff
        control.value = (bits << 8) | 1
        deadline = time.monotonic() + 1
        while not status.value & 1:
            pci.require(time.monotonic() < deadline, "SPI completion timeout")
        value = (rxhi.value << 32) | rxlo.value
        return (value & ((1 << bits) - 1)).to_bytes(len(data), 'big')

    def read(header, count):
        pci.require(header == b'\x9f' or (len(header) == 5 and header[0] == 0x13),
                    "Unsupported flash read")
        outgoing = header + bytes(count)
        try:
            cs.value = 0
            response = b''.join(shift(outgoing[i:i+5]) for i in range(0, len(outgoing), 5))
        finally:
            cs.value = 1
        return response[len(header):]

    # STARTUPE2 clock handoff with flash deselected, per the pinned host source.
    cs.value = 1
    shift(b'\xff')
    rdid = read(b'\x9f', 6)
    pci.note(f"RDID {rdid.hex(' ')}")
    pci.require(rdid == bytes.fromhex('0102194d0180'), "Unexpected flash identity")
    digest = hashlib.sha256()
    for pos in range(0, len(expected), 65536):
        want = expected[pos:pos + 65536]
        got = read(b'\x13' + (SLOT + pos).to_bytes(4, 'big'), len(want))
        if got != want:
            i = next(i for i, (a, b) in enumerate(zip(got, want)) if a != b)
            raise RuntimeError(f"Flash differs at {SLOT + pos + i:#010x}")
        digest.update(got)
    pci.require(digest.hexdigest() == DIGEST, "Unexpected readback digest")
    pci.note(f"Verified {len(expected)} bytes at {SLOT:#010x}, SHA-256 {digest.hexdigest()}")

    if capture_fd is not None:
        capture_twice(read, capture_fd, expected)


def capture_twice(read, fd, operational):
    size, step = 32 << 20, 64 << 10
    digest = hashlib.sha256()
    for pass_number in (1, 2):
        for address in range(0, size, step):
            data = read(b'\x13' + address.to_bytes(4, 'big'), step)
            pci.require(len(data) == step, f"Short read at {address:#x}")
            if SLOT <= address < SLOT + len(operational):
                start = address - SLOT
                want = operational[start:start+step]
                pci.require(data[:len(want)] == want, "Unexpected operational slot contents")
            if pass_number == 1:
                pci.require(os.pwrite(fd, data, address) == step, "Short capture write")
                digest.update(data)
            else:
                pci.require(os.pread(fd, step, address) == data, f"Readbacks differ at {address:#x}")
    os.fsync(fd)
    pci.note(f"Verified two complete {size}-byte reads; SHA-256 {digest.hexdigest()}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bdf", type=pci.pci_device, required=True, metavar="BDF")
    parser.add_argument("--image", type=Path, default=IMAGE, help="pinned operational binary")
    parser.add_argument("--full-dump", type=Path, help="new path for two matched 32 MiB reads")
    args = parser.parse_args()
    dev = args.bdf
    pci.require(os.geteuid() == 0 and sys.byteorder == "little", "Requires root on a little-endian Linux host")
    expected = args.image.read_bytes()
    pci.require(len(expected) == 2281320 and hashlib.sha256(expected).hexdigest() == DIGEST,
                "Local operational image differs from the pinned release")
    def interrupted(signum, frame):
        raise InterruptedError(f"Signal {signum}")
    for sig in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(sig, interrupted)
    with contextlib.ExitStack() as stack:
        lock = os.open('/run/lock/fpgas-acorn.lock', os.O_RDONLY | os.O_CREAT | os.O_NOFOLLOW, 0o644)
        stack.callback(os.close, lock)
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        identity(dev)
        cfg = os.open(dev / 'config', os.O_RDWR | os.O_SYNC)
        stack.callback(os.close, cfg)
        fd = os.open(dev / 'resource0', os.O_RDWR | os.O_SYNC)
        stack.callback(os.close, fd)
        bar = stack.enter_context(mmap.mmap(fd, 0x5000, flags=mmap.MAP_SHARED,
                                            prot=mmap.PROT_READ | mmap.PROT_WRITE))
        original = pci.read_command(cfg)
        pci.require(not original & pci.MASTER, "Bus mastering already enabled")
        identity(dev)
        capture = None
        if args.full_dump:
            if os.path.lexists(args.full_dump):
                parser.error("Full dump destination exists")
            capture = stack.enter_context(tempfile.NamedTemporaryFile(dir=args.full_dump.parent))
        try:
            if not original & pci.MEM:
                pci.set_command(cfg, original | pci.MEM)
            pci.supervised(compare, bar, expected, capture.fileno() if capture else None)
        finally:
            current = pci.read_command(cfg)
            pci.require(current in (original, original | pci.MEM), "Concurrent PCI COMMAND change")
            if current != original:
                pci.set_command(cfg, original)
            pci.note(f"PCI COMMAND restored/verified {original:#06x}")
        if capture:
            os.link(capture.name, args.full_dump)  # exclusive publication after restoration


if __name__ == '__main__':
    try:
        main()
    except (OSError, RuntimeError) as error:
        sys.exit(str(error))
