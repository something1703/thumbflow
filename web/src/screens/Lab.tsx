import { marked } from 'marked';
import { useMemo } from 'react';
import { useApp } from '../app/AppContext';
import { Link } from '../app/Link';
import { DepthChart, TasksChart } from '../charts/charts';
import { useWidth } from '../charts/useWidth';
import { Title } from '../components/Title';
import { LAB_PAGES, type LabPage } from '../content/lab';
import { markersOf } from '../lib/events';
import { runDuration } from '../lib/series';
import { useRuns, type RunData } from '../lib/runData';
import { metricRows } from '../lib/summaryRows';

marked.setOptions({ gfm: true, async: false });
const html = (md: string): string => marked.parse(md, { async: false });

function Md({ md }: { md: string }) {
  // Content is authored in this repository (web/src/content/lab/*.md) and compiled into the bundle.
  return <div className="md" dangerouslySetInnerHTML={{ __html: html(md) }} />;
}

function RunCharts({ run }: { run: RunData }) {
  const [ref, width] = useWidth<HTMLDivElement>(640);
  if (run.state === 'loading') return <p className="dim num">loading {run.runId}</p>;
  if (!run.timeline) return <p className="dim num">runs/{run.runId}/timeline.json is not available{run.error ? `: ${run.error}` : ''}.</p>;
  const tl = run.timeline;
  const markers = markersOf(tl);
  const common = { width, duration: runDuration(tl), tl, images: null, markers, playhead: null, height: 120 } as const;
  return (
    <figure ref={ref} className="run-chart" data-testid="lab-chart">
      <figcaption className="label num">{run.runId}</figcaption>
      <DepthChart {...common} />
      <TasksChart {...common} xAxis height={140} />
    </figure>
  );
}

function Report({ page }: { page: LabPage }) {
  const { config } = useApp();
  const runs = useRuns(page.meta.run_ids, config.cdn_base);
  const rows = useMemo(() => metricRows(runs.map((r) => r.summary)), [runs]);
  const find = (name: string) => page.sections.find((s) => s.heading.toLowerCase().startsWith(name));
  const setup = find('setup');
  const conclusion = find('conclusion');
  const changed = page.sections.find((s) => s.heading.toLowerCase().startsWith('what we changed'));
  const rest = page.sections.filter((s) => ![find('question'), find('hypothesis'), setup, conclusion, changed].includes(s));
  const recorded = page.meta.run_ids.length > 0;

  const row = (label: string, body: React.ReactNode, testid?: string) => (
    <section className="report-row" data-testid={testid}>
      <h2 className="label">{label}</h2>
      <div>{body}</div>
    </section>
  );

  return (
    <article className="report" data-testid="lab-report">
      <header className="report-head">
        <span className="num exp">{page.meta.experiment}</span>
        <h1>{page.meta.title}</h1>
        {page.meta.fixture && <p className="fixture-flag num">FIXTURE: synthetic data for offline development, not a result</p>}
        <p className="num dim">{recorded ? `run${page.meta.run_ids.length > 1 ? 's' : ''}: ${page.meta.run_ids.join(', ')}` : 'no recorded run yet'}</p>
      </header>
      {page.intro && <Md md={page.intro} />}
      {find('question') && row('Question', <Md md={find('question')?.md ?? ''} />)}
      {find('hypothesis') && row('Hypothesis', <Md md={find('hypothesis')?.md ?? ''} />)}
      {setup && row('Setup', <Md md={setup.md} />)}
      {row(
        'Result',
        recorded ? (
          <>
            {runs.map((r) => (
              <RunCharts key={r.runId} run={r} />
            ))}
            <p>
              {page.meta.run_ids.map((id) => (
                <Link key={id} to="/timeline" params={{ replay: id }} className="btn-link" data-testid="replay-run">
                  Replay this run: <span className="num">{id}</span>
                </Link>
              ))}
            </p>
          </>
        ) : (
          <p className="dim">No recording yet. The chart and the replay button appear when runs/&lt;run_id&gt;/ exists and the run id is added to this page.</p>
        ),
        'lab-result',
      )}
      {row(
        'Numbers',
        rows.length > 0 ? (
          <table className="data num" data-testid="lab-numbers">
            <thead>
              <tr>
                <th>metric</th>
                {runs.map((r) => (
                  <th key={r.runId}>{r.runId}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.label}>
                  <th scope="row">{r.label}</th>
                  {r.values.map((v, i) => (
                    <td key={i}>{v}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <p className="dim">No summary.json for this experiment yet.</p>
        ),
      )}
      {rest.map((s) => row(s.heading, <Md md={s.md} />))}
      {conclusion && row('Conclusion', <Md md={conclusion.md} />)}
      {changed && row('What we changed because of it', <Md md={changed.md} />)}
    </article>
  );
}

export function LabScreen() {
  const { loc } = useApp();
  const id = loc.path.split('/')[2];
  const page = LAB_PAGES.find((p) => p.id === id) ?? LAB_PAGES[0];
  return (
    <>
      <Title no="04" name="Lab" lead="One page per experiment, laid out like a printed lab report." />
      <div className="lab-layout">
        <nav className="lab-index" aria-label="Experiments">
          <ul>
            {LAB_PAGES.map((p) => (
              <li key={p.id}>
                <Link to={`/lab/${p.id}`} className={p.id === page?.id ? 'active' : undefined} aria-current={p.id === page?.id ? 'page' : undefined}>
                  <span className="num exp">{p.meta.experiment}</span> {p.meta.title}
                  <span className="num dim state">{p.meta.fixture ? 'fixture' : p.meta.run_ids.length > 0 ? `${p.meta.run_ids.length} run` : 'pending'}</span>
                </Link>
              </li>
            ))}
          </ul>
        </nav>
        {page ? <Report page={page} /> : <p className="notice">No lab pages found.</p>}
      </div>
    </>
  );
}
