# SPDX-License-Identifier: MIT
"""Inspect a saved 32 MiB Acorn flash image without accessing hardware."""
import argparse
import hashlib
import itertools
from pathlib import Path
import struct

SIZE = 32 << 20
BLOCK = 64 << 10  # Display granularity, independent of the flash erase geometry.
SYNC = bytes.fromhex("aa995566")
TRIBUS = "4efb2fbd772919482782009e69c04ab45d38163e1df2a5c7367d1f9efb0a4098"
TRIBUS_SIZE = 6434344


def header_fields(data, sync):
    """Walk sequential Type 1 writes in the initial plaintext header only."""
    pos = sync + 4
    limit = min(len(data), pos + 4096)
    while pos + 4 <= limit:
        word, = struct.unpack_from(">I", data, pos)
        pos += 4
        if word == 0x20000000:
            continue
        if word >> 27 != 6 or word & 0x1800:
            return
        reg, count = (word >> 13) & 0x3fff, word & 0x7ff
        if reg == 2:
            yield "frame data header"
            return
        if pos + count * 4 > limit:
            return
        if count == 1:
            value, = struct.unpack_from(">I", data, pos)
            names = {4: "CMD", 5: "CTL0", 6: "MASK", 12: "IDCODE", 16: "WBSTAR",
                     17: "TIMER", 26: "encrypted word count"}
            if reg in names:
                label = " (IPROG)" if reg == 4 and value == 15 else ""
                yield f"{names[reg]}={value:#010x}{label}"
            if reg == 4 and value == 15:
                yield "following fields are stored after IPROG"
            if reg == 26 or (reg == 4 and value == 13):
                return
        pos += 4 * count


def report(data):
    erased = b"\xff" * BLOCK
    blocks = range(0, SIZE, BLOCK)
    for blank, group in itertools.groupby(blocks, lambda off: data[off:off + BLOCK] == erased):
        offsets = list(group)
        print(f"[{offsets[0]:#010x}, {offsets[-1] + BLOCK:#010x}) "
              f"{'all ff' if blank else 'each 64 KiB block contains data'}")
    for base in (0, 0x400000, 0x680000):
        first = data.find(SYNC, base, base + 256)
        print(f"At {base:#010x}, first 256 bytes: "
              + (f"sync at {first:#010x}" if first >= 0 else "no sync"))
    slot = data[0x680000:0x680000 + TRIBUS_SIZE]
    digest = hashlib.sha256(slot).hexdigest()
    print(f"Tribus window SHA-256 {digest}, exact archived image match: {digest == TRIBUS}")
    offset = data.find(SYNC)
    while offset >= 0:
        print(f"Sync candidate {offset:#010x}: " + ", ".join(header_fields(data, offset)))
        offset = data.find(SYNC, offset + 4)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("--sha256", required=True, help="Digest reported by the two-pass backup")
    args = parser.parse_args()
    if not args.capture.is_file() or args.capture.stat().st_size != SIZE:
        parser.error("Expected a 32 MiB regular capture file")
    data = args.capture.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if len(data) != SIZE or digest != args.sha256.lower():
        parser.error("Capture differs from the expected size or SHA-256")
    print(f"Capture SHA-256 {digest}")
    report(data)


if __name__ == "__main__":
    main()
