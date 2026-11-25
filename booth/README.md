# Render Booth

Static web app that path traces Onshape GLBs in the student's browser (Phase 3). Phase 1 holds only
the TypeScript material resolver in `src/resolver/`, which must pass every vector in
`shared/resolver/vectors/`.

```bash
pnpm -C booth install
pnpm -C booth test
pnpm -C booth typecheck
```

`src/generated/materials.ts` is written by `shared/codegen/gen.py`. Don't edit it.
