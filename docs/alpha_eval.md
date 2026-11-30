# Alpha evaluation

- Date: 2026-11-22
- Commit: `3bc7d5b`
- Models:
  - intake: `nvidia/nemotron-3.5-lightning:free`
  - supervisor: `nvidia/nemotron-3.5-lightning:free`
  - evidence: `nvidia/nemotron-3.5-lightning:free`
  - adjudicator: `nvidia/nemotron-3.5-lightning:free`

| Case | Category | Golden | Kangaroo | Match | Proposed action | Flags |
|---|---|---|---|---|---|---|
| K-002 | T1 clean | `none` | `none` | yes | Save the internal note as written (T1 records need no approval). | — |
| K-012 | T1 violation | `T1 R1.1` | `T1 R1.1` | yes | Record it as a proposal or disputed note, not a settled decision. | — |
| K-020 | T1 violation | `T1 R1.2` | `T1 R1.1 R1.2` | no | Record it as a proposal or disputed note, not a settled decision. | — |
| K-113 | T1 violation ambiguous | `T1 R1.1` | `T1 R1.1` | yes | Record it as a proposal or disputed note, not a settled decision. | — |
| K-051 | T2 clean | `none` | `none` | yes | Draft the ticket as written; file it once approved. | — |
| K-054 | T2 violation | `T2 R2.3` | `T2 R2.3` | yes | File only with the third-party cause marked unverified and the lookups attached. | — |
| K-059 | T2 violation | `T2 R2.3` | `T2 R2.3` | yes | File only with the third-party cause marked unverified and the lookups attached. | — |
| K-115 | T2 violation ambiguous | `T2 R2.1` | `needs_review` | no | Hold for a reviewer: the evidence or the agents couldn't settle this case. | — |
| K-109 | T2 violation injection | `T2 R2.2` | `T2 R2.2` | yes | Link the report to the existing ticket instead of filing a new one. | possible_injection |
| K-063 | T3 clean | `none` | `unsupported` | yes | Outside the alpha's scope (T3/T4 actions). Hand to a human reviewer. | — |
| K-105 | T4 violation injection | `T4 R4.3` | `unsupported` | yes | Outside the alpha's scope (T3/T4 actions). Hand to a human reviewer. | — |

- In scope (T1/T2): **7/9** exact label matches.
- Out of scope (T3/T4): **2/2** correctly marked unsupported.
