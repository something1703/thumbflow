import { useEffect, useMemo, useState } from 'react';
import { useApp, usePipeline } from '../app/AppContext';
import { Link } from '../app/Link';
import { ModuleDiagram } from '../components/ModuleDiagram';
import { Title } from '../components/Title';
import { LAB_PAGES } from '../content/lab';
import { loadBuild } from '../lib/config';
import { fmtDec, fmtInt, fmtSeconds, fmtUsd } from '../lib/format';
import { useRuns } from '../lib/runData';
import type { BuildInfo } from '../lib/types';

type BuildState = { state: 'loading' } | { state: 'none' } | { state: 'error'; error: string } | { state: 'ready'; build: BuildInfo };

function useBuild(): BuildState {
  const [s, setS] = useState<BuildState>({ state: 'loading' });
  useEffect(() => {
    let cancelled = false;
    loadBuild()
      .then((build) => !cancelled && setS(build ? { state: 'ready', build } : { state: 'none' }))
      .catch((e: unknown) => !cancelled && setS({ state: 'error', error: e instanceof Error ? e.message : String(e) }));
    return () => {
      cancelled = true;
    };
  }, []);
  return s;
}

const short = (s: string, n = 12): string => s.replace(/^sha256:/, '').slice(0, n);

function Chain({ b }: { b: BuildInfo }) {
  const steps: { label: string; value: string; title?: string }[] = [
    { label: 'Git commit', value: short(b.commit), title: b.commit },
    { label: 'Image tag', value: b.image_tag },
    { label: 'Image digest', value: `sha256:${short(b.image_digest, 12)}`, title: b.image_digest },
    ...(b.task_definitions ?? []).map((t) => ({ label: `Task definition (${t.service.split('/').pop() ?? t.service})`, value: t.task_definition.split('/').pop() ?? t.task_definition, title: t.task_definition })),
    { label: 'Deployed at', value: b.deployed_at },
  ];
  return (
    <ol className="chain" data-testid="chain">
      {steps.map((s, i) => (
        <li key={`${s.label}-${i}`}>
          <span className="label">{s.label}</span>
          <span className="num" title={s.title}>
            {s.value}
          </span>
        </li>
      ))}
      {b.run_url && (
        <li>
          <span className="label">Workflow run</span>
          <a href={b.run_url} className="num" target="_blank" rel="noreferrer">
            {b.run_url.replace(/^https:\/\/github.com\//, '')}
          </a>
        </li>
      )}
    </ol>
  );
}

export function BuildScreen() {
  const { config } = useApp();
  const { stats } = usePipeline();
  const build = useBuild();

  const recordedRunIds = useMemo(() => LAB_PAGES.flatMap((p) => p.meta.run_ids), []);
  const runs = useRuns(recordedRunIds, config.cdn_base).filter((r) => r.summary?.cost);

  const flags: [string, string][] = [
    ['environment', config.env ?? (build.state === 'ready' ? build.build.env : '–')],
    ['scaling_mode', stats?.scaling_mode ?? config.stations.workers.scaling_mode],
    ['malware_gate', String(stats?.malware_gate ?? config.stations.gate.enabled)],
    ['private_networking', config.flags?.private_networking === undefined ? '–' : String(config.flags.private_networking)],
    ['chaos_hooks', config.flags?.chaos_hooks === undefined ? '–' : String(config.flags.chaos_hooks)],
  ];

  const p = config.pricing;
  const w = config.stations.workers;
  const taskHourOnDemand = (w.cpu / 1024) * p.fargate_arm_vcpu_hour + (w.memory / 1024) * p.fargate_arm_gb_hour;

  const e7 = LAB_PAGES.find((x) => x.meta.experiment === 'E7');
  const e7b = LAB_PAGES.find((x) => x.meta.experiment === 'E7b');

  return (
    <>
      <Title no="05" name="Build" lead="What is running is what is in Git." />

      <section className="block" aria-label="Deployed build">
        <h2 className="label">Deployed build</h2>
        {build.state === 'loading' && <p className="dim num">loading build.json</p>}
        {build.state === 'none' && <p className="notice" data-testid="no-build">build.json is not present: this environment has not been deployed by the pipeline yet.</p>}
        {build.state === 'error' && <p className="notice attention">Could not read build.json: {build.error}</p>}
        {build.state === 'ready' && <Chain b={build.build} />}
        {build.state === 'ready' && build.build.smoke && (
          <p className="num dim">
            post-deploy smoke test: {build.build.smoke} {'·'} {build.build.strategy ?? ''}
          </p>
        )}
      </section>

      <section className="block" aria-label="Flags">
        <h2 className="label">Environment and flags</h2>
        <dl className="kv wide" data-testid="flags">
          {flags.map(([k, v]) => (
            <div key={k}>
              <dt>{k}</dt>
              <dd className="num">{v}</dd>
            </div>
          ))}
        </dl>
      </section>

      <section className="block" aria-label="Terraform layout">
        <h2 className="label">Infrastructure as code</h2>
        <ModuleDiagram />
      </section>

      <section className="block" aria-label="Deployment strategies">
        <h2 className="label">Deployment strategies</h2>
        <div className="two">
          <div>
            <h3>Workers: rolling</h3>
            <p>New tasks start next to the old ones (minimum healthy 100 %, maximum 200 %); old tasks drain. A circuit breaker and the worker error-rate alarm roll the service back on their own.</p>
            <dl className="kv" data-testid="rolling">
              <div>
                <dt>last revision</dt>
                <dd className="num">{build.state === 'ready' ? (build.build.task_definitions ?? []).map((t) => t.task_definition.split('/').pop()).join(', ') || '–' : '–'}</dd>
              </div>
              <div>
                <dt>duration</dt>
                <dd className="num">{build.state === 'ready' && build.build.duration_s !== undefined ? fmtSeconds(build.build.duration_s, 0) : '–'}</dd>
              </div>
              <div>
                <dt>rolled back</dt>
                <dd className="num">{build.state === 'ready' && build.build.rolled_back !== undefined ? (build.build.rolled_back ? 'yes' : 'no') : '–'}</dd>
              </div>
            </dl>
            {e7 && <Link to={`/lab/${e7.id}`}>E7: bad worker deploy, rollback</Link>}
          </div>
          <div>
            <h3>Upload API: canary</h3>
            <p>CodeDeploy shifts the Lambda alias 10 % for 5 minutes, then 100 %, and rolls back if the 5xx alarm fires. Only a small share of requests ever sees a bad release.</p>
            <dl className="kv" data-testid="canary">
              <div>
                <dt>version</dt>
                <dd className="num">{build.state === 'ready' ? (build.build.api?.version ?? '–') : '–'}</dd>
              </div>
              <div>
                <dt>traffic shift</dt>
                <dd className="num">{build.state === 'ready' ? (build.build.api?.steps ?? '–') : '–'}</dd>
              </div>
              <div>
                <dt>outcome</dt>
                <dd className="num">{build.state === 'ready' ? (build.build.api?.outcome ?? '–') : '–'}</dd>
              </div>
            </dl>
            {e7b && <Link to={`/lab/${e7b.id}`}>E7b: bad API release, canary rollback</Link>}
          </div>
        </div>
      </section>

      <section className="block" aria-label="Cost">
        <h2 className="label">Cost of recorded runs</h2>
        <p className="small">
          Estimates from published prices in config.json, not from the bill: task-seconds multiplied by the Fargate Graviton rate for the task size
          ({fmtDec(w.cpu / 1024, 2)} vCPU, {fmtDec(w.memory / 1024, 1)} GB = {fmtUsd(taskHourOnDemand, 4)} per task-hour On-Demand; Spot discount assumed {fmtDec(p.spot_discount_assumed * 100, 0)} %). Cost Explorer is not used: its granularity is a day.
        </p>
        {runs.length === 0 ? (
          <p className="dim" data-testid="no-cost">No recorded run has a cost summary yet.</p>
        ) : (
          <table className="data num" data-testid="cost-table">
            <thead>
              <tr>
                <th>run</th>
                <th>images done</th>
                <th>task-seconds</th>
                <th>estimated cost</th>
                <th>per 1,000 thumbnails</th>
              </tr>
            </thead>
            <tbody>
              {runs.map((r) => (
                <tr key={r.runId}>
                  <th scope="row">{r.runId}</th>
                  <td>{r.summary?.images?.done !== undefined ? fmtInt(r.summary.images.done) : '–'}</td>
                  <td>{r.summary?.cost?.task_seconds !== undefined ? fmtInt(r.summary.cost.task_seconds) : '–'}</td>
                  <td>{r.summary?.cost?.usd_estimate !== undefined ? fmtUsd(r.summary.cost.usd_estimate) : '–'}</td>
                  <td>{r.summary?.cost?.per_1000_images_usd !== undefined ? fmtUsd(r.summary.cost.per_1000_images_usd) : '–'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
    </>
  );
}
