# Program and verify a compatible CLE-215+

## Compatibility

The hardware run used an x86-64 Ubuntu host, a CLE-215+ (XC7A200T-FBG484-3, 1 GiB DDR3) and 32 MiB S25FL256S flash. Before conversion, the card exposed an unbound `1e24:021f`, class `120000`, with a 128 KiB user BAR0 and a 64 KiB XDMA BAR2. PCI bus mastering was off. The user window returned the model tag `215+`. The SPI flash reported RDID prefix `01 02 19 4d 01 80 32 30`, CFI `QRY`, size exponent 25 and QUAD enabled.

The flash at `0x680000` matched the archived Tribus CLE-215+ payload exactly. The original whole-chip SHA-256 was `bcbb401e5c4e148bc4f9b3a598be4d72d15d8951427fb34eb0838191fd8dead6`. If your capture differs, stop after offline analysis. Preserve the differing digest and layout for a compatibility report. Substituting your hash for the pinned value skips the investigation needed to support a different layout. Factory shipment history is unknown. CLE-215, CLE-101, NiteFury/LiteFury and other mining builds have no verified install profile here.

## 1. Select the endpoint and run offline tests

Use Python 3 on x86-64 Linux with PCI sysfs, sudo, pciutils, curl, and GNU coreutils. Work from a checkout you control because later steps run its Python files as root. The Python tools use only the standard library. Use Bash for these commands. Each numbered stage has an observable result before you continue.

```bash
git clone https://github.com/joecookcoding/sqrl-acorn-pcie-bootstrap.git
cd sqrl-acorn-pcie-bootstrap
/usr/bin/python3 -m unittest discover -v
lspci -Dnn -d 1e24:021f
```

Set the full address to the card you physically intend to convert. `0000:05:00.0` was the test card’s address. The hardware commands require an explicit BDF and refuse a bound driver. If another process owns the device, finish that workload and resolve ownership before continuing. This workflow uses CPU access to the BARs and keeps bus mastering off.

```bash
BDF=0000:05:00.0  # replace with your card's address
lspci -Dnnv -s "$BDF"
```

## 2. Preserve the original contents

Allow at least 64 MiB for the two captures. Start from your ordinary login. The backup coordinator requests sudo for hardware access, creates a private output directory and prints its path. Memory decoding is enabled temporarily. SPI controller register writes are necessary even for a flash read.

```bash
/usr/bin/python3 -I acorn_backup.py --bdf "$BDF" --output-parent "$HOME"
```

Wait for `Two matching 32 MiB captures` and the restored PCI COMMAND line for each pass. Set the following variable to the actual directory printed by the tool. Preserve both files and their checksum manifest on durable storage. A `.partial` file indicates an incomplete run.

```bash
BACKUP_DIR="$HOME/acorn-backup-REPLACE_WITH_PRINTED_SUFFIX"
(cd "$BACKUP_DIR" && sha256sum -c SHA256SUMS)
FACTORY=bcbb401e5c4e148bc4f9b3a598be4d72d15d8951427fb34eb0838191fd8dead6
/usr/bin/python3 -I acorn_layout.py "$BACKUP_DIR/read1.bin" --sha256 "$FACTORY"
```

For the supported capture, look for the base header’s `WBSTAR=0x00680000` followed by `IPROG`, a second sync at `0x680030`, and an exact archived Tribus match. For a different capture, you can give the offline layout tool the digest printed by your own two-pass backup to produce a report. The installer's supported original digest stays pinned. The original backups remain the reference for recovery. [Flash layout and fingerprint](evidence.md)

## 3. Fetch the replacement and check the offline plan

Download as your ordinary user in the checkout root. The release tag, filename and SHA-256 select the operational CLE-215+ build. The installer checks the input digests independently. No miner download is needed.

```bash
IMAGE=acorn-cle-215p-sqrl_acorn_operational.bin
RELEASE=https://github.com/fpgas-online/fpgas.online-test-designs/releases/download/vivado-bitstreams-acorn-pcie-20261001-ge568a408e7bd
curl -fLsS "$RELEASE/$IMAGE" -o "$IMAGE"
echo "9b3658b52d742772af718cc48f02c2fc21868205ab27f5063176127c65a6d971  $IMAGE" | sha256sum -c -
/usr/bin/python3 -I acorn_install.py --backup "$BACKUP_DIR/read1.bin"
```

Expected plan: 35 sectors from `0x00680000` through `0x008affff`, with expected full-flash SHA-256 `6fd31ae5caa3adb283b23f9537613baa6310920ff5de38ab8f568f75eeb65ace`. The plan runs entirely on local files. [Pinned release](https://github.com/fpgas-online/fpgas.online-test-designs/releases/tag/vivado-bitstreams-acorn-pcie-20261001-ge568a408e7bd)

## 4. Program the slot

This step persistently replaces the Tribus image. Keep the host and M.2 rail powered until verification finishes. Review the [recovery options](recovery.md) first.

```bash
sudo -- /usr/bin/python3 -I acorn_install.py --bdf "$BDF" \
  --backup "$BACKUP_DIR/read1.bin" --program
```

The writer checks identity and reads the entire live flash before setting write enable. It validates, erases and verifies individual 64 KiB sectors, preserves the original bytes after the new payload, commits the first 128 bytes containing the sync word last, and compares the entire 32 MiB with the expected result. A successful run on the reference host ended with:

```text
Programmed and verified full flash SHA-256 6fd31ae5caa3adb283b23f9537613baa6310920ff5de38ab8f568f75eeb65ace
PCI COMMAND restored/verified 0x0000
```

## 5. Cold boot and verify through the replacement

Arrange a clean shutdown and a way to power the host back on. Remove power from the M.2 rail between shutdown and startup. A warm reboot can leave the FPGA running the previous configuration. After boot, rediscover the BDF in case firmware reassigned it.

```bash
lspci -Dnn -d 10ee:7021
BDF=0000:05:00.0  # set to the new endpoint's actual BDF
lspci -Dnnv -s "$BDF"
sudo -- /usr/bin/python3 -I acorn_operational_verify.py --bdf "$BDF"
```

The new endpoint should show subsystem `1e24:021f`, class `0580` and a 1 MiB BAR0. A disabled memory BAR before driver attachment was observed on the test board. The verifier checks the running build first, reads RDID, compares the installed bytes at `0x680000` and restores PCI COMMAND. The expected **slot** digest is `9b3658b52d742772af718cc48f02c2fc21868205ab27f5063176127c65a6d971`. The **full-chip** digest in step 4 covers a different byte range. [Verified output](evidence.md)
