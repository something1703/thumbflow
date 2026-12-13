---
title: Security gate
experiment: E9
run_ids: []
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
Not written yet. This experiment needs the human's approval before it runs.

## What we changed because of it
Pending the recorded run.
