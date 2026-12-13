import { usePipeline } from '../app/AppContext';
import { fmtClock } from '../lib/format';
import { useApp } from '../app/AppContext';

/** Bottom strip: the last six events, newest first. Signal colour only on scaling, alarms, DLQ and draining. */
export function Ticker() {
  const { replay } = useApp();
  const { ticker } = usePipeline();
  return (
    <div className="ticker num" role="log" aria-label="Recent events" data-testid="ticker">
      {ticker.length === 0 && <span className="dim">waiting for events</span>}
      {ticker.map((e) => (
        <span key={e.id} className={e.attention ? 'attention' : ''}>
          {replay && <b>{fmtClock(e.ts)}</b>} {e.text}
        </span>
      ))}
    </div>
  );
}
