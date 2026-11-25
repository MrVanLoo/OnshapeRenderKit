// Size and round-trip error of the Ultra HDR environments, per HDRI and encoder setting.
//   node --experimental-strip-types scripts/ultrahdr-report.ts [assets dir]
// The default dir is assets-cache/booth/ (BOOTH_ASSETS_DIR also works).
import { existsSync, readFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { compareHdr, decodeUltraHdr, encodeUltraHdr, readHdr } from './ultrahdr.ts';

const here = dirname(fileURLToPath(import.meta.url));
const dir = resolve(process.argv[2] ?? process.env.BOOTH_ASSETS_DIR ?? join(here, '..', '..', 'assets-cache', 'booth'));
const ids = ['hdri_studio_soft', 'hdri_studio_dark', 'hdri_workshop', 'hdri_outdoor_overcast'];
const pct = (v: number): string => `${(v * 100).toFixed(2)}%`;

for (const id of ids) {
  const file = join(dir, `${id}.hdr`);
  if (!existsSync(file)) {
    console.log(`${id}: missing`);
    continue;
  }
  const raw = readFileSync(file);
  const img = readHdr(raw);
  for (const gainScale of [1] as const) {
    for (const q of [85, 92, 95, 98]) {
      const t = performance.now();
      const enc = encodeUltraHdr(img, { gainScale, sdrQuality: q, gainQuality: q });
      const ms = performance.now() - t;
      const s = compareHdr(img, decodeUltraHdr(enc.bytes));
      console.log(
        `${id} gain/${gainScale} q${q}: ${(raw.length / 1e6).toFixed(2)} MB -> ${(enc.bytes.length / 1e6).toFixed(3)} MB in ${ms.toFixed(0)} ms;` +
          ` pixel error median ${pct(s.medianRelError)}, p99 ${pct(s.p99RelError)}; mean luminance ${pct(s.meanLuminanceError)};` +
          ` floor irradiance ${pct(s.floorIrradianceError)}; peak ${enc.peak.toFixed(0)}`,
      );
    }
  }
}
