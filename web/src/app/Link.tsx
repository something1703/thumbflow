import type { AnchorHTMLAttributes, MouseEvent, ReactNode } from 'react';
import { hrefTo, navigate } from '../lib/router';
import { useApp } from './AppContext';

interface Props extends Omit<AnchorHTMLAttributes<HTMLAnchorElement>, 'href'> {
  to: string;
  /** query parameters to set (null removes) on top of the sticky ones */
  params?: Record<string, string | null>;
  children: ReactNode;
}

/** In-app link that keeps ?replay / ?present / ?speed / ?run across screens. */
export function Link({ to, params, children, onClick, ...rest }: Props) {
  const { loc } = useApp();
  const href = hrefTo(to, loc.params, params);
  const click = (e: MouseEvent<HTMLAnchorElement>): void => {
    onClick?.(e);
    if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    const [path = to, search = ''] = href.split('?');
    const q = new URLSearchParams(search);
    const next: Record<string, string | null> = {};
    for (const k of ['replay', 'present', 'speed', 'run', 'lab']) next[k] = q.get(k);
    navigate(path, next);
  };
  return (
    <a href={href} onClick={click} {...rest}>
      {children}
    </a>
  );
}
