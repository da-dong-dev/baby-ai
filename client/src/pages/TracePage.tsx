/**
 * @file TracePage.tsx
 * @description 隐藏排障页：按 trace_id 回放一次请求的阶段耗时。
 *
 * 入口：`/#/debug/trace?trace_id=xxx`。只在开发模式或
 * `VITE_ENABLE_TRACE_VIEW=true` 时由 main.tsx 渲染；后端接口默认也关着。
 *
 * 页面刻意做得很小：一个输入框 + 一条 Timeline。它不是产品功能，
 * 是排查「这轮为什么慢/为什么走到兜底」的工具。
 */

import { Alert, Button, Card, Empty, Input, Space, Tag, Timeline, Typography } from 'antd';
import { useCallback, useEffect, useState } from 'react';

import {
  getTrace,
  type TraceDetail,
  type TraceSpan,
  type TraceStatus,
} from '../services/trace-api';

const STATUS_COLOR: Record<TraceStatus, string> = {
  ok: 'green',
  slow: 'gold',
  error: 'red',
};

const STATUS_LABEL: Record<TraceStatus, string> = {
  ok: '正常',
  slow: '慢',
  error: '异常',
};

/** `#/debug/trace?trace_id=xxx` —— 项目没有路由，用 hash 分流。 */
function readHashTraceId(): string {
  const hash = window.location.hash.replace(/^#\/?/, '');
  const [path, query = ''] = hash.split('?');
  if (path !== 'debug/trace') return '';
  return new URLSearchParams(query).get('trace_id') ?? '';
}

function writeHashTraceId(traceId: string) {
  const next = traceId
    ? `#/debug/trace?trace_id=${encodeURIComponent(traceId)}`
    : '#/debug/trace';
  if (window.location.hash !== next) {
    window.history.replaceState(null, '', next);
  }
}

function durationText(ms: number | null): string {
  return ms === null ? '未结束' : `${ms} ms`;
}

function spanColor(span: TraceSpan): string {
  if (span.end_at === null || span.attrs.ok === false) return 'red';
  if ((span.duration_ms ?? 0) >= 3000) return 'gold';
  return 'blue';
}

function SpanBody({ span }: { span: TraceSpan }) {
  return (
    <Space direction="vertical" size={2} style={{ width: '100%' }}>
      <Space wrap>
        <Typography.Text strong>{span.name}</Typography.Text>
        <Typography.Text type="secondary">
          {durationText(span.duration_ms)}
        </Typography.Text>
      </Space>
      <pre
        style={{
          margin: 0,
          fontSize: 12,
          background: '#f6f8fa',
          padding: '6px 8px',
          borderRadius: 6,
          whiteSpace: 'pre-wrap',
          wordBreak: 'break-all',
        }}
      >
        {JSON.stringify(span.attrs, null, 2)}
      </pre>
    </Space>
  );
}

export function TracePage() {
  const [traceId, setTraceId] = useState(readHashTraceId);
  const [detail, setDetail] = useState<TraceDetail | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  const load = useCallback(async (id: string) => {
    const value = id.trim();
    if (!value) return;
    setLoading(true);
    setError('');
    try {
      const trace = await getTrace(value);
      setDetail(trace);
      setTraceId(value);
      writeHashTraceId(value);
    } catch {
      setDetail(null);
      setError('查不到这条 trace：确认后端已开 ENABLE_TRACE_API，且 id 正确');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const initial = readHashTraceId();
    if (initial) {
      void load(initial);
    }
  }, [load]);

  return (
    <main style={{ maxWidth: 960, margin: '0 auto', padding: 24 }}>
      <Typography.Title level={3}>Trace 排障</Typography.Title>
      <Typography.Paragraph type="secondary">
        输入响应头里的 <code>X-Trace-Id</code>，看这次请求经过了哪些阶段、各花了多久。
      </Typography.Paragraph>

      <Space.Compact style={{ width: '100%', marginBottom: 16 }}>
        <Input
          placeholder="粘贴 trace_id"
          value={traceId}
          onChange={(event) => setTraceId(event.target.value)}
          onPressEnter={() => void load(traceId)}
        />
        <Button loading={loading} onClick={() => void load(traceId)}>
          查看
        </Button>
      </Space.Compact>

      {error ? <Alert type="error" showIcon message={error} /> : null}

      <Card
        style={{ marginTop: 16 }}
        title={detail ? `trace ${detail.trace_id}` : '调用链'}
        extra={
          detail ? (
            <Space>
              <Tag color={STATUS_COLOR[detail.status]}>
                {STATUS_LABEL[detail.status]}
              </Tag>
              <Typography.Text type="secondary">
                {durationText(detail.duration_ms)} · {detail.spans.length} spans
              </Typography.Text>
            </Space>
          ) : null
        }
      >
        {!detail && !error ? (
          <Empty description="输入 trace_id 后查看" />
        ) : null}
        {detail ? (
          <Timeline
            items={detail.spans.map((span) => ({
              color: spanColor(span),
              children: <SpanBody span={span} />,
            }))}
          />
        ) : null}
      </Card>
    </main>
  );
}
