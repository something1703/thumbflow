import { parseBuild, parseConfig, parseSummary } from './contracts';
import type { BuildInfo, Config, Summary } from './types';

/** config.json is no-cache and tiny; fetched once at start. Failure is surfaced, never replaced by guesses. */
export async function loadConfig(fetchFn: typeof fetch = (...a) => fetch(...a)): Promise<Config> {
  const res = await fetchFn('/config.json', { cache: 'no-cache' });
  if (!res.ok) throw new Error(`config.json returned ${res.status}`);
  return parseConfig(await res.json());
}

/** build.json: null when this environment has never been deployed by CI (404) */
export async function loadBuild(fetchFn: typeof fetch = (...a) => fetch(...a)): Promise<BuildInfo | null> {
  const res = await fetchFn('/build.json', { cache: 'no-cache' });
  if (res.status === 404 || res.status === 403) return null;
  if (!res.ok) throw new Error(`build.json returned ${res.status}`);
  return parseBuild(await res.json());
}

export async function loadSummary(
  runId: string,
  base = '',
  fetchFn: typeof fetch = (...a) => fetch(...a),
): Promise<Summary | null> {
  const res = await fetchFn(`${base}/runs/${encodeURIComponent(runId)}/summary.json`);
  if (!res.ok) return null;
  return parseSummary(await res.json());
}

/** true in `vite dev` and in the Playwright fixture build; never in a production bundle */
export const IS_FIXTURE = import.meta.env.VITE_FIXTURE === '1';
export const FIXTURE_RUN = 'fixture-e2-burst';

/** The first screen's data source: an explicit replay, the live backend, the fixture, or nothing. */
export function chooseMode(config: Config, replayParam: string | null): { kind: 'replay'; runId: string } | { kind: 'live' } | { kind: 'none' } {
  if (replayParam) return { kind: 'replay', runId: replayParam };
  if (config.api_base !== null || config.ws_url !== null) return { kind: 'live' };
  if (IS_FIXTURE) return { kind: 'replay', runId: FIXTURE_RUN };
  return { kind: 'none' };
}
