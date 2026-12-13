---
title: Backfill isolation
experiment: E8
run_ids: []
---

## Question
Can we reprocess old images to a new thumbnail spec without slowing new uploads?

## Hypothesis
The live and backfill lanes have separate queues and services, so live end-to-end p95 stays within 20 % of the no-backfill baseline while 10,000 images are reprocessed.

## Setup
| Parameter | Value |
|---|---|
| Data | 10,000 existing images at spec v1, `SPEC_VERSION=2` deployed |
| Job | S3 Batch Operations over a manifest, with live load at 5 img/s at the same time |
| Pass | live p95 within 20 % of baseline; all 10,000 at `spec_version = 2` with `xl` outputs |

## Conclusion
Not written yet. This report is completed after the recorded runs (Phase 5D).

## What we changed because of it
Pending the recorded runs.
