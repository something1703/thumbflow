---
title: Engine and task size
experiment: E4
run_ids: []
---

## Question
How much does libvips save versus Pillow, and what task size is cheapest per image?

## Hypothesis
libvips is faster and lighter than Pillow on large inputs, and the smallest task that does not run out of memory has the lowest cost per image.

## Setup
| Parameter | Value |
|---|---|
| Corpus | 1,000 images, four tasks fixed |
| Variants | `IMAGE_ENGINE` in vips, pillow; task size 0.25 vCPU / 0.5 GB, 0.5 / 1, 1 / 2 |
| Measure | images/s per task, peak memory, `ProcessingMs` p95, cost per 1,000 |

## Conclusion
Not written yet. The default task size is chosen from this data (architecture §9, ADR-002).

## What we changed because of it
Pending the recorded runs.
