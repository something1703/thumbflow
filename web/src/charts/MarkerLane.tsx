import { useState } from 'react';
import { scaleLinear } from 'd3-scale';
import { MARGIN } from './ChartFrame';
import { fmtClock } from '../lib/format';
import type { Marker, MarkerKind } from '../lib/events';

const LANE_H = 44;
const CHAR_W = 6.6;

function Glyph({ kind, filled }: { kind: MarkerKind; filled: boolean }) {
  // Shape carries the meaning; fill is only the alarm's state. Colour is never the only signal.
  const common = { className: `glyph glyph-${kind}${filled ? ' on' : ''}` } as const;
  switch (kind) {
    case 'alarm':
      return <path d="M0,-6 L6,5 L-6,5 Z" {...common} />;
    case 'scale':
      return <path d="M0,-6 L6,0 L0,6 L-6,0 Z" {...common} />;
    case 'deploy':
      return <rect x={-5} y={-5} width={10} height={10} {...common} />;
    case 'fis':
      return <path d="M-5,-5 L5,5 M5,-5 L-5,5" {...common} />;
    case 'task':
      return <path d="M0,-4 L0,4" {...common} />;
    default:
      return <circle r={4} {...common} />;
  }
}

/** The strip of event glyphs above the charts. Hover or focus a glyph to see the recorded event verbatim. */
export function MarkerLane({ markers, width, duration, onPick }: { markers: Marker[]; width: number; duration: number; onPick?: (t: number) => void }) {
  const [hover, setHover] = useState<Marker | null>(null);
  const innerW = Math.max(10, width - MARGIN.left - MARGIN.right);
  const x = scaleLinear().domain([0, Math.max(1, duration)]).range([0, innerW]);

  // Greedy label placement on two rows so neighbouring labels never overprint.
  const ends = [-Infinity, -Infinity];
  // A label that would run off the right edge is flipped to the left of its glyph.
  const placed = markers.map((m) => {
    if (m.minor) return { m, row: 0, label: false, flip: false };
    const px = x(m.t);
    const w = m.label.length * CHAR_W + 12;
    const flip = px + w > innerW + MARGIN.right - 8;
    const start = flip ? px - w : px;
    const row = ends.findIndex((e) => start > e + 6);
    if (row < 0) return { m, row: 0, label: false, flip };
    ends[row] = flip ? px + 6 : px + w;
    return { m, row, label: true, flip };
  });

  return (
    <div className="lane" data-testid="marker-lane">
      <svg width={width} height={LANE_H} role="group" aria-label="Event markers">
        <g transform={`translate(${MARGIN.left},0)`}>
          {placed.map(({ m, row, label, flip }, i) => (
            <g
              key={`${m.t}-${i}`}
              transform={`translate(${x(m.t)},${m.minor ? 36 : 12 + row * 16})`}
              tabIndex={0}
              role="button"
              aria-label={`${fmtClock(m.t)} ${m.label}`}
              className="marker"
              data-kind={m.kind}
              onMouseEnter={() => setHover(m)}
              onMouseLeave={() => setHover(null)}
              onFocus={() => setHover(m)}
              onBlur={() => setHover(null)}
              onClick={() => onPick?.(m.t)}
            >
              <Glyph kind={m.kind} filled={m.kind === 'alarm' && m.raw.state === 'ALARM'} />
              {label && (
                <text x={flip ? -9 : 9} dy="0.32em" textAnchor={flip ? 'end' : 'start'} className="marker-text num">
                  {m.label}
                </text>
              )}
            </g>
          ))}
        </g>
      </svg>
      {hover && (
        <pre className="raw hover-only" style={{ left: Math.min(width - 320, Math.max(0, MARGIN.left + x(hover.t))) }} data-testid="marker-raw">
          {JSON.stringify(hover.raw, null, 1)}
        </pre>
      )}
    </div>
  );
}
