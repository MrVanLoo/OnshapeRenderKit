// Build-time wood textures for the booth (shared/materials/WOOD.md, "Where the maps come from").
//
// fetch_assets.py writes ambientCG's 1K zips to assets-cache/booth/<asset id>.zip. The booth
// can't fetch anything at run time (CSP connect-src 'none'), so this plugin reads the three maps
// the manifest names (Color, Roughness, NormalGL JPGs) straight out of each zip, downscales them,
// and serves them as base64 from the `virtual:booth-wood` module. Only those three entries are
// ever read; the bundled .blend (which can carry Python) and the rest of the zip are skipped.
//
// The zip reader handles the plain zips ambientCG publishes: stored or deflated entries, no
// ZIP64, no encryption. Anything else is refused and that texture stays flat.
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { crc32, inflateRawSync } from 'node:zlib';
import type { Plugin } from 'vite';

export const WOOD_ID = 'virtual:booth-wood';

type Role = 'color' | 'roughness' | 'normal';
const ROLES: readonly Role[] = ['color', 'roughness', 'normal'];

interface ManifestTexture {
  id: string;
  kind: string;
  maps?: Record<Role, string>;
  variants?: { booth?: { format: string } };
}

export interface ZipEntry {
  readonly name: string;
  readonly method: number;
  readonly crc: number;
  readonly compressedSize: number;
  readonly size: number;
  readonly localOffset: number;
}

/** Central directory of a zip file. */
export function zipEntries(zip: Buffer): ZipEntry[] {
  // End of central directory: signature 0x06054b50, within the last 22 + 65535 bytes.
  let eocd = -1;
  for (let i = zip.length - 22; i >= Math.max(0, zip.length - 22 - 0xffff); i--) {
    if (zip.readUInt32LE(i) === 0x06054b50) {
      eocd = i;
      break;
    }
  }
  if (eocd < 0) throw new Error('not a zip (no end of central directory)');
  const count = zip.readUInt16LE(eocd + 10);
  let p = zip.readUInt32LE(eocd + 16);
  if (count === 0xffff || p === 0xffffffff) throw new Error('ZIP64 is not supported');
  const out: ZipEntry[] = [];
  for (let i = 0; i < count; i++) {
    if (zip.readUInt32LE(p) !== 0x02014b50) throw new Error('bad central directory entry');
    const flags = zip.readUInt16LE(p + 8);
    const nameLen = zip.readUInt16LE(p + 28);
    const extraLen = zip.readUInt16LE(p + 30);
    const commentLen = zip.readUInt16LE(p + 32);
    const entry: ZipEntry = {
      name: zip.toString('utf8', p + 46, p + 46 + nameLen),
      method: zip.readUInt16LE(p + 10),
      crc: zip.readUInt32LE(p + 16),
      compressedSize: zip.readUInt32LE(p + 20),
      size: zip.readUInt32LE(p + 24),
      localOffset: zip.readUInt32LE(p + 42),
    };
    if (flags & 1) throw new Error(`${entry.name} is encrypted`);
    out.push(entry);
    p += 46 + nameLen + extraLen + commentLen;
  }
  return out;
}

/** One entry's bytes, CRC-checked. */
export function zipRead(zip: Buffer, e: ZipEntry): Buffer {
  const lh = e.localOffset;
  if (zip.readUInt32LE(lh) !== 0x04034b50) throw new Error(`bad local header for ${e.name}`);
  const start = lh + 30 + zip.readUInt16LE(lh + 26) + zip.readUInt16LE(lh + 28);
  const raw = zip.subarray(start, start + e.compressedSize);
  let data: Buffer;
  if (e.method === 0) data = Buffer.from(raw);
  else if (e.method === 8) data = inflateRawSync(raw, { maxOutputLength: Math.max(e.size, 1) });
  else throw new Error(`${e.name}: compression method ${e.method} is not supported`);
  if (data.length !== e.size || crc32(data) >>> 0 !== e.crc >>> 0) throw new Error(`${e.name}: size or CRC mismatch`);
  return data;
}

/** The entry for one map: a top-level `<anything>_<map>.jpg`, nothing else. */
export function findMap(entries: readonly ZipEntry[], map: string): ZipEntry | undefined {
  const suffix = `_${map}.jpg`;
  return entries.find((e) => !e.name.includes('/') && e.name.endsWith(suffix));
}

function hasSips(): boolean {
  if (process.platform !== 'darwin') return false;
  try {
    execFileSync('/usr/bin/sips', ['--help'], { stdio: 'ignore' });
    return true;
  } catch {
    return false;
  }
}

/** Downscale a JPEG so its longer side is at most `max` px, with macOS sips. Cached by content. */
function downscale(jpg: Buffer, max: number, quality: number, cacheDir: string): Buffer {
  const key = createHash('sha256').update(jpg).update(`|${max}|${quality}`).digest('hex').slice(0, 24);
  const out = join(cacheDir, `${key}.jpg`);
  if (existsSync(out)) return readFileSync(out);
  mkdirSync(cacheDir, { recursive: true });
  const src = join(cacheDir, `${key}.src.jpg`);
  writeFileSync(src, jpg);
  execFileSync('/usr/bin/sips', ['-Z', String(max), '-s', 'format', 'jpeg', '-s', 'formatOptions', String(quality), src, '--out', out], { stdio: 'ignore' });
  return readFileSync(out);
}

export interface WoodPluginOptions {
  /** Folder with <asset id>.zip. Default assets-cache/booth/ (BOOTH_ASSETS_DIR overrides). */
  readonly dir?: string;
  /** false: embed nothing (tests). Default: BOOTH_EMBED_WOOD !== '0'. */
  readonly embed?: boolean;
  /** Longest side in px; 0 keeps the 1K originals. Default BOOTH_WOOD_SIZE or 1024 (Bill, 2026-11-25; the 1K originals are about 18 MB). */
  readonly maxSize?: number;
  /** JPEG quality for the downscaled maps. Default BOOTH_WOOD_QUALITY or 80. */
  readonly quality?: number;
  /** Embed normal maps. Default: BOOTH_WOOD_NORMALS !== '0'. */
  readonly normals?: boolean;
}

export function boothWood(repo: string, opts: WoodPluginOptions = {}): Plugin {
  const env = process.env;
  const dir = opts.dir ?? (env.BOOTH_ASSETS_DIR ? resolve(env.BOOTH_ASSETS_DIR) : join(repo, 'assets-cache', 'booth'));
  const embed = opts.embed ?? env.BOOTH_EMBED_WOOD !== '0';
  const maxSize = opts.maxSize ?? Number(env.BOOTH_WOOD_SIZE ?? 1024);
  const quality = opts.quality ?? Number(env.BOOTH_WOOD_QUALITY ?? 80);
  const normals = opts.normals ?? env.BOOTH_WOOD_NORMALS !== '0';
  const cacheDir = join(repo, 'booth', 'node_modules', '.cache', 'renderkit-wood');
  return {
    name: 'renderkit-booth-wood',
    resolveId: (id) => (id === WOOD_ID ? `\0${WOOD_ID}` : null),
    load(id) {
      if (id !== `\0${WOOD_ID}`) return null;
      const manifest = JSON.parse(readFileSync(join(repo, 'shared/assets/manifest.json'), 'utf8')) as { assets: ManifestTexture[] };
      const out: Record<string, Partial<Record<Role, string>>> = {};
      const sizes: string[] = [];
      const textures = manifest.assets.filter((a) => a.kind === 'texture' && a.variants?.booth?.format === 'zip' && a.maps);
      const files = textures.map((a) => join(dir, `${a.id}.zip`)).filter((f) => existsSync(f));
      let skip: string | null = null;
      if (!embed) skip = 'embedding off';
      else if (files.length === 0) skip = 'no zips in assets-cache/booth';
      else if (maxSize > 0 && !hasSips()) skip = 'no image resizer (macOS sips); set BOOTH_WOOD_SIZE=0 to embed the 1K originals';
      if (skip === null) {
        for (const a of textures) {
          const file = join(dir, `${a.id}.zip`);
          if (!existsSync(file) || !a.maps) continue;
          this.addWatchFile(file);
          try {
            const zip = readFileSync(file);
            const entries = zipEntries(zip);
            const set: Partial<Record<Role, string>> = {};
            let bytes = 0;
            for (const role of ROLES) {
              if (role === 'normal' && !normals) continue;
              const entry = findMap(entries, a.maps[role]);
              if (!entry) throw new Error(`no *_${a.maps[role]}.jpg`);
              let jpg = zipRead(zip, entry);
              if (maxSize > 0) jpg = downscale(jpg, maxSize, quality, cacheDir);
              bytes += jpg.length;
              set[role] = jpg.toString('base64');
            }
            out[a.id] = set;
            sizes.push(`${a.id} ${(bytes / 1024).toFixed(0)} KB`);
          } catch (e) {
            this.warn(`wood texture ${a.id} skipped: ${String(e)}`);
          }
        }
      }
      this.info?.(skip ? `Wood textures embedded: none (${skip}; flat tints)` : `Wood textures embedded at ${maxSize || '1K'} px${normals ? '' : ', no normal maps'}: ${sizes.join(', ')}`);
      return `export const WOOD_MAPS = ${JSON.stringify(out)};`;
    },
  };
}
