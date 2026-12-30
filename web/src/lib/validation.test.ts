import { describe, expect, it } from 'vitest';
import {
  MAX_VIDEO_BYTES,
  validateVideoFile,
} from './validation';

describe('上传视频校验', () => {
  it('接受大小写不敏感的 mp4 与 mov', () => {
    expect(MAX_VIDEO_BYTES).toBe(524288000);
    expect(validateVideoFile({ name: 'example.mp4', size: 1024 })).toEqual({ ok: true });
    expect(validateVideoFile({ name: 'DANCE.MOV', size: 1024 })).toEqual({ ok: true });
    expect(validateVideoFile({ name: 'clip.v2.mp4', size: 524288000 })).toEqual({ ok: true });
  });

  it('拒绝其他扩展名', () => {
    expect(validateVideoFile({ name: 'clip.avi', size: 1024 })).toEqual({
      ok: false,
      code: 'unsupported_media_type',
      message: '只支持 MP4 / MOV 视频',
    });
    expect(validateVideoFile({ name: 'clip', size: 1024 })).toMatchObject({
      ok: false,
      code: 'unsupported_media_type',
    });
  });

  it('拒绝空文件', () => {
    expect(validateVideoFile({ name: 'empty.mp4', size: 0 })).toEqual({
      ok: false,
      code: 'empty_video',
      message: '视频文件为空',
    });
  });

  it('拒绝超过 500 MiB 的文件', () => {
    expect(validateVideoFile({ name: 'huge.mp4', size: 524288001 })).toEqual({
      ok: false,
      code: 'payload_too_large',
      message: '视频超过 500 MB 上限',
    });
  });
});
