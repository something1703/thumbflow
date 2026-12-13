---
title: Chaos, kill half the workers mid-burst
experiment: E6
run_ids: []
---

## Question
Is work lost when tasks die unexpectedly, or when Spot capacity is reclaimed?

## Hypothesis
Nothing is lost: messages return to the queue after the visibility timeout, the conditional claim stops duplicates from doing double work, and outputs are deterministic so a re-run writes the same keys.

## Setup
| Parameter | Value |
|---|---|
| Load | 5,000-image burst |
| Fault | FIS template `uc15-dev-stop-half-workers`, started when running tasks reach 6 |
| Pass | `lost = 0`; no image has two different output sets; recovery visible with the FIS marker |

## Conclusion
Not written yet. This experiment needs the human's approval before it runs.

## What we changed because of it
Pending the recorded run.
