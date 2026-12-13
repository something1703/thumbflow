import { describe, expect, it } from 'vitest';
import { parseCsv, parseImagesCsv } from './csv';

describe('parseCsv', () => {
  it('handles quotes, doubled quotes, commas and CRLF', () => {
    expect(parseCsv('a,b\r\n"x, y","he said ""hi"""\r\n')).toEqual([
      ['a', 'b'],
      ['x, y', 'he said "hi"'],
    ]);
  });
  it('keeps empty fields and skips blank lines', () => {
    expect(parseCsv('a,,c\n\n1,2,\n')).toEqual([
      ['a', '', 'c'],
      ['1', '2', ''],
    ]);
  });
});

describe('parseImagesCsv', () => {
  const header = 'image_id,status,reason_code,t_accepted,t_uploaded,t_done,end_to_end_ms,bytes_in,worker_capacity,worker_arch';
  it('rebases epoch timestamps to the run start', () => {
    const rows = parseImagesCsv(`${header}\nabc,DONE,,1000500,1001000,1003000,2000,4096,FARGATE_SPOT,ARM64\n`, 1_000_000);
    expect(rows).toHaveLength(1);
    expect(rows[0]).toMatchObject({ image_id: 'abc', status: 'DONE', t_accepted: 500, t_uploaded: 1000, t_done: 3000, end_to_end_ms: 2000, bytes_in: 4096, worker_capacity: 'FARGATE_SPOT' });
  });
  it('leaves empty cells undefined rather than 0', () => {
    const rows = parseImagesCsv(`${header}\nabc,REJECTED,TOO_LARGE,1000500,,,,,,\n`, 1_000_000);
    expect(rows[0]?.t_uploaded).toBeUndefined();
    expect(rows[0]?.reason_code).toBe('TOO_LARGE');
  });
  it('drops rows without an id and tolerates a missing header', () => {
    expect(parseImagesCsv(`${header}\n,DONE,,1,2,3,4,5,x,y\n`, 0)).toEqual([]);
    expect(parseImagesCsv('', 0)).toEqual([]);
  });
});
