// WCAG 2.1 AA checks: axe-core scans in both color schemes, before and after loading a GLB, plus
// keyboard reachability, the live regions and reduced motion. None of this needs the GPU (no
// render is started), so it runs on CI like the rest. VoiceOver still needs a human (README,
// "Accessibility").
import AxeBuilder from '@axe-core/playwright';
import { expect, test, type Page } from '@playwright/test';
import { smokeModel } from './make-glb';

const TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'];

async function open(page: Page): Promise<string[]> {
  const pageErrors: string[] = [];
  page.on('pageerror', (e) => pageErrors.push(String(e)));
  const url = test.info().project.use.baseURL;
  if (!url) throw new Error('project has no baseURL');
  await page.goto(url);
  await page.waitForLoadState('load');
  return pageErrors;
}

async function loadModel(page: Page): Promise<void> {
  const glb = await smokeModel();
  await page.getByTestId('file-input').setInputFiles({ name: 'smoke.glb', mimeType: 'model/gltf-binary', buffer: Buffer.from(glb) });
  await expect(page.getByTestId('part-row')).toHaveCount(4);
}

/** Runs axe and fails on serious or critical violations; attaches the full result either way. */
async function scan(page: Page, label: string): Promise<void> {
  const result = await new AxeBuilder({ page }).withTags(TAGS).analyze();
  await test.info().attach(`axe-${label}.json`, { body: JSON.stringify(result.violations, null, 2), contentType: 'application/json' });
  const summary = result.violations.map((v) => `${v.id}/${v.impact ?? '?'}×${v.nodes.length}`).join(', ') || 'none';
  console.log(`axe ${test.info().project.name} ${label}: ${result.passes.length} rules pass; violations: ${summary}`);
  const bad = result.violations
    .filter((v) => v.impact === 'serious' || v.impact === 'critical')
    .map((v) => `${v.id} (${v.impact}): ${v.help}\n${v.nodes.map((n) => `    ${n.target.join(' ')}: ${n.failureSummary ?? ''}`).join('\n')}`);
  expect(bad, `axe ${label}`).toEqual([]);
}

for (const scheme of ['light', 'dark'] as const) {
  test(`axe: no serious or critical violations (${scheme})`, async ({ page }) => {
    await page.emulateMedia({ colorScheme: scheme });
    const errors = await open(page);
    await scan(page, `${scheme}-empty`);

    // The controls that only show up with options on: aperture, focus note, transparent note.
    // Set before loading: once a model is in, CI's software WebGL keeps Chromium too busy
    // previewing to answer clicks and menus in time (see the DoF test in features.spec.ts).
    await page.getByTestId('dof').check();
    await expect(page.getByTestId('fstop')).toBeVisible();
    await page.getByTestId('background').selectOption('transparent');
    await expect(page.getByTestId('transparent-note')).toBeVisible();
    await scan(page, `${scheme}-options`);

    await loadModel(page);
    await scan(page, `${scheme}-model`);
    expect(errors).toEqual([]);
  });
}

/** Tabs from the top of the page and returns each stop as "tag:name". */
async function tabStops(page: Page, n: number): Promise<string[]> {
  const stops: string[] = [];
  for (let i = 0; i < n; i++) {
    await page.keyboard.press('Tab');
    stops.push(
      await page.evaluate(() => {
        const el = document.activeElement as HTMLElement | null;
        if (!el) return '';
        const name = el.getAttribute('aria-label') ?? (el.closest('label')?.textContent ?? el.textContent ?? '').trim();
        return `${el.tagName.toLowerCase()}:${name}`;
      }),
    );
  }
  return stops;
}

const outline = (page: Page, selector: string): Promise<string> =>
  page.locator(selector).first().evaluate((el) => getComputedStyle(el).outlineStyle);

test('keyboard: open, the drop-zone button and the canvas are reachable in order, with a focus ring', async ({ page, browserName }) => {
  const errors = await open(page);
  if (browserName === 'webkit') {
    // WebKit, like Safari by default, tabs only to text fields, selects and tabindex elements;
    // buttons and the file input need Option-Tab or Safari's "Press Tab to highlight each item"
    // (README, "Accessibility"). Check each stop takes focus instead of walking the Tab order.
    for (const el of [page.getByTestId('file-input'), page.getByRole('button', { name: 'Choose a file…' }), page.getByTestId('canvas')]) {
      await el.focus();
      await expect(el).toBeFocused();
    }
    await page.getByTestId('file-input').focus();
  } else {
    const stops = await tabStops(page, 6);
    const at = (re: RegExp): number => stops.findIndex((s) => re.test(s));
    const msg = stops.join(' | ');
    expect(at(/^input:Open GLB or setup/), msg).toBe(0);
    expect(at(/^button:Choose a file/), msg).toBeGreaterThan(0);
    expect(at(/^canvas:Render preview/), msg).toBeGreaterThan(at(/^button:Choose a file/));
    await page.getByTestId('file-input').focus();
  }
  // The file input is visually hidden; its label draws the ring.
  expect(await outline(page, 'label.button')).not.toBe('none');

  // Arrow keys orbit: the view becomes custom, so no view preset stays pressed.
  const view = page.getByRole('group', { name: 'View' });
  await expect(view.getByRole('button', { pressed: true })).toHaveCount(1);
  await page.getByTestId('canvas').focus();
  await page.keyboard.press('ArrowLeft');
  await expect(view.getByRole('button', { pressed: true })).toHaveCount(0);
  expect(errors).toEqual([]);
});

test('labels: every control has an accessible name; the parts table has headers', async ({ page }) => {
  const errors = await open(page);
  // Options before the model, as in the axe test above.
  await page.getByTestId('dof').check();
  await loadModel(page);
  // A select's name includes its value ("Aperture f/2.8"), so match the start.
  await expect(page.getByLabel(/^Aperture/)).toHaveAttribute('data-testid', 'fstop');
  await expect(page.getByLabel(/^Environment/)).toHaveAttribute('data-testid', 'environment');
  await expect(page.getByLabel(/^Background/)).toHaveAttribute('data-testid', 'background');
  await expect(page.getByLabel(/^Depth of field/)).toHaveAttribute('data-testid', 'dof');
  await expect(page.getByLabel('Open GLB or setup…')).toHaveAttribute('data-testid', 'file-input');
  await expect(page.getByLabel('Render progress')).toBeVisible();

  const table = page.getByTestId('part-list');
  await expect(table.getByRole('columnheader')).toHaveText(['Part', 'Material', 'Why', 'Override']);
  await expect(table.getByRole('rowheader')).toHaveCount(4);
  await expect(page.getByLabel('Tint for Base plate')).toBeVisible();

  // No control without a name (axe checks this too; this names the culprit directly).
  const unnamed = await page.evaluate(() =>
    [...document.querySelectorAll<HTMLElement>('input, select, button, textarea, canvas[tabindex]')]
      .filter((el) => {
        const labelled = el.getAttribute('aria-label') || el.getAttribute('aria-labelledby') || (el as HTMLInputElement).labels?.length;
        return !labelled && !(el.tagName === 'BUTTON' && el.textContent?.trim());
      })
      .map((el) => el.outerHTML.slice(0, 120)),
  );
  expect(unnamed).toEqual([]);
  expect(errors).toEqual([]);
});

test('live regions: errors are alerts, notes are polite, the sample counter is silent', async ({ page }) => {
  const errors = await open(page);
  await page.getByTestId('file-input').setInputFiles({ name: 'notes.txt', mimeType: 'text/plain', buffer: Buffer.from('hi') });
  await expect(page.getByRole('alert')).toContainText('Drop a .glb file');

  await loadModel(page);
  const live = await page.evaluate(() => {
    const inLive = (sel: string): boolean => !!document.querySelector(sel)?.closest('[role=status], [role=alert], [aria-live]');
    return { samples: inLive('[data-testid=samples]'), progress: inLive('progress'), announce: inLive('[data-testid=render-announcement]') };
  });
  expect(live).toEqual({ samples: false, progress: false, announce: true });
  // Nothing to announce while previewing; the text changes only when a render starts or ends.
  await expect(page.getByTestId('render-announcement')).toHaveText('');
  expect(errors).toEqual([]);
});

test('reduced motion: nothing animates', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await open(page);
  await loadModel(page);
  expect(await page.evaluate(() => document.getAnimations().length)).toBe(0);
});
