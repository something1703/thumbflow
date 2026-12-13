import { useApp, usePipeline } from '../app/AppContext';
import { describe, type StationId } from '../lib/stations';
import { AzSplit } from './SlotGrid';

/** Right-hand panel: what the component does, its actual configuration from config.json, and its live numbers. */
export function StationPanel({ id, onClose }: { id: StationId; onClose: () => void }) {
  const { config } = useApp();
  const state = usePipeline();
  const d = describe(id, config, state);
  return (
    <aside className="panel" aria-label={`${d.title} details`} data-testid="station-panel">
      <header>
        <h2>{d.title}</h2>
        <button type="button" onClick={onClose} aria-label="Close panel">
          Close
        </button>
      </header>
      <p>{d.blurb}</p>
      <h3 className="label">Configuration (config.json)</h3>
      {d.config.length === 0 ? (
        <p className="dim">Nothing configurable is published for this station.</p>
      ) : (
        <dl className="kv" data-testid="panel-config">
          {d.config.map(([k, v]) => (
            <div key={k}>
              <dt>{k}</dt>
              <dd className="num">{v}</dd>
            </div>
          ))}
        </dl>
      )}
      <h3 className="label">Now</h3>
      <dl className="kv" data-testid="panel-live">
        {d.live.map(([k, v]) => (
          <div key={k}>
            <dt>{k}</dt>
            <dd className="num">{v}</dd>
          </div>
        ))}
      </dl>
      {id === 'workers' && (
        <>
          <h3 className="label">Availability Zones</h3>
          <AzSplit />
        </>
      )}
      <p className="dim small">Counters count what this page has seen: the whole run in replay, since you opened it when live.</p>
    </aside>
  );
}
