import { useEffect, useState } from 'react';
import { useApp, usePipeline } from '../app/AppContext';
import { MetroMap } from '../components/MetroMap';
import { ReplayControls } from '../components/ReplayControls';
import { SlotGrid } from '../components/SlotGrid';
import { StationPanel } from '../components/StationPanel';
import { Ticker } from '../components/Ticker';
import { Title } from '../components/Title';
import type { StationId } from '../lib/stations';

export function MapScreen() {
  const { replay, sourceStatus, openPicker, live } = useApp();
  const { stats, connection } = usePipeline();
  const [selected, setSelected] = useState<StationId | null>(null);

  useEffect(() => {
    const onKey = (e: KeyboardEvent): void => {
      if (e.key === 'Escape') setSelected(null);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  const lead = replay
    ? `Replaying ${replay.timeline.run_id}. Dots are images moving through the system at the recorded pace.`
    : live
      ? 'Live. Dots are images moving through the system now.'
      : 'The pipeline, left to right: an upload becomes a message, a worker turns it into thumbnails.';

  return (
    <>
      <Title no="01" name="Map" lead={lead} />
      {sourceStatus.state === 'none' && (
        <p className="notice" data-testid="no-source">
          No live backend is configured in this environment. Press <kbd>R</kbd> or <button type="button" className="link" onClick={openPicker}>pick a recorded run</button> to replay one.
        </p>
      )}
      {live && connection.state === 'reconnecting' && (
        <p className="notice attention" role="status" data-testid="reconnecting">
          Reconnecting, attempt {connection.attempt}. The numbers below are the last values received.
        </p>
      )}
      {replay && <ReplayControls replay={replay} compact />}
      <div className={`map-layout${selected ? ' with-panel' : ''}`}>
        <div className="map-main">
          <MetroMap selected={selected} onSelect={(id) => setSelected((cur) => (cur === id ? null : id))} />
          <SlotGrid />
        </div>
        {selected && <StationPanel id={selected} onClose={() => setSelected(null)} />}
      </div>
      <Ticker />
      {!stats && sourceStatus.state === 'ready' && live && <p className="dim num">waiting for the first stats response</p>}
    </>
  );
}
