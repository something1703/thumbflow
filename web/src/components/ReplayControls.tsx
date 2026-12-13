import { useMemo } from 'react';
import { useReplayState, useSourceTime } from '../app/AppContext';
import { markersOf } from '../lib/events';
import { fmtClock } from '../lib/format';
import { SPEEDS } from '../source/replayClock';
import type { ReplaySource } from '../source/replaySource';

/** Play / pause, 1x 4x 10x 30x, scrubber, jump to markers. Keys: Space, arrows, [ ]. */
export function ReplayControls({ replay, compact = false }: { replay: ReplaySource; compact?: boolean }) {
  const { playing, speed } = useReplayState(replay);
  const t = useSourceTime(10);
  const times = useMemo(() => markersOf(replay.timeline).filter((m) => !m.minor).map((m) => m.t), [replay]);
  const jump = (dir: 1 | -1): void => {
    const to = replay.markerTime(dir, times);
    if (to !== undefined) replay.seek(to);
  };
  return (
    <div className={`controls${compact ? ' compact' : ''}`} role="group" aria-label="Replay controls" data-testid="replay-controls">
      <button type="button" className="btn-primary" onClick={() => replay.toggle()} aria-pressed={playing} data-testid="play">
        {playing ? 'Pause' : replay.clockModel.ended ? 'Replay' : 'Play'}
      </button>
      <span className="speeds" role="group" aria-label="Speed">
        {SPEEDS.map((s) => (
          <button key={s} type="button" className={s === speed ? 'on' : ''} aria-pressed={s === speed} onClick={() => replay.setSpeed(s)} data-testid={`speed-${s}`}>
            {s}
            {'×'}
          </button>
        ))}
      </span>
      <input
        type="range"
        className="scrub"
        min={0}
        max={Math.round(replay.duration)}
        step={500}
        value={Math.round(t)}
        onChange={(e) => replay.seek(Number(e.target.value))}
        aria-label="Position in the run"
        data-testid="scrubber"
      />
      <span className="num pos" data-testid="position">
        {fmtClock(t)} / {fmtClock(replay.duration)}
      </span>
      {!compact && (
        <span className="jump">
          <button type="button" onClick={() => jump(-1)} aria-label="Previous marker" title="Shift + Left">
            {'‹'} marker
          </button>
          <button type="button" onClick={() => jump(1)} aria-label="Next marker" title="Shift + Right">
            marker {'›'}
          </button>
        </span>
      )}
    </div>
  );
}
