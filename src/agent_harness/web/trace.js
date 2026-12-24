// Turns the flat list of trace events into the spans that the timeline draws.

/**
 * A span: { id, kind: 'llm' | 'tool' | 'human', name, start, end, failed, attempts, ... }.
 * `end` is null while it is still going on. Times are milliseconds since the epoch.
 */
export function toSpans(events) {
  const spans = [];
  const open = new Map();
  const begin = (key, span) => { spans.push(span); open.set(key, span); return span; };
  const finish = (key, at, extra) => {
    const span = open.get(key);
    if (!span) return;
    open.delete(key);
    Object.assign(span, { end: at }, extra);
  };

  for (const { id, type, data, created_at } of events) {
    const at = Date.parse(created_at);
    switch (type) {
      case 'llm.request':
        begin('llm', { id: `llm-${id}`, kind: 'llm', name: data.model, start: at, end: null });
        break;
      case 'llm.response':
        finish('llm', at, {
          failed: data.outcome !== 'ok', detail: data.detail, text: data.text, calls: data.tool_calls ?? [],
          inputTokens: data.input_tokens, outputTokens: data.output_tokens, ms: data.latency_ms,
        });
        break;
      case 'tool.started':
        begin(data.call_id, { id: data.call_id, kind: 'tool', name: data.tool, arguments: data.arguments, start: at, end: null, attempts: [] });
        break;
      case 'tool.attempt_failed':
        open.get(data.call_id)?.attempts.push({ at, number: data.attempt, message: data.message, willRetry: data.will_retry });
        break;
      case 'tool.succeeded':
      case 'tool.failed':
        if (!open.has(data.call_id)) { // Refused by validation: it never started.
          begin(data.call_id, { id: data.call_id, kind: 'tool', name: data.tool, start: at, end: null, attempts: [] });
        }
        finish(data.call_id, at, { failed: type === 'tool.failed', output: data.output, error: data.error, ms: data.latency_ms });
        break;
      case 'approval.requested':
        begin(data.approval_id, { id: data.approval_id, kind: 'human', name: data.tool, arguments: data.arguments, start: at, end: null });
        break;
      case 'approval.decided':
        finish(data.approval_id, at, { decision: data.decision, by: data.decided_by, reason: data.reason });
        break;
      case 'run.finished':
        for (const [key, span] of [...open]) finish(key, at, { failed: span.kind !== 'human', interrupted: data.error || data.reason });
        break;
    }
  }
  return spans;
}

/**
 * Where to draw each span, in percent. Waiting for a person can take hours, so it takes no room on
 * the axis: the axis shows working time only.
 */
export function layout(spans, now) {
  const waits = [];
  for (const s of spans.filter((s) => s.kind === 'human').sort((a, b) => a.start - b.start)) {
    const last = waits.at(-1);
    const end = s.end ?? now;
    if (last && s.start <= last.end) last.end = Math.max(last.end, end);
    else waits.push({ start: s.start, end });
  }
  const origin = Math.min(...spans.map((s) => s.start));
  const place = (t) => t - origin - waits.reduce((sum, w) => sum + Math.max(0, Math.min(t, w.end) - w.start), 0);
  const total = Math.max(1, ...spans.map((s) => place(s.end ?? now)));
  const percent = (t) => (place(t) / total) * 100;
  const bars = new Map(spans.map((s) => {
    const left = percent(s.start);
    const parts = [];
    let from = left;
    for (const attempt of s.attempts ?? []) {
      const to = percent(attempt.at);
      parts.push({ left: from, width: to - from, retry: true });
      from = to;
    }
    if (!s.failed || !parts.length) parts.push({ left: from, width: percent(s.end ?? now) - from, retry: false });
    return [s.id, parts];
  }));
  return { total, bars };
}
