import { useEffect } from 'react';
import { navigate, SCREENS } from '../lib/router';
import type { ReplaySource } from '../source/replaySource';

interface Handlers {
  replay: ReplaySource | null;
  toggleTheme: () => void;
  toggleChrome: () => void;
  openPicker: () => void;
  closePicker: () => void;
  pickerOpen: boolean;
  /** marker times (ms) for Shift+arrow jumps; supplied by the Timeline screen */
  markerTimes: () => number[];
}

const typing = (t: EventTarget | null): boolean =>
  t instanceof HTMLElement && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.tagName === 'SELECT' || t.isContentEditable);

/**
 * Global keys (04-ui-spec §2 and §4): 1-5 screens, R replay picker, Space play/pause, D theme, F hide chrome,
 * [ and ] speed, arrows seek 5 s (Shift: jump to the next marker), Esc closes the picker.
 */
export function useShortcuts(h: Handlers): void {
  useEffect(() => {
    const onKey = (e: KeyboardEvent): void => {
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === 'Escape' && h.pickerOpen) {
        h.closePicker();
        return;
      }
      if (typing(e.target) || h.pickerOpen) return;
      const screen = SCREENS.find((s) => s.key === e.key);
      if (screen) {
        const keep: Record<string, string | null> = {};
        const q = new URLSearchParams(location.search);
        for (const k of ['replay', 'present', 'speed', 'run']) keep[k] = q.get(k);
        navigate(screen.path, keep);
        return;
      }
      const r = h.replay;
      switch (e.key) {
        case 'r':
        case 'R':
          h.openPicker();
          break;
        case 'd':
        case 'D':
          h.toggleTheme();
          break;
        case 'f':
        case 'F':
          h.toggleChrome();
          break;
        case ' ':
          if (r) {
            e.preventDefault();
            r.toggle();
          }
          break;
        case '[':
          r?.stepSpeed(-1);
          break;
        case ']':
          r?.stepSpeed(1);
          break;
        case 'ArrowLeft':
        case 'ArrowRight': {
          if (!r) break;
          const dir = e.key === 'ArrowRight' ? 1 : -1;
          if (e.shiftKey) {
            const to = r.markerTime(dir, h.markerTimes());
            if (to !== undefined) r.seek(to);
          } else r.seek(r.clockModel.t + dir * 5000);
          e.preventDefault();
          break;
        }
        default:
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [h]);
}
