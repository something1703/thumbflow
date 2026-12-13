import { useCallback, useEffect, useMemo, useRef, useState, type DragEvent } from 'react';
import { useApp } from '../app/AppContext';
import { QrCode } from '../components/QrCode';
import { Title } from '../components/Title';
import { fmtBytes, fmtPct, pctDelta } from '../lib/format';
import { buildReceipt, emptyImage, fmtOffset, mergeEvent, mergeLedger, type ImageState } from '../lib/receipt';
import { setParams } from '../lib/router';
import { getImage, isTerminal, postToS3, precheck, requestUpload, RUN_ID, thumbUrl, UploadError } from '../lib/upload';
import { LiveSource } from '../source/liveSource';

type Phase = 'idle' | 'requesting' | 'uploading' | 'tracking' | 'finished' | 'failed';

interface Picked {
  name: string;
  size: number;
  type: string;
  url: string;
  w?: number;
  h?: number;
}

const POLL_MS = 1500;
const GIVE_UP_MS = 3 * 60_000;

export function UploadScreen() {
  const { config, loc, replay } = useApp();
  const apiBase = config.api_base;
  const [phase, setPhase] = useState<Phase>('idle');
  const [error, setError] = useState<string | null>(null);
  const [picked, setPicked] = useState<Picked | null>(null);
  const [image, setImage] = useState<ImageState | null>(null);
  const [over, setOver] = useState(false);
  const runParam = loc.params.get('run') ?? 'adhoc';
  const [runDraft, setRunDraft] = useState(runParam);
  const runId = RUN_ID.test(runParam) ? runParam : 'adhoc';
  const stop = useRef<(() => void) | null>(null);

  useEffect(() => () => stop.current?.(), []);
  // keyed on the URL, not the object: updating width and height must not revoke the URL the <img> still uses
  const pickedUrl = picked?.url;
  useEffect(() => () => (pickedUrl ? URL.revokeObjectURL(pickedUrl) : undefined), [pickedUrl]);

  // The Upload screen keeps its own channel: it works the same whether the rest of the app is live or replaying.
  const channel = useMemo(() => new LiveSource({ api_base: config.api_base, ws_url: config.ws_url }), [config.api_base, config.ws_url]);

  const start = useCallback(
    async (file: File) => {
      stop.current?.();
      setError(null);
      setImage(null);
      const bad = precheck(file, config.stations.upload);
      if (bad) {
        setError(bad);
        setPhase('failed');
        return;
      }
      if (apiBase === null) return;
      const url = URL.createObjectURL(file);
      const p: Picked = { name: file.name, size: file.size, type: file.type, url };
      setPicked(p);
      const probe = new Image();
      probe.onload = () => setPicked((cur) => (cur && cur.url === url ? { ...cur, w: probe.naturalWidth, h: probe.naturalHeight } : cur));
      probe.src = url;

      try {
        setPhase('requesting');
        const resp = await requestUpload(apiBase, { filename: file.name, content_type: file.type, size_bytes: file.size, run_id: runId });
        let state = emptyImage(resp.image_id);
        setImage(state);
        setPhase('uploading');
        await postToS3(resp.upload, file, file.name);
        setPhase('tracking');

        let live = true;
        const off = channel.subscribeImage(resp.image_id, (e) => {
          state = mergeEvent(state, e);
          setImage(state);
          if (isTerminal(state.status)) void finish();
        });
        const t0 = Date.now();
        let timer: ReturnType<typeof setTimeout> | undefined;
        const finish = async (): Promise<void> => {
          if (!live) return;
          live = false;
          off();
          if (timer) clearTimeout(timer);
          try {
            const item = await getImage(apiBase, resp.image_id);
            if (item) {
              state = mergeLedger(state, item);
              setImage(state);
            }
          } catch {
            /* the receipt already has what the WebSocket delivered */
          }
          setPhase('finished');
        };
        const poll = async (): Promise<void> => {
          if (!live) return;
          try {
            const item = await getImage(apiBase, resp.image_id);
            if (item) {
              state = mergeLedger(state, item);
              setImage(state);
              if (isTerminal(state.status)) return void finish();
            }
          } catch {
            /* transient: the next poll retries */
          }
          if (Date.now() - t0 > GIVE_UP_MS) {
            live = false;
            off();
            setError('Still processing after 3 minutes. The image is not lost: it stays in the queue until a worker picks it up.');
            setPhase('failed');
            return;
          }
          timer = setTimeout(() => void poll(), POLL_MS);
        };
        timer = setTimeout(() => void poll(), 600);
        stop.current = () => {
          live = false;
          off();
          if (timer) clearTimeout(timer);
        };
      } catch (e) {
        setError(e instanceof UploadError ? `${e.code} — ${e.message}` : e instanceof Error ? e.message : String(e));
        setPhase('failed');
      }
    },
    [apiBase, channel, config.stations.upload, runId],
  );

  const onDrop = (e: DragEvent): void => {
    e.preventDefault();
    setOver(false);
    const f = e.dataTransfer.files[0];
    if (f) void start(f);
  };

  const gate = config.stations.gate.enabled;
  const rows = image ? buildReceipt(image, { gate }) : [];
  const busy = phase === 'requesting' || phase === 'uploading' || phase === 'tracking';
  const pageUrl = `${location.origin}/upload?run=${runId}`;

  return (
    <>
      <Title no="02" name="Upload" lead="Drop a photo. The receipt below fills in as the image moves through the pipeline." />
      {apiBase === null && (
        <p className="notice" data-testid="upload-disabled">
          This environment has no upload API in config.json, so uploads are disabled. {replay ? 'You are replaying a recorded run; ' : ''}the receipt needs the live pipeline.
        </p>
      )}
      <div className="upload-grid">
        <section>
          <label
            className={`dropzone${over ? ' over' : ''}${apiBase === null ? ' disabled' : ''}`}
            onDragOver={(e) => {
              e.preventDefault();
              setOver(true);
            }}
            onDragLeave={() => setOver(false)}
            onDrop={onDrop}
            data-testid="dropzone"
          >
            <input
              type="file"
              accept={config.stations.upload.types.join(',')}
              disabled={apiBase === null || busy}
              onChange={(e) => {
                const f = e.target.files?.[0];
                if (f) void start(f);
                e.target.value = '';
              }}
              data-testid="file-input"
            />
            <span className="dz-title">{busy ? 'Working' : 'Drop an image here, or choose a file'}</span>
            <span className="dz-sub num">
              {config.stations.upload.types.map((t) => t.replace('image/', '')).join(' · ')} {'·'} up to {fmtBytes(config.stations.upload.max_bytes)}
            </span>
          </label>

          {error && (
            <p className="notice attention" role="alert" data-testid="upload-error">
              {error}
            </p>
          )}

          {picked && (
            <pre className="receipt" aria-label="Journey receipt" data-testid="receipt">
              <span className="r-head">
                {picked.name} {'·'} {fmtBytes(picked.size)}
              </span>
              {'\n'}
              {rows.map((r) => (
                <span key={r.stage} className={`r-row${r.done ? '' : ' pending'}${r.attention ? ' attention' : ''}`} data-stage={r.stage} data-done={r.done}>
                  {r.at !== null ? fmtOffset(r.at).padStart(8) : '    …   '} {r.name.padEnd(9)} {r.text}
                  {'\n'}
                </span>
              ))}
              {phase === 'requesting' && <span className="r-row pending">requesting a presigned POST{'\n'}</span>}
              {phase === 'uploading' && <span className="r-row pending">sending to S3{'\n'}</span>}
            </pre>
          )}

          {picked && image && <BeforeAfter picked={picked} image={image} cdnBase={config.cdn_base} />}
        </section>

        <aside className="share" aria-label="Share this page">
          <h2 className="label">Audience upload</h2>
          <QrCode text={pageUrl} />
          <p className="num small break" data-testid="qr-url">
            {pageUrl}
          </p>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (RUN_ID.test(runDraft)) setParams({ run: runDraft });
            }}
          >
            <label htmlFor="upload-run" className="label">
              run_id for uploads from this page
            </label>
            <div className="inline">
              <input id="upload-run" className="num" value={runDraft} onChange={(e) => setRunDraft(e.target.value.trim())} spellCheck={false} />
              <button type="submit" disabled={!RUN_ID.test(runDraft) || runDraft === runParam}>
                Set
              </button>
            </div>
            {!RUN_ID.test(runDraft) && <p className="small attention">3 to 40 characters: a-z, 0-9, hyphen.</p>}
          </form>
        </aside>
      </div>
    </>
  );
}

function BeforeAfter({ picked, image, cdnBase }: { picked: Picked; image: ImageState; cdnBase: string }) {
  const item = image.ledger;
  const md = item?.outputs?.['md.webp'];
  const src = item ? thumbUrl(item, cdnBase) : null;
  const hadGps = item?.had_gps;
  const ratio = md ? pctDelta(picked.size, md.bytes) : null;
  return (
    <section className="before-after" aria-label="Original and thumbnail" data-testid="before-after">
      <figure>
        <img src={picked.url} alt="Your original" />
        <figcaption className="num">
          original {'·'} {picked.w && picked.h ? `${picked.w} × ${picked.h} px · ` : ''}
          {fmtBytes(picked.size)}
        </figcaption>
      </figure>
      <figure>
        {src ? <img src={src} alt="Generated thumbnail md.webp" data-testid="thumb" /> : <div className="ph">{image.status === 'REJECTED' ? 'no thumbnail' : 'thumbnail not written yet'}</div>}
        <figcaption className="num">
          md.webp {'·'} {md ? `${md.w} × ${md.h} px · ${fmtBytes(md.bytes)}` : '–'}
          {ratio !== null && ` · ${ratio < 0 ? '−' : '+'}${fmtPct(Math.abs(ratio))}`}
        </figcaption>
      </figure>
      {hadGps !== undefined && (
        <p className="gps num" data-testid="gps-line">
          Location data in original: {hadGps ? 'yes' : 'no'} {'·'} in thumbnails: removed
        </p>
      )}
    </section>
  );
}
