import type { JSX } from 'preact';
import { LIBRARY } from '../generated/materials';
import { choiceLabel, family as getFamily, normalizeChoice, sameChoice, type MaterialChoice } from '../materials/library';
import { SOURCE_LABELS, effectiveChoice, partColors, type Effective, type Overrides, type PartInfo } from '../model/parts';

interface Props {
  readonly parts: readonly PartInfo[];
  readonly overrides: Overrides;
  readonly onOverride: (part: PartInfo, choice: MaterialChoice | null) => void;
  readonly onColorOverride: (color: string, choice: MaterialChoice) => void;
}

function partEffective(part: PartInfo, overrides: Overrides): { first: Effective; mixed: boolean } {
  const all = part.primitives.map((p) => effectiveChoice(part, p, overrides));
  const first = all[0] ?? { choice: { family: LIBRARY.fallback.family, tint: null, level: null }, source: 'fallback' as const };
  const mixed = all.some((e) => !sameChoice(e.choice, first.choice) || e.source !== first.source);
  return { first, mixed };
}

export function PartList({ parts, overrides, onOverride, onColorOverride }: Props): JSX.Element {
  return (
    <table class="parts" data-testid="part-list">
      <caption class="visually-hidden">Each part, the material the booth chose, why, and controls to override it</caption>
      <thead>
        <tr>
          <th scope="col">Part</th>
          <th scope="col">Material</th>
          <th scope="col">Why</th>
          <th scope="col">Override</th>
        </tr>
      </thead>
      <tbody>
        {parts.map((part, i) => (
          <PartRow key={part.key} rowId={`part-name-${i}`} part={part} overrides={overrides} onOverride={onOverride} onColorOverride={onColorOverride} />
        ))}
      </tbody>
    </table>
  );
}

function PartRow({ rowId, part, overrides, onOverride, onColorOverride }: { rowId: string; part: PartInfo } & Omit<Props, 'parts'>): JSX.Element {
  const { first, mixed } = partEffective(part, overrides);
  const choice = first.choice;
  const fam = getFamily(choice.family);
  const colors = partColors(part);
  const color = colors[0] ?? '#000000';
  const overridden = overrides.parts[part.key] !== undefined;
  const label = part.name || 'unnamed part';

  const set = (c: { family: string; tint?: string | null; level?: string | null }): void => {
    const n = normalizeChoice(c);
    if (n) onOverride(part, n);
  };

  return (
    <tr data-testid="part-row" data-part-key={part.key}>
      <th scope="row" class="part-cell">
        <span class="swatches">
          {colors.map((c) => (
            <span key={c} class="swatch" role="img" aria-label={`Color ${c}`} title={c} ref={(el) => el?.style.setProperty('background', c)} />
          ))}
        </span>
        <span class="part-name" id={rowId}>
          {part.name || '(unnamed part)'}
        </span>
        <span class="muted"> · {part.triangles.toLocaleString()} tris</span>
      </th>
      <td data-testid="part-material">{mixed ? `${choiceLabel(choice)} (mixed faces)` : choiceLabel(choice)}</td>
      <td>
        <span class={`step step-${first.source}`} data-testid="part-step">
          {SOURCE_LABELS[first.source]}
        </span>
      </td>
      <td class="override">
        <select
          aria-label={`Material family for ${label}`}
          value={choice.family}
          onChange={(e) => set({ family: e.currentTarget.value })}
        >
          {LIBRARY.families.map((f) => (
            <option key={f.id} value={f.id}>
              {f.label}
            </option>
          ))}
        </select>
        {fam && fam.tintMode === 'palette' && fam.tints.length > 1 && (
          <select aria-label={`Tint for ${label}`} value={choice.tint ?? ''} onChange={(e) => set({ ...choice, tint: e.currentTarget.value })}>
            {choice.tint === null && <option value="">Part's own color</option>}
            {fam.tints.map((t) => (
              <option key={t.id} value={t.id}>
                {t.label}
              </option>
            ))}
          </select>
        )}
        {fam?.levels && (
          <select aria-label={`Brightness for ${label}`} value={choice.level ?? ''} onChange={(e) => set({ ...choice, level: e.currentTarget.value })}>
            {fam.levels.map((l) => (
              <option key={l.id} value={l.id}>
                {l.label}
              </option>
            ))}
          </select>
        )}
        <button type="button" title={`Use this material for every part colored ${color}`} aria-describedby={rowId} onClick={() => onColorOverride(color, choice)}>
          All this color
        </button>
        {overridden && (
          <button type="button" aria-describedby={rowId} onClick={() => onOverride(part, null)}>
            Reset
          </button>
        )}
      </td>
    </tr>
  );
}
