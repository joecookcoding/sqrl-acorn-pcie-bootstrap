# AI and audio experiments

The converted board has an XC7A200T and 1 GiB of DDR3. The completed milestone is a working PCIe SoC and a verified SPI read path. The experiments below are planned. No model throughput or accelerator speedup has been measured.

| Experiment | First deliverable | Evidence to collect |
|---|---|---|
| Audio processing | A fixed-point FIR filter with coefficients in BRAM and PCM blocks submitted through a small mailbox. | Match a software reference sample for sample. Report end-to-end latency, including transfers, against the audio block duration. |
| Quantized inference | An INT8 matrix-vector kernel with defined accumulation, saturation and rounding. | Match integer outputs on fixed test vectors, then measure throughput with BRAM-resident and DDR-resident weights. |
| Speculative LLM decoding | Evaluate a small draft model or offloaded draft kernel that fits card memory. Keep the target verifier on the host/GPU. | Report accepted tokens per second against target-only decoding, draft acceptance rate, batch size, transfer time and memory footprint. |

Before the first experiment is installed persistently, validate a future update procedure for the retained `0x680000` layout, preserve a known-good PCIe/SPI build, and establish recovery if a custom design loses its endpoint. The current release covers the initial conversion and post-boot readback. Contributions can start offline with synthesizable kernels, test vectors and host baselines.
