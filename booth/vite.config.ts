import { createHash } from 'node:crypto';
import { existsSync, readFileSync, renameSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig, type Plugin } from 'vite';
import { viteSingleFile } from 'vite-plugin-singlefile';
import { encodeUltraHdr, readHdr } from './scripts/ultrahdr.js';
import { boothWood } from './scripts/wood-plugin.js';

const here = dirname(fileURLToPath(import.meta.url));
const repo = resolve(here, '..');
const pkg = JSON.parse(readFileSync(join(here, 'package.json'), 'utf8')) as { version: string };

// ---------------------------------------------------------------------------------------------
// HDRIs. fetch_assets.py writes them to assets-cache/booth/<asset id>.<format>. They're embedded
// in the bundle because CSP connect-src 'none' blocks fetch() of any URL, same-origin included.
// Missing files are fine: the booth falls back to a neutral environment.
//
// By default each .hdr is re-encoded as an Ultra HDR JPEG (scripts/ultrahdr.ts), about a sixth
// of the size. BOOTH_HDRI_FORMAT=hdr embeds the .hdr files as they are, the fallback if Ultra HDR
// ever decodes wrong in a browser.
// ---------------------------------------------------------------------------------------------
const HDRI_ID = 'virtual:booth-hdri';

function boothAssets(): Plugin {
  const dir = process.env.BOOTH_ASSETS_DIR ? resolve(process.env.BOOTH_ASSETS_DIR) : join(repo, 'assets-cache', 'booth');
  const embed = process.env.BOOTH_EMBED_HDRI !== '0';
  const encoding = process.env.BOOTH_HDRI_FORMAT ?? 'ultrahdr';
  if (encoding !== 'ultrahdr' && encoding !== 'hdr') throw new Error(`BOOTH_HDRI_FORMAT must be "ultrahdr" or "hdr", not "${encoding}"`);
  const quality = Number(process.env.BOOTH_UHDR_QUALITY ?? 95);
  return {
    name: 'renderkit-booth-assets',
    resolveId: (id) => (id === HDRI_ID ? `\0${HDRI_ID}` : null),
    load(id) {
      if (id !== `\0${HDRI_ID}`) return null;
      const envs = JSON.parse(readFileSync(join(repo, 'shared/presets/environments.json'), 'utf8')) as { environments: Array<{ hdri: string }> };
      const manifest = JSON.parse(readFileSync(join(repo, 'shared/assets/manifest.json'), 'utf8')) as {
        assets: Array<{ id: string; variants?: { booth?: { format: string } } }>;
      };
      const out: Record<string, { format: string; base64: string }> = {};
      for (const assetId of new Set(envs.environments.map((e) => e.hdri))) {
        const format = manifest.assets.find((a) => a.id === assetId)?.variants?.booth?.format;
        if (!format) continue;
        const file = join(dir, `${assetId}.${format}`);
        // Only watch files that exist: in dev a watched file becomes an import of this module.
        if (embed && existsSync(file)) {
          this.addWatchFile(file);
          const raw = readFileSync(file);
          if (format === 'hdr' && encoding === 'ultrahdr') {
            const { bytes } = encodeUltraHdr(readHdr(raw), { sdrQuality: quality, gainQuality: quality });
            out[assetId] = { format: 'ultrahdr', base64: Buffer.from(bytes).toString('base64') };
          } else {
            out[assetId] = { format, base64: raw.toString('base64') };
          }
        }
      }
      const found = Object.entries(out).map(([id, a]) => `${id} (${a.format}, ${((a.base64.length * 3) / 4 / 1e6).toFixed(2)} MB)`);
      this.info?.(`HDRIs embedded: ${found.length ? found.join(', ') : 'none (neutral fallback)'}`);
      return `export const HDRI_ASSETS = ${JSON.stringify(out)};`;
    },
  };
}

// ---------------------------------------------------------------------------------------------
// Content-Security-Policy. connect-src 'none' makes "no network after load" something the
// browser enforces. Dev needs a websocket for HMR and inline <style> tags for CSS, so dev gets a
// relaxed policy and builds get the strict one.
// ---------------------------------------------------------------------------------------------
const STRICT = {
  'default-src': ["'none'"],
  'script-src': ["'self'"],
  'style-src': ["'self'"],
  'img-src': ["'self'", 'blob:', 'data:'],
  'font-src': ["'self'"],
  'connect-src': ["'none'"],
  // The WebGPU tracer builds BVHs in workers started from blob: URLs (src/render/bvh-worker.ts).
  'worker-src': ['blob:'],
  'object-src': ["'none'"],
  'base-uri': ["'none'"],
  'form-action': ["'none'"],
};
type Policy = Record<string, string[]>;

const policyText = (p: Policy): string =>
  Object.entries(p)
    .map(([k, v]) => `${k} ${v.join(' ')}`)
    .join('; ');
const cspMeta = (p: Policy): string => `<meta http-equiv="Content-Security-Policy" content="${policyText(p)}" />`;

function csp(mode: 'dev' | 'build' | 'single'): Plugin {
  return {
    name: 'renderkit-csp',
    transformIndexHtml: {
      order: 'pre',
      handler(html) {
        let policy: Policy = STRICT;
        // BOOTH_DEV_STRICT_CSP=1 keeps the build policy in dev, to see what it breaks.
        if (mode === 'dev' && process.env.BOOTH_DEV_STRICT_CSP !== '1') {
          policy = { ...STRICT, 'style-src': ["'self'", "'unsafe-inline'"], 'connect-src': ["'self'", 'ws:', 'wss:'] };
        }
        // The single-file build gets hashes for its inline script and style after bundling.
        return html.replace('%BOOTH_CSP%', mode === 'single' ? '%BOOTH_CSP_SINGLE%' : cspMeta(policy));
      },
    },
  };
}

/** After the single-file build: hash inline scripts and styles into the CSP, rename to booth.html. */
function singleFinish(outDir: string): Plugin {
  return {
    name: 'renderkit-single-finish',
    apply: 'build',
    enforce: 'post',
    closeBundle() {
      const from = join(outDir, 'index.html');
      let html = readFileSync(from, 'utf8');
      const hashes = (tag: string): string[] =>
        [...html.matchAll(new RegExp(`<${tag}\\b[^>]*>([\\s\\S]*?)</${tag}>`, 'g'))]
          .map((m) => m[1] ?? '')
          .filter((body) => body.length > 0)
          .map((body) => `'sha256-${createHash('sha256').update(body, 'utf8').digest('base64')}'`);
      const policy: Policy = { ...STRICT, 'script-src': hashes('script'), 'style-src': hashes('style') };
      if (policy['script-src']?.length === 0) policy['script-src'] = ["'none'"];
      if (policy['style-src']?.length === 0) policy['style-src'] = ["'none'"];
      html = html.replace('%BOOTH_CSP_SINGLE%', cspMeta(policy));
      writeFileSync(from, html);
      renameSync(from, join(outDir, 'booth.html'));
    },
  };
}

export default defineConfig(({ command, mode }) => {
  const single = mode === 'single';
  const outDir = single ? 'dist-single' : 'dist';
  return {
    base: './',
    define: { __BOOTH_VERSION__: JSON.stringify(pkg.version) },
    plugins: [
      boothAssets(),
      boothWood(repo), // wood maps from the texture zips (shared/materials/WOOD.md)
      csp(command === 'serve' ? 'dev' : single ? 'single' : 'build'),
      ...(single ? [viteSingleFile(), singleFinish(join(here, outDir))] : []),
    ],
    server: { fs: { allow: [repo] } },
    build: {
      outDir,
      emptyOutDir: true,
      // No modulepreload polyfill: it would be an inline script, and the booth targets current
      // Safari and Chrome only.
      modulePreload: { polyfill: false },
      target: 'es2022',
      chunkSizeWarningLimit: 4000,
    },
  };
});
