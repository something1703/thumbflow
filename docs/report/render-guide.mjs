// Print docs/interview-guide.md to docs/Thumbflow-Interview-Guide.pdf (run from the repository root).
import { chromium } from "../../web/node_modules/@playwright/test/index.mjs";
import { marked } from "../../web/node_modules/marked/lib/marked.esm.js";
import { readFileSync } from "node:fs";

const md = readFileSync("docs/interview-guide.md", "utf8");
const css = `
body{font:10.5pt/1.5 -apple-system,"Helvetica Neue",Arial,sans-serif;color:#1d2328;margin:0}
h1{font-size:22pt;margin:0 0 4pt}h2{font-size:15pt;margin:22pt 0 6pt;padding-bottom:3pt;border-bottom:2px solid #1f6f6a;break-after:avoid}
h3{font-size:12pt;margin:14pt 0 4pt;break-after:avoid}
p{margin:4pt 0 6pt}code{font:9pt ui-monospace,Menlo,monospace;background:#f1f3f4;padding:0 2pt;border-radius:2pt}
pre{background:#f6f7f8;padding:8pt;font-size:8.5pt;overflow:hidden}
table{border-collapse:collapse;width:100%;margin:6pt 0 10pt;font-size:9pt}
th{background:#eef1f2;text-align:left}th,td{border-bottom:1px solid #dde2e5;padding:4pt 6pt;vertical-align:top}
tr{break-inside:avoid}blockquote{margin:6pt 0;padding:6pt 10pt;border-left:4px solid #1f6f6a;background:#f3f8f7}
hr{border:0;margin:6pt 0}a{color:#1f6f6a}
p>strong:first-child{color:#0f4f4b}`;
const html = `<!doctype html><html><head><meta charset="utf-8"><style>${css}</style></head><body>${marked.parse(md)}</body></html>`;
const browser = await chromium.launch();
const page = await browser.newPage();
await page.setContent(html, { waitUntil: "load" });
await page.pdf({
  path: "docs/Thumbflow-Interview-Guide.pdf", format: "A4", printBackground: true,
  margin: { top: "16mm", bottom: "16mm", left: "15mm", right: "15mm" }, displayHeaderFooter: true,
  headerTemplate: "<span></span>",
  footerTemplate: '<div style="font-size:7pt;color:#888;width:100%;padding:0 15mm;display:flex;justify-content:space-between"><span>Thumbflow (UC15) interview guide</span><span><span class="pageNumber"></span> / <span class="totalPages"></span></span></div>',
});
await browser.close();
console.log("wrote docs/Thumbflow-Interview-Guide.pdf");
