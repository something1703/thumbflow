---
title: Poison inputs and the dead-letter path
experiment: E5
run_ids: []
---

## Question
Do bad inputs get rejected with reasons, do crashes land in the dead-letter queue after three receives, and can we redrive after a fix?

## Hypothesis
Every poison file is rejected with the expected reason code and never retried; the ten crash-hook images reach the DLQ after three receives and complete after a redrive.

## Setup
| Parameter | Value |
|---|---|
| Load | 1,000 `mixed-v1` + 30 `poison-v1` + 10 `chaos-v1` |
| Flags | `CHAOS_HOOKS=on`, then off for the redrive |
| Pass | rejected = 30 with correct codes; DLQ 10, then 0 after `start-message-move-task`; reconcile `lost = 0` |

## Conclusion
Not written yet. This report is completed after the recorded run (Phase 5D).

## What we changed because of it
Pending the recorded run.
