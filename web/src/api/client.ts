import { ApiError, parseErrorResponse } from './errors';
import type {
  HealthResponse,
  RunDetail,
  RunListResponse,
} from './types';

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, {
      ...init,
      headers: {
        Accept: 'application/json',
        ...(init?.headers ?? {}),
      },
    });
  } catch (error) {
    throw ApiError.network(error instanceof Error ? error.message : 'Network request failed');
  }

  if (!response.ok) {
    let bodyText = '';
    try {
      bodyText = await response.text();
    } catch {
      bodyText = '';
    }
    throw parseErrorResponse(response.status, bodyText);
  }

  if (response.status === 204) {
    return undefined as T;
  }

  let bodyText = '';
  try {
    bodyText = await response.text();
  } catch (error) {
    throw ApiError.network(error instanceof Error ? error.message : 'Failed to read response');
  }

  try {
    return JSON.parse(bodyText) as T;
  } catch {
    throw new ApiError({
      status: response.status,
      code: 'internal_error',
      message: `Invalid JSON response from ${path}`,
    });
  }
}

export function fetchHealth(): Promise<HealthResponse> {
  return requestJson<HealthResponse>('/api/health');
}

export function fetchRuns(limit = 50): Promise<RunListResponse> {
  return requestJson<RunListResponse>(`/api/runs?limit=${limit}`);
}

export function fetchRun(id: string): Promise<RunDetail> {
  return requestJson<RunDetail>(`/api/runs/${encodeURIComponent(id)}`);
}

export function cancelRun(id: string): Promise<RunDetail> {
  return requestJson<RunDetail>(`/api/runs/${encodeURIComponent(id)}/cancel`, {
    method: 'POST',
  });
}

export function deleteRun(id: string): Promise<void> {
  return requestJson<void>(`/api/runs/${encodeURIComponent(id)}`, {
    method: 'DELETE',
  });
}

export interface UploadOptions {
  onProgress?: (percent: number | null) => void;
}

export function uploadVideo(file: File, options: UploadOptions = {}): Promise<RunDetail> {
  return new Promise<RunDetail>((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', '/api/runs');

    xhr.upload.onprogress = (event) => {
      if (!options.onProgress) return;
      if (event.lengthComputable && event.total > 0) {
        const percent = Math.round((event.loaded / event.total) * 100);
        options.onProgress(Math.max(0, Math.min(100, percent)));
      } else {
        options.onProgress(null);
      }
    };

    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        try {
          resolve(JSON.parse(xhr.responseText) as RunDetail);
        } catch {
          reject(
            new ApiError({
              status: xhr.status,
              code: 'internal_error',
              message: 'Invalid JSON response from upload endpoint',
            }),
          );
        }
        return;
      }
      reject(parseErrorResponse(xhr.status, xhr.responseText));
    };

    xhr.onerror = () => reject(ApiError.network('Failed to upload video'));
    xhr.ontimeout = () => reject(ApiError.network('Upload request timed out'));
    xhr.onabort = () => reject(ApiError.network('Upload request aborted'));

    const form = new FormData();
    form.append('video', file, file.name);
    xhr.send(form);
  });
}

export function previewUrl(runId: string): string {
  return `/api/runs/${encodeURIComponent(runId)}/preview`;
}

export function glbDownloadUrl(runId: string): string {
  return `/api/runs/${encodeURIComponent(runId)}/artifact/glb`;
}
