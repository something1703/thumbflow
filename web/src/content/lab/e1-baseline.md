---
title: Baseline, where does the time go
experiment: E1
run_ids: []
---

## Question
What is the latency of each stage for a single image at low load?

## Hypothesis
With one warm task and 1 image/s, processing is dominated by the S3 download and the libvips resize, not by queueing. End-to-end p95 stays under 5 s.

## Setup
| Parameter | Value |
|---|---|
| Corpus | 100 images from `mixed-v1` |
| Load | steady, 1 image/s |
| Workers | one warm task (min capacity 1 for the run, restored to 0 after) |
| Pass | p95 end-to-end under 5 s; all 100 `DONE`; `had_gps` true where the input had GPS and no GPS in any output |

## Conclusion
Not written yet. This report is completed after the recorded run (Phase 5D); the average processing time measured here sets the backlog-per-task target used in E3.

## What we changed because of it
Pending the recorded run.
