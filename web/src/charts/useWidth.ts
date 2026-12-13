import { useCallback, useEffect, useState } from 'react';

/**
 * Width of an element, tracked with ResizeObserver. The element is attached through a callback ref, so it is
 * measured whenever it mounts, including when it appears after data has loaded. `fallback` is used until the
 * first measurement.
 */
export function useWidth<T extends HTMLElement>(fallback = 900): [(el: T | null) => void, number] {
  const [el, setEl] = useState<T | null>(null);
  const [w, setW] = useState(fallback);
  const ref = useCallback((node: T | null) => setEl(node), []);
  useEffect(() => {
    if (!el) return;
    const measure = (): void => {
      const next = Math.floor(el.getBoundingClientRect().width);
      if (next > 0) setW(next);
    };
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, [el]);
  return [ref, w];
}
