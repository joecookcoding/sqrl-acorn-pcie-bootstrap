# SPDX-License-Identifier: MIT
"""Replace the embedded CLE-215+ image in a pinned Tribus ELF, entirely offline."""
import argparse
import hashlib
import os
from pathlib import Path
import struct
import tempfile

MINER_HASH = "886e25416c7d573918c59db2799b3451fa22a337f14ca64f660dcd9608fc76a1"
TRIBUS_HASH = "4efb2fbd772919482782009e69c04ab45d38163e1df2a5c7367d1f9efb0a4098"
IMAGE_START = 0x172000
OLD_LENGTH = 6434344
LENGTH_FIELD = 0x794E30
SYNC = bytes.fromhex("aa995566")
IDCODE = 0x03636093


def check_raw_image(image):
    if len(image) < 256 or len(image) > OLD_LENGTH or len(image) % 4:
        raise ValueError("Expected a word-aligned raw image between 256 and 6,434,344 bytes")
    # The recovered encrypted original has no visible IDCODE in its plaintext header.
    if hashlib.sha256(image).hexdigest() == TRIBUS_HASH:
        return
    sync = image.find(SYNC, 0, 256)
    if sync < 8 or sync % 4 or image[:4] != b"\xff" * 4:
        raise ValueError("Expected a raw SPI .bin with a Xilinx sync word near the start")
    # Parse the cleartext packet headers up to the first frame-data transfer.
    pos = sync + 4
    while pos + 4 <= len(image):
        header, = struct.unpack_from(">I", image, pos)
        pos += 4
        if header >> 29 != 1:
            break
        reg = (header >> 13) & 0x3fff
        count = header & 0x7ff
        if pos + count * 4 > len(image) or reg == 2:
            break
        if header == 0x30018001:
            part, = struct.unpack_from(">I", image, pos)
            if part != IDCODE:
                raise ValueError(f"Unexpected FPGA IDCODE {part:#010x}")
            return
        pos += count * 4
    raise ValueError("No XC7A200T IDCODE write in the plaintext packet header")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("miner", type=Path, help="Original unmodified jayrug AcornMiner")
    parser.add_argument("image", type=Path, help="CLE-215+ raw SPI configuration image")
    parser.add_argument("output", type=Path, help="New non-executable ELF data file")
    parser.add_argument("--sha256", required=True, help="Expected SHA-256 for the input image")
    args = parser.parse_args()
    if not all(path.is_file() for path in (args.miner, args.image)):
        parser.error("Both inputs must be regular files")
    miner = bytearray(args.miner.read_bytes())
    if hashlib.sha256(miner).hexdigest() != MINER_HASH:
        parser.error("Original miner digest differs from the pinned ELF")
    image = args.image.read_bytes()
    if hashlib.sha256(image).hexdigest() != args.sha256.lower():
        parser.error("Image digest differs from the requested digest")
    try:
        check_raw_image(image)
    except ValueError as exc:
        parser.error(str(exc))
    miner[IMAGE_START:IMAGE_START + len(image)] = image
    struct.pack_into("<I", miner, LENGTH_FIELD, len(image))
    # Bytes past the selected length are never part of the supplied buffer.
    # Keeping them preserves all other bytes of this specific ELF.
    with tempfile.NamedTemporaryFile(dir=args.output.parent, delete=False) as tmp:
        staged = Path(tmp.name)
        try:
            tmp.write(miner)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.fchmod(tmp.fileno(), 0o444)
            os.link(staged, args.output)  # Never replace a previous result.
        finally:
            staged.unlink(missing_ok=True)
    print(f"{len(image)} image bytes; {hashlib.sha256(miner).hexdigest()}  {args.output}")


if __name__ == "__main__":
    main()
