import { describe, expect, it } from 'vitest';
import { ApiError, describeActionError, parseErrorResponse } from './errors';

describe('API 错误体解析', () => {
  it('解析统一错误体 {code, message}', () => {
    const error = parseErrorResponse(
      413,
      '{"code":"payload_too_large","message":"Video exceeds the 500 MiB limit"}',
    );
    expect(error).toBeInstanceOf(ApiError);
    expect(error.status).toBe(413);
    expect(error.code).toBe('payload_too_large');
    expect(error.technicalMessage).toBe('Video exceeds the 500 MiB limit');
  });

  it('空响应、HTML 与纯文本视为服务内部错误', () => {
    for (const body of ['', '<html><body>502 Bad Gateway</body></html>', 'plain text error']) {
      const error = parseErrorResponse(500, body);
      expect(error.code).toBe('internal_error');
      expect(describeActionError(error)).toBe('服务内部错误，请查看日志');
    }
  });

  it('JSON 缺少 code 时视为服务内部错误', () => {
    const error = parseErrorResponse(400, '{"message":"oops"}');
    expect(error.code).toBe('internal_error');
    expect(error.status).toBe(400);
  });

  it('未知错误码回落到服务内部错误文案', () => {
    const error = parseErrorResponse(500, '{"code":"brand_new_code","message":"x"}');
    expect(describeActionError(error)).toBe('服务内部错误，请查看日志');
  });

  it('网络错误使用网络提示文案', () => {
    const error = ApiError.network('Failed to fetch');
    expect(describeActionError(error)).toBe('无法连接服务，请确认服务已启动后重试');
  });

  it('非 API 错误回落到服务内部错误文案', () => {
    expect(describeActionError(new Error('boom'))).toBe('服务内部错误，请查看日志');
    expect(describeActionError('boom')).toBe('服务内部错误，请查看日志');
  });
});
