import { useMemo } from 'react';
import * as QRCode from 'qrcode';

/** QR code drawn as hand-built SVG rects so it takes the page's ink and paper (no canvas, no data URL). */
export function QrCode({ text, size = 144 }: { text: string; size?: number }) {
  const cells = useMemo(() => {
    const q = QRCode.create(text, { errorCorrectionLevel: 'M' });
    const n = q.modules.size;
    const rects: string[] = [];
    for (let r = 0; r < n; r++) {
      let c = 0;
      while (c < n) {
        if (q.modules.get(r, c)) {
          let len = 1;
          while (c + len < n && q.modules.get(r, c + len)) len++;
          rects.push(`M${c},${r}h${len}v1h${-len}z`);
          c += len;
        } else c++;
      }
    }
    return { n, d: rects.join('') };
  }, [text]);
  const quiet = 2;
  return (
    <svg className="qr" width={size} height={size} viewBox={`${-quiet} ${-quiet} ${cells.n + quiet * 2} ${cells.n + quiet * 2}`} role="img" aria-label={`QR code for ${text}`} shapeRendering="crispEdges">
      <rect x={-quiet} y={-quiet} width={cells.n + quiet * 2} height={cells.n + quiet * 2} className="qr-bg" />
      <path d={cells.d} className="qr-fg" />
    </svg>
  );
}
