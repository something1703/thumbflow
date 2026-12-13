import { useSyncExternalStore } from 'react';

// A 40-line router: five screens, one level of sub-path (/lab/e2). History API only; no dependency.

export const SCREENS = [
  { key: '1', path: '/', label: 'Map' },
  { key: '2', path: '/upload', label: 'Upload' },
  { key: '3', path: '/timeline', label: 'Timeline' },
  { key: '4', path: '/lab', label: 'Lab' },
  { key: '5', path: '/build', label: 'Build' },
] as const;

/** Query parameters that follow the user across screens. */
const STICKY = ['replay', 'present', 'speed', 'run', 'lab'] as const;

const NAV_EVENT = 'uc15:navigate';

function subscribe(cb: () => void): () => void {
  window.addEventListener('popstate', cb);
  window.addEventListener(NAV_EVENT, cb);
  return () => {
    window.removeEventListener('popstate', cb);
    window.removeEventListener(NAV_EVENT, cb);
  };
}

const snapshot = (): string => `${location.pathname}${location.search}`;

export interface Location {
  path: string;
  params: URLSearchParams;
}

export function useLocation(): Location {
  const s = useSyncExternalStore(subscribe, snapshot, () => '/');
  const [path = '/', search = ''] = s.split('?');
  return { path: path === '' ? '/' : path, params: new URLSearchParams(search) };
}

/** Which screen a path belongs to (`/lab/e2` -> `/lab`). */
export function screenOf(path: string): string {
  const hit = SCREENS.find((s) => s.path !== '/' && (path === s.path || path.startsWith(`${s.path}/`)));
  return hit?.path ?? '/';
}

export function navigate(path: string, params?: Record<string, string | null>, replace = false): void {
  const next = new URLSearchParams(location.search);
  for (const [k, v] of Object.entries(params ?? {})) {
    if (v === null) next.delete(k);
    else next.set(k, v);
  }
  const url = `${path}${next.size > 0 ? `?${next.toString()}` : ''}`;
  if (url === snapshot()) return;
  if (replace) history.replaceState(null, '', url);
  else history.pushState(null, '', url);
  window.dispatchEvent(new Event(NAV_EVENT));
}

/** Keep the sticky query parameters when linking to another screen. */
export function hrefTo(path: string, current: URLSearchParams, extra?: Record<string, string | null>): string {
  const q = new URLSearchParams();
  for (const k of STICKY) {
    const v = current.get(k);
    if (v !== null) q.set(k, v);
  }
  for (const [k, v] of Object.entries(extra ?? {})) {
    if (v === null) q.delete(k);
    else q.set(k, v);
  }
  return `${path}${q.size > 0 ? `?${q.toString()}` : ''}`;
}

export function setParams(params: Record<string, string | null>): void {
  navigate(location.pathname, params, true);
}
