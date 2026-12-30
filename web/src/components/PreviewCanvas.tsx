import { useEffect, useRef, useState } from 'react';
import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js';
import { previewUrl } from '../api/client';
import { ApiError, describeActionError, parseErrorResponse } from '../api/errors';
import { NETWORK_ERROR_MESSAGE } from '../lib/errorMessages';

type PreviewStatus = 'loading' | 'playing' | 'error';

interface PreviewCanvasProps {
  runId: string;
}

function disposeMaterial(material: THREE.Material) {
  for (const value of Object.values(material)) {
    if (value instanceof THREE.Texture) value.dispose();
  }
  material.dispose();
}

function disposeObject(root: THREE.Object3D) {
  root.traverse((object) => {
    const candidate = object as THREE.Object3D & {
      geometry?: THREE.BufferGeometry;
      material?: THREE.Material | THREE.Material[];
    };
    candidate.geometry?.dispose();
    if (Array.isArray(candidate.material)) {
      candidate.material.forEach(disposeMaterial);
    } else if (candidate.material) {
      disposeMaterial(candidate.material);
    }
  });
}

async function describePreviewError(error: unknown): Promise<string> {
  if (error instanceof ApiError) return describeActionError(error);
  if (error instanceof TypeError) return NETWORK_ERROR_MESSAGE;
  const response = (error as { response?: Response } | null | undefined)?.response;
  if (response && typeof response.status === 'number') {
    let bodyText = '';
    try {
      const copy = typeof response.clone === 'function' ? response.clone() : response;
      bodyText = await copy.text();
    } catch {
      bodyText = '';
    }
    return describeActionError(parseErrorResponse(response.status, bodyText));
  }
  return '预览加载失败，请稍后重试';
}

export function PreviewCanvas({ runId }: PreviewCanvasProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const [status, setStatus] = useState<PreviewStatus>('loading');
  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const [animationName, setAnimationName] = useState<string | null>(null);

  useEffect(() => {
    setStatus('loading');
    setStatusMessage(null);
    setAnimationName(null);

    const container = containerRef.current;
    if (!container) return;

    let disposed = false;
    let renderer: THREE.WebGLRenderer;
    try {
      renderer = new THREE.WebGLRenderer({ antialias: true, alpha: false });
    } catch {
      setStatus('error');
      setStatusMessage('当前浏览器不支持 WebGL，无法预览动作');
      return;
    }

    const initialWidth = container.clientWidth || 640;
    const initialHeight = container.clientHeight || 360;
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setClearColor(0x0b1220, 1);
    renderer.setSize(initialWidth, initialHeight, false);
    renderer.domElement.style.display = 'block';
    renderer.domElement.style.width = '100%';
    renderer.domElement.style.height = '100%';
    renderer.domElement.setAttribute('role', 'img');
    renderer.domElement.setAttribute('aria-label', 'GLB 动作预览画布');
    container.appendChild(renderer.domElement);

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(45, initialWidth / initialHeight, 0.01, 100);
    camera.position.set(2.2, 1.6, 3.2);
    camera.lookAt(0, 0.9, 0);

    scene.add(new THREE.HemisphereLight(0xe2e8f0, 0x1e293b, 2.1));
    const keyLight = new THREE.DirectionalLight(0xffffff, 2.2);
    keyLight.position.set(2.5, 4, 3);
    scene.add(keyLight);
    const grid = new THREE.GridHelper(4, 8, 0x334155, 0x1e293b);
    scene.add(grid);

    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.dampingFactor = 0.08;
    controls.target.set(0, 0.9, 0);
    controls.update();

    let mixer: THREE.AnimationMixer | null = null;
    let loadedRoot: THREE.Object3D | null = null;

    const loader = new GLTFLoader();
    loader.load(
      previewUrl(runId),
      (gltf) => {
        if (disposed) {
          disposeObject(gltf.scene);
          return;
        }
        loadedRoot = gltf.scene;
        scene.add(gltf.scene);

        const bounds = new THREE.Box3().setFromObject(gltf.scene);
        if (!bounds.isEmpty()) {
          const size = new THREE.Vector3();
          const center = new THREE.Vector3();
          bounds.getSize(size);
          bounds.getCenter(center);
          const span = Math.max(size.x, size.y, size.z, 0.5);
          controls.target.copy(center);
          camera.position.set(center.x + span * 1.1, center.y + span * 0.35, center.z + span * 1.8);
          camera.near = Math.max(span / 200, 0.01);
          camera.far = Math.max(span * 100, 100);
          camera.updateProjectionMatrix();
          controls.update();
        }

        if (gltf.animations.length > 0) {
          const clip =
            gltf.animations.find((item) => item.name === 'motion') ?? gltf.animations[0];
          mixer = new THREE.AnimationMixer(gltf.scene);
          const action = mixer.clipAction(clip);
          action.setLoop(THREE.LoopRepeat, Infinity);
          action.play();
          setAnimationName(clip.name || 'motion');
        } else {
          setAnimationName(null);
        }
        setStatus('playing');
      },
      undefined,
      (error) => {
        if (disposed) return;
        void describePreviewError(error).then((message) => {
          if (disposed) return;
          setStatus('error');
          setStatusMessage(message);
        });
      },
    );

    const clock = new THREE.Clock();
    let frameId = 0;
    const renderFrame = () => {
      if (disposed) return;
      frameId = window.requestAnimationFrame(renderFrame);
      mixer?.update(clock.getDelta());
      controls.update();
      renderer.render(scene, camera);
    };
    frameId = window.requestAnimationFrame(renderFrame);

    const resizeObserver = new ResizeObserver(() => {
      if (disposed) return;
      const width = container.clientWidth || 640;
      const height = container.clientHeight || 360;
      renderer.setSize(width, height, false);
      camera.aspect = width / height;
      camera.updateProjectionMatrix();
    });
    resizeObserver.observe(container);

    return () => {
      disposed = true;
      window.cancelAnimationFrame(frameId);
      resizeObserver.disconnect();
      controls.dispose();
      mixer?.stopAllAction();
      if (loadedRoot) disposeObject(loadedRoot);
      disposeObject(grid);
      scene.clear();
      renderer.dispose();
      renderer.domElement.remove();
    };
  }, [runId]);

  return (
    <div className="relative h-80 w-full overflow-hidden rounded-lg border border-slate-800 bg-slate-950">
      <div ref={containerRef} className="h-full w-full" />

      {status === 'loading' ? (
        <div
          role="status"
          className="absolute inset-0 flex items-center justify-center bg-slate-950/60 text-sm text-slate-300"
        >
          正在加载预览…
        </div>
      ) : null}

      {status === 'error' ? (
        <div
          role="alert"
          className="absolute inset-0 flex items-center justify-center bg-slate-950/80 p-4 text-center text-sm text-rose-200"
        >
          {statusMessage}
        </div>
      ) : null}

      {status === 'playing' ? (
        <>
          <div className="pointer-events-none absolute bottom-2 left-2 rounded-md border border-slate-700/80 bg-slate-950/70 px-2 py-1 text-[11px] text-slate-200">
            {animationName ? `正在播放：${animationName} · 自动循环` : '模型已加载（无动画）'}
          </div>
          <div className="pointer-events-none absolute right-2 top-2 rounded-md border border-slate-700/80 bg-slate-950/70 px-2 py-1 text-[11px] text-slate-300">
            拖动旋转 · 滚轮缩放
          </div>
        </>
      ) : null}
    </div>
  );
}
