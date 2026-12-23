# F-FPSHIFT — move misplaced footprints using the photo recreation

Status: proposed 2026-11-21 (proposal pending). Scope: Cartagena (Bocagrande) first; the method is city-agnostic.
Related: [F-PHOTOVIEW](F-PHOTOVIEW-elevated-photo-heights.md) part 2, step G3 (reviewed footprint fixes), and [F-MASKFIT](F-MASKFIT-footprint-blob-matching.md).

## Goal

Some OSM footprints in Bocagrande sit 35–55 m from the building the street-level photos show.
The photo recreation (`claude/scripts/recreate_photos.py`) catches this. When its forward-warp test
(A4) shifts our rendered box sideways, the box matches the photo mask. Height readings taken against a
misplaced box are wrong. For example, 24722 reads 120 m where the model has 189 m, and 24153 reads 80 m
where the model has 104 m. The B1 readings therefore exclude these boxes. This plan moves the boxes,
or flags them for review, so later height readings can use them.

## Evidence (2026-11-21, `claude/scripts/footprint_fixes.py`)

- 17 buildings have a consensus shift: two or more frames agree within 10 m.
- 4 more buildings are inconsistent; no shift is proposed for them.
- 8 of the 17 consensus shifts hit the search limit. Their true offset may be larger.
- There is no per-seed pose offset. The shifts are per building, so this is not a camera error.
- 7 shifts are confirmed by the Colombian cadastre. At the shifted position, a cadastre polygon
  overlaps the box (overlap ≥ 0.25). At the original position, the overlap is about 0.

  | id | shift | cadastre overlap shifted / original |
  |---|---|---|
  | 24023 | 54 m | 0.71 / 0.00 |
  | 24694 | 38 m | 0.66 / 0.04 |
  | 24089 | 37 m | 0.60 / 0.00 |
  | 24722 | 50 m | 0.53 / 0.00 |
  | 24052 | 47 m | 0.34 / 0.00 |
  | 24876 | 35 m | 0.31 / 0.00 |
  | 37738 Palmetto Eliptic | 53 m | 0.27 / 0.00 |

- 53 photo-tall buildings sit on 1–2 floor cadastre blocks. They are probably the same fault: a tall
  building whose box is somewhere else. Their shift is not yet measured.

## Approach

1. Widen the A4 search past its current limit so the 8 edge cases resolve. Record the full shift field
   per building and per frame.
2. Snap each confirmed shift to the cadastre polygon at the target. Take the cadastre geometry and
   keep the OSM id. Shifts the cadastre does not confirm stay as review items and are not applied.
3. Write the result as an override layer: `runs/<city>/footprint_overrides.json`, holding id, new
   ring, source and evidence. Use the reviewed-fix path from F-PHOTOVIEW G3. Never edit the OSM
   cache, and leave `data.db` and `cache/` untouched.
4. Re-run the recreation and `run_mask_heights.py` with the overrides applied. The moved buildings'
   readings re-enter B1 only if they pass the same gate (IQR, sign agreement, hi-res cross-check).
5. For the 53 cadastre-low buildings, search for the nearest tall cadastre polygon (≥ 10 floors,
   within 80 m). Feed it as a candidate target into step 2.

## Target files

- `claude/scripts/recreate_photos.py` (A4 search range)
- `claude/scripts/footprint_fixes.py`
- the F-PHOTOVIEW G3 override loader (location set by that plan)
- `claude/scripts/run_mask_heights.py`

## Success criteria

- IoU on the Cartagena recreation frames rises for the moved buildings. Skyline error does not rise
  on any good strip (seed_1, seed_4, seed_5, near0, near4).
- Readings for 24722, 24153 and 24052 come within 25% of the model, or of the cadastre floor height.
- Zero overrides are applied without cadastre confirmation or a user review.

## Risks

- A shift can make the recreation better while the footprint is still wrong, because the box can
  slide onto a neighbour's silhouette. The cadastre check guards against this; the photo test alone
  does not.
- The cadastre's 4.13 m-per-floor heights fit towers, but not podiums.
- The override layer must not interfere with F-MASKFIT blob matching. Apply overrides before matching.

## Decisions

(none yet)
