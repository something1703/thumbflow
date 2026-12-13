import { IS_FIXTURE } from '../../lib/config';
import { splitFrontmatter, splitSections, toLabMeta, type LabMeta, type LabSection } from '../../lib/frontmatter';

export interface LabPage {
  meta: LabMeta;
  id: string;
  intro: string;
  sections: LabSection[];
}

const real = import.meta.glob<string>('./*.md', { query: '?raw', import: 'default', eager: true });
const fixture: Record<string, string> = IS_FIXTURE
  ? import.meta.glob<string>('../../fixtures/lab/*.md', { query: '?raw', import: 'default', eager: true })
  : {};

/** natural order: E1 < E2 < ... < E7 < E7b < E8; fixture pages last */
export const experimentOrder = (a: string, b: string): number => {
  const num = (s: string): number => Number(/\d+/.exec(s)?.[0] ?? 0);
  return num(a) - num(b) || a.localeCompare(b);
};

export function parseLabPages(files: Record<string, string>): LabPage[] {
  return Object.entries(files).map(([file, src]) => {
    const { meta, body } = splitFrontmatter(src);
    const m = toLabMeta(file, meta);
    return { meta: m, id: m.id, ...splitSections(body) };
  });
}

export const LAB_PAGES: LabPage[] = [
  ...parseLabPages(real).sort((a, b) => experimentOrder(a.meta.experiment, b.meta.experiment)),
  ...parseLabPages(fixture),
];
