import { describe, expect, it } from 'vitest';
import { failureMessage } from './failure';

describe('failureMessage', () => {
  it('names the size and says to re-export coarser for a big model', () => {
    const m = failureMessage({ kind: 'gpu-error', detail: 'Binding size (191627040) is larger than the maximum\nmore' }, 3_481_600);
    expect(m).toBe(
      "The booth couldn't render this model (3,481,600 triangles). It may be too big for this computer: re-export the GLB from Onshape at Coarse resolution and load that. Details: Binding size (191627040) is larger than the maximum",
    );
  });

  it('says to reload when the GPU is lost', () => {
    const m = failureMessage({ kind: 'device-lost', detail: '' }, 2_500_000);
    expect(m).toMatch(/^The graphics processor stopped while rendering this model \(2,500,000 triangles\)\. Reload the page/);
    expect(m).not.toContain('Details');
  });

  it("doesn't blame size for a small model", () => {
    const m = failureMessage({ kind: 'build', detail: 'boom' }, 12_000);
    expect(m).toContain('Try loading the model again');
    expect(m).not.toContain('Coarse');
  });

  it('works without a model', () => {
    expect(failureMessage({ kind: 'gpu-error', detail: 'x' }, null)).toMatch(/^The booth couldn't render this model\. Try/);
  });

  it('keeps the details line short', () => {
    const m = failureMessage({ kind: 'gpu-error', detail: 'y'.repeat(500) }, null);
    expect(m.length).toBeLessThan(400);
  });
});
