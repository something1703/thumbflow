import { utcFormat } from 'd3-time-format';
import { useMemo } from 'react';
import { useApp, usePipeline, useReplayState, useSourceTime } from '../app/AppContext';
import { LatencyChart, DepthChart, OutcomesChart, TasksChart, type ChartProps } from '../charts/charts';
import { MarkerLane } from '../charts/MarkerLane';
import { useWidth } from '../charts/useWidth';
import { ReplayControls } from '../components/ReplayControls';
import { Title } from '../components/Title';
import { markersOf, markerOf, toRaw, type Marker } from '../lib/events';
import { fmtClock, fmtMs } from '../lib/format';
import { runDuration } from '../lib/series';
import type { PipelineEvent, Timeline, TimelineEventRaw } from '../lib/types';
import type { HistoryPoint } from '../source/store';

const started = utcFormat('%Y-%m-%d %H:%M:%S UTC');

/** Live mode has no recording: build a Timeline-shaped view from what the store has seen since the page opened. */
function liveTimeline(history: HistoryPoint[], events: { t: number; event: PipelineEvent }[]): Timeline {
  return {
    schema: 1,
    run_id: 'live',
    started_at: new Date(0).toISOString(),
    ended_at: new Date(history[history.length - 1]?.t ?? 0).toISOString(),
    params: {},
    samples: history.map((h) => ({
      t: h.t,
      live: { visible: h.visible, in_flight: h.in_flight },
      dlq: { live: h.dlq },
      svc: { live: { desired: h.desired, running: h.running, pending: h.pending } },
    })),
    events: events.map(({ t, event }) => toRaw(event, t)).filter((e): e is TimelineEventRaw => e !== null),
  };
}

export function TimelineScreen() {
  const { replay, live, config, sourceStatus } = useApp();
  const state = usePipeline();
  const [ref, width] = useWidth<HTMLDivElement>();
  useReplayState(replay); // re-render when images.csv arrives
  const t = useSourceTime(20);

  const tl: Timeline | null = useMemo(() => {
    if (replay) return replay.timeline;
    if (live && state.history.length > 1) return liveTimeline(state.history, state.liveEvents);
    return null;
  }, [replay, live, state.history, state.liveEvents]);

  const markers: Marker[] = useMemo(() => {
    if (!tl) return [];
    if (replay) return markersOf(tl);
    return tl.events.map(markerOf);
  }, [tl, replay]);

  if (!tl) {
    return (
      <>
        <Title no="03" name="Timeline" lead="Scaling evidence on one time axis." />
        <p className="notice" data-testid="timeline-empty">
          {sourceStatus.state === 'none'
            ? 'No data source. Press R to replay a recorded run.'
            : live
              ? 'Collecting samples. Charts appear after the second stats poll (2 s apart).'
              : 'Loading the run.'}
        </p>
      </>
    );
  }

  const duration = Math.max(runDuration(tl), 1000);
  const slo = config.slo?.e2e_p95_ms ?? 5000;
  const common: ChartProps = {
    width,
    duration,
    tl,
    images: replay ? replay.images : null,
    markers,
    playhead: replay ? t : null,
    ...(replay ? { onSeek: (ms: number) => replay.seek(ms) } : {}),
  };

  return (
    <>
      <Title no="03" name="Timeline" lead={replay ? `Recorded run ${tl.run_id}, ${tl.experiment ?? 'no experiment'}, started ${started(new Date(tl.started_at))}.` : 'Live: samples since this page opened. CloudWatch 1-minute series exist only in recorded runs.'} />
      {replay && <ReplayControls replay={replay} />}
      <div ref={ref} className="charts" data-testid="timeline">
        <MarkerLane markers={markers} width={width} duration={duration} {...(replay ? { onPick: (ms: number) => replay.seek(ms) } : {})} />
        <section className="chart-block" aria-label="Queue depth">
          <header>
            <h2 className="label">Queue depth <span className="unit">messages visible</span></h2>
            <p className="legend">
              <i className="key key-real" /> real depth, 2 s samples
              <i className="key key-autoscaler" /> what the autoscaler sees, CloudWatch 1 min
            </p>
          </header>
          <DepthChart {...common} />
        </section>
        <section className="chart-block" aria-label="Tasks">
          <header>
            <h2 className="label">Tasks <span className="unit">tasks</span></h2>
            <p className="legend">
              <i className="key key-running" /> running
              <i className="key key-desired" /> desired
              <i className="key key-pending" /> pending
            </p>
          </header>
          <TasksChart {...common} />
        </section>
        <section className="chart-block" aria-label="Latency">
          <header>
            <h2 className="label">End-to-end latency <span className="unit">per minute</span></h2>
            <p className="legend">
              <i className="key key-p50" /> p50
              <i className="key key-p95" /> p95
              {tl.latency_ms?.e2e?.p95 !== undefined && <span className="num dim"> whole run p95 {fmtMs(tl.latency_ms.e2e.p95)}</span>}
            </p>
          </header>
          <LatencyChart {...common} sloMs={slo} />
        </section>
        <section className="chart-block" aria-label="Outcomes">
          <header>
            <h2 className="label">Outcomes <span className="unit">images per 10 s</span></h2>
            <p className="legend">
              <i className="key key-done" /> done
              <i className="key key-rejected" /> rejected
              <i className="key key-duplicate" /> duplicate
              <i className="key key-error" /> error
            </p>
          </header>
          <OutcomesChart {...common} xAxis />
        </section>
      </div>
      <details className="event-log hover-only">
        <summary>Event log, {markers.length} events</summary>
        <table className="data">
          <thead>
            <tr>
              <th>T</th>
              <th>kind</th>
              <th>recorded event</th>
            </tr>
          </thead>
          <tbody>
            {tl.events.map((e, i) => (
              <tr key={i}>
                <td className="num">{fmtClock(e.t)}</td>
                <td>{e.kind}</td>
                <td className="num raw-inline">{JSON.stringify(e)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </>
  );
}
