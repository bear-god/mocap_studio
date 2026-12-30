export const INTERNAL_ERROR_MESSAGE = '服务内部错误，请查看日志';

export const NETWORK_ERROR_MESSAGE = '无法连接服务，请确认服务已启动后重试';

export const HTTP_ERROR_MESSAGES = {
  invalid_request: '请求格式不正确，请重试',
  missing_video: '未选择视频文件',
  empty_video: '视频文件为空',
  invalid_query: '查询参数不正确',
  unsupported_media_type: '只支持 MP4 / MOV 视频',
  payload_too_large: '视频超过 500 MB 上限',
  not_found: '任务不存在或已被删除',
  run_active: '任务正在处理中，请先取消再删除',
  run_not_active: '任务已结束，无法取消',
  artifact_not_ready: '产物尚未生成，请等待任务完成',
  artifact_not_available: '该产物不可用',
  artifact_missing: '产物文件缺失，请重新转换',
  worker_unavailable: '推理服务尚未就绪，请稍后重试',
  internal_error: '服务内部错误，请查看日志',
} as const;

export const RUN_ERROR_MESSAGES = {
  server_restarted: '服务重启导致任务中断，请重新上传',
  worker_crashed: '推理进程异常退出，请重试',
  worker_protocol_error: '推理进程通信异常，请重试',
  worker_timeout: '推理服务启动超时，请稍后重试',
  inference_failed: '转换失败',
  invalid_input: '视频无法读取，请换一个文件',
  body_model_missing: '缺少 SMPL-H 模型文件，请先完成环境准备',
  body_model_invalid: 'SMPL-H 模型文件损坏，请重新准备环境',
  unsupported_joint_count: '只支持 SMPL-H 52 关节动作',
  motion_invalid: '动作数据不合法，请重试',
  motion_missing: '动作数据缺失，请重试',
  skin_weights_invalid: '蒙皮权重异常，请检查模型文件',
  write_failed: '产物写入失败，请检查磁盘空间',
  glb_export_failed: 'GLB 导出失败，请重试',
  internal_error: '服务内部错误，请查看日志',
} as const;

export function httpErrorMessage(code: string | null | undefined): string {
  if (!code) return INTERNAL_ERROR_MESSAGE;
  return (HTTP_ERROR_MESSAGES as Record<string, string>)[code] ?? INTERNAL_ERROR_MESSAGE;
}

export function runErrorMessage(code: string | null | undefined): string {
  if (!code) return INTERNAL_ERROR_MESSAGE;
  return (RUN_ERROR_MESSAGES as Record<string, string>)[code] ?? INTERNAL_ERROR_MESSAGE;
}
