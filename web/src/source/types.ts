import type { ImageEvent, PipelineEvent, Stats } from '../lib/types';

export type Unsubscribe = () => void;

export interface SourceClock {
  /** replay: ms since run start. live: epoch ms. */
  now: number;
  mode: 'live' | 'replay';
  speed: number;
}

export type ConnectionState = 'idle' | 'connecting' | 'open' | 'reconnecting';

export interface ConnectionInfo {
  state: ConnectionState;
  /** consecutive failed attempts since the last good connection */
  attempt: number;
  detail?: string;
}

/**
 * Everything the screens read. Components never call AWS; they see this and nothing else (04-ui-spec §3).
 * Two implementations: LiveSource (HTTP stats + WebSocket) and ReplaySource (a recorded run on a virtual clock).
 */
export interface PipelineSource {
  readonly kind: 'live' | 'replay';
  /** every 2 s (live: GET /api/v1/stats; replay: the recorder's 2 s samples) */
  subscribeStats(cb: (s: Stats) => void): Unsubscribe;
  /** image | batch | task | alarm | service (and deploy | fis in recordings) */
  subscribeEvents(cb: (e: PipelineEvent) => void): Unsubscribe;
  /** the journey of one image (WebSocket topic image:<id>) */
  subscribeImage(id: string, cb: (e: ImageEvent) => void): Unsubscribe;
  /** the source jumped (replay seek): consumers clear derived state; a snapshot follows */
  subscribeReset(cb: () => void): Unsubscribe;
  subscribeConnection(cb: (c: ConnectionInfo) => void): Unsubscribe;
  clock(): SourceClock;
  start(): void;
  stop(): void;
}

/** Tiny typed listener set. */
export class Emitter<A extends unknown[]> {
  private ls = new Set<(...a: A) => void>();
  on(cb: (...a: A) => void): Unsubscribe {
    this.ls.add(cb);
    return () => {
      this.ls.delete(cb);
    };
  }
  emit(...a: A): void {
    for (const l of [...this.ls]) l(...a);
  }
  get size(): number {
    return this.ls.size;
  }
}
