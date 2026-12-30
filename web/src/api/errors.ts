import {
  INTERNAL_ERROR_MESSAGE,
  NETWORK_ERROR_MESSAGE,
  httpErrorMessage,
} from '../lib/errorMessages';

export interface ApiErrorInit {
  status: number;
  code: string;
  message: string;
  isNetworkError?: boolean;
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly technicalMessage: string;
  readonly isNetworkError: boolean;

  constructor(init: ApiErrorInit) {
    super(init.message);
    this.name = 'ApiError';
    this.status = init.status;
    this.code = init.code;
    this.technicalMessage = init.message;
    this.isNetworkError = init.isNetworkError ?? false;
  }

  static network(message: string): ApiError {
    return new ApiError({
      status: 0,
      code: 'network_error',
      message,
      isNetworkError: true,
    });
  }
}

export function parseErrorResponse(status: number, bodyText: string): ApiError {
  const fallbackMessage = bodyText.trim() || `HTTP ${status}`;
  if (bodyText.trim().length > 0) {
    try {
      const payload: unknown = JSON.parse(bodyText);
      if (payload && typeof payload === 'object' && !Array.isArray(payload)) {
        const record = payload as Record<string, unknown>;
        const code =
          typeof record.code === 'string' && record.code.length > 0
            ? record.code
            : 'internal_error';
        const message =
          typeof record.message === 'string' && record.message.length > 0
            ? record.message
            : `HTTP ${status}`;
        return new ApiError({ status, code, message });
      }
    } catch {
      return new ApiError({ status, code: 'internal_error', message: fallbackMessage });
    }
  }
  return new ApiError({ status, code: 'internal_error', message: fallbackMessage });
}

export function describeActionError(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.isNetworkError) return NETWORK_ERROR_MESSAGE;
    return httpErrorMessage(error.code);
  }
  return INTERNAL_ERROR_MESSAGE;
}
