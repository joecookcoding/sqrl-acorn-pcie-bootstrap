# Hardware record and original firmware

Cook Coding tested one CLE-215+ on December 5, 2026. The same PCIe function remained at `0000:05:00.0` across this test. The tools explicitly select a BDF because Linux assigns addresses per host.

| Observation | Original mining firmware | Replacement firmware |
|---|---|---|
| PCI identity | `1e24:021f`, processing accelerator | `10ee:7021`, subsystem `1e24:021f`, memory controller |
| PCI memory windows | BAR0 128 KiB user aperture, BAR2 64 KiB XDMA aperture | BAR0 1 MiB, LiteX CSRs |
| Identification | BAR2 +0x2000/+0x3000 returned `1fc20006` and `1fc30006`. BAR0 +0 returned `3231352b` (“215+”). | BAR0 +0x800 held the running build string. |
| SPI controller | Xilinx XSpi at BAR0 +0x10000. Control/status/TX/RX/SS at peripheral offsets 0x60/64/68/6c/70. | 40-bit SPI master, control/status at BAR0 +0x3800/+0x3804, MOSI/MISO at +0x3808/+0x3810 and active-low flash select at +0x4000. |
| Flash evidence | RDID `01 02 19 4d 01 80 32 30`, CFI `QRY`, size exponent 25. SR1 `00`, CR1 `02`. | Six-byte RDID and a byte-for-byte comparison of the operational slot. |

## How we found the SPI path

The historical Linux driver maps the user aperture separately from XDMA control. In the pinned AcornMiner ELF, instructions at virtual addresses `0x424bbd–0x424bf2` pass SPI base `0x10000` into the initializer. Its STARTUP branch at `0x410474` queues a short `9f 00 00` transaction. The update routine accesses flash address `0x680000`. On our card, inhibited master mode changed control/status from `0x180/0xa5` to `0x186/0x25`. An early identification attempt returned ones. With the preliminary read in place, both capture passes returned the full part identity. This establishes a working sequence on the tested card. [Archived SQRL driver](https://web.archive.org/web/20220123185238id_/https://download.squirrelsresearch.com/sqrldma.run.gz) · [Pinned miner for static inspection](https://github.com/jayrug/acorn-hiveOS/blob/611e1fe5ba90b746a05ba69413b04a02b537f8ea/AcornMiner) · [Xilinx XSpi implementation](https://github.com/Xilinx/embeddedsw/blob/master/XilinxProcessorIPLib/drivers/spi/src/xspi.c)

The mining releases had already used PCIe for bundled image updates. This project used an independent host-side reader and installer to preserve the original contents and replace an identified slot with a different PCIe design. The optional historical `tribus_image.py` is a file-only research tool. The completed conversion used neither a repacked executable nor a mining driver. [Contemporary Tribus release](https://web.archive.org/web/20190822081003/https://thefpgaforum.com/threads/tribus-solo-miner-for-acorns.87/) · [Miner mirror and original usage](https://github.com/jayrug/acorn-hiveOS/tree/611e1fe5ba90b746a05ba69413b04a02b537f8ea)

## Installed layout

Two independent 33,554,432-byte captures matched exactly. Their upper and lower halves differed. Offline inspection found sync words at `0x30` and `0x680030`. The base header wrote `WBSTAR=0x00680000` and issued `IPROG`. The range `[0x680000, 0xca2e28)` contained the 6,434,344-byte archived Tribus CLE-215+ payload byte for byte. Its header requests decryption. The intervening range `[0x3456b0, 0x680000)` and every byte after the Tribus payload read as ff. The selected plaintext operational image subsequently booted on this card. [AMD 7 Series configuration guide](https://docs.amd.com/v/u/en-US/ug470_7Series_Config)

| Bytes hashed | SHA-256 |
|---|---|
| Original 32 MiB capture | `bcbb401e5c4e148bc4f9b3a598be4d72d15d8951427fb34eb0838191fd8dead6` |
| Archived Tribus payload at 0x680000 | `4efb2fbd772919482782009e69c04ab45d38163e1df2a5c7367d1f9efb0a4098` |
| Selected 2,281,320-byte operational image | `9b3658b52d742772af718cc48f02c2fc21868205ab27f5063176127c65a6d971` |
| Programmed 32 MiB chip | `6fd31ae5caa3adb283b23f9537613baa6310920ff5de38ab8f568f75eeb65ace` |
| Operational release CSR JSON | `0d2161570d303f83d70006c56c2bdcda05dae7e52cd204cdfac5e5c818cfd79f` |

## Verification after boot

The first verification used the running mining firmware to read the entire programmed flash. After the cold boot, the new endpoint used a different SPI controller and independently read the operational image. This is the operator’s output from the second verification:

```text
Running build: fpgas-online Acorn PCIe SoC cle-215+ 2026-10-01 15:34:49
RDID 01 02 19 4d 01 80
Verified 2281320 bytes at 0x00680000, SHA-256 9b3658b52d742772af718cc48f02c2fc21868205ab27f5063176127c65a6d971
PCI COMMAND restored/verified 0x0000
```

The operational verifier uses the register layout and shift order of the pinned upstream build. Bus mastering stayed off throughout the demonstrated bootstrap. Replacement-endpoint writes, fallback after a broken image, factory volatile loading over PCIe, and AI workloads remain untested. [fpgas.online host implementation](https://github.com/fpgas-online/fpgas.online-test-designs/blob/a6b0b7ef46962e54250c4bd8b1e0c68016b25660/verify/src/fpgas_online_verify/boards/acorn/spi_flash.py) · [Upstream programming guide](https://github.com/fpgas-online/fpgas.online-test-designs/blob/a6b0b7ef46962e54250c4bd8b1e0c68016b25660/docs/hardware/acorn-pcie-programming.md)
