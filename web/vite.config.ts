import { readFileSync, readdirSync, existsSync } from 'node:fs';
import { resolve, join } from 'node:path';
import { defineConfig, type Plugin } from 'vitest/config';
import react from '@vitejs/plugin-react';

/**
 * Fixture assets (offline development and the Playwright smoke test).
 *
 * In `vite dev` and `vite build --mode fixture` the files under src/fixtures/site are served at the site root
 * (`/config.json`, `/build.json`, `/runs/<fixture run>/...`), exactly where CloudFront serves the real ones.
 * A production build never contains them: config.json is written by Terraform, build.json by deploy-worker.yml,
 * runs/ lives in its own bucket.
 */
function fixtureAssets(fixtureBuild: boolean): Plugin {
  const root = resolve(import.meta.dirname, 'src/fixtures/site');
  const files = (): string[] => {
    const out: string[] = [];
    const walk = (dir: string, prefix: string): void => {
      for (const e of readdirSync(dir, { withFileTypes: true })) {
        if (e.isDirectory()) walk(join(dir, e.name), `${prefix}${e.name}/`);
        else out.push(`${prefix}${e.name}`);
      }
    };
    if (existsSync(root)) walk(root, '');
    return out;
  };
  const type = (f: string): string =>
    f.endsWith('.json') ? 'application/json' : f.endsWith('.csv') ? 'text/csv' : 'application/octet-stream';
  return {
    name: 'uc15-fixture-assets',
    configureServer(server) {
      server.middlewares.use((req, res, next) => {
        const path = decodeURIComponent((req.url ?? '').split('?')[0] ?? '');
        const rel = path.replace(/^\//, '');
        if (rel && files().includes(rel)) {
          res.setHeader('content-type', type(rel));
          res.setHeader('cache-control', 'no-cache');
          res.end(readFileSync(join(root, rel)));
          return;
        }
        next();
      });
    },
    generateBundle() {
      if (!fixtureBuild) return;
      for (const f of files()) this.emitFile({ type: 'asset', fileName: f, source: readFileSync(join(root, f)) });
    },
  };
}

export default defineConfig(({ mode, command }) => ({
  plugins: [react(), ...(mode === 'production' ? [] : [fixtureAssets(command === 'build')])],
  build: { target: 'es2022', sourcemap: false },
  server: { port: 5173 },
  test: {
    environment: 'node',
    include: ['src/**/*.test.ts'],
    restoreMocks: true,
  },
}));
