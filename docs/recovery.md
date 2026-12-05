# Recovery and interrupted programming

Keep your own two complete captures and `SHA256SUMS`. The original base image is preserved at address zero. It contains the MultiBoot jump to `0x680000`. The bootstrap succeeded without an external programmer; a PCIe-only recovery from a failed configuration was never demonstrated.

| Where it stopped | Action |
|---|---|
| Backup or offline plan | Preserve the error and any partial file. Check the chosen BDF, PCI IDs, BAR sizes, driver ownership and image digest. Restart backup in a fresh output directory after resolving the cause. Use only two complete matching reads as a recovery source. |
| Erase/program/readback before a verified full-chip digest | **Keep power on.** The original gateware can continue running from FPGA SRAM while its flash slot is incomplete. Save the exact address and error. Resolve a known cause while the original endpoint remains reachable. |
| Cold boot still shows the mining ID | Confirm the M.2 rail actually lost power, then check the same physical slot. A stock endpoint after a genuine cold boot could indicate fallback. Capture the PCI IDs and a fresh two-pass read for offline comparison before considering a write. |
| Cold boot shows the replacement ID but slot verification fails | Check the BDF, running build string, RDID, slot address, and local image SHA. Preserve the first differing address. Leave the card powered for diagnosis. |
| Neither endpoint appears | Check power and PCI enumeration after a clean cold start. A PCIe flash tool requires a working endpoint. Use an independent configuration path if the endpoint remains absent. |

## Resume a recognized interrupted install

If the **original Tribus endpoint is still running**, you have corrected the failure, and you intend to complete the same pinned install, run the same step 4 command with the same BDF and original backup. The writer reads the full chip first. It admits original sectors, completed target chunks and blank chunks inside the bounded window, and requires every byte outside those sectors to match the backup. It commits the configuration header last. Torn or unfamiliar data can cause refusal. Preserve that state for analysis rather than changing the expected digest. The resume behavior was tested in simulation; a deliberate hardware power-loss trial was outside the experiment.

## Restoring a card that cannot enumerate

The following is a **physical recovery procedure for a qualified operator**, based on vendor tooling. It has not been exercised on the reference card.

1. On a separate host or service bench, recheck the saved pair with `sha256sum -c SHA256SUMS` and `cmp read1.bin read2.bin`. Confirm the files belong to the target card and each is exactly 33,554,432 bytes.
2. Use a powered, compatible carrier and the documented Acorn P1 JTAG pinout. Confirm orientation, reference voltage and common ground. Follow the carrier’s PCIe-detach procedure before reconfiguring an enumerated endpoint. [Acorn wiring and programming notes](https://github.com/fpgas-online/fpgas.online-test-designs/blob/a6b0b7ef46962e54250c4bd8b1e0c68016b25660/docs/hardware/acorn-pcie-programming.md)
3. With a supported JTAG adapter, connect Vivado Hardware Manager to the XC7A200T. Confirm the FPGA part and exact installed flash model. Add the matching S25FL256S configuration-memory device. If the part or geometry cannot be matched, stop.
4. In **Program Configuration Memory Device**, use the saved raw full-chip BIN as the configuration-memory image from address zero. Check the displayed target range and select erase, program and verify for the full 32 MiB. This deliberate restore overwrites the base and operational regions. A slot-only BIN is insufficient. [AMD configuration memory programming procedure](https://docs.amd.com/r/2022.2-English/ug908-vivado-programming-debugging/Programming-a-Configuration-Memory-Device)
5. After verification, cold boot, identify `1e24:021f`, and use the stock backup procedure to recapture and compare the full-chip SHA-256. If using an external SPI reader instead, verify voltage and electrical isolation from the FPGA before attachment.

The public installer installs the pinned replacement. It has no factory-restore mode. Upstream golden/operational programming recipes install a different layout and cannot reconstruct your card’s original backup.
