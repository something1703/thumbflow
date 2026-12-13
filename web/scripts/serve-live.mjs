// Serve the production UI on http://localhost:4173 against the live dev stack, standing in for CloudFront while the
// distribution is off (ADR-035). Same routing as the distribution:
//   /api/*        -> the HTTP API (prefix stripped, as the CloudFront function does)
//   /config.json, /build.json -> the site bucket   /runs/* -> the runs bucket   anything else -> dist/ (SPA fallback)
// S3 reads use the caller's AWS CLI profile; nothing is made public.
//   pnpm build && AWS_PROFILE=default node scripts/serve-live.mjs [--env dev] [--port 4173]
import { createServer } from 'node:http';
import { execFileSync } from 'node:child_process';
import { existsSync, readFileSync, statSync } from 'node:fs';
import { extname, join, normalize, resolve } from 'node:path';

const args = process.argv.slice(2);
const opt = (name, def) => (args.includes(`--${name}`) ? args[args.indexOf(`--${name}`) + 1] : def);
const env = opt('env', 'dev');
const port = Number(opt('port', '4173'));
const dist = resolve(import.meta.dirname, '../dist');
if (!existsSync(join(dist, 'index.html'))) throw new Error('dist/ missing: run `pnpm build` first');

const ci = JSON.parse(
  execFileSync('aws', ['ssm', 'get-parameter', '--name', `/uc15/${env}/ci/outputs`, '--query', 'Parameter.Value', '--output', 'text']).toString(),
);
const api = String(ci.api_endpoint).replace(/\/$/, '');
const siteBucket = ci.site_bucket;
const runsBucket = ci.runs_bucket ?? ci.bucket_names?.runs ?? siteBucket.replace('-site-', '-runs-');

const s3 = (bucket, key) => {
  try {
    return execFileSync('aws', ['s3', 'cp', `s3://${bucket}/${key}`, '-', '--quiet'], { maxBuffer: 256 * 1024 * 1024 });
  } catch {
    return null;
  }
};
const types = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml',
  '.json': 'application/json', '.csv': 'text/csv', '.png': 'image/png', '.webp': 'image/webp', '.ico': 'image/x-icon' };

createServer(async (req, res) => {
  const url = new URL(req.url ?? '/', 'http://localhost');
  const path = decodeURIComponent(url.pathname);
  try {
    if (path.startsWith('/api/')) {
      const body = ['GET', 'HEAD'].includes(req.method ?? 'GET') ? undefined : await new Promise((ok) => {
        const chunks = []; req.on('data', (c) => chunks.push(c)); req.on('end', () => ok(Buffer.concat(chunks)));
      });
      const r = await fetch(api + path.slice(4) + url.search, {
        method: req.method, body, headers: { 'content-type': req.headers['content-type'] ?? 'application/json' },
      });
      res.writeHead(r.status, { 'content-type': r.headers.get('content-type') ?? 'application/json', 'cache-control': 'no-store' });
      res.end(Buffer.from(await r.arrayBuffer()));
      return;
    }
    if (path === '/config.json' || path === '/build.json' || path.startsWith('/runs/')) {
      const data = path.startsWith('/runs/') ? s3(runsBucket, path.slice(1)) : s3(siteBucket, path.slice(1));
      if (!data) { res.writeHead(404).end(); return; }
      res.writeHead(200, { 'content-type': types[extname(path)] ?? 'application/octet-stream', 'cache-control': 'no-cache' });
      res.end(data);
      return;
    }
    let file = normalize(join(dist, path));
    if (!file.startsWith(dist) || !existsSync(file) || statSync(file).isDirectory()) file = join(dist, 'index.html');
    res.writeHead(200, { 'content-type': types[extname(file)] ?? 'application/octet-stream' });
    res.end(readFileSync(file));
  } catch (err) {
    res.writeHead(502, { 'content-type': 'text/plain' }).end(String(err));
  }
}).listen(port, () => console.log(`Thumbflow UI (live ${env}) on http://localhost:${port}  api=${api}`));
