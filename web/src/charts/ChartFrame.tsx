import { scaleLinear, type ScaleLinear } from 'd3-scale';
import { useRef, type ReactNode } from 'react';
import { fmtClock } from '../lib/format';
import type { Marker } from '../lib/events';

export const MARGIN = { top: 8, right: 16, bottom: 26, left: 64 } as const;

export interface FrameCtx {
  x: ScaleLinear<number, number>;
  y: ScaleLinear<number, number>;
  innerW: number;
  innerH: number;
}

interface Props {
  /** accessible name of the chart */
  label: string;
  /** data-chart attribute used by the tests */
  chart: string;
  width: number;
  height: number;
  duration: number;
  yMax: number;
  yFormat?: (n: number) => string;
  yTicks?: number;
  markers?: Marker[];
  /** ms; null hides the playhead */
  playhead?: number | null;
  onSeek?: (t: number) => void;
  /** draw the time axis (only the last chart in a stack needs it) */
  xAxis?: boolean;
  children: (ctx: FrameCtx) => ReactNode;
}

/**
 * The shared frame of every Timeline chart: identical margins and x scale (0..duration), so a vertical line at the
 * same time lands at the same pixel in all four. Handles gridlines, axes, event hairlines, playhead and scrubbing.
 */
export function ChartFrame({ label, chart, width, height, duration, yMax, yFormat = String, yTicks = 4, markers = [], playhead = null, onSeek, xAxis = false, children }: Props) {
  const innerW = Math.max(10, width - MARGIN.left - MARGIN.right);
  const bottom = xAxis ? MARGIN.bottom : 8;
  const innerH = Math.max(10, height - MARGIN.top - bottom);
  const x = scaleLinear().domain([0, Math.max(1, duration)]).range([0, innerW]);
  const y = scaleLinear().domain([0, yMax > 0 ? yMax : 1]).range([innerH, 0]).nice(yTicks);
  const dragging = useRef(false);
  const svgRef = useRef<SVGSVGElement>(null);

  const seekFrom = (clientX: number): void => {
    if (!onSeek || !svgRef.current) return;
    const box = svgRef.current.getBoundingClientRect();
    onSeek(Math.min(duration, Math.max(0, x.invert(clientX - box.left - MARGIN.left))));
  };

  const xTicks = x.ticks(Math.max(2, Math.floor(innerW / 90)));
  return (
    <svg
      ref={svgRef}
      className="chart"
      width={width}
      height={height}
      role="img"
      aria-label={label}
      data-chart={chart}
      onPointerDown={(e) => {
        if (!onSeek) return;
        dragging.current = true;
        e.currentTarget.setPointerCapture(e.pointerId);
        seekFrom(e.clientX);
      }}
      onPointerMove={(e) => {
        if (dragging.current) seekFrom(e.clientX);
      }}
      onPointerUp={() => {
        dragging.current = false;
      }}
    >
      <g transform={`translate(${MARGIN.left},${MARGIN.top})`}>
        {y.ticks(yTicks).map((v) => (
          <g key={v} transform={`translate(0,${y(v)})`}>
            <line x2={innerW} className="grid" />
            <text x={-8} dy="0.32em" textAnchor="end" className="axis-text num">
              {yFormat(v)}
            </text>
          </g>
        ))}
        {markers
          .filter((m) => !m.minor)
          .map((m, i) => (
            <line key={`${m.t}-${i}`} x1={x(m.t)} x2={x(m.t)} y1={0} y2={innerH} className={`mark-line${m.kind === 'alarm' && m.raw.state === 'ALARM' ? ' attention' : ''}`} />
          ))}
        {children({ x, y, innerW, innerH })}
        {playhead !== null && (
          <>
            <rect x={x(playhead)} y={0} width={Math.max(0, innerW - x(playhead))} height={innerH} className="future" />
            <line x1={x(playhead)} x2={x(playhead)} y1={-MARGIN.top} y2={innerH} className="playhead" />
          </>
        )}
        <line x2={innerW} y1={innerH} y2={innerH} className="axis" />
        {xAxis &&
          xTicks.map((v) => (
            <g key={v} transform={`translate(${x(v)},${innerH})`}>
              <line y2={5} className="axis" />
              <text y={18} textAnchor="middle" className="axis-text num">
                {fmtClock(v)}
              </text>
            </g>
          ))}
      </g>
    </svg>
  );
}
