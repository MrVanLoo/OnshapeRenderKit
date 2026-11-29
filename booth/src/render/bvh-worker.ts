// A BVH worker for the WebGPU tracer's setSceneAsync() (render/bvh.ts), so loading a big model
// doesn't freeze the page (spike S8, "BVH build: main thread or background worker").
//
// three-mesh-bvh ships GenerateMeshBVHWorker, but it starts its worker from a separate file
// (`new URL('./generateMeshBVH.worker.js', import.meta.url)`), which the multi-file build would
// fetch after load and the single-file build can't hold. So the same worker script is imported
// with Vite's `?worker&inline`: it's bundled into the page and started from a blob: URL (the CSP
// allows `worker-src blob:` for this). The message protocol below follows GenerateMeshBVHWorker
// (three-mesh-bvh 0.9.18, MIT, Copyright (c) 2018 Garrett Johnson).
import { Box3, BufferAttribute, type BufferGeometry } from 'three';
import { MeshBVH } from 'three-mesh-bvh';
import BVHWorker from 'three-mesh-bvh/src/workers/generateMeshBVH.worker.js?worker&inline';

interface GenerateOptions {
  readonly onProgress?: (progress: number) => void;
  readonly setBoundingBox?: boolean;
  readonly [key: string]: unknown;
}

interface WorkerReply {
  readonly error: string | null;
  readonly serialized: (Parameters<typeof MeshBVH.deserialize>[0] & { index?: Uint32Array | Uint16Array }) | null;
  readonly position: Float32Array | null;
  readonly progress: number;
}

/** One worker that builds one geometry's BVH at a time (the tracer runs several in parallel). */
export class InlineBVHWorker {
  readonly name = 'InlineBVHWorker';
  running = false;
  private worker: Worker | null = new BVHWorker();

  generate(geometry: BufferGeometry, options: GenerateOptions = {}): Promise<MeshBVH> {
    if (this.running) throw new Error('InlineBVHWorker: already running a job');
    const worker = this.worker;
    if (!worker) throw new Error('InlineBVHWorker: disposed');
    this.running = true;
    const done = new Promise<MeshBVH>((resolve, reject) => {
      const position = geometry.getAttribute('position');
      if ((position as { isInterleavedBufferAttribute?: boolean }).isInterleavedBufferAttribute) {
        throw new Error('InlineBVHWorker: interleaved attributes are not supported');
      }
      worker.onerror = (e) => reject(new Error(`InlineBVHWorker: ${e.message}`));
      worker.onmessage = (e: MessageEvent<WorkerReply>) => {
        const data = e.data;
        if (data.error) {
          worker.onmessage = null;
          reject(new Error(data.error));
        } else if (data.serialized && data.position) {
          const { serialized } = data;
          const bvh = MeshBVH.deserialize(serialized, geometry, { setIndex: false });
          // The arrays were transferred to the worker (and neutered here); put back the ones it
          // returned.
          (geometry.attributes.position as BufferAttribute).array = data.position;
          if (serialized.index) {
            if (geometry.index) geometry.index.array = serialized.index;
            else geometry.setIndex(new BufferAttribute(serialized.index, 1, false));
          }
          if (options.setBoundingBox !== false) geometry.boundingBox = bvh.getBoundingBox(new Box3());
          options.onProgress?.(data.progress);
          worker.onmessage = null;
          resolve(bvh);
        } else {
          options.onProgress?.(data.progress);
        }
      };
      const index = geometry.index ? geometry.index.array : null;
      const positions = position.array;
      const transfer = [positions.buffer, ...(index ? [index.buffer] : [])].filter(
        (b): b is ArrayBuffer => typeof SharedArrayBuffer === 'undefined' || !(b instanceof SharedArrayBuffer),
      );
      worker.postMessage(
        {
          index,
          position: positions,
          options: { ...options, onProgress: null, includedProgressCallback: Boolean(options.onProgress), groups: [...geometry.groups] },
        },
        transfer,
      );
    });
    return done.finally(() => {
      this.running = false;
    });
  }

  dispose(): void {
    this.worker?.terminate();
    this.worker = null;
  }
}
