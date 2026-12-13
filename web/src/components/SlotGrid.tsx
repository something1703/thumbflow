import { useApp, usePipeline } from '../app/AppContext';
import { azSplit, type Slot } from '../lib/slots';

const capLabel = (c?: string): string => (c === 'FARGATE_SPOT' ? 'Spot' : c === 'FARGATE' ? 'On-Demand' : (c ?? 'capacity unknown'));

function slotTitle(s: Slot): string {
  if (s.state === 'empty') return 'unused slot';
  const id = s.task ? `task ${s.task.slice(0, 4)}` : 'task';
  return `${id} · ${s.state} · ${capLabel(s.capacity)} · ${s.az ?? 'AZ unknown'}`;
}

/** One square per possible task. Filled = RUNNING, dashed = starting, signal = draining, empty = unused. */
export function SlotGrid() {
  const { config } = useApp();
  const { slots, stats } = usePipeline();
  const running = slots.filter((s) => s.state === 'running').length;
  const pending = slots.filter((s) => s.state === 'pending').length;
  const draining = slots.filter((s) => s.state === 'draining').length;
  return (
    <section className="slots" aria-label="Worker slots">
      <header>
        <h2 className="label">Worker slots</h2>
        <p className="num dim" data-testid="slot-summary">
          {running} running {'·'} {pending} starting {'·'} {draining} draining {'·'} {slots.length - running - pending - draining} unused of {config.stations.workers.max}
          {stats && ` · desired ${stats.services.live.desired}`}
        </p>
      </header>
      <ul className="slot-grid" data-testid="slot-grid">
        {slots.map((s, i) => (
          <li key={i} className={`slot slot-${s.state}`} title={slotTitle(s)} data-state={s.state} aria-label={slotTitle(s)} />
        ))}
      </ul>
      <p className="legend">
        <i className="slot slot-running" /> running
        <i className="slot slot-pending" /> starting
        <i className="slot slot-draining" /> draining
        <i className="slot slot-empty" /> unused
      </p>
    </section>
  );
}

/** Tasks per Availability Zone (Workers station panel). */
export function AzSplit() {
  const { slots } = usePipeline();
  const split = azSplit(slots);
  if (split.length === 0) return <p className="dim">No tasks running.</p>;
  return (
    <ul className="az-split" data-testid="az-split">
      {split.map((a) => (
        <li key={a.az}>
          <span className="num">{a.az}</span>
          <span className="az-bar" aria-hidden="true">
            {Array.from({ length: a.running }, (_, i) => (
              <i key={i} />
            ))}
          </span>
          <span className="num">{a.running} tasks</span>
        </li>
      ))}
    </ul>
  );
}
