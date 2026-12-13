import { createContext, useContext, useEffect, useState, useSyncExternalStore } from 'react';
import type { Config } from '../lib/types';
import type { Location } from '../lib/router';
import type { LiveSource } from '../source/liveSource';
import type { ReplaySource } from '../source/replaySource';
import type { PipelineState, PipelineStore } from '../source/store';
import type { PipelineSource } from '../source/types';

export type Theme = 'light' | 'dark';

export interface AppValue {
  config: Config;
  source: PipelineSource | null;
  replay: ReplaySource | null;
  live: LiveSource | null;
  store: PipelineStore;
  /** loading a replay, or the error that stopped it */
  sourceStatus: { state: 'loading' | 'ready' | 'error' | 'none'; error?: string; runId?: string };
  loc: Location;
  present: boolean;
  theme: Theme;
  toggleTheme: () => void;
  chromeHidden: boolean;
  reducedMotion: boolean;
  /** run ids the picker offers: those named by the lab pages, the fixture in fixture builds, and the current one */
  knownRuns: string[];
  openPicker: () => void;
}

const Ctx = createContext<AppValue | null>(null);
export const AppProvider = Ctx.Provider;

export function useApp(): AppValue {
  const v = useContext(Ctx);
  if (!v) throw new Error('useApp outside <AppProvider>');
  return v;
}

export function usePipeline(): PipelineState {
  const { store } = useApp();
  return useSyncExternalStore(store.subscribe, store.getSnapshot);
}

/** Re-render when the replay's play state, speed, position (after seek) or data changes. Never per frame. */
export function useReplayState(replay: ReplaySource | null): {
  playing: boolean;
  speed: number;
  hasImages: boolean;
  version: number;
} {
  const [version, setVersion] = useState(0);
  useEffect(() => {
    if (!replay) return;
    return replay.subscribeChange(() => setVersion((v) => v + 1));
  }, [replay]);
  return {
    playing: replay?.clockModel.playing ?? false,
    speed: replay?.clockModel.speed ?? 1,
    hasImages: replay?.images != null,
    version,
  };
}

/** The source's position in ms, sampled `fps` times a second (replay: ms since start; live: ms since page load). */
export function useSourceTime(fps = 4): number {
  const { replay, live } = useApp();
  const [t, setT] = useState(0);
  useEffect(() => {
    const read = (): number => (replay ? replay.clockModel.t : live ? live.elapsed() : 0);
    // read() lives inside the timer callback, not the effect body, so the first value arrives one tick later
    const id = setInterval(() => setT(read()), Math.round(1000 / fps));
    return () => clearInterval(id);
  }, [replay, live, fps]);
  return t;
}

export function useMediaQuery(q: string): boolean {
  const subscribe = (cb: () => void): (() => void) => {
    const m = window.matchMedia(q);
    m.addEventListener('change', cb);
    return () => m.removeEventListener('change', cb);
  };
  return useSyncExternalStore(subscribe, () => window.matchMedia(q).matches, () => false);
}
