import { useCallback, useEffect, useMemo, useState } from 'react';
import { AppProvider, useMediaQuery, type AppValue, type Theme } from './app/AppContext';
import { ReplayPicker } from './app/ReplayPicker';
import { TopBar } from './app/TopBar';
import { useShortcuts } from './app/useShortcuts';
import { chooseMode, FIXTURE_RUN, IS_FIXTURE, loadConfig } from './lib/config';
import { markersOf } from './lib/events';
import { useLocation } from './lib/router';
import type { Config } from './lib/types';
import { LAB_PAGES } from './content/lab';
import { BuildScreen } from './screens/Build';
import { LabScreen } from './screens/Lab';
import { MapScreen } from './screens/Map';
import { TimelineScreen } from './screens/Timeline';
import { UploadScreen } from './screens/Upload';
import { LiveSource } from './source/liveSource';
import { ReplaySource } from './source/replaySource';
import { PipelineStore } from './source/store';

function useTheme(present: boolean): [Theme, () => void] {
  const [theme, setTheme] = useState<Theme>(() => (document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light'));
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    document.documentElement.dataset.present = present ? '1' : '0';
  }, [theme, present]);
  const toggle = useCallback(() => {
    setTheme((t) => {
      const next: Theme = t === 'dark' ? 'light' : 'dark';
      try {
        localStorage.setItem('uc15-theme', next);
      } catch {
        /* private mode: the toggle still works for this page view */
      }
      return next;
    });
  }, []);
  return [theme, toggle];
}

interface HostState {
  live: LiveSource | null;
  replay: ReplaySource | null;
  status: AppValue['sourceStatus'];
}

/**
 * Owns the data source for one mode. Remounted (key) whenever the mode changes, so state never needs resetting.
 * Live: created synchronously, started in an effect. Replay: fetched, validated, then attached.
 */
function SourceHost({ mode, config, store, children }: { mode: ReturnType<typeof chooseMode>; config: Config; store: PipelineStore; children: (h: HostState) => React.ReactNode }) {
  const live = useMemo(() => (mode.kind === 'live' ? new LiveSource(config) : null), [mode.kind, config]);
  const [loaded, setLoaded] = useState<{ replay?: ReplaySource; error?: string }>({});

  useEffect(() => {
    if (!live) return;
    store.attach(live);
    live.start();
    return () => {
      live.stop();
      store.detach();
    };
  }, [live, store]);

  const runId = mode.kind === 'replay' ? mode.runId : null;
  useEffect(() => {
    if (runId === null) return;
    let cancelled = false;
    ReplaySource.load(runId, config.cdn_base)
      .then((r) => {
        if (!cancelled) setLoaded({ replay: r });
      })
      .catch((e: unknown) => {
        if (!cancelled) setLoaded({ error: e instanceof Error ? e.message : String(e) });
      });
    return () => {
      cancelled = true;
    };
  }, [runId, config.cdn_base]);

  const replay = loaded.replay ?? null;
  useEffect(() => {
    if (!replay) return;
    store.attach(replay);
    replay.start();
    const speed = Number(new URLSearchParams(location.search).get('speed'));
    if (speed > 0) replay.setSpeed(speed);
    return () => {
      replay.stop();
      store.detach();
    };
  }, [replay, store]);

  const status: AppValue['sourceStatus'] =
    mode.kind === 'none'
      ? { state: 'none' }
      : mode.kind === 'live'
        ? { state: 'ready' }
        : loaded.error !== undefined
          ? { state: 'error', runId: runId ?? '', error: loaded.error }
          : replay
            ? { state: 'ready', runId: runId ?? '' }
            : { state: 'loading', runId: runId ?? '' };
  return <>{children({ live, replay, status })}</>;
}

function Shell({ config }: { config: Config }) {
  const loc = useLocation();
  const present = loc.params.get('present') === '1';
  const [theme, toggleTheme] = useTheme(present);
  const [chromeHidden, setChromeHidden] = useState(false);
  const [pickerOpen, setPickerOpen] = useState(false);
  const reducedMotion = useMediaQuery('(prefers-reduced-motion: reduce)');
  const store = useMemo(() => new PipelineStore(config.stations.workers.max), [config]);
  const replayParam = loc.params.get('replay');
  const mode = useMemo(() => chooseMode(config, replayParam), [config, replayParam]);
  const modeKey = mode.kind === 'replay' ? `replay:${mode.runId}` : mode.kind;

  const knownRuns = useMemo(() => {
    const ids = new Set<string>();
    for (const p of LAB_PAGES) p.meta.run_ids.forEach((id) => ids.add(id));
    if (IS_FIXTURE) ids.add(FIXTURE_RUN);
    if (replayParam) ids.add(replayParam);
    return [...ids];
  }, [replayParam]);

  return (
    <SourceHost key={modeKey} mode={mode} config={config} store={store}>
      {({ live, replay, status }) => (
        <Frame
          value={{
            config,
            source: replay ?? live,
            replay,
            live,
            store,
            sourceStatus: status,
            loc,
            present,
            theme,
            toggleTheme,
            chromeHidden,
            reducedMotion,
            knownRuns,
            openPicker: () => setPickerOpen(true),
          }}
          pickerOpen={pickerOpen}
          setPickerOpen={setPickerOpen}
          toggleChrome={() => setChromeHidden((v) => !v)}
        />
      )}
    </SourceHost>
  );
}

/** Layout, shortcuts and the screen switch. Rendered inside the source host so it always sees a settled source. */
function Frame({ value, pickerOpen, setPickerOpen, toggleChrome }: { value: AppValue; pickerOpen: boolean; setPickerOpen: (v: boolean) => void; toggleChrome: () => void }) {
  const { replay, toggleTheme, loc, present, chromeHidden, sourceStatus } = value;
  const markerTimes = useCallback(() => (replay ? markersOf(replay.timeline).filter((m) => !m.minor).map((m) => m.t) : []), [replay]);
  useShortcuts({ replay, toggleTheme, toggleChrome, openPicker: () => setPickerOpen(true), closePicker: () => setPickerOpen(false), pickerOpen, markerTimes });

  const first = loc.path.split('/')[1] ?? '';
  return (
    <AppProvider value={value}>
      <div className={`app${chromeHidden ? ' chrome-hidden' : ''}${present ? ' present' : ''}`}>
        {!chromeHidden && <TopBar />}
        <main id="main" className="screen">
          {sourceStatus.state === 'error' && (
            <p className="notice attention" role="alert">
              Could not load run <span className="num">{sourceStatus.runId}</span>: {sourceStatus.error}. Press <kbd>R</kbd> to pick another.
            </p>
          )}
          {first === '' && <MapScreen />}
          {first === 'upload' && <UploadScreen />}
          {first === 'timeline' && <TimelineScreen />}
          {first === 'lab' && <LabScreen />}
          {first === 'build' && <BuildScreen />}
          {!['', 'upload', 'timeline', 'lab', 'build'].includes(first) && (
            <p className="notice">
              No screen at <span className="num">{loc.path}</span>. Use the numbers 1 to 5.
            </p>
          )}
        </main>
        {pickerOpen && <ReplayPicker onClose={() => setPickerOpen(false)} />}
      </div>
    </AppProvider>
  );
}

/** Loads config.json, then renders the shell. A broken config is an error page, not a guess. */
export function App() {
  const [state, setState] = useState<{ config?: Config; error?: string }>({});
  useEffect(() => {
    loadConfig()
      .then((config) => setState({ config }))
      .catch((e: unknown) => setState({ error: e instanceof Error ? e.message : String(e) }));
  }, []);
  if (state.error)
    return (
      <div className="boot">
        <h1 className="label">Thumbflow</h1>
        <p role="alert">Could not read /config.json: {state.error}</p>
        <p className="dim">Terraform writes this file to the site bucket (docs/02-contracts.md §12).</p>
      </div>
    );
  if (!state.config)
    return (
      <div className="boot">
        <p className="dim num">loading config.json</p>
      </div>
    );
  return <Shell config={state.config} />;
}
