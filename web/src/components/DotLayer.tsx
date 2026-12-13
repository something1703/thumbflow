import { useEffect, useRef } from 'react';
import { DotEmitter, imagesPerDot } from '../lib/dots';
import type { PipelineStore } from '../source/store';
import type { StationDef } from '../lib/stations';

const SVG_NS = 'http://www.w3.org/2000/svg';
/** real time a dot takes to cross one segment */
const TRAVEL_MS = 1500;

export interface Edge {
  from: StationDef;
  to: StationDef;
  /** before the queue the flow is arrivals; after it, completions */
  rate: 'arrival' | 'done';
}

/**
 * Travelling dots. One dot is k images (k = ceil(total rate / 20)), so there are never more than ~20 dots a second on
 * screen. Dots are moved imperatively (no React render per frame). `speed()` is the replay speed (0 when paused), so
 * dots appear at the pace the recorded system moved.
 */
export function DotLayer({ edges, store, speed, onK }: { edges: Edge[]; store: PipelineStore; speed: () => number; onK: (k: number) => void }) {
  const g = useRef<SVGGElement>(null);
  const speedRef = useRef(speed);
  const onKRef = useRef(onK);
  useEffect(() => {
    speedRef.current = speed;
    onKRef.current = onK;
  });

  useEffect(() => {
    const layer = g.current;
    if (!layer) return;
    const emitters = edges.map(() => new DotEmitter());
    const live: { el: SVGCircleElement; edge: Edge; born: number }[] = [];
    let last = performance.now();
    let lastK = 0;
    let raf = 0;
    const frame = (now: number): void => {
      const dt = Math.min(0.1, (now - last) / 1000);
      last = now;
      const r = store.currentRates();
      const sp = speedRef.current();
      const rates = edges.map((e) => (e.rate === 'arrival' ? r.arrival : r.done) * sp);
      const k = imagesPerDot(rates.reduce((a, b) => a + b, 0));
      if (k !== lastK) {
        lastK = k;
        onKRef.current(k);
      }
      edges.forEach((edge, i) => {
        const n = (emitters[i]).step(rates[i], dt, k);
        for (let j = 0; j < n; j++) {
          const el = document.createElementNS(SVG_NS, 'circle');
          el.setAttribute('r', '4.5');
          el.setAttribute('class', 'dot');
          layer.appendChild(el);
          live.push({ el, edge, born: now - (j * 30) });
        }
      });
      for (let i = live.length - 1; i >= 0; i--) {
        const d = live[i];
        const p = (now - d.born) / TRAVEL_MS;
        if (p >= 1) {
          d.el.remove();
          live.splice(i, 1);
          continue;
        }
        d.el.setAttribute('cx', String(d.edge.from.x + (d.edge.to.x - d.edge.from.x) * Math.max(0, p)));
        d.el.setAttribute('cy', String(d.edge.from.y));
      }
      raf = requestAnimationFrame(frame);
    };
    raf = requestAnimationFrame(frame);
    return () => {
      cancelAnimationFrame(raf);
      live.forEach((d) => d.el.remove());
    };
  }, [edges, store]);

  return <g ref={g} className="dots" aria-hidden="true" data-testid="dots" />;
}
