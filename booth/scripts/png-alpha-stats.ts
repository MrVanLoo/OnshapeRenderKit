// Alpha statistics of a saved PNG, and a preview over a checkerboard (for looking at transparent
// renders):  node --experimental-strip-types scripts/png-alpha-stats.ts in.png [preview.png]
import { readFileSync, writeFileSync } from 'node:fs';
import { deflateSync, inflateSync } from 'node:zlib';
import { decodePng } from '../src/png/png-decode.ts';
import { crc32 } from '../src/png/png-text.ts';

const [file, preview] = process.argv.slice(2);
if (!file) throw new Error('usage: png-alpha-stats.ts in.png [preview.png]');
const png = decodePng(new Uint8Array(readFileSync(file)), (z) => new Uint8Array(inflateSync(z)));
const { width: w, height: h, rgba } = png;
const hist = new Uint32Array(256);
for (let i = 3; i < rgba.length; i += 4) hist[rgba[i] ?? 0]!++;
const n = w * h;
const bands = [0, 1, 8, 32, 64, 128, 192, 255, 256];
const out: string[] = [];
for (let b = 0; b < bands.length - 1; b++) {
  let c = 0;
  for (let a = bands[b]!; a < bands[b + 1]!; a++) c += hist[a]!;
  out.push(`alpha ${bands[b]}-${bands[b + 1]! - 1}: ${((c / n) * 100).toFixed(2)}%`);
}
console.log(`${file}: ${w}x${h}`);
console.log(out.join('\n'));
// Alpha along the bottom row and the left column, every 1/8.
const row = (y: number): string => Array.from({ length: 9 }, (_, k) => rgba[(y * w + Math.min(w - 1, Math.round((k * w) / 8))) * 4 + 3]).join(' ');
console.log(`top row: ${row(0)}\nmiddle row: ${row(Math.floor(h / 2))}\nbottom row: ${row(h - 1)}`);

if (preview) {
  const raw = new Uint8Array(h * (w * 3 + 1));
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      const i = (y * w + x) * 4;
      const a = (rgba[i + 3] ?? 0) / 255;
      const bg = ((x >> 4) + (y >> 4)) % 2 ? 230 : 180;
      for (let c = 0; c < 3; c++) raw[y * (w * 3 + 1) + 1 + x * 3 + c] = Math.round((rgba[i + c] ?? 0) * a + bg * (1 - a));
    }
  }
  const chunk = (type: string, data: Uint8Array): Uint8Array => {
    const o = new Uint8Array(12 + data.length);
    const v = new DataView(o.buffer);
    v.setUint32(0, data.length);
    for (let i = 0; i < 4; i++) o[4 + i] = type.charCodeAt(i);
    o.set(data, 8);
    v.setUint32(8 + data.length, crc32(o, 4, 8 + data.length));
    return o;
  };
  const ihdr = new Uint8Array(13);
  new DataView(ihdr.buffer).setUint32(0, w);
  new DataView(ihdr.buffer).setUint32(4, h);
  ihdr.set([8, 2, 0, 0, 0], 8);
  const parts = [new Uint8Array([137, 80, 78, 71, 13, 10, 26, 10]), chunk('IHDR', ihdr), chunk('IDAT', new Uint8Array(deflateSync(raw))), chunk('IEND', new Uint8Array(0))];
  writeFileSync(preview, Buffer.concat(parts));
}
