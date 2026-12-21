# SQRL Acorn PCIe Bootstrap

Cook Coding converted a SQRL Acorn CLE-215+ running Tribus mining firmware into a [fpgas.online PCIe SoC](https://github.com/fpgas-online/fpgas.online-test-designs) using its existing PCIe connection. The conversion used Linux userspace, no physical JTAG programmer, and no mining executable. After a cold boot, the replacement firmware identified the flash and read back all 2,281,320 bytes of its own image.

This repository contains the host tools and the procedure used for that conversion. fpgas.online built the replacement gateware. SQRL’s historical miner supplied the evidence for reaching the SPI controller in the original design. [Hardware evidence and prior work](docs/evidence.md)

| What was tested | Result on one CLE-215+ |
|---|---|
| Preserve the original flash | Two independent 32 MiB reads matched byte for byte. |
| Program the operational slot | 35 sectors starting at `0x680000`. Full-chip readback matched the expected contents, including the factory base image. |
| Boot the replacement | Stock PCI ID `1e24:021f` changed to `10ee:7021`, subsystem `1e24:021f`. |
| Verify through the new endpoint | The build identifier, S25FL256S ID, and slot SHA-256 all matched. PCI COMMAND returned to `0x0000`. |

## Start here

1. [Check compatibility and follow the programming procedure](docs/programming.md). The installer accepts one known original **whole-flash digest**, one replacement image, and one stock boot layout. A matching card label or PCI ID alone is insufficient.
2. [Read the recovery instructions before programming](docs/recovery.md). A backup is useful only while a working interface can reach the chip. The controlled cold-power procedure establishes whether the operational endpoint returns.
3. [Compare your results with the hardware record](docs/evidence.md). For compatibility reports, share the model, PCI IDs, hashes and failing step. Keep full-chip dumps private.
4. [Follow the AI accelerator experiments](docs/experiments.md). Audio DSP, quantized inference and speculative decoding are planned work.

**Keep the stock boot address in view.** This board’s base image jumps to `0x680000`. Upstream flash layouts commonly place their operational image at `0x400000`. Future updates on a converted card need a writer and image built for the layout actually installed. This project has demonstrated reading through the replacement endpoint. Its installer runs through the original Tribus endpoint.

## License and firmware

The original host tools, tests and documentation are MIT licensed. Obtain the pinned operational image directly from its publisher using the instructions. This repository distributes source only. It includes no SQRL firmware, mining executables, repacked miners, upstream bitstreams or per-card flash dumps. [License](LICENSE) · [Upstream gateware and release](https://github.com/fpgas-online/fpgas.online-test-designs/releases/tag/vivado-bitstreams-acorn-pcie-20261001-ge568a408e7bd)
