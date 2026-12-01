/**
 * @file trace-api.ts
 * @description 内部排障页用的 trace 查询接口。
 *
 * 后端默认关闭（`ENABLE_TRACE_API=false` 时 404），前端也只在
 * `import.meta.env.DEV` 或 `VITE_ENABLE_TRACE_VIEW=true` 时渲染入口。
 *
 * 类型与后端 `core/trace_query.get_trace()` 的返回结构保持一致。
 */

import { request } from './api';

export type TraceStatus = 'ok' | 'slow' | 'error';

export type TraceSpan = {
  span_id: string;
  parent_span_id: string | null;
  name: string;
  start_at: string;
  end_at: string | null;
  duration_ms: number | null;
  attrs: Record<string, unknown>;
};

export type TraceDetail = {
  trace_id: string;
  started_at: string;
  duration_ms: number | null;
  status: TraceStatus;
  spans: TraceSpan[];
};

/**
 * 按 trace_id 取一次请求的完整调用链。
 *
 * @param traceId 服务端 `X-Trace-Id` 响应头里的 id
 * @throws ApiError 404（接口关闭或 id 不存在）等非 2xx
 */
export function getTrace(traceId: string): Promise<TraceDetail> {
  return request<TraceDetail>(`/traces/${encodeURIComponent(traceId)}`);
}
