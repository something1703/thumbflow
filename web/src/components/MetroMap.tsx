import { useMemo, useState } from 'react';
import { usePipeline, useApp } from '../app/AppContext';
import { counterOf, layoutStations, MAIN_Y, MAP_H, MAP_W, type StationDef, type StationId } from '../lib/stations';
import { DotLayer, type Edge } from './DotLayer';

/** Hand-written SVG: the architecture as a metro line, left to right (04-ui-spec Screen 1). */
export function MetroMap({ selected, onSelect }: { selected: StationId | null; onSelect: (id: StationId) => void }) {
  const { config, store, replay, reducedMotion } = useApp();
  const state = usePipeline();
  const gate = state.stats?.malware_gate ?? config.stations.gate.enabled;
  const stations = useMemo(() => layoutStations(gate), [gate]);
  const [k, setK] = useState(1);
  const by = (id: StationId): StationDef => stations.find((s) => s.id === id) as StationDef;

  const main = stations.filter((s) => s.line === 'main');
  const queue = by('queue');
  const workers = by('workers');
  const dlq = by('dlq');
  const bfq = by('bf-queue');
  const bfd = by('bf-dlq');
  const dlqCount = state.stats?.queues.live_dlq.visible ?? 0;
  const bfDlqCount = state.stats?.queues.backfill_dlq?.visible ?? 0;
  const sv = state.stats?.services.live;
  const scaling = sv !== undefined && (sv.desired !== sv.running || sv.pending > 0);

  const edges: Edge[] = useMemo(() => {
    const m = stations.filter((s) => s.line === 'main');
    const qi = m.findIndex((s) => s.id === 'queue');
    return m.slice(0, -1).map((from, i) => ({ from, to: m[i + 1], rate: i < qi ? ('arrival' as const) : ('done' as const) }));
  }, [stations]);

  const speed = (): number => (replay ? (replay.clockModel.playing ? replay.clockModel.speed : 0) : 1);

  return (
    <figure className="metro" data-testid="metro">
      <svg viewBox={`0 0 ${MAP_W} ${MAP_H}`} role="group" aria-label="Pipeline map: upload API, S3 originals, queue, workers, S3 thumbnails, DynamoDB">
        {/* lines */}
        <path className="line main" d={`M${main[0]?.x},${MAIN_Y} H${main[main.length - 1]?.x}`} />
        <path className={`line siding${dlqCount > 0 ? ' attention' : ''}`} d={`M${queue.x},${MAIN_Y} L${dlq.x},${MAIN_Y - 46} V${dlq.y}`} />
        <path className="line backfill" d={`M${bfq.x - 150},${bfq.y} H${bfq.x} H${workers.x - 36} Q${workers.x},${bfq.y} ${workers.x},${bfq.y - 36} V${MAIN_Y}`} />
        <path className={`line siding thin${bfDlqCount > 0 ? ' attention' : ''}`} d={`M${bfq.x},${bfq.y} L${bfd.x},${bfq.y + 26} V${bfd.y}`} />
        <text x={bfq.x - 150} y={bfq.y - 12} className="line-label">
          backfill line
        </text>
        <text x={dlq.x + 16} y={(MAIN_Y + dlq.y) / 2 - 6} className="line-label">
          after {config.stations.queue.max_receive_count} receives
        </text>

        {!reducedMotion && <DotLayer edges={edges} store={store} speed={speed} onK={setK} />}

        {stations.map((s) => {
          const attention = (s.id === 'dlq' && dlqCount > 0) || (s.id === 'bf-dlq' && bfDlqCount > 0) || (s.id === 'workers' && scaling);
          const above = s.id === 'dlq' || s.id === 'bf-dlq' ? 'right' : 'center';
          const lx = above === 'right' ? s.x + 18 : s.x;
          return (
            <g
              key={s.id}
              className={`station${selected === s.id ? ' selected' : ''}${attention ? ' attention' : ''}${s.line !== 'main' ? ' side' : ''}`}
              transform={`translate(${s.x},${s.y})`}
              tabIndex={0}
              role="button"
              aria-pressed={selected === s.id}
              aria-label={`${s.label}: ${counterOf(s.id, state)}`}
              data-station={s.id}
              onClick={() => onSelect(s.id)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' || e.key === ' ') {
                  e.preventDefault();
                  e.stopPropagation();
                  onSelect(s.id);
                }
              }}
            >
              <circle r={s.line === 'main' ? 11 : 8} className={`st-dot${s.id === 'dlq' || s.id === 'bf-dlq' ? ' dashed' : ''}`} />
              {s.id === 'workers' && scaling && <circle r={19} className="st-ring" />}
              <text x={lx - s.x} y={above === 'right' ? -2 : -26} textAnchor={above === 'right' ? 'start' : 'middle'} className="st-label">
                {s.label}
              </text>
              <text x={lx - s.x} y={above === 'right' ? 16 : 36} textAnchor={above === 'right' ? 'start' : 'middle'} className="st-count num">
                {counterOf(s.id, state)}
              </text>
            </g>
          );
        })}
      </svg>
      <figcaption className="legend num" data-testid="dot-legend">
        {reducedMotion ? (
          'Reduced motion: counters tick, nothing travels.'
        ) : (
          <>
            <i className="key key-dot" /> 1 dot = {k} {k === 1 ? 'image' : 'images'}
          </>
        )}
        <span className="sep" />
        <span>solid line: main flow</span>
        <span className="sep" />
        <span>dashed: dead-letter siding</span>
        <span className="sep" />
        <span>thin: backfill</span>
      </figcaption>
    </figure>
  );
}
