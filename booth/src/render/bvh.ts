// The one place the path tracer's BVH gets built. Bill's call (pending spike S8): build on the main
// thread, no worker, for now. A worker version replaces only this function, for example by calling
// tracer.setBVHWorker(new ParallelMeshBVHWorker()) once and using tracer.setSceneAsync(). The CSP
// would then need worker-src for the worker script. Both backends (render/backend.ts) build here.
import type { Camera, Scene } from 'three';
import type { TracerBackend } from './backend';

export function buildPathTracerScene(tracer: TracerBackend, scene: Scene, camera: Camera): Promise<void> {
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
