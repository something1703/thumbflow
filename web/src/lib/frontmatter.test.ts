import { describe, expect, it } from 'vitest';
import { LAB_PAGES, parseLabPages } from '../content/lab';
import { splitFrontmatter, splitSections, toLabMeta } from './frontmatter';

describe('splitFrontmatter', () => {
  it('reads scalars, inline lists and dash lists', () => {
    const { meta, body } = splitFrontmatter('---\ntitle: "A: b"\nexperiment: E2\nrun_ids: [e2-burst-01, e2-burst-02]\nmore:\n  - x\n  - y\n---\n\n## Question\nhi\n');
    expect(meta).toEqual({ title: 'A: b', experiment: 'E2', run_ids: ['e2-burst-01', 'e2-burst-02'], more: ['x', 'y'] });
    expect(body.trim().startsWith('## Question')).toBe(true);
  });
  it('treats an empty inline list as no runs', () => {
    expect(splitFrontmatter('---\nrun_ids: []\n---\nx').meta.run_ids).toEqual([]);
  });
  it('passes through a file without front-matter', () => {
    expect(splitFrontmatter('# hi')).toEqual({ meta: {}, body: '# hi' });
  });
});

describe('splitSections', () => {
  it('splits on level-2 headings and keeps the intro', () => {
    const { intro, sections } = splitSections('intro text\n\n## Question\nq?\n\n## Setup\n| a |\n');
    expect(intro).toBe('intro text');
    expect(sections.map((s) => s.heading)).toEqual(['Question', 'Setup']);
    expect(sections[0]?.md).toBe('q?');
  });
});

describe('toLabMeta', () => {
  it('derives id and defaults from the file name', () => {
    expect(toLabMeta('./e2-burst.md', {})).toMatchObject({ id: 'e2-burst', title: 'e2-burst', experiment: 'E2-BURST', run_ids: [], fixture: false });
  });
});

describe('lab content shipped in the bundle', () => {
  it('has E1 to E9 and E7b, in order, each with the report sections', () => {
    const ex = LAB_PAGES.filter((p) => !p.meta.fixture).map((p) => p.meta.experiment);
    expect(ex).toEqual(['E1', 'E2', 'E3', 'E4', 'E5', 'E6', 'E7', 'E7b', 'E8', 'E9']);
    for (const p of LAB_PAGES) {
      const h = p.sections.map((s) => s.heading.toLowerCase());
      expect(h.some((x) => x.startsWith('question'))).toBe(true);
      expect(h.some((x) => x.startsWith('hypothesis'))).toBe(true);
      expect(h.some((x) => x.startsWith('setup'))).toBe(true);
      expect(h.some((x) => x.startsWith('conclusion'))).toBe(true);
      expect(h.some((x) => x.startsWith('what we changed'))).toBe(true);
    }
  });
  it('lists the fixture page only in fixture builds (vitest runs without VITE_FIXTURE)', () => {
    expect(LAB_PAGES.some((p) => p.meta.fixture)).toBe(false);
  });
  it('parseLabPages marks the fixture and names its run', () => {
    const [p] = parseLabPages({ './f.md': '---\nfixture: true\nrun_ids: [fixture-e2-burst]\n---\n## Question\nx' });
    expect(p?.meta.fixture).toBe(true);
    expect(p?.meta.run_ids).toEqual(['fixture-e2-burst']);
  });
});
