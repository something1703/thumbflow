import { fmtClock } from '../lib/format';
import { SCREENS, screenOf } from '../lib/router';
import { Link } from './Link';
import { useApp, usePipeline, useReplayState, useSourceTime } from './AppContext';

function ModeBadge() {
  const { source, replay, sourceStatus } = useApp();
  const { connection } = usePipeline();
  const { speed } = useReplayState(replay);
  if (sourceStatus.state === 'loading') return <span className="badge badge-outline">LOADING {sourceStatus.runId}</span>;
  if (sourceStatus.state === 'error') return <span className="badge badge-alert">RUN NOT LOADED</span>;
  if (!source) return <span className="badge badge-outline">NO SOURCE</span>;
  if (replay)
    return (
      <span className="badge badge-outline num" data-testid="mode">
        REPLAY {replay.timeline.run_id} {'×'}
        {speed}
      </span>
    );
  const retry = connection.state === 'reconnecting';
  return (
    <span className={`badge ${retry ? 'badge-alert' : 'badge-solid'}`} data-testid="mode">
      {retry ? `RECONNECTING · attempt ${connection.attempt}` : connection.state === 'connecting' ? 'CONNECTING' : 'LIVE'}
    </span>
  );
}

function Clock() {
  const t = useSourceTime(4);
  return (
    <span className="num" data-testid="clock">
      {fmtClock(t)}
    </span>
  );
}

export function TopBar() {
  const { config, loc, replay, present } = useApp();
  const active = screenOf(loc.path);
  return (
    <header className="topbar" role="banner">
      <div className="topbar-id">
        <strong className="wordmark">Thumbflow</strong>
        <span className="num dim">{config.region}</span>
        {config.env && <span className="num dim">{config.env}</span>}
      </div>
      <div className="topbar-mode">
        <ModeBadge />
        {replay && <Clock />}
        {!replay && !present && <Clock />}
      </div>
      <nav className="topbar-nav" aria-label="Screens">
        {SCREENS.map((s) => (
          <Link key={s.path} to={s.path} className={s.path === active ? 'active' : undefined} aria-current={s.path === active ? 'page' : undefined}>
            <kbd>{s.key}</kbd> {s.label}
          </Link>
        ))}
      </nav>
    </header>
  );
}
