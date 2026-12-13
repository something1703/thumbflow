import { max } from 'd3-array';
import { curveStepAfter, line } from 'd3-shape';
import { useId, useMemo } from 'react';
import { fmtInt, fmtMs, fmtSeconds } from '../lib/format';
import { latencyBins, outcomeBins } from '../lib/series';
import type { Marker } from '../lib/events';
import type { ImageRow, Point, Timeline } from '../lib/types';
import { ChartFrame } from './ChartFrame';

export interface ChartProps {
  width: number;
  duration: number;
  tl: Timeline;
  images: ImageRow[] | null;
  markers: Marker[];
  playhead: number | null;
  onSeek?: (t: number) => void;
  xAxis?: boolean;
  height?: number;
}

const path = (pts: Point[], curve: 'step' | 'linear', x: (n: number) => number, y: (n: number) => number): string => {
  const gen = line<Point>().x((d) => x(d[0])).y((d) => y(d[1]));
  if (curve === 'step') gen.curve(curveStepAfter);
  return gen(pts) ?? '';
};

/** 1. Queue depth: real (2 s samples, solid) versus what the autoscaler sees (CloudWatch 1-min, stepped, dashed). */
export function DepthChart(p: ChartProps) {
  const real: Point[] = useMemo(() => p.tl.samples.map((s) => [s.t, s.live.visible]), [p.tl]);
  const cw = p.tl.cw?.visible_1m;
  const top = Math.max(max(real, (d) => d[1]) ?? 0, max(cw ?? [], (d) => d[1]) ?? 0);

  // Measured gap: first time the queue was non-empty -> first ALARM of the visible alarm.
  const firstVisible = real.find((d) => d[1] > 0)?.[0];
  const firstAlarm = p.markers.find((m) => m.kind === 'alarm' && m.raw.state === 'ALARM' && String(m.raw.name).includes('visible'))?.t;
  const delay = firstVisible !== undefined && firstAlarm !== undefined && firstAlarm >= firstVisible ? firstAlarm - firstVisible : null;

  return (
    <ChartFrame label="Queue depth: real depth against what the autoscaler sees" chart="depth" width={p.width} height={p.height ?? 170} duration={p.duration} yMax={top} yFormat={fmtInt} markers={p.markers} playhead={p.playhead} {...(p.onSeek ? { onSeek: p.onSeek } : {})} {...(p.xAxis ? { xAxis: true } : {})}>
      {({ x, y }) => (
        <>
          {cw && cw.length > 0 && <path d={path(cw, 'step', x, y)} className="s-autoscaler" data-series="autoscaler" />}
          <path d={path(real, 'linear', x, y)} className="s-real" data-series="real" />
          {delay !== null && firstVisible !== undefined && firstAlarm !== undefined && (
            <g className="gap" data-testid="scaling-delay">
              <line x1={x(firstVisible)} x2={x(firstAlarm)} y1={y(top) + 10} y2={y(top) + 10} />
              <line x1={x(firstVisible)} x2={x(firstVisible)} y1={y(top) + 5} y2={y(top) + 15} />
              <line x1={x(firstAlarm)} x2={x(firstAlarm)} y1={y(top) + 5} y2={y(top) + 15} />
              <text x={x(firstAlarm) + 6} y={y(top) + 14} className="num">
                scaling delay {fmtSeconds(delay / 1000, 0)}
              </text>
            </g>
          )}
        </>
      )}
    </ChartFrame>
  );
}

/** 2. Tasks: desired (stepped, dashed) against running (solid) and pending (hatched). */
export function TasksChart(p: ChartProps) {
  const id = useId().replace(/:/g, '');
  const sv = p.tl.samples;
  const desired: Point[] = sv.map((s) => [s.t, s.svc.live.desired]);
  const running: Point[] = sv.map((s) => [s.t, s.svc.live.running]);
  const stacked: Point[] = sv.map((s) => [s.t, s.svc.live.running + s.svc.live.pending]);
  const top = Math.max(max(desired, (d) => d[1]) ?? 0, max(stacked, (d) => d[1]) ?? 0);
  return (
    <ChartFrame label="Tasks: desired, running and pending" chart="tasks" width={p.width} height={p.height ?? 150} duration={p.duration} yMax={top} yFormat={fmtInt} yTicks={Math.min(5, Math.max(2, top))} markers={p.markers} playhead={p.playhead} {...(p.onSeek ? { onSeek: p.onSeek } : {})} {...(p.xAxis ? { xAxis: true } : {})}>
      {({ x, y }) => (
        <>
          <defs>
            <pattern id={`hatch-${id}`} width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
              <line x1="0" y1="0" x2="0" y2="6" className="hatch-line" />
            </pattern>
          </defs>
          <path d={`${path(stacked, 'step', x, y)} L${x(sv[sv.length - 1]?.t ?? 0)},${y(0)} L${x(0)},${y(0)} Z`} fill={`url(#hatch-${id})`} className="s-pending" data-series="pending" />
          <path d={path(stacked, 'step', x, y)} className="s-pending-edge" />
          <path d={path(desired, 'step', x, y)} className="s-desired" data-series="desired" />
          <path d={path(running, 'step', x, y)} className="s-running" data-series="running" />
        </>
      )}
    </ChartFrame>
  );
}

/** 3. Latency: EndToEndMs p50/p95 per minute with the SLO line. */
export function LatencyChart(p: ChartProps & { sloMs: number }) {
  const bins = useMemo(() => {
    const cw = p.tl.cw;
    if (cw?.e2e_p50_1m && cw.e2e_p95_1m) {
      return cw.e2e_p95_1m.map((d, i) => ({ t: d[0], p95: d[1], p50: cw.e2e_p50_1m?.[i]?.[1] ?? NaN, n: 0 }));
    }
    return p.images ? latencyBins(p.images, 60_000) : [];
  }, [p.tl, p.images]);
  const top = Math.max(p.sloMs * 1.2, max(bins, (b) => b.p95) ?? 0);
  return (
    <ChartFrame label="End-to-end latency p50 and p95 per minute" chart="latency" width={p.width} height={p.height ?? 150} duration={p.duration} yMax={top} yFormat={(v) => fmtMs(v).replace(' ms', ' ms')} markers={p.markers} playhead={p.playhead} {...(p.onSeek ? { onSeek: p.onSeek } : {})} {...(p.xAxis ? { xAxis: true } : {})}>
      {({ x, y, innerW }) => (
        <>
          <line x1={0} x2={innerW} y1={y(p.sloMs)} y2={y(p.sloMs)} className="slo" />
          <text x={innerW - 4} y={y(p.sloMs) - 5} textAnchor="end" className="slo-text num">
            SLO {fmtMs(p.sloMs)}
          </text>
          {bins.length > 0 ? (
            <>
              <path d={path(bins.map((b) => [b.t, b.p95]), 'linear', x, y)} className="s-p95" data-series="p95" />
              <path d={path(bins.map((b) => [b.t, b.p50]), 'linear', x, y)} className="s-p50" data-series="p50" />
              {bins.map((b) => (
                <circle key={b.t} cx={x(b.t)} cy={y(b.p95)} r={2.5} className="dot-p95" />
              ))}
            </>
          ) : (
            <text x={innerW / 2} y={y(top / 2)} textAnchor="middle" className="empty-text">
              {p.images === null ? 'loading per-image data (images.csv)' : 'no per-image data in this recording'}
            </text>
          )}
        </>
      )}
    </ChartFrame>
  );
}

/** 4. Outcomes: stacked thin bars per 10 s. */
export function OutcomesChart(p: ChartProps) {
  const id = useId().replace(/:/g, '');
  const bins = useMemo(() => (p.images ? outcomeBins(p.images, 10_000, p.duration) : []), [p.images, p.duration]);
  const top = max(bins, (b) => b.done + b.rejected + b.duplicate + b.error) ?? 0;
  return (
    <ChartFrame label="Outcomes per 10 seconds: done, rejected, duplicate, error" chart="outcomes" width={p.width} height={p.height ?? 120} duration={p.duration} yMax={top} yFormat={fmtInt} yTicks={3} markers={p.markers} playhead={p.playhead} {...(p.onSeek ? { onSeek: p.onSeek } : {})} {...(p.xAxis ? { xAxis: true } : {})}>
      {({ x, y, innerW }) => {
        const bw = Math.max(1, Math.min(14, (x(10_000) - x(0)) - 1.5));
        return (
          <>
            <defs>
              <pattern id={`rej-${id}`} width="4" height="4" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
                <rect width="4" height="4" className="rej-bg" />
                <line x1="0" y1="0" x2="0" y2="4" className="rej-line" />
              </pattern>
              <pattern id={`dup-${id}`} width="4" height="4" patternUnits="userSpaceOnUse">
                <rect width="4" height="4" className="dup-bg" />
                <circle cx="2" cy="2" r="0.8" className="dup-dot" />
              </pattern>
            </defs>
            {bins.map((b) => {
              let acc = 0;
              const seg = (n: number, cls: string, fill?: string) => {
                if (n === 0) return null;
                const y0 = y(acc + n);
                const h = y(acc) - y0;
                acc += n;
                return <rect key={cls} x={x(b.t)} y={y0} width={bw} height={h} className={cls} {...(fill ? { fill } : {})} />;
              };
              return (
                <g key={b.t} data-bin={b.t}>
                  {seg(b.done, 'o-done')}
                  {seg(b.rejected, 'o-rejected', `url(#rej-${id})`)}
                  {seg(b.duplicate, 'o-duplicate', `url(#dup-${id})`)}
                  {seg(b.error, 'o-error')}
                </g>
              );
            })}
            {bins.length === 0 && (
              <text x={innerW / 2} y={y(top / 2)} textAnchor="middle" className="empty-text">
                {p.images === null ? 'loading per-image data (images.csv)' : 'no per-image data in this recording'}
              </text>
            )}
          </>
        );
      }}
    </ChartFrame>
  );
}
