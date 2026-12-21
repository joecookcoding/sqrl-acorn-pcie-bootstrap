# Recovery on the converted CLE-215+

Preserve both original full-chip captures, the SQRL base at zero, and the operational image at 0x680000. The operational endpoint was observed after a previous cold boot. The rail voltage and exact power sequence were unrecorded.

Use the approved spare-slot flow for all future trials. If staging is interrupted, preserve the observed state and logs and keep the operational endpoint available. If the experimental endpoint stops responding, allow its independent deadline to elapse and rescan its parent port. If it remains absent, the owner can use the controlled cold-power procedure. Absence of any endpoint after confirmed rail loss and restoration ends PCIe recovery attempts.

The [deployment readiness report](/home/prime/repos/acorn-ai-core/docs/deployment-readiness.md) contains the owner commands, verification limits and expected ROM and flash identities.
