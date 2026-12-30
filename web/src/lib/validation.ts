import { httpErrorMessage } from './errorMessages';

export const MAX_VIDEO_BYTES = 500 * 1024 * 1024;

export interface VideoFileInfo {
  name: string;
  size: number;
}

export type VideoValidationErrorCode =
  | 'unsupported_media_type'
  | 'empty_video'
  | 'payload_too_large';

export type VideoValidationResult =
  | { ok: true }
  | { ok: false; code: VideoValidationErrorCode; message: string };

function reject(code: VideoValidationErrorCode): VideoValidationResult {
  return { ok: false, code, message: httpErrorMessage(code) };
}

export function validateVideoFile(file: VideoFileInfo): VideoValidationResult {
  const lastDot = file.name.lastIndexOf('.');
  const extension = lastDot >= 0 ? file.name.slice(lastDot + 1).toLowerCase() : '';
  if (extension !== 'mp4' && extension !== 'mov') {
    return reject('unsupported_media_type');
  }
  if (file.size <= 0) {
    return reject('empty_video');
  }
  if (file.size > MAX_VIDEO_BYTES) {
    return reject('payload_too_large');
  }
  return { ok: true };
}
