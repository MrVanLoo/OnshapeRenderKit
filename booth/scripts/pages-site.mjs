// Assembles the GitHub Pages development site from the two booth builds (.github/workflows/pages.yml).
//
//   node scripts/pages-site.mjs <out dir>
//
// Run it after `pnpm build` and `pnpm build:single`. It writes the same layout as the release zip,
// plus a landing page that links to both:
//
//   <out>/index.html    landing page
//   <out>/dist/         the multi-file build
//   <out>/booth.html    the single-file build
//
// Both builds use relative URLs (vite base './'), so they work under the /OnshapeRenderKit/
// project subpath without a Pages-only base.
import { cpSync, existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const booth = resolve(here, '..');
const outArg = process.argv[2];
if (!outArg) {
  console.error('usage: node scripts/pages-site.mjs <out dir>');
  process.exit(2);
}
const out = resolve(outArg);
const dist = join(booth, 'dist');
const single = join(booth, 'dist-single', 'booth.html');
for (const p of [join(dist, 'index.html'), single]) {
  if (!existsSync(p)) {
    console.error(`pages-site: ${p} is missing. Run pnpm build and pnpm build:single first.`);
    process.exit(1);
  }
}

rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });
cpSync(dist, join(out, 'dist'), { recursive: true });
cpSync(single, join(out, 'booth.html'));

const { version } = JSON.parse(readFileSync(join(booth, 'package.json'), 'utf8'));
const sha = (process.env.GITHUB_SHA ?? '').slice(0, 7);
const built = new Date().toISOString().replace(/\.\d+Z$/, 'Z');
const esc = (s) => s.replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);

// No scripts, no styles, no requests: the strictest policy that still shows a page of links.
writeFileSync(
  join(out, 'index.html'),
  `<!doctype html>
<html lang="en">
  <head>
    <meta charset="UTF-8" />
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; base-uri 'none'; form-action 'none'" />
    <meta name="viewport" content="width=device-width, initial-scale=1.0" />
    <meta name="referrer" content="no-referrer" />
    <meta name="robots" content="noindex" />
    <title>Render Booth (development)</title>
  </head>
  <body>
    <h1>Render Booth: development build</h1>
    <p>Version ${esc(version)}${sha ? `, commit ${esc(sha)}` : ''}, built ${esc(built)}.</p>
    <ul>
      <li><a href="./dist/">Multi-file build (dist/)</a></li>
      <li><a href="./booth.html">Single-file build (booth.html)</a></li>
    </ul>
    <p>
      For development only. This build has no HDRIs or wood textures (neutral environment, flat wood
      tints). Students use the booth on billvanloo.com.
    </p>
  </body>
</html>
`,
);
console.log(`pages-site: wrote ${out} (index.html, dist/, booth.html)`);
