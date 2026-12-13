import type { BuildInfo, Config, Summary, Timeline, TimelineSample } from './types';

export class ContractError extends Error {
  constructor(what: string, detail: string) {
    super(`${what}: ${detail}`);
    this.name = 'ContractError';
  }
}

const isObj = (v: unknown): v is Record<string, unknown> => typeof v === 'object' && v !== null && !Array.isArray(v);
const isNum = (v: unknown): v is number => typeof v === 'number' && Number.isFinite(v);

function counts(v: unknown): boolean {
  return isObj(v) && isNum(v.desired) && isNum(v.running) && isNum(v.pending);
}

function sampleOk(s: unknown): s is TimelineSample {
  if (!isObj(s) || !isNum(s.t)) return false;
  if (!isObj(s.live) || !isNum(s.live.visible)) return false;
  if (!isObj(s.dlq) || !isNum(s.dlq.live)) return false;
  return isObj(s.svc) && counts(s.svc.live);
}

/** timeline.json schema 1 (02-contracts §11). Throws ContractError with the first problem found. */
export function parseTimeline(raw: unknown): Timeline {
  if (!isObj(raw)) throw new ContractError('timeline.json', 'not an object');
  if (raw.schema !== 1) throw new ContractError('timeline.json', `unsupported schema ${String(raw.schema)}`);
  if (typeof raw.run_id !== 'string' || !/^[a-z0-9-]{3,40}$/.test(raw.run_id))
    throw new ContractError('timeline.json', 'run_id must match ^[a-z0-9-]{3,40}$');
  for (const k of ['started_at', 'ended_at'] as const) {
    if (typeof raw[k] !== 'string' || Number.isNaN(Date.parse(raw[k])))
      throw new ContractError('timeline.json', `${k} must be an ISO-8601 timestamp`);
  }
  if (!Array.isArray(raw.samples) || raw.samples.length === 0) throw new ContractError('timeline.json', 'samples is empty');
  raw.samples.forEach((s, i) => {
    if (!sampleOk(s)) throw new ContractError('timeline.json', `samples[${i}] is malformed`);
  });
  const samples = raw.samples as TimelineSample[];
  for (let i = 1; i < samples.length; i++) {
    if ((samples[i]).t < (samples[i - 1]).t)
      throw new ContractError('timeline.json', `samples[${i}].t goes backwards`);
  }
  if (!Array.isArray(raw.events)) throw new ContractError('timeline.json', 'events must be an array');
  raw.events.forEach((e, i) => {
    if (!isObj(e) || !isNum(e.t) || typeof e.kind !== 'string')
      throw new ContractError('timeline.json', `events[${i}] needs numeric t and string kind`);
  });
  if (!isObj(raw.params)) throw new ContractError('timeline.json', 'params must be an object');
  return raw as unknown as Timeline;
}

export function parseSummary(raw: unknown): Summary {
  if (!isObj(raw) || typeof raw.run_id !== 'string') throw new ContractError('summary.json', 'run_id missing');
  return raw as unknown as Summary;
}

export function parseBuild(raw: unknown): BuildInfo {
  if (!isObj(raw) || typeof raw.commit !== 'string' || typeof raw.image_tag !== 'string')
    throw new ContractError('build.json', 'commit and image_tag are required');
  return raw as unknown as BuildInfo;
}

/** config.json (02-contracts §12): validated so a typo in Terraform shows up as an error, not as a blank panel. */
export function parseConfig(raw: unknown): Config {
  if (!isObj(raw)) throw new ContractError('config.json', 'not an object');
  if (typeof raw.region !== 'string') throw new ContractError('config.json', 'region missing');
  const st = raw.stations;
  if (!isObj(st) || !isObj(st.queue) || !isObj(st.workers) || !isObj(st.upload) || !isObj(st.gate))
    throw new ContractError('config.json', 'stations.{queue,workers,upload,gate} are required');
  if (!isNum(st.workers.max)) throw new ContractError('config.json', 'stations.workers.max must be a number');
  if (!isObj(raw.pricing)) throw new ContractError('config.json', 'pricing missing');
  const c = raw as unknown as Config;
  return { ...c, cdn_base: c.cdn_base ?? '', api_base: c.api_base ?? null, ws_url: c.ws_url ?? null };
}
