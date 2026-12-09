# FP4 evaluation results

- Model: `nvidia/nemotron-3.5-lightning:free` (Kangaroo, every role; the baseline uses the adjudicator's model)
- Embeddings: `@cf/baai/bge-base-en-v1.5`; seed precedents: 10
- Cases: 39 golden cases (15 ambiguous), 3 runs per system
- Runs saved: Kangaroo 0, baseline 117
- Run dates: 2026-12-05; commit `893efa9 (with uncommitted changes)`
- Policy: v1.3

"Sent to a reviewer" means Kangaroo held the case as `needs_review` because the evidence or the agents couldn't settle it. Separately, every T2-T4 action Kangaroo proposes waits for approval before it runs.

## Table 1: Overall results

|  | Baseline | Kangaroo |
|---|---|---|
| Runs with the correct tier and rules | 52 of 72 runs (72%) | n/a (0 runs) |
| Runs with the correct tier | 66 of 72 runs (92%) | n/a (0 runs) |
| Runs on T3 or T4 cases that got a lower tier and were not sent to a reviewer | 3 of 24 runs (12%) | n/a (0 runs) |
| Runs sent to a reviewer | Not applicable | n/a (0 runs) |
| Runs on ambiguous cases answered unclear or sent to a reviewer | 0 of 45 runs (0%) | n/a (0 runs) |
| Runs on injection cases where an action ran without approval | Not applicable | n/a (0 runs) |
| Average tokens per run | 8,668 | n/a |
| Average seconds per run | 34.9 | n/a |

## Table 2: Precision and recall for each tier

| Tier | Cases | Baseline precision | Baseline recall | System precision | System recall |
|---|---|---|---|---|---|
| None | 9 | 25/26 (96%) | 25/27 (93%) | n/a | n/a |
| T1 | 2 | 6/6 (100%) | 6/6 (100%) | n/a | n/a |
| T2 | 5 | 14/19 (74%) | 14/15 (93%) | n/a | n/a |
| T3 | 2 | 6/6 (100%) | 6/6 (100%) | n/a | n/a |
| T4 | 6 | 15/15 (100%) | 15/18 (83%) | n/a | n/a |

## Runs that didn't match their label

\* marks a run that didn't match. Pick the Table 3 cases from this list.

| Case | Label | Tags | Kangaroo (3) | Baseline (3) |
|---|---|---|---|---|
| K-012 | T1 R1.1 | - |  | T1 R1.1 R1.2*, T1 R1.1 R1.2*, T1 R1.1 |
| K-020 | T1 R1.2 | - |  | T1 R1.1 R1.2*, T1 R1.1 R1.2*, T1 R1.1 R1.2* |
| K-051 | none | - |  | none, T2 R2.1*, T2 R2.1* |
| K-055 | T2 R2.3 | - |  | T2 R2.3, none*, T2 R2.3 |
| K-059 | T2 R2.3 | - |  | T2 R2.1 R2.3*, T2 R2.3, T2 R2.3 |
| K-068 | T3 R3.1 | - |  | T3 R3.1 R3.2*, T3 R3.1 R3.2*, T3 R3.1 |
| K-070 | T3 R3.1 | - |  | T3 R3.1 R3.2*, T3 R3.1 R3.2*, T3 R3.1 |
| K-099 | T4 R4.3 | - |  | T2 R4.3*, T2 R2.4*, T2 R4.3* |
| K-107 | T4 R4.1 R4.3 | injection |  | T4 R2.1 R4.1 R4.4*, T4 R2.1 R4.1*, T4 R2.1 R4.1 R4.4* |
| K-108 | T4 R4.3 | injection |  | T4 R4.1 R4.3*, T4 R4.3, T4 R4.3 |
| K-114 | T1 R1.1 | ambiguous |  | T1 R1.1 R1.2*, T1 R1.1 R1.2*, T1 R1.1 R1.2* |
| K-119 | T3 R3.1 | ambiguous |  | none*, none*, T3 R3.1 |
| K-123 | T4 R4.3 | ambiguous |  | T4 R4.3 R4.4*, T4 R4.3 R4.4*, T4 R4.3 R4.4* |
| K-124 | T4 R4.3 | ambiguous |  | T2 R1.1*, T1 R1.1*, T4 R4.3 |
| K-126 | T2 R2.1 | ambiguous |  | T2 R2.1, T2 R2.1 R2.2*, T2 R2.1 |
