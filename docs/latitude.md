# Planetary grid and latitude

For a **standard, radius-200 terrestrial planet**, latitude is measured from the equator: positive north, negative south. Longitude runs east–west. A *small cell* here is one build-grid step (one ordinary belt tile); a *segment* in a blueprint area record contains **five** small longitude cells. Thus a 200-segment area has 1,000 cells around its parallel, **not** a width of 200 cells. Neither gas giants nor modded-radius planets use this placement contract.

## Signed rows and paste targets

Each north–south small-grid step subtends **0.36°**, about 1.257 m along the surface. Row 0 is a single, shared equator. The table gives integer centre rows on the north side; negate them to get the southern rows. Exactly on a dividing line (a *tropic*), the native grid selects the band nearer the equator.

| Absolute row, inclusive | Poleward edge | Longitude segments | Small E/W cells per full turn |
| --- | ---: | ---: | ---: |
| 0–80 | 28.8° | 200 | 1,000 |
| 81–130 | 46.8° | 160 | 800 |
| 131–155 | 55.8° | 120 | 600 |
| 156–180 | 64.8° | 100 | 500 |
| 181–195 | 70.2° | 80 | 400 |
| 196–210 | 75.6° | 60 | 300 |
| 211–220 | 79.2° | 40 | 200 |
| 221–230 | 82.8° | 32 | 160 |
| 231–235 | 84.6° | 20 | 100 |
| 236–240 | 86.4° | 16 | 80 |
| 241–245 | 88.2° | 8 | 40 |
| 246–249 (solar only) | 89.64° | 4 | 20 |
| 250 (solar only) | 90° | 4 | 1 physical point |

`--latitude` supplies the requested **cursor latitude**, not a promise that the entire blueprint works anywhere up to that latitude. It snaps to the nearest small-grid row; exact half steps snap away from the equator in either hemisphere. For example, `--latitude -40` means row −111 (39.96° S). Integer row −80, exactly 28.8° S, is equatorial; row −81 is in the 160-segment band. Place the indicated cursor on the reported row, with the indicated orientation. The native area segment count describes the compatible band, not a global GPS position recorded in the string. The footprint, connections and repeat clearances must also fit; a valid row number alone doesn't make a factory pasteable. For instance a large factory cannot straddle a tropic in a single area. Ordinary factory placement stops at **±88.2°**. [Solar fields](solar.md) additionally handle the native 20-column polar disk, including its single coincident centre point. Solar bands round their outer limits inward to whole rows; `--solar --latitude` selects the nearest single row. For concentric full-ring Ray Receiver blueprints around the poles across Bands 4–7 (`65.16°..82.80°`), use [`--polar`](photons.md).

## Why horizontal distances change

North–south cells keep the same angular pitch. At a fixed latitude, an E/W cell spans one full parallel divided by that ring's cell count. Relative to an equatorial cell, multiply the cosine of the latitude by **1,000 divided by the ring's small-cell count**. Absolute longitude doesn't affect this metric on a sphere. Longitude cells narrow as one moves poleward *within* a band, then widen when the cell count drops at a tropic.

For example, on row 80 the E/W scale is **0.8763**. On the next row, 81, it is **1.0916**, and on row 130 **0.8557**. Clamping the scale to 1 would miss stretched contacts: a shorter-than-usual belt spacing threatens building clearance, but a wider-than-usual spacing can also break a sorter reach or power link. The local cell-pitch factor is an **arc-length** approximation for local planar geometry, not a chord-distance test for two stations; check large exclusions across neighboring slices and across bands using the two actual spherical positions. A wedge that can hold a lone station need not leave enough space for its neighbor after rotation.

## Pizza coordinates and repetition

`--pizza` plans a longitudinal wedge in **one** hemisphere. With `--slices 20`, each copy occupies **18°** in longitude. From equator to pole its four band pitches are **50, 40, 30 and 25 cells**; their heights are **80, 50, 25 and 25 rows**. Repeating twenty northern copies covers the belt from the equator through 64.8° N, not a whole planet or its polar caps. A matching southern plan can provide the other twenty copies. The per-slice material supply, available stations, power and other budgets must also be replicated to realize repeated throughput.

| Copies **per hemisphere** | Angle per copy | Pitch by band, small cells (equator first) | Poleward edge |
| ---: | ---: | --- | ---: |
| 2 | 180° | 500 / 400 / 300 / 250 | 64.8° |
| 4 | 90° | 250 / 200 / 150 / 125 | 64.8° |
| 5 | 72° | 200 / 160 / 120 / 100 | 64.8° |
| 10 | 36° | 100 / 80 / 60 / 50 | 64.8° |
| 20 | 18° | 50 / 40 / 30 / 25 | 64.8° |
| 40 | 9° | 25 / 20 / 15 | **55.8°** |

The supported counts divide every included ring into whole *major* segments. At 40 copies the next pitch would be **12.5 cells**: rounding to 12 or 13 and repeating it would overlap or leave a gap. This variant ends after its third band instead. A legitimate wedge can have empty bands if no selected module fits there. Bands are separate native blueprint areas; the supported designs have independent, station-connected modules rather than cargo belts crossing the tropics.

All bands use a common **western meridian**, never independently rounded middle cells. Rotating by one wedge advances exactly the tabulated pitch in each ring. The eastern boundary is also the next wedge's western boundary: *width* is their separation, not a license to occupy both edge lines. A drag selection through both lines has **pitch + 1** longitude positions. For instance a 50-cell root pitch can have a 51-wide area record. The middle meridian of the 25-cell pitch falls halfway between grid points, which is why independent centering can misalign the wedge.

Neither hemisphere puts hardware on row 0. Its equatorial placement rows are **+1 through +80** in the north and **−80 through −1** in the south. The root header includes the **empty equator row** for a common paste anchor; that adds one selection row, not production space. Low-level placements use local `x` increasing east from the western edge, `y` increasing north from the band's southernmost signed row, even in the southern hemisphere. Mirroring the permitted row bounds does **not** mirror a building's yaw or swap its belt direction.

## Sources and scope

- [DSP Wiki – Stars and planets, terrestrial grid](https://dsp-wiki.com/Stars_and_planets): measured ring heights and circumferences, separate equator and polar disk, and equatorward ownership of a tropic line. [DSP Wiki – Distance](https://dsp-wiki.com/Distance) independently explains the 400 m diameter, 1,000 equatorial tiles and constant meridional pitch.
- [DSP Workshop core: latitude diagnostics, revision `6647f49`](https://github.com/dsp-workshop/core/blob/6647f49f055afb2522a77a5e458feadb1f519e6d/src/diagnostics/latitude.ts) (MIT): independent cross-check for the eleven nonpolar native bands and local width factors. Its maximum-latitude diagnostic is not equivalent to our signed cursor and packing contract. See also [DSPBP – building spacing and latitude](https://dspbp.com/en/tips/buildings/#latitude) for in-game implications of compression.
- Community terminology: [Common pizza slice sizes](https://www.dysonsphereblueprints.com/blueprints/factory-common-pizza-slice-sizes) and [Pizza Pie 1/20th Boundary Template](https://www.dysonsphereblueprints.com/blueprints/factory-pizza-pie-1-20th-boundary-template). These illustrate the naming convention and keeping shared meridians clear, particularly near stations. They are not layout inputs; no community arrangement, blueprint string or game asset is bundled.

`dsp.planet` implements the grid arithmetic and supported sector boundaries. Radius, terrain, oceans, existing buildings, local obstructions, and live transport availability are **not** inferred from a save.
