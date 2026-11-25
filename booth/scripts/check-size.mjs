// Fails when dist-single/booth.html is over the plan's 15 MB limit (docs/plan.md, "Single-file
// build"), or when it would make network requests: every <script> and stylesheet must be inline.
import { readFileSync, statSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const LIMIT = 15 * 1024 * 1024;
const file = process.argv[2] ?? join(dirname(fileURLToPath(import.meta.url)), '..', 'dist-single', 'booth.html');

let size;
try {
  size = statSync(file).size;
} catch {
  console.error(`check-size: ${file} not found. Run pnpm -C booth build:single first.`);
  process.exit(1);
}

const html = readFileSync(file, 'utf8');
const problems = [];
if (size > LIMIT) problems.push(`${(size / 1048576).toFixed(2)} MB is over the 15 MB limit`);
if (/<script\b[^>]*\bsrc=/i.test(html)) problems.push('has an external <script src>');
if (/<link\b[^>]*rel=["']?(stylesheet|modulepreload)/i.test(html)) problems.push('has an external stylesheet or modulepreload link');
if (!/http-equiv="Content-Security-Policy"[^>]*connect-src 'none'/.test(html)) problems.push("has no CSP meta tag with connect-src 'none'");

const mb = (size / 1048576).toFixed(2);
if (problems.length > 0) {
  console.error(`check-size: ${file} (${mb} MB) ${problems.join('; ')}`);
  process.exit(1);
}
console.log(`check-size: ${file} is ${mb} MB of 15 MB, fully inline, CSP connect-src 'none'.`);
