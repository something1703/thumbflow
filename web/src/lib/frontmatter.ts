// Lab pages are Markdown with a small YAML-ish header. Supported: `key: value`, `key: [a, b]` and `- item` lists.
// Deliberately tiny: the content is ours, and a full YAML parser is a dependency the page does not earn.

export interface LabMeta {
  id: string;
  title: string;
  experiment: string;
  run_ids: string[];
  /** only listed in fixture builds */
  fixture: boolean;
  [k: string]: string | string[] | boolean;
}

export function splitFrontmatter(src: string): { meta: Record<string, string | string[]>; body: string } {
  const m = /^---\r?\n([\s\S]*?)\r?\n---\r?\n?/.exec(src);
  if (!m) return { meta: {}, body: src };
  const meta: Record<string, string | string[]> = {};
  let listKey: string | null = null;
  for (const line of (m[1] ?? '').split(/\r?\n/)) {
    if (line.trim() === '' || line.trimStart().startsWith('#')) continue;
    const item = /^\s*-\s+(.*)$/.exec(line);
    if (item && listKey) {
      (meta[listKey] as string[]).push(unquote(item[1] ?? ''));
      continue;
    }
    const kv = /^([A-Za-z0-9_]+):\s*(.*)$/.exec(line);
    if (!kv) continue;
    const key = kv[1];
    const val = (kv[2] ?? '').trim();
    if (val === '') {
      meta[key] = [];
      listKey = key;
    } else if (val.startsWith('[') && val.endsWith(']')) {
      meta[key] = val
        .slice(1, -1)
        .split(',')
        .map((s) => unquote(s.trim()))
        .filter((s) => s !== '');
      listKey = null;
    } else {
      meta[key] = unquote(val);
      listKey = null;
    }
  }
  return { meta, body: src.slice(m[0].length) };
}

function unquote(s: string): string {
  return /^(["']).*\1$/.test(s) ? s.slice(1, -1) : s;
}

export function toLabMeta(file: string, meta: Record<string, string | string[]>): LabMeta {
  const id = file.replace(/^.*\//, '').replace(/\.md$/, '');
  const runs = meta.run_ids;
  return {
    ...meta,
    id,
    title: typeof meta.title === 'string' ? meta.title : id,
    experiment: typeof meta.experiment === 'string' ? meta.experiment : id.toUpperCase(),
    run_ids: Array.isArray(runs) ? runs : [],
    fixture: meta.fixture === 'true',
  };
}

export interface LabSection {
  heading: string;
  /** Markdown body of the section */
  md: string;
}

/** Split on `## ` headings: the printed lab report's rows (Question, Hypothesis, Setup, ...). */
export function splitSections(body: string): { intro: string; sections: LabSection[] } {
  const parts = body.split(/^## +/m);
  const intro = (parts.shift() ?? '').trim();
  const sections = parts.map((p) => {
    const nl = p.indexOf('\n');
    return { heading: (nl < 0 ? p : p.slice(0, nl)).trim(), md: (nl < 0 ? '' : p.slice(nl + 1)).trim() };
  });
  return { intro, sections };
}
