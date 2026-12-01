// The one place the path tracer's BVH gets built, for both backends (render/backend.ts). WebGPU
// builds in background workers (render/bvh-worker.ts; the CSP allows `worker-src blob:` for them);
// the WebGL fallback builds on the main thread.
import type { Camera, Scene } from 'three';
import type { TracerBackend } from './backend';

/**
 * Builds the path tracer's scene. The WebGPU backend builds the mesh BVHs in workers
 * (render/bvh-worker.ts) and the page stays responsive; the WebGL fallback builds them on the
 * main thread, so the page freezes for the build (about 1.4 s per million triangles on the M5).
 */
export function buildPathTracerScene(tracer: TracerBackend, scene: Scene, camera: Camera, onProgress: (fraction: number) => void = () => undefined): Promise<void> {
  if (tracer.setSceneAsync) return tracer.setSceneAsync(scene, camera, onProgress);
  tracer.setScene(scene, camera);
  return Promise.resolve();
}

/**
 * Resolves after the browser has painted at least once, so a "Preparing model…" message set just
 * before shows up before a long synchronous build blocks the main thread.
 */
export function afterNextPaint(): Promise<void> {
  return new Promise((ok) => requestAnimationFrame(() => setTimeout(ok, 0)));
}
