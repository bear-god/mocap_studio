import { createServer } from 'node:http';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { randomUUID } from 'node:crypto';

const HOST = '127.0.0.1';
const PORT = Number(process.env.FAKE_API_PORT ?? '8787');
const FIXTURE_DIR = fileURLToPath(new URL('../../docs/spec/fixtures/', import.meta.url));

function loadFixture(name) {
  return JSON.parse(readFileSync(`${FIXTURE_DIR}${name}`, 'utf8'));
}

function clone(value) {
  return JSON.parse(JSON.stringify(value));
}

const FIXTURES = {
  healthReady: loadFixture('health-ready.json'),
  healthDegraded: loadFixture('health-degraded.json'),
  runCreate: loadFixture('run-create-response.json'),
  runRunning: loadFixture('run-detail-running.json'),
  runSucceeded: loadFixture('run-detail-succeeded.json'),
  runFailed: loadFixture('run-detail-failed.json'),
};

function buildPreviewGlb() {
  const positions = new Float32Array([
    -0.5, 0, 0,
    0.5, 0, 0,
    0, 1, 0,
  ]);
  const indices = new Uint16Array([0, 1, 2]);
  const times = new Float32Array([0, 1]);
  const rotations = new Float32Array([
    0, 0, 0, 1,
    0, Math.SQRT1_2, 0, Math.SQRT1_2,
  ]);

  const positionBytes = Buffer.from(positions.buffer);
  const indexBytes = Buffer.from(indices.buffer);
  const timeBytes = Buffer.from(times.buffer);
  const rotationBytes = Buffer.from(rotations.buffer);
  const binary = Buffer.concat([positionBytes, indexBytes, Buffer.alloc(2), timeBytes, rotationBytes]);

  const gltf = {
    asset: { version: '2.0', generator: 'mocap_studio-fake' },
    scene: 0,
    scenes: [{ nodes: [0] }],
    nodes: [{ name: 'SMPL_H', mesh: 0 }],
    meshes: [
      {
        name: 'SMPL_H_body',
        primitives: [{ attributes: { POSITION: 0 }, indices: 1, material: 0 }],
      },
    ],
    materials: [
      {
        pbrMetallicRoughness: {
          baseColorFactor: [0.78, 0.72, 0.66, 1],
          metallicFactor: 0,
          roughnessFactor: 0.85,
        },
        doubleSided: true,
      },
    ],
    accessors: [
      {
        bufferView: 0,
        componentType: 5126,
        count: 3,
        type: 'VEC3',
        min: [-0.5, 0, 0],
        max: [0.5, 1, 0],
      },
      { bufferView: 1, componentType: 5123, count: 3, type: 'SCALAR' },
      { bufferView: 2, componentType: 5126, count: 2, type: 'SCALAR', min: [0], max: [1] },
      { bufferView: 3, componentType: 5126, count: 2, type: 'VEC4' },
    ],
    bufferViews: [
      { buffer: 0, byteOffset: 0, byteLength: 36, target: 34962 },
      { buffer: 0, byteOffset: 36, byteLength: 6, target: 34963 },
      { buffer: 0, byteOffset: 44, byteLength: 8 },
      { buffer: 0, byteOffset: 52, byteLength: 32 },
    ],
    buffers: [{ byteLength: binary.length }],
    animations: [
      {
        name: 'motion',
        samplers: [{ input: 2, output: 3, interpolation: 'LINEAR' }],
        channels: [{ sampler: 0, target: { node: 0, path: 'rotation' } }],
      },
    ],
  };

  const jsonChunk = Buffer.from(JSON.stringify(gltf), 'utf8');
  const jsonPad = (4 - (jsonChunk.length % 4)) % 4;
  const jsonPadded = Buffer.concat([jsonChunk, Buffer.alloc(jsonPad, 0x20)]);
  const binPad = (4 - (binary.length % 4)) % 4;
  const binPadded = Buffer.concat([binary, Buffer.alloc(binPad)]);

  const header = Buffer.alloc(12);
  header.writeUInt32LE(0x46546c67, 0);
  header.writeUInt32LE(2, 4);
  header.writeUInt32LE(12 + 8 + jsonPadded.length + 8 + binPadded.length, 8);

  const jsonHeader = Buffer.alloc(8);
  jsonHeader.writeUInt32LE(jsonPadded.length, 0);
  jsonHeader.writeUInt32LE(0x4e4f534a, 4);

  const binHeader = Buffer.alloc(8);
  binHeader.writeUInt32LE(binPadded.length, 0);
  binHeader.writeUInt32LE(0x004e4942, 4);

  return Buffer.concat([header, jsonHeader, jsonPadded, binHeader, binPadded]);
}

const GLB_BYTES = buildPreviewGlb();

function createDefaultUpload() {
  return {
    mode: 'ok',
    delayMs: 0,
    status: 503,
    code: 'worker_unavailable',
    message: 'Worker is not ready (state=starting)',
  };
}

const state = {
  healthMode: 'ready',
  upload: createDefaultUpload(),
  previewError: null,
  deleteErrors: new Map(),
  runs: new Map(),
  order: [],
  requests: [],
};

function addFixtureRun(name) {
  const run = clone(FIXTURES[name]);
  state.runs.set(run.id, run);
  state.order.push(run.id);
}

function resetState(options = {}) {
  state.runs.clear();
  state.order = [];
  state.requests = [];
  state.deleteErrors.clear();
  state.previewError = options.previewError ?? null;
  state.healthMode = options.health ?? 'ready';
  state.upload = { ...createDefaultUpload(), ...(options.upload ?? {}) };

  if (!options.empty) {
    addFixtureRun('runRunning');
    addFixtureRun('runSucceeded');
    addFixtureRun('runFailed');
  }
  if (options.deleteErrors) {
    for (const [id, error] of Object.entries(options.deleteErrors)) {
      state.deleteErrors.set(id, error);
    }
  }
}

function toSummary(run) {
  const { params: _params, stages: _stages, ...summary } = run;
  return summary;
}

function sendJson(res, status, payload, extraHeaders = {}) {
  const body = JSON.stringify(payload);
  res.writeHead(status, {
    'Content-Type': 'application/json; charset=utf-8',
    'Content-Length': Buffer.byteLength(body),
    ...extraHeaders,
  });
  res.end(body);
}

function sendError(res, status, code, message) {
  sendJson(res, status, { code, message });
}

function sendText(res, status, text) {
  res.writeHead(status, {
    'Content-Type': 'text/plain; charset=utf-8',
    'Content-Length': Buffer.byteLength(text),
  });
  res.end(text);
}

function readBody(req, delayMs = 0) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    req.on('data', (chunk) => chunks.push(chunk));
    req.on('end', () => resolve(Buffer.concat(chunks)));
    req.on('error', reject);
    if (delayMs > 0) {
      req.pause();
      setTimeout(() => {
        if (!req.destroyed) req.resume();
      }, delayMs);
    }
  });
}

async function readJson(req) {
  const raw = await readBody(req, 0);
  if (raw.length === 0) return {};
  return JSON.parse(raw.toString('utf8'));
}

function computeVideoStem(filename) {
  const lastDot = filename.lastIndexOf('.');
  const stem = lastDot >= 0 ? filename.slice(0, lastDot) : filename;
  const sanitized = stem.replace(/[^A-Za-z0-9._-]+/g, '_').replace(/^[._-]+|[._-]+$/g, '').slice(0, 80);
  return sanitized || 'video';
}

function extractFilename(body, contentType) {
  const headerText = body.subarray(0, Math.min(body.length, 4096)).toString('utf8');
  const videoMatch = /name="video";\s*filename="([^"]*)"/.exec(headerText);
  if (videoMatch) return videoMatch[1];
  if (contentType.includes('multipart/form-data')) {
    const fallback = /filename="([^"]*)"/.exec(headerText);
    if (fallback) return fallback[1];
  }
  return null;
}

function healthPayload() {
  if (state.healthMode === 'ready' || state.healthMode === 'ok') {
    return clone(FIXTURES.healthReady);
  }
  if (state.healthMode === 'degraded') {
    return clone(FIXTURES.healthDegraded);
  }
  if (state.healthMode === 'unavailable') {
    const health = clone(FIXTURES.healthDegraded);
    health.worker.state = 'unavailable';
    health.worker.last_error = {
      code: 'worker_crashed',
      message: 'Worker exited with code 1',
    };
    return health;
  }
  return null;
}

function sendGlb(res, run, inline) {
  const headers = {
    'Content-Type': 'model/gltf-binary',
    'Content-Length': String(GLB_BYTES.length),
    'Cache-Control': 'no-store',
  };
  headers['Content-Disposition'] = inline
    ? 'inline'
    : `attachment; filename="${run.video_stem}_flowhmr.glb"`;
  res.writeHead(200, headers);
  res.end(GLB_BYTES);
}

async function handleUpload(req, res) {
  const body = await readBody(req, state.upload.delayMs ?? 0);
  const filename = extractFilename(body, String(req.headers['content-type'] ?? ''));

  if (state.upload.mode === 'error') {
    sendError(
      res,
      state.upload.status ?? 503,
      state.upload.code ?? 'worker_unavailable',
      state.upload.message ?? 'Upload rejected',
    );
    return;
  }

  if (!filename) {
    sendError(res, 400, 'missing_video', 'No video file part found');
    return;
  }

  const lastDot = filename.lastIndexOf('.');
  const extension = lastDot >= 0 ? filename.slice(lastDot + 1).toLowerCase() : '';
  if (extension !== 'mp4' && extension !== 'mov') {
    sendError(res, 415, 'unsupported_media_type', 'Only .mp4 and .mov are supported');
    return;
  }

  const run = clone(FIXTURES.runCreate);
  run.id = randomUUID();
  run.filename = filename;
  run.video_stem = computeVideoStem(filename);
  run.created_at = new Date().toISOString();
  state.runs.set(run.id, run);
  state.order.unshift(run.id);
  sendJson(res, 201, run, { Location: `/api/runs/${run.id}` });
}

function handleCancel(res, id) {
  const run = state.runs.get(id);
  if (!run) {
    sendError(res, 404, 'not_found', 'Run not found');
    return;
  }
  if (run.status === 'queued') {
    run.status = 'cancelled';
    run.cancel_requested = true;
    run.finished_at = new Date().toISOString();
    sendJson(res, 202, run);
    return;
  }
  if (run.status === 'running') {
    run.cancel_requested = true;
    sendJson(res, 202, run);
    return;
  }
  if (run.status === 'cancelled') {
    sendJson(res, 200, run);
    return;
  }
  sendError(res, 409, 'run_not_active', 'Run is not active');
}

function handleDelete(res, id) {
  const forced = state.deleteErrors.get(id);
  if (forced) {
    sendError(res, forced.status, forced.code, forced.message);
    return;
  }
  const run = state.runs.get(id);
  if (!run) {
    sendError(res, 404, 'not_found', 'Run not found');
    return;
  }
  if (run.status === 'queued' || run.status === 'running') {
    sendError(res, 409, 'run_active', 'Run is still active');
    return;
  }
  state.runs.delete(id);
  state.order = state.order.filter((runId) => runId !== id);
  res.writeHead(204);
  res.end();
}

function handlePreview(res, id) {
  if (state.previewError) {
    sendError(
      res,
      state.previewError.status,
      state.previewError.code,
      state.previewError.message,
    );
    return;
  }
  const run = state.runs.get(id);
  if (!run) {
    sendError(res, 404, 'not_found', 'Run not found');
    return;
  }
  if (run.status !== 'succeeded' || !run.artifacts.glb.available) {
    sendError(res, 409, 'artifact_not_ready', 'Artifact is not ready');
    return;
  }
  sendGlb(res, run, true);
}

function handleGlbArtifact(res, id) {
  const run = state.runs.get(id);
  if (!run) {
    sendError(res, 404, 'not_found', 'Run not found');
    return;
  }
  if (run.status !== 'succeeded' || !run.artifacts.glb.available) {
    sendError(res, 409, 'artifact_not_ready', 'Artifact is not ready');
    return;
  }
  sendGlb(res, run, false);
}

function handleNpzArtifact(res, id) {
  const run = state.runs.get(id);
  if (!run) {
    sendError(res, 404, 'not_found', 'Run not found');
    return;
  }
  if (run.status !== 'succeeded') {
    sendError(res, 409, 'artifact_not_ready', 'Artifact is not ready');
    return;
  }
  if (!run.artifacts.npz.available) {
    sendError(res, 404, 'artifact_not_available', 'NPZ artifact is not available');
    return;
  }
  const body = Buffer.from('fake-npz');
  res.writeHead(200, {
    'Content-Type': 'application/octet-stream',
    'Content-Disposition': `attachment; filename="${run.video_stem}_flowhmr.npz"`,
    'Content-Length': String(body.length),
    'Cache-Control': 'no-store',
  });
  res.end(body);
}

async function handleTestConfig(req, res) {
  const body = await readJson(req);
  if (typeof body.health === 'string') state.healthMode = body.health;
  if (body.upload && typeof body.upload === 'object') {
    state.upload = { ...state.upload, ...body.upload };
  }
  if ('previewError' in body) state.previewError = body.previewError;
  if (body.deleteErrors && typeof body.deleteErrors === 'object') {
    state.deleteErrors.clear();
    for (const [id, error] of Object.entries(body.deleteErrors)) {
      state.deleteErrors.set(id, error);
    }
  }
  sendJson(res, 200, { ok: true });
}

async function handleRequest(req, res) {
  const url = new URL(req.url ?? '/', `http://${req.headers.host ?? `${HOST}:${PORT}`}`);
  const pathname = url.pathname;
  const method = req.method ?? 'GET';
  state.requests.push({ method, path: req.url ?? pathname, at: Date.now() });

  if (method === 'POST' && pathname === '/__test/reset') {
    const body = await readJson(req);
    resetState(body);
    sendJson(res, 200, { ok: true, order: [...state.order] });
    return;
  }

  if (method === 'POST' && pathname === '/__test/config') {
    await handleTestConfig(req, res);
    return;
  }

  if (method === 'GET' && pathname === '/__test/state') {
    sendJson(res, 200, {
      healthMode: state.healthMode,
      upload: state.upload,
      previewError: state.previewError,
      order: [...state.order],
      runs: state.order.map((id) => toSummary(state.runs.get(id))),
      requests: [...state.requests],
    });
    return;
  }

  const testRunMatch = /^\/__test\/runs\/([^/]+)$/.exec(pathname);
  if (testRunMatch) {
    const id = decodeURIComponent(testRunMatch[1]);
    if (method === 'GET') {
      const run = state.runs.get(id);
      if (!run) {
        sendError(res, 404, 'not_found', 'Run not found');
        return;
      }
      sendJson(res, 200, run);
      return;
    }
    if (method === 'PUT') {
      const body = await readJson(req);
      if (!body || typeof body !== 'object' || typeof body.id !== 'string') {
        sendError(res, 400, 'invalid_request', 'Run detail payload required');
        return;
      }
      state.runs.set(body.id, body);
      if (!state.order.includes(body.id)) state.order.unshift(body.id);
      sendJson(res, 200, body);
      return;
    }
  }

  if (method === 'GET' && pathname === '/api/health') {
    if (state.healthMode === 'unreachable') {
      sendText(res, 502, 'Bad Gateway');
      return;
    }
    const payload = healthPayload();
    if (!payload) {
      sendError(res, 500, 'internal_error', 'Unknown health mode');
      return;
    }
    sendJson(res, 200, payload);
    return;
  }

  if (pathname === '/api/runs') {
    if (method === 'GET') {
      const limitRaw = url.searchParams.get('limit');
      const offsetRaw = url.searchParams.get('offset');
      const limit = limitRaw === null ? 50 : Number(limitRaw);
      const offset = offsetRaw === null ? 0 : Number(offsetRaw);
      if (!Number.isInteger(limit) || limit < 1 || limit > 200) {
        sendError(res, 400, 'invalid_query', 'limit must be an integer between 1 and 200');
        return;
      }
      if (!Number.isInteger(offset) || offset < 0) {
        sendError(res, 400, 'invalid_query', 'offset must be a non-negative integer');
        return;
      }
      const all = state.order.map((id) => toSummary(state.runs.get(id)));
      sendJson(res, 200, {
        runs: all.slice(offset, offset + limit),
        total: all.length,
        limit,
        offset,
      });
      return;
    }
    if (method === 'POST') {
      await handleUpload(req, res);
      return;
    }
  }

  const cancelMatch = /^\/api\/runs\/([^/]+)\/cancel$/.exec(pathname);
  if (method === 'POST' && cancelMatch) {
    handleCancel(res, decodeURIComponent(cancelMatch[1]));
    return;
  }

  const previewMatch = /^\/api\/runs\/([^/]+)\/preview$/.exec(pathname);
  if (method === 'GET' && previewMatch) {
    handlePreview(res, decodeURIComponent(previewMatch[1]));
    return;
  }

  const artifactMatch = /^\/api\/runs\/([^/]+)\/artifact\/(glb|npz)$/.exec(pathname);
  if (method === 'GET' && artifactMatch) {
    const id = decodeURIComponent(artifactMatch[1]);
    if (artifactMatch[2] === 'glb') handleGlbArtifact(res, id);
    else handleNpzArtifact(res, id);
    return;
  }

  const runMatch = /^\/api\/runs\/([^/]+)$/.exec(pathname);
  if (runMatch) {
    const id = decodeURIComponent(runMatch[1]);
    if (method === 'GET') {
      const run = state.runs.get(id);
      if (!run) {
        sendError(res, 404, 'not_found', 'Run not found');
        return;
      }
      sendJson(res, 200, run);
      return;
    }
    if (method === 'DELETE') {
      handleDelete(res, id);
      return;
    }
  }

  sendError(res, 404, 'not_found', 'Resource not found');
}

resetState();

const server = createServer((req, res) => {
  handleRequest(req, res).catch((error) => {
    console.error('[fake-api] request failed:', error);
    if (!res.headersSent) {
      sendError(res, 500, 'internal_error', 'Fake API server failure');
    } else {
      res.end();
    }
  });
});

server.listen(PORT, HOST, () => {
  console.log(`[fake-api] listening on http://${HOST}:${PORT}`);
});

function shutdown() {
  server.close(() => process.exit(0));
}

process.on('SIGTERM', shutdown);
process.on('SIGINT', shutdown);
