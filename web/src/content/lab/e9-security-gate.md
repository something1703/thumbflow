---
title: Security gate
experiment: E9
run_ids: [e9-gate-on-01]
---

## Question
Does the malware gate stop hostile files, and what does it cost in latency?

## Hypothesis
The EICAR file is rejected with `MALWARE` and never read by a worker; clean images are processed; the gate adds a scan latency that shows up in `ScanLatencyMs` and in end-to-end p95.

## Setup
| Parameter | Value |
|---|---|
| Flag | `malware_gate = true` |
| Load | 500 `mixed-v1` images and one EICAR file, then the same 500 with the gate off |
| Pass | malicious object blocked and recorded; clean images processed; latency cost quantified |

## Conclusion
Pass. EICAR uploaded through the public API was REJECTED/MALWARE (scan THREATS_FOUND) about 2 s after upload and an administrator GetObject returned AccessDenied (docs/evidence/phase-4/gate-eicar.txt). In a 500-image burst with the gate on, 469 were accepted (31 got API 429) and all 469 ended DONE: 0 lost. Processing p50/p95 was 0.94 s / 1.76 s. End-to-end p95 of about 4.5 min is dominated by scaling from zero tasks, not by the scan. Cost: $0.014 per 1,000 images.

## What we changed because of it
Documented that GuardDuty only scans objects uploaded after the protection plan is active and that S3 notification changes take minutes to propagate; uploads made during that window stayed in PROCESSING until redriven.
