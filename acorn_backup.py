# SPDX-License-Identifier: MIT
"""Two independent PCIe flash reads on a Tribus CLE-215+, via Linux sysfs."""
import argparse
from contextlib import ExitStack
import ctypes
import fcntl
import hashlib
import mmap
import os
from pathlib import Path
import platform
import re
import signal
import stat
import struct
import subprocess
import sys
import tempfile
import time

SIZE = 32 * 1024 * 1024
BLOCK = 128  # 133 bytes with the address header, within the miner's 256-byte batch.
MEM = 2
MASTER = 4
CR, SR, TX, RX, SS = 0x60, 0x64, 0x68, 0x6c, 0x70
INHIBIT = 0x100
CONTROL = 0x86  # Mode 0, manual slave select, master, enabled.
RX_EMPTY, TX_EMPTY, TX_FULL = 1, 4, 8
IDLE_STATUS = (0x05, 0x25)  # Only the informational slave-mode-select bit may vary.
SPI_STATUS_BITS = ("RX_EMPTY", "RX_FULL", "TX_EMPTY", "TX_FULL", "MODE_FAULT",
                   "SLAVE_MODE_SELECT", "CPOL_CPHA_ERROR", "SLAVE_MODE_ERROR",
                   "MSB_ERROR", "LOOPBACK_ERROR", "COMMAND_ERROR")
STATUS_ERRORS = 0x7d0  # Mode fault and AXI Quad SPI configuration/command errors.


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def note(message):
    print(message, file=sys.stderr, flush=True)


def pci_device(bdf):
    if not re.fullmatch(r"[0-9a-fA-F]{4}:[0-9a-fA-F]{2}:[01][0-9a-fA-F]\.[0-7]", bdf):
        raise argparse.ArgumentTypeError("Expected a PCI address such as 0000:05:00.0")
    return Path("/sys/bus/pci/devices") / bdf.lower()


def identity(device):
    require(platform.machine() == "x86_64" and sys.byteorder == "little", "Requires the Linux x86-64 mapping")
    require(not (device / "driver").is_symlink(), "A driver owns this endpoint")
    for key, expected in (("vendor", 0x1e24), ("device", 0x021f), ("class", 0x120000)):
        require(int((device / key).read_text(), 16) == expected, f"Unexpected {key}")
    bars = (device / "resource").read_text().splitlines()
    for index, size in ((0, 0x20000), (2, 0x10000)):
        start, end, flags = (int(word, 16) for word in bars[index].split())
        require(start and end - start + 1 == size and flags & 0x200, f"Unexpected BAR{index}")
    power = device / "power_state"
    if power.exists():
        require(power.read_text().strip() == "D0", "Endpoint is not in D0")


def transaction(registers, header, length):
    """Queue one complete read while clocks are inhibited, then select and run."""
    require((header in (b"\x9f", b"\x05", b"\x35") and 0 < length <= 64)
            or (len(header) == 5 and header[0] == 0x13 and 0 < length <= BLOCK),
            "Unsupported flash read")
    return exchange(registers, header + bytes(length))[len(header):]


def exchange(registers, frame):
    """One prevalidated, FIFO-sized frame on the selected SPI peripheral."""
    opcode = frame[0]
    writing = opcode in (0x04, 0x06, 0x12, 0xdc)
    if writing:
        require(registers[CR].value == (CONTROL | INHIBIT) and registers[SS].value in (1, 0xffffffff),
                "SPI was not inhibited and deselected before write frame")
    tx, rx, sr = registers[TX], registers[RX], registers[SR]
    status = sr.value
    require(status in IDLE_STATUS, f"SPI FIFOs not idle before read: SR={status:#x}")
    response = bytearray(len(frame))
    for byte in frame:
        status = sr.value
        require(not status & (TX_FULL | STATUS_ERRORS) and status & RX_EMPTY,
                f"Cannot queue complete opcode {opcode:#04x} frame: SR={status:#x}; transfer inhibited")
        tx.value = byte
    status = sr.value
    require(not status & (TX_EMPTY | STATUS_ERRORS) and status & RX_EMPTY,
            f"Unexpected staged frame status for opcode {opcode:#04x}: SR={status:#x}")
    deadline = time.monotonic() + 5
    try:
        registers[SS].value = 0xfffffffe
        if opcode == 0x9f or writing:
            selected = registers[SS].value
            if opcode == 0x9f:
                note(f"RDID {len(frame)}-byte frame, selected SSR={selected:#010x}")
            require(selected in (0, 0xfffffffe), f"Flash select readback failed before opcode {opcode:#04x} clocks")
        registers[CR].value = CONTROL
        for index in range(len(response)):
            while True:
                status = sr.value
                if status & STATUS_ERRORS:
                    raise RuntimeError(f"SPI status error {status:#x}")
                if not status & RX_EMPTY:
                    break
                if time.monotonic() > deadline:
                    raise RuntimeError("Timed out waiting for SPI receive data")
            response[index] = rx.value & 0xff
        status = sr.value
        require(status in IDLE_STATUS, f"Unexpected end of opcode {opcode:#04x} frame: SR={status:#x}")
    finally:
        registers[CR].value = CONTROL | INHIBIT
        registers[SS].value = 0xffffffff
        if opcode == 0x9f or writing:
            deselected = registers[SS].value
            require(deselected in (1, 0xffffffff), f"Flash deselect readback failed: SSR={deselected:#x}")
    return response


def report_spi_status(control, status, select, interrupts):
    flags = [name for bit, name in enumerate(SPI_STATUS_BITS) if status & (1 << bit)]
    note(f"XSpi CR={control:#010x} SR={status:#010x} SSR={select:#010x} DGIER={interrupts:#010x}")
    note(f"SR flags: {', '.join(flags) or 'none'}; reserved={status & ~0x7ff:#010x}")


def read_flash(registers, output, operation=None):
    old_control, old_select = registers[CR].value, registers[SS].value
    status, interrupts = registers[SR].value, registers[0x1c].value
    report_spi_status(old_control, status, old_select, interrupts)
    require(old_control <= 0x3ff and old_select in (1, 0xffffffff)
            and (old_control & INHIBIT or not old_control & 2),
            "SPI is absent, selected or enabled without transfer inhibit")
    observed_startup = (old_control, status, old_select, interrupts) == (0x180, 0xa5, 1, 0)
    require(status in IDLE_STATUS or observed_startup,
            "SPI FIFOs are occupied or status is invalid")
    require(interrupts == 0, "SPI interrupts enabled; controller may already be in use")
    try:
        registers[CR].value = CONTROL | INHIBIT
        control, status, select = registers[CR].value, registers[SR].value, registers[SS].value
        note(f"Inhibited master CR={control:#010x} SR={status:#010x} SSR={select:#010x}")
        require(control == (CONTROL | INHIBIT) and status in IDLE_STATUS and select == old_select,
                "Inhibited master readback failed before flash command")
        # Tribus enables the Xilinx STARTUP dummy Read-ID (XSpi CR 721229).
        # End its CS frame before requesting the identification used for validation.
        startup = transaction(registers, b"\x9f", 2)
        note(f"STARTUP RDID returned {startup.hex(' ')} (diagnostic only)")
        ident = transaction(registers, b"\x9f", 64)
        note(f"RDID {ident[:8].hex(' ')}; CFI {ident[16:19]!r}; size exponent {ident[0x27]}")
        require(ident != b"\xff" * 64, "All 64 RDID bytes are ff after STARTUP frame; no array read attempted")
        require(ident[:3] == b"\x01\x02\x19" and ident[5] == 0x80
                and ident[16:19] == b"QRY" and ident[0x27] == 25,
                "Unrecognized flash identity/family/capacity; no array read attempted")
        status = transaction(registers, b"\x05", 1)[0]
        require(status & 3 == 0, "Flash reports busy or write-enable latch set")
        config = transaction(registers, b"\x35", 1)[0]
        note(f"Flash SR1={status:#04x}, CR1={config:#04x}, QUAD={(config >> 1) & 1}")
        if operation is not None:
            operation(registers, ident, status, config)
            return
        for address in range(0, SIZE, BLOCK):
            header = b"\x13" + address.to_bytes(4, "big")
            output.write(transaction(registers, header, BLOCK))
            if address % (4 * 1024 * 1024) == 0:
                note(f"Reading flash at {address:#010x}")
        output.flush()
    finally:
        if registers[SS].value != old_select:
            registers[SS].value = old_select
        registers[CR].value = old_control
        require(registers[CR].value == old_control and registers[SS].value == old_select,
                "SPI control/select restoration failed")


def read_bar_child(bars, status_only=False, operation=None):
    ctrl, user, spi = bars
    irq, config = (struct.unpack_from("<I", ctrl, off)[0] for off in (0, 0x1000))
    note(f"BAR2 XDMA identifiers {irq:#010x} {config:#010x}")
    require(irq >> 16 == 0x1fc2 and config >> 16 == 0x1fc3, "XDMA control map mismatch")
    tag, = struct.unpack_from("<I", user)
    note(f"BAR0 model tag {tag:#010x}")
    require(tag == int.from_bytes(b"215+", "big"), "Factory model tag mismatch")
    if status_only:
        # One aligned sample of each register. MODF can clear on an SR read.
        report_spi_status(*(struct.unpack_from("<I", spi, off)[0] for off in (CR, SR, SS, 0x1c)))
        return
    registers = {off: ctypes.c_uint32.from_buffer(spi, off) for off in (0x1c, CR, SR, TX, RX, SS)}
    read_flash(registers, sys.stdout.buffer, operation)


def read_command(fd):
    data = os.pread(fd, 2, 4)
    require(len(data) == 2, "Short PCI command-register read")
    return int.from_bytes(data, "little")


def set_command(fd, value):
    require(not value & MASTER, "Bus mastering must stay disabled")
    require(os.pwrite(fd, value.to_bytes(2, "little"), 4) == 2
            and read_command(fd) == value, "PCI command write/readback failed")


def supervised(function, *args):
    # The supervisor can restore memory decoding if the kernel faults a BAR access.
    child = os.fork()
    if child == 0:
        try:
            function(*args)
        except BaseException as exc:
            note(f"Capture stopped: {exc!r}")
            os._exit(1)
        os._exit(0)
    try:
        _, status = os.waitpid(child, 0)
    except BaseException:
        try:
            os.kill(child, signal.SIGTERM)
        except ProcessLookupError:
            pass
        os.waitpid(child, 0)
        raise
    code = os.waitstatus_to_exitcode(status)
    require(code == 0, f"BAR reader failed (exit status {code})")


def privileged_capture(device, status_only=False, operation=None):
    require(os.geteuid() == 0 and (status_only or operation is not None or stat.S_ISREG(os.fstat(1).st_mode)),
            "Capture requires root and a regular output file; use the normal entry point")
    def interrupted(signum, frame):
        raise InterruptedError(f"Signal {signum}")
    for sig in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(sig, interrupted)
    with ExitStack() as stack:
        lock_name = device.name.replace(":", "_").replace(".", "_")
        lockfd = os.open(f"/run/lock/sqrl-acorn-{lock_name}.lock",
                         os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        stack.callback(os.close, lockfd)
        fcntl.flock(lockfd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        identity(device)
        cfg = os.open(device / "config", os.O_RDWR | os.O_SYNC)
        stack.callback(os.close, cfg)
        bars = []
        for idx, offset, size, write in [(2, 0x2000, 8192, False), (0, 0, 4096, False),
                                          (0, 0x10000, 4096, not status_only)]:
            flags = os.O_RDWR if write else os.O_RDONLY
            fd = os.open(device / f"resource{idx}", flags | os.O_SYNC)
            stack.callback(os.close, fd)
            prot = mmap.PROT_READ | (mmap.PROT_WRITE if write else 0)
            bars.append(stack.enter_context(mmap.mmap(fd, size, flags=mmap.MAP_SHARED,
                                                       prot=prot, offset=offset)))
        original = read_command(cfg)
        require(not original & MASTER, "Bus mastering is already enabled")
        identity(device)
        try:
            if not original & MEM:
                set_command(cfg, original | MEM)
            supervised(read_bar_child, bars, status_only, operation)
        finally:
            current = read_command(cfg)
            require(current in (original, original | MEM), "PCI command changed concurrently; inspect endpoint")
            if current != original:
                set_command(cfg, original)
            note(f"PCI COMMAND restored/verified {original:#06x}")


def verify_copies(first, second):
    require(first.stat().st_size == SIZE and second.stat().st_size == SIZE, "Incomplete capture")
    a, b = first.read_bytes(), second.read_bytes()
    require(a == b, "The two flash reads differ")
    require(a[:SIZE // 2] != a[SIZE // 2:], "Upper and lower 16 MiB match exactly; cannot rule out aliasing")
    sync = a.find(bytes.fromhex("aa995566"))
    require(sync >= 0, "No recognizable raw Xilinx sync word; review before treating as a backup")
    return hashlib.sha256(a).hexdigest(), sync


def backup(parent, device):
    identity(device)
    folder = Path(tempfile.mkdtemp(prefix="acorn-backup-", dir=parent)).resolve()
    note(f"Backup directory: {folder}")
    reads = []
    for number in (1, 2):
        partial = folder / f"read{number}.partial"
        with partial.open("xb") as out:
            cmd = [sys.executable, "-I", str(Path(__file__).resolve()), "--capture", "--bdf", device.name]
            if os.geteuid() != 0:
                cmd = ["sudo", "--"] + cmd
            subprocess.run(cmd, stdout=out, check=True)
            os.fsync(out.fileno())
        require(partial.stat().st_size == SIZE, f"Incomplete {partial.name}")
        reads.append(partial)
    digest, sync = verify_copies(*reads)
    for idx, path in enumerate(reads, 1):
        path.rename(folder / f"read{idx}.bin")
    (folder / "SHA256SUMS").write_text("".join(f"{digest}  read{idx}.bin\n" for idx in (1, 2)))
    print(f"Two matching 32 MiB captures; first sync {sync:#x}; SHA-256 {digest}\n{folder}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bdf", type=pci_device, required=True, metavar="BDF")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--spi-status", action="store_true", help="Report SPI control/status using read-only BAR mappings")
    mode.add_argument("--capture", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--output-parent", type=Path, default=Path.cwd())
    args = parser.parse_args()
    try:
        if args.spi_status:
            if os.geteuid() != 0:
                subprocess.run(["sudo", "--", sys.executable, "-I", str(Path(__file__).resolve()), "--spi-status", "--bdf", args.bdf.name], check=True)
            else:
                privileged_capture(args.bdf, status_only=True)
        elif args.capture:
            privileged_capture(args.bdf)
        else:
            backup(args.output_parent, args.bdf)
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
