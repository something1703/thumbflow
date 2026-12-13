import { useEffect, useRef, useState } from 'react';
import { navigate } from '../lib/router';
import { useApp } from './AppContext';

/** `R`: pick a recorded run (or go back to live). Lists the runs the lab pages name, plus any run id typed in. */
export function ReplayPicker({ onClose }: { onClose: () => void }) {
  const { knownRuns, replay, config } = useApp();
  const [typed, setTyped] = useState('');
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => input.current?.focus(), []);
  const canLive = config.api_base !== null || config.ws_url !== null;

  const go = (runId: string | null): void => {
    navigate(location.pathname === '/upload' ? '/' : location.pathname, { replay: runId });
    onClose();
  };
  const valid = /^[a-z0-9-]{3,40}$/.test(typed);

  return (
    <div className="picker-backdrop" onClick={onClose} role="presentation">
      <div className="picker" role="dialog" aria-modal="true" aria-label="Choose a recorded run" onClick={(e) => e.stopPropagation()}>
        <h2 className="label">Replay a recorded run</h2>
        <ul className="picker-list">
          {canLive && (
            <li>
              <button type="button" onClick={() => go(null)} className={replay ? '' : 'on'}>
                <span>Live</span>
                <span className="dim">current system</span>
              </button>
            </li>
          )}
          {knownRuns.map((id) => (
            <li key={id}>
              <button type="button" onClick={() => go(id)} className={replay?.timeline.run_id === id ? 'on' : ''}>
                <span className="num">{id}</span>
                <span className="dim">runs/{id}/timeline.json</span>
              </button>
            </li>
          ))}
          {knownRuns.length === 0 && <li className="dim pad">No runs are named by the lab pages yet. Type a run id below.</li>}
        </ul>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (valid) go(typed);
          }}
          className="picker-form"
        >
          <label htmlFor="run-id" className="label">
            run_id
          </label>
          <input id="run-id" ref={input} value={typed} onChange={(e) => setTyped(e.target.value.trim())} placeholder="e2-burst-01" className="num" spellCheck={false} />
          <button type="submit" disabled={!valid}>
            Replay
          </button>
        </form>
        <p className="dim small">Esc closes. Runs are read from /runs/&lt;run_id&gt;/ on this site; nothing else is contacted.</p>
      </div>
    </div>
  );
}
