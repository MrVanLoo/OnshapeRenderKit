import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vitest/config';
import { boothWood } from './scripts/wood-plugin.js';

const repo = resolve(dirname(fileURLToPath(import.meta.url)), '..');

export default defineConfig({
  // Tests run like a build without fetched assets: no embedded wood maps, flat tints.
  plugins: [boothWood(repo, { embed: false })],
  test: {
    environment: 'node',
    include: ['src/**/*.test.ts'],
  },
});
