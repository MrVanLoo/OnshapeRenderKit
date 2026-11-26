import { renameSync, existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { resolve } from 'node:path';
import type { Plugin } from 'vite';
import { defineConfig } from 'vitest/config';
import { viteSingleFile } from 'vite-plugin-singlefile';

const here = fileURLToPath(new URL('.', import.meta.url));
const repoRoot = resolve(here, '../..');

// The single-file build writes dist-single/index.html; Bill copies one file named s8.html.
function renameSingle(outDir: string): Plugin {
  return {
    name: 's8-rename-single',
    apply: 'build',
    closeBundle() {
      const from = resolve(outDir, 'index.html');
      if (existsSync(from)) renameSync(from, resolve(outDir, 's8.html'));
    },
  };
}

// The dev server's hot reload needs a websocket; built pages keep connect-src to blob:/data:.
const devCsp: Plugin = {
  name: 's8-dev-csp',
  apply: 'serve',
  transformIndexHtml(html) {
    return html.replace('connect-src blob: data:', "connect-src 'self' ws: blob: data:");
  },
};

export default defineConfig(({ mode }) => {
  const single = mode === 'single';
  const outDir = resolve(here, single ? 'dist-single' : 'dist');
  return {
    base: './',
    // materials.json and the presets live in ../../shared and are imported directly.
    server: { fs: { allow: [repoRoot] } },
    build: {
      outDir,
      emptyOutDir: true,
      target: 'es2022',
      chunkSizeWarningLimit: 4000,
      assetsInlineLimit: single ? 100_000_000 : 4096,
      // the polyfill fetch()es module preloads, which the CSP forbids
      modulePreload: { polyfill: false },
      rollupOptions: {
        onwarn(warning, warn) {
          // three-mesh-bvh 0.9.18's webgpu/index.js re-exports two different closestPointToTriangle
          // functions. Nothing here imports that name (the library's own modules import it from its
          // file directly), so the bundler dropping it from the index is harmless. Gone with 0.10.
          if (warning.code === 'NAMESPACE_CONFLICT' && /three-mesh-bvh/.test(warning.message)) return;
          warn(warning);
        },
      },
    },
    plugins: single ? [devCsp, viteSingleFile(), renameSingle(outDir)] : [devCsp],
    test: {
      include: ['src/**/*.test.ts'],
      environment: 'node',
    },
  };
});
