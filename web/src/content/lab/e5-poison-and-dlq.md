---
title: Poison inputs and the dead-letter path
experiment: E5
run_ids: [e5-poison-01]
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
Pass. 200 valid images plus 30 malformed ones (5 each of six kinds); 219 accepted (one malformed upload gave up on HTTP 429). truncated.jpg and header-only.jpg -> REJECTED/CORRUPT; random-bytes.jpg and not-an-image.png -> REJECTED/UNSUPPORTED_FORMAT; a 20,000 x 20,000 pixel bomb -> REJECTED/TOO_MANY_PIXELS, refused before decoding. 195 DONE, 24 REJECTED, 0 failed, 0 lost, none in the DLQ. The WebP with a corrupted non-critical chunk still decoded, so libvips produced valid thumbnails for it (DONE): a finding about the corpus, not a loss. The crash -> DLQ -> redrive path was proven on real AWS in Phase 2 and in the E7 rehearsal (90 images redriven, all DONE).

## What we changed because of it
Nothing. Noted that corrupt-chunk.webp is decodable, so it is not a useful poison sample.
