# J9 protocol: manual design vs MCP-driven design (frozen before J7 starts)

This protocol is written before the first wire is drawn, so the comparison cannot be adjusted to the result.

## Two designs, same inputs

- **Version A, manual (J7 schematic, J8 layout):** I draw it myself in Altium Designer. A read-only MCP server may be used for review only (Claude reads the files and comments), never to place or route.
- **Version B, MCP-driven (J9):** the same board, redone from scratch with an MCP server that drives Altium (placing, wiring, routing on request).

Frozen inputs for both: [docs/j7-schematic-plan.md](j7-schematic-plan.md), the same BOM, the same design rules (4 layers, stack-up, clearances to be fixed at the start of J8), and the checklist below.

## Metrics

| Metric | How it is measured |
|---|---|
| Time | `hardware/time-log.csv`, one line per session: date, version, phase (schematic / layout), start, end, what was done |
| ERC violations at the first check | Altium ERC report, count by severity |
| DRC violations at the first check | Altium DRC report, count by rule |
| Human corrections (version B) | every change I make by hand after the MCP has worked, counted and described |
| Checklist score | each item below: 0 (missing), 1 (partial), 2 (done), scored at the end by the same person on both versions |
| Vias, sense-trace length, board area | from Altium reports |
| Perceived effort | 1 to 5, noted at the end of each session |

## Layout checklist (scored on both versions)

1. Kelvin connection on each of the four shunts.
2. Sense pairs routed together, away from the power path and gate drive.
3. Guard ring around the R1 sense pair and the G1 INA190 inputs.
4. Separate analog and digital return paths, joined at one point near the ADC.
5. Decoupling within 2 mm of every supply pin.
6. Gate drive loops short, with the drivers next to their MOSFETs.
7. The current path from `VBUS_IN` to `DUT_OUT` wide enough for 500 mA with a temperature rise under 10 °C.
8. Test points on every node listed in the schematic plan.
9. R4 (0.1 Ω, 25 mW at 500 mA) away from R1 and the INA190 of G1 (thermal EMF and drift).
10. Fabrication outputs (Gerber, drill, BOM, pick-and-place) generated without errors.

## Known bias

I do version A first, so I will know the design well when I do version B. B can only gain from that. The results will say so, and I will not present B's time as what a newcomer would take.
