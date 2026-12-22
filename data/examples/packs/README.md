# Illustrative Information Packs

Tracked, synthetic test packs for the mandatory and developmental learning tracks described in
[`ARCHITECTURE.md §3.5`](../../../ARCHITECTURE.md#35-supplementary-information-packs-mandatory--developmental)
and [`docs/LEARNING.md`](../../../docs/LEARNING.md#mandatory-and-developmental-information-packs).
**These are illustrative fixtures, not legal or tax advice.** Values, thresholds, procedures and
dates inside them are deliberately simplified for testing.

The statutory anchors (`ITA_2025:*`, `ITR_2026:*`) are real UIDs from the current local statutory
KB, so the packs can be linked and learned against that KB.

## Pack layout

```text
<pack-dir>/
├── pack.json
└── documents/
    └── <document-id>/
        ├── document.json        # DoclingDocument (raw or wrapped)
        └── annotations.json     # statutory links + structured facts
```

- One directory = one pack. `pack_id` is the pack identity; `revision` is only a label.
- Learning a pack with an existing `pack_id` replaces the whole previous pack.
- Effective dates and supersession lists are intentionally not part of this format.
- `pack reset --yes` removes all mandatory/developmental packs and returns the KB to the
  statutory-only baseline.

## Included examples

| # | Directory | `pack_id` | Track | Revision | Focus |
|---|---|---|---|---|---|
| 1 | `mandatory/01-hra-exemption/` | `HRA_EXEMPTION` | mandatory | `v1` | HRA claim procedure and evidence checklist |
| 2 | `mandatory/02-hra-exemption-revision/` | `HRA_EXEMPTION` | mandatory | `v2` | Replacement pack: changed threshold and non-metro rate |
| 3 | `mandatory/03-efiling-return-procedure/` | `EFILING_RETURN_PROCEDURE` | mandatory | `v1` | Return filing and electronic verification procedure |
| 4 | `mandatory/04-tds-salary-compliance/` | `TDS_SALARY_COMPLIANCE` | mandatory | `v1` | Salary TDS withholding, statements, certificates and corrections |
| 5 | `developmental/05-tax-slab-introduction/` | `TAX_SLAB_STRUCTURE` | developmental | `v1` | New slab table (Docling table unit) with numeric facts |
| 6 | `developmental/06-rebate-marginal-relief/` | `REBATE_MARGINAL_RELIEF` | developmental | `v1` | Rebate amount and marginal-relief threshold |
| 7 | `developmental/07-advance-tax-instalments/` | `ADVANCE_TAX_INSTALMENTS` | developmental | `v1` | Fast-changing instalment schedule with four rate facts |

Totals: 7 pack directories, 6 unique `pack_id`s, 4 mandatory examples (3 IDs) and 3 developmental
examples.

## Planned demo flow

```text
virtual-ca pack validate data/examples/packs/mandatory/01-hra-exemption
virtual-ca pack learn    data/examples/packs/mandatory/01-hra-exemption
virtual-ca pack learn    data/examples/packs/mandatory/02-hra-exemption-revision
# HRA_EXEMPTION now serves v2 only; v1 facts/units are replaced.

virtual-ca pack list
virtual-ca pack list --track developmental
virtual-ca pack show REBATE_MARGINAL_RELIEF

# Hard reset demonstration: forget all mandatory/developmental learning.
virtual-ca pack reset --yes
virtual-ca pack list          # empty
virtual-ca stats              # statutory counts unchanged
```

## Annotation notes

- `links[]` attach a generic document unit to an existing statutory UID via a `quote` that must
  resolve to exactly one unit.
- `facts[]` use stable keys (for example `hra.rent_receipt_threshold`) so replacement packs can
  carry the same key with a new value.
- The HRA pair demonstrates replacement: `02-hra-exemption-revision` has the same `pack_id`
  (`HRA_EXEMPTION`) with changed facts (`150000` vs `100000`, `45` vs `40` percent) and revision
  `v2`.
