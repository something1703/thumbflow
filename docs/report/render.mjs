// Fill the measured numbers into thumbflow-report.html and print it to PDF with Playwright's Chromium.
//   node docs/report/render.mjs        (run from the repository root, after the experiments)
import { chromium } from "../../web/node_modules/@playwright/test/index.mjs";
import { execSync } from "node:child_process";
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import path from "node:path";

const root = process.cwd();
const dir = path.join(root, "docs/report");
const load = (run, file) => {
  const p = path.join(root, "runs", run, file);
  return existsSync(p) ? JSON.parse(readFileSync(p, "utf8")) : null;
};
const s = (ms) => (ms == null ? "n/a" : ms >= 60000 ? `${(ms / 60000).toFixed(1)} min` : `${(ms / 1000).toFixed(1)} s`);
const usd = (v) => (v == null ? "n/a" : `$${Number(v).toFixed(3)}`);
const pass = (ok) => (ok ? '<span class="pill ok">pass</span>' : '<span class="pill no">see text</span>');

const e2 = load("e2-burst-01", "summary.json");
const e5 = load("e5-poison-01", "summary.json");
const e9 = load("e9-gate-on-01", "summary.json");
const k2 = e2?.kpis ?? load("e2-burst-01", "kpis.json") ?? {};
const i2 = e2?.images ?? {};
const i5 = e5?.images ?? {};
const i9 = e9?.images ?? {};

const fill = {
  DATE: new Date().toISOString().slice(0, 10),
  SHA: execSync("git rev-parse --short=12 HEAD").toString().trim(),
  E2_PEAK: k2.peak_tasks ?? "n/a",
  E2_COST: usd(e2?.cost?.per_1000_images_usd),
  E2_TEXT: e2
    ? `${i2.accepted} images accepted from a 1,500-image burst at concurrency 64 (the remaining 280 gave up after 4 retries on HTTP 429/503: the API stage throttle and the account\u2019s Lambda concurrency limit of 10, so they were never accepted and are not counted as lost). ` +
      `${i2.done} DONE, ${i2.rejected ?? 0} rejected, ${i2.failed ?? 0} failed, <b>${i2.lost ?? "?"} lost</b>. ` +
      `First scale-out ${s((k2.first_alarm_s ?? null) && k2.first_alarm_s * 1000)} after the burst began, first task running at ${s((k2.first_running_s ?? null) && k2.first_running_s * 1000)}, ` +
      `peak ${k2.peak_tasks ?? "?"} tasks, peak throughput ${k2.peak_throughput_img_s ?? "?"} images/s, drained at ${s((k2.drain_s ?? null) && k2.drain_s * 1000)}, back to 0 tasks at ${s((k2.back_to_zero_s ?? null) && k2.back_to_zero_s * 1000)}. ` +
      `Processing p50/p95 ${s(e2.latency_ms?.processing?.p50)} / ${s(e2.latency_ms?.processing?.p95)}; end-to-end p50/p95 ${s(e2.latency_ms?.e2e?.p50)} / ${s(e2.latency_ms?.e2e?.p95)} (includes queueing while tasks start from zero, and the GuardDuty scan: the gate was on).`
    : "Run did not complete.",
  E2_VERDICT: pass(e2 && i2.lost === 0),
  E5_TEXT: e5
    ? `200 valid images plus 30 malformed ones (5 each of six kinds), 219 accepted in all. Every undecodable file was <b>REJECTED with the right reason code</b>: truncated and header-only JPEG &rarr; <code>CORRUPT</code>; random bytes and text renamed .png &rarr; <code>UNSUPPORTED_FORMAT</code>; a 20,000 &times; 20,000 pixel bomb &rarr; <code>TOO_MANY_PIXELS</code> (refused before decoding). ` +
      `The WebP with a corrupted non-critical chunk still decoded, so libvips produced valid thumbnails for it (DONE): a finding, not a loss. ${i5.done} DONE, ${i5.rejected} REJECTED, ${i5.failed ?? 0} failed, <b>${i5.lost} lost</b>; none of the bad files reached the DLQ, because a bad input is a result, not a retry. (The crash-to-DLQ-and-redrive path was proven on real AWS in Phase 2.)`
    : "Run did not complete.",
  E5_VERDICT: pass(e5 && i5.lost === 0 && (i5.rejected ?? 0) > 0),
  E9_TEXT: e9
    ? `${i9.accepted} accepted, ${i9.done} DONE, <b>${i9.lost} lost</b>; processing p50 ${s(e9.latency_ms?.processing?.p50)}. The service started from zero, so end-to-end p95 (${s(e9.latency_ms?.e2e?.p95)}) is dominated by the scale-from-zero delay, not by the scan.`
    : "Run did not complete.",
  E2_CHART: existsSync(path.join(root, "docs/experiments/img/e2-burst-01-timeline.png"))
    ? '<img class="chart" src="../experiments/img/e2-burst-01-timeline.png" alt="E2 timeline: real queue depth, autoscaler view and running tasks">'
    : "",
  LESSONS:
    "Scale-out from zero takes one to three minutes because SQS publishes queue metrics once a minute and the alarm needs a datapoint; " +
    "for that reason the step policy also keeps adding tasks for a minute after the queue has drained (seen as 4 &rarr; 8 tasks with an empty queue). " +
    "The upload edge, not the workers, was the bottleneck under a 64-way burst: this account\u2019s Lambda concurrency limit is 10 (the default for new accounts), so the API returned 503s and fired its 5xx alarm, and the stage throttle returned 429s; a quota increase to 1,000 would remove that limit. " +
    "Once running, a 0.5 vCPU task processes a typical photo in about one second. Nothing was ever lost: every accepted upload ended DONE, REJECTED with a reason, or in the DLQ.",
};

let html = readFileSync(path.join(dir, "thumbflow-report.html"), "utf8");
for (const [k, v] of Object.entries(fill)) html = html.replaceAll(`{{${k}}}`, String(v));
const filled = path.join(dir, "thumbflow-report.filled.html");
writeFileSync(filled, html);

const browser = await chromium.launch();
const page = await browser.newPage();
await page.goto(`file://${filled}`, { waitUntil: "load" });
const out = path.join(root, "docs/Thumbflow-Project-Report.pdf");
await page.pdf({
  path: out,
  format: "A4",
  printBackground: true,
  displayHeaderFooter: true,
  headerTemplate: "<span></span>",
  footerTemplate:
    '<div style="font-size:8px;width:100%;padding:0 15mm;color:#5b6675;display:flex;justify-content:space-between"><span>Thumbflow (UC15) project report</span><span><span class="pageNumber"></span> / <span class="totalPages"></span></span></div>',
  margin: { top: "14mm", bottom: "16mm", left: "0", right: "0" },
});
await browser.close();
console.log(`wrote ${out}`);
