// Writes the SYNTHETIC fixture stand-ins (shared/glb/tools/synth.py --standins) before the e2e run,
// so no GLB goes into git. They stand in for Bill's RK-02, RK-04, RK-05 and RK-06 exports until
// those exist (booth/README.md, "Acceptance tests"). Needs uv, as the Python tests do.
import { execFileSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, '..', '..');

/** Where the stand-ins go. Gitignored. */
export const STANDINS_DIR = join(here, '.standins');

export interface StandinPart {
  readonly name: string;
  readonly colors: readonly string[];
  readonly alpha: number;
  readonly triangles: number;
  /** RK-02 only: the palette color this swatch was written in. */
  readonly palette?: { key: string; family: string; tint: string | null; level: string | null };
}

export interface StandinFile {
  readonly file: string;
  readonly standsInFor: string;
  readonly triangles: number;
  readonly parts: readonly StandinPart[];
}

export interface StandinManifest {
  readonly synthetic: true;
  readonly files: Readonly<Record<string, StandinFile>>;
}

export function readStandins(): StandinManifest {
  return JSON.parse(readFileSync(join(STANDINS_DIR, 'standins.json'), 'utf8')) as StandinManifest;
}

export default function globalSetup(): void {
  const args = ['run', '--project', join(root, 'render-queue'), 'python', join(root, 'shared', 'glb', 'tools', 'synth.py'), '--standins', STANDINS_DIR];
  try {
    execFileSync('uv', args, { cwd: root, stdio: 'inherit' });
  } catch (e) {
    throw new Error(`Couldn't write the fixture stand-ins with \`uv ${args.join(' ')}\`. The e2e tests need uv (https://docs.astral.sh/uv/). ${String(e)}`);
  }
}
