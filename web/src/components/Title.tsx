import type { ReactNode } from 'react';

/** The title block of a screen: number, name, one plain sentence. Like the corner of an engineering drawing. */
export function Title({ no, name, lead, children }: { no: string; name: string; lead?: string; children?: ReactNode }) {
  return (
    <div className="title-block">
      <span className="tb-no num">{no}</span>
      <h1>{name}</h1>
      {lead && <p className="tb-lead">{lead}</p>}
      {children}
    </div>
  );
}
