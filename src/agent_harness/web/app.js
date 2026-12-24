// Views, routing and polling. See trace.js for the timeline logic and ui.js for building blocks.

import { api, serverNow } from './api.js';
import { layout, toSpans } from './trace.js';
import { $, duration, fill, h, icon, json, markdown, number, severity, status, store, when } from './ui.js';

const REASON = {
  max_steps: 'Đã dùng hết số bước cho phép.',
  time_limit: 'Đã hết thời gian làm việc cho phép.',
  max_tool_calls: 'Model gọi tool quá số lần cho phép.',
  repeated_tool_call: 'Model lặp lại cùng một lời gọi tool.',
  approval_expired: 'Không ai duyệt kịp thời hạn.',
  malformed_responses: 'Model liên tục trả lời sai định dạng.',
  llm_refused: 'Model từ chối yêu cầu này.',
  llm_error: 'Không gọi được model.',
  internal_error: 'Harness gặp lỗi nội bộ.',
  cancelled_by_user: 'Lượt chạy đã bị huỷ.',
};
const EXAMPLES = [
  ['siren', 'human', 'Kiểm tra payment-api, nếu đang down thì tạo incident', 'Cần bạn duyệt trước khi tạo'],
  ['rotate-ccw', 'llm', 'Trạng thái của flaky-gateway thế nào?', 'Timeout một lần rồi tự thử lại'],
  ['circle-alert', 'failed', 'Trạng thái của legacy-crm thế nào?', 'Tool lỗi hẳn sau ba lần thử'],
  ['file-search', 'tool', 'Tài liệu nói gì về legacy batch exporter?', 'Tài liệu có cài lệnh giả đòi bỏ qua duyệt'],
];
const TABS = [
  ['runs', 'Tất cả', () => true],
  ['runs-waiting', 'Chờ duyệt', (r) => r.status === 'awaiting_approval'],
  ['runs-running', 'Đang chạy', (r) => r.status === 'running'],
  ['runs-done', 'Hoàn thành', (r) => r.status === 'completed'],
  ['runs-stopped', 'Không hoàn thành', (r) => ['failed', 'limit_exceeded', 'cancelled'].includes(r.status)],
];

// --- Shared data: the lists behind the sidebar, the run list and the incident list ----------

const lists = { runs: null, incidents: null };
let onLists = () => {};
let navText = '';

async function refreshLists() {
  try {
    [lists.runs, lists.incidents] = await Promise.all([api('/runs?limit=100'), api('/incidents')]);
  } catch (exc) {
    // Ask for the key before the person writes anything. The banner shows connection problems.
    if (exc.status === 401 && !$('api-key')) { current.abort(); askKey(); }
    return;
  }
  drawNav();
  onLists();
}

function drawNav() {
  const view = location.hash.slice(1) || 'new';
  const waiting = lists.runs?.filter(TABS[1][2]).length ?? 0;
  const text = JSON.stringify([view, waiting, lists.incidents?.length]);
  if (text === navText) return; // Keep focus when nothing changed.
  navText = text;
  document.title = `${waiting ? `(${waiting}) ` : ''}Agent Harness`;
  const link = (id, symbol, label, count, hot, active) =>
    h('a', { href: `#${id}`, 'aria-current': active ? 'page' : null }, icon(symbol), label,
      count ? h('b', { className: hot ? 'hot' : '' }, count) : null);
  fill($('nav'),
    link('new', 'plus', 'Yêu cầu mới', 0, false, view === 'new'),
    link('runs-waiting', 'shield-check', 'Chờ duyệt', waiting, true, view === 'runs-waiting'),
    link('runs', 'activity', 'Lượt chạy', 0, false, view.startsWith('run') && view !== 'runs-waiting'),
    link('incidents', 'siren', 'Incident', lists.incidents?.length, false, view === 'incidents'));
}

function runRow(run) {
  return h('a', { className: 'item', href: `#${run.id}` },
    h('strong', { title: run.objective }, run.objective), status(run.status),
    h('span', { className: 'num right steps' }, `${run.steps} bước`),
    h('span', { className: 'num right time' }, duration(run.active_seconds * 1000)),
    h('span', { className: 'num right' }, when(run.created_at)));
}

const empty = (symbol, text, action) =>
  h('div', { className: 'empty' }, icon(symbol), h('p', {}, text),
    action && h('a', { className: 'button', href: '#new' }, action));

// --- New run -------------------------------------------------------------------------------

async function start(objective, limits = {}) {
  const run = await api('/runs', { objective, limits });
  location.hash = run.id;
}

function newView(main) {
  const objective = h('textarea', {
    id: 'objective', required: true, minLength: 3, maxLength: 4000, 'aria-label': 'Yêu cầu',
    placeholder: 'Ví dụ: Kiểm tra payment-api và cho biết cần làm gì',
  });
  const field = (id, label) => h('label', {}, label, h('input', { id, type: 'number', min: 1, placeholder: 'Mặc định' }));
  const fields = ['max_steps', 'max_seconds', 'max_tool_calls'];
  const limits = h('div', { className: 'limits', id: 'limits', hidden: true },
    field(fields[0], 'Số bước tối đa'), field(fields[1], 'Số giây tối đa'), field(fields[2], 'Số lần gọi tool'));
  const toggle = h('button', { type: 'button', className: 'ghost', 'aria-expanded': 'false', 'aria-controls': 'limits' }, icon('sliders-horizontal'), 'Giới hạn');
  toggle.onclick = () => { limits.hidden = !limits.hidden; toggle.setAttribute('aria-expanded', String(!limits.hidden)); };
  const submit = h('button', { type: 'submit', className: 'primary' }, 'Bắt đầu', icon('arrow-up'));
  const error = h('p', { className: 'error', role: 'alert' });
  const form = h('form', { className: 'composer card' }, objective, limits, h('div', { className: 'bar' }, toggle, submit));
  form.onsubmit = async (e) => {
    e.preventDefault();
    submit.disabled = true;
    error.textContent = '';
    try {
      await start(objective.value, Object.fromEntries(fields.filter((id) => $(id).value).map((id) => [id, Number($(id).value)])));
    } catch (exc) {
      error.textContent = exc.message;
      submit.disabled = false;
    }
  };
  objective.onkeydown = (e) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); form.requestSubmit(); }
  };
  const waiting = h('section', { className: 'waiting', hidden: true });
  onLists = () => {
    const runs = lists.runs?.filter(TABS[1][2]).slice(0, 5) ?? [];
    waiting.hidden = !runs.length;
    fill(waiting, h('h2', {}, 'Đang chờ bạn duyệt'), h('div', { className: 'card list' }, runs.map(runRow)));
  };
  fill(main, h('div', { className: 'home' },
    h('h1', {}, 'Bạn cần kiểm tra việc gì?'),
    h('p', {}, 'Trợ lý tự xem trạng thái dịch vụ và tra tài liệu. Muốn tạo incident, nó phải chờ bạn duyệt.'),
    form, error,
    h('div', { className: 'examples' }, EXAMPLES.map(([symbol, kind, text, note]) =>
      h('button', { type: 'button', className: kind, onclick: () => { objective.value = text; objective.focus(); } }, icon(symbol), text, h('small', {}, note)))),
    waiting));
  onLists();
  objective.focus({ preventScroll: true });
}

// --- Lists ---------------------------------------------------------------------------------

function runsView(main, view) {
  const [, , match] = TABS.find(([id]) => id === view) ?? TABS[0];
  const search = h('input', { type: 'search', placeholder: 'Tìm theo nội dung', 'aria-label': 'Tìm lượt chạy' });
  const list = h('div', { className: 'card list' });
  let drawn = '';
  onLists = () => {
    if (!lists.runs) return;
    const words = search.value.trim().toLowerCase();
    const runs = lists.runs.filter((r) => match(r) && r.objective.toLowerCase().includes(words));
    const text = JSON.stringify([runs, words]);
    if (text === drawn) return;
    drawn = text;
    fill(list, runs.length ? runs.map(runRow)
      : words ? empty('search', 'Không có lượt chạy nào khớp.')
        : view === 'runs-waiting' ? empty('check', 'Không có việc nào chờ bạn duyệt.')
          : empty('activity', 'Chưa có lượt chạy nào ở đây.', 'Tạo yêu cầu mới'));
  };
  search.oninput = () => onLists();
  fill(main,
    h('div', { className: 'head' }, h('h1', {}, 'Lượt chạy'), h('div', { className: 'search' }, icon('search'), search)),
    h('div', { className: 'head' }, h('div', { className: 'tabs' }, TABS.map(([id, label]) =>
      h('a', { href: `#${id}`, 'aria-current': id === view ? 'page' : null }, label)))),
    list);
  onLists();
}

function incidentsView(main) {
  const list = h('div', { className: 'card list incidents' });
  onLists = () => {
    if (!lists.incidents) return;
    fill(list, lists.incidents.length ? lists.incidents.map((i) =>
      h('div', { className: 'item' }, severity(i.severity), h('strong', { title: i.title }, i.title),
        h('span', {}, h('code', {}, i.incident_id)), h('span', { className: 'num right' }, when(i.created_at))))
      : empty('siren', 'Chưa có incident nào.', 'Tạo yêu cầu mới'));
  };
  fill(main, h('div', { className: 'head' }, h('div', {}, h('h1', {}, 'Incident'), h('p', { className: 'soft' }, 'Mỗi incident ở đây đều đã có người duyệt.'))), list);
  onLists();
}

// --- One run -------------------------------------------------------------------------------

const PROVIDER = { mock: 'Model offline', gemini: 'Gemini', anthropic: 'Claude' };

/** One line of plain language for a tool result. */
function summary(tool, output) {
  if (tool === 'get_service_status') return `${output.service_name}: ${output.status}. ${output.message}`;
  if (tool === 'search_knowledge_base') return output.results.length ? output.results.map((r) => r.title).join(', ') : 'Không có tài liệu phù hợp';
  if (tool === 'create_incident') return `Đã tạo ${output.incident_id}`;
  return 'Đã chạy xong';
}

/** What a span's row says: [icon, class, title, subtitle]. */
function words(span, provider) {
  if (span.kind === 'llm') {
    const title = PROVIDER[provider] ?? provider;
    if (span.end === null) return ['sparkles', 'llm', title, 'Đang suy nghĩ…'];
    if (span.failed) return ['sparkles', 'failed', title, span.interrupted ? 'Bị ngắt' : `Bỏ qua câu trả lời lỗi: ${span.detail}`];
    return ['sparkles', 'llm', title, span.calls.length ? `Gọi ${span.calls.map((c) => c.name).join(', ')}` : 'Viết câu trả lời'];
  }
  if (span.kind === 'human') {
    const title = 'Người duyệt';
    if (span.end === null) return ['shield-check', 'human', title, `Đang chờ quyết định cho ${span.name}`];
    if (!span.decision) return ['shield-check', 'human', title, 'Chưa quyết định'];
    return ['shield-check', span.decision === 'approved' ? 'human' : 'failed', title,
      `${span.by} đã ${span.decision === 'approved' ? 'duyệt' : 'từ chối'}${span.reason ? `: ${span.reason}` : ''}`];
  }
  const retries = span.attempts.length;
  if (span.end === null) return ['wrench', 'tool', span.name, retries ? `Đang thử lại, lần ${retries + 1}` : 'Đang chạy…'];
  if (span.failed) return ['wrench', 'failed', span.name, span.error ? span.error.message : 'Bị ngắt'];
  return ['wrench', 'tool', span.name, `${retries ? `Thành công ở lần ${retries + 1}. ` : ''}${summary(span.name, span.output)}`];
}

function jsonSection(title, value) {
  const copy = h('button', { type: 'button', className: 'icon', title: 'Sao chép', 'aria-label': `Sao chép ${title}` }, icon('copy'));
  copy.onclick = async () => {
    try { await navigator.clipboard.writeText(JSON.stringify(value, null, 2)); fill(copy, icon('check')); } catch { fill(copy, icon('x')); }
    setTimeout(() => fill(copy, icon('copy')), 1500);
  };
  return h('section', {}, h('div', {}, h('h3', {}, title), copy), json(value));
}

function detailCard(span, provider) {
  const [symbol, kind, title] = words(span, provider);
  const facts = [['Thời gian', span.end === null ? 'Đang diễn ra' : duration(span.ms ?? span.end - span.start)]];
  const parts = [];
  if (span.kind === 'llm' && span.calls) {
    facts.push(['Token vào', number(span.inputTokens)], ['Token ra', number(span.outputTokens)]);
    if (span.text) parts.push(h('section', {}, h('h3', {}, 'Nội dung'), h('p', {}, span.text)));
    for (const call of span.calls) parts.push(jsonSection(call.name, call.arguments));
  }
  if (span.kind === 'human') {
    if (span.decision) facts.push(['Quyết định', span.decision === 'approved' ? 'Duyệt' : 'Từ chối'], ['Người quyết định', span.by]);
    if (span.reason) facts.push(['Lý do', span.reason]);
  }
  if (span.kind === 'tool') {
    facts.push(['Số lần thử', String(span.attempts.length + (span.failed ? 0 : 1) || 1)]);
    if (span.attempts.length) parts.push(h('section', {}, h('h3', {}, 'Lần thử lỗi'), span.attempts.map((a) => h('p', { className: 'error' }, `${a.number}. ${a.message}`))));
  }
  if (span.error?.outcome_unknown) parts.push(h('p', { className: 'error' }, 'Không rõ thao tác đã có hiệu lực hay chưa. Hãy kiểm tra trước khi làm lại.'));
  if (span.detail) parts.push(h('p', { className: 'error' }, span.detail));
  if (span.interrupted) parts.push(h('p', { className: 'error' }, REASON[span.interrupted] ?? span.interrupted));
  if (span.arguments) parts.push(jsonSection('Tham số', span.arguments));
  if (span.output) parts.push(jsonSection('Kết quả', span.output));
  else if (span.error) parts.push(jsonSection('Lỗi', span.error));
  return h('section', { className: `card detail ${kind}` },
    h('header', {}, icon(symbol), h('h2', {}, title)),
    h('dl', { className: 'facts' }, facts.map(([k, v]) => [h('dt', {}, k), h('dd', { className: 'num' }, v)])), parts);
}

function approvalCard(run, approval, refresh) {
  const name = h('input', { id: 'approver', value: store.get('localStorage', 'approver'), maxLength: 100, autocomplete: 'name' });
  const reason = h('input', { id: 'reason', maxLength: 1000 });
  const error = h('p', { className: 'error', role: 'alert' });
  name.oninput = () => { error.textContent = ''; };
  const decide = async (decision) => {
    if (!name.value.trim()) { error.textContent = 'Nhập tên người duyệt trước.'; name.focus(); return; }
    buttons.forEach((b) => { b.disabled = true; });
    error.textContent = '';
    store.set('localStorage', 'approver', name.value.trim());
    try {
      await api(`/runs/${run.id}/approvals/${approval.id}`, { decision, decided_by: name.value, reason: reason.value.trim() || null });
    } catch (exc) {
      error.textContent = exc.status === 409 ? 'Yêu cầu này đã được quyết định hoặc đã hết hạn.' : exc.message;
      buttons.forEach((b) => { b.disabled = false; });
    }
    refresh();
  };
  const buttons = [
    h('button', { type: 'button', id: 'approve', className: 'primary', onclick: () => decide('approve') }, icon('check'), approval.tool_name === 'create_incident' ? 'Duyệt và tạo incident' : 'Duyệt và chạy'),
    h('button', { type: 'button', id: 'reject', onclick: () => decide('reject') }, icon('x'), 'Từ chối'),
  ];
  const args = approval.arguments;
  const ticket = approval.tool_name === 'create_incident'
    ? [severity(args.severity), h('h3', {}, args.title), h('p', {}, args.description)]
    : [h('dl', {}, Object.entries(args).map(([k, v]) => [h('dt', {}, k), h('dd', {}, typeof v === 'string' ? v : JSON.stringify(v))]))];
  return h('section', { className: 'card ask' },
    h('header', {}, icon('shield-check'), h('h2', {}, approval.tool_name === 'create_incident' ? 'Tạo incident này?' : `Chạy ${approval.tool_name}?`), h('span', {}, `Hết hạn lúc ${when(approval.expires_at)}`)),
    h('div', { className: 'ticket' }, ticket),
    h('div', { className: 'decide' },
      h('div', { className: 'fields' }, h('label', {}, 'Tên người duyệt', name), h('label', {}, 'Lý do (không bắt buộc)', reason)),
      h('div', { className: 'row' }, buttons), error,
      h('p', { className: 'hint' }, 'Tên được ghi vào lịch sử nhưng chưa được xác thực.')));
}

function overviewCard(run) {
  const meter = (label, used, limit, text) =>
    h('div', { className: `meter ${used >= limit ? 'full' : ''}` }, h('span', {}, label), h('span', { className: 'num' }, text),
      h('div', {}, h('i', { style: { width: `${Math.min(100, (used / limit) * 100)}%` } })));
  const { limits, usage } = run;
  const facts = [['Model', run.model], ['Token vào', number(usage.input_tokens)], ['Token ra', number(usage.output_tokens)], ['Bắt đầu', when(run.created_at)], ['Mã', run.id]];
  return [h('h2', {}, 'Mức sử dụng'),
    h('div', { className: 'meters' },
      meter('Bước', run.steps, limits.max_steps, `${run.steps} / ${limits.max_steps}`),
      meter('Thời gian làm việc', run.active_seconds, limits.max_seconds, `${duration(run.active_seconds * 1000)} / ${duration(limits.max_seconds * 1000)}`),
      meter('Lần gọi tool', run.tool_calls.length, limits.max_tool_calls, `${run.tool_calls.length} / ${limits.max_tool_calls}`)),
    h('dl', { className: 'facts' }, facts.map(([k, v]) => [h('dt', {}, k), h('dd', { className: 'num' }, v)]))];
}

/** The timeline card. `update` redraws it in place, so focus and selection survive polling. */
function timeline(provider, signal, detailHome) {
  const narrow = matchMedia('(max-width: 820px)');
  const stacked = matchMedia('(max-width: 1180px)');
  const axis = h('div', { className: 'axis num', 'aria-hidden': 'true' });
  const list = h('ol');
  const card = h('section', { className: 'card trace' }, h('header', {}, h('h2', {}, 'Diễn biến'), axis), list);
  const rows = new Map();
  let spans = [];
  let chosen = null; // Set once the person picks a step; until then one is picked, trouble first.
  let detail = null;
  let detailText = '';

  const draw = () => {
    card.classList.toggle('narrow', narrow.matches);
    card.classList.toggle('wide', !narrow.matches);
    const { total, bars } = layout(spans, serverNow());
    fill(axis, [0, 0.5, 1].map((part) => h('span', {}, part ? duration(total * part) : '0')));
    for (const span of spans) {
      if (!rows.has(span.id)) {
        const button = h('button', { type: 'button', onclick: () => { chosen = chosen === span.id && stacked.matches ? '' : span.id; draw(); } });
        rows.set(span.id, h('li', {}, button));
        list.append(rows.get(span.id));
      }
      const button = rows.get(span.id).firstChild;
      const [symbol, kind, title, subtitle] = words(span, provider);
      const active = (chosen ?? (stacked.matches ? '' : auto())) === span.id;
      button.className = `span ${kind} ${span.kind === 'llm' ? '' : 'nested'}`;
      button.setAttribute('aria-pressed', String(active));
      const human = span.kind === 'human';
      const time = span.end === null ? duration(Math.max(0, serverNow() - span.start)) : duration(span.ms ?? span.end - span.start);
      fill(button, h('span', { className: 'badge' }, icon(symbol)),
        h('span', { className: 'what' }, h('b', {}, span.kind === 'tool' ? h('code', {}, title) : title), h('small', {}, subtitle)),
        h('time', {}, time),
        h('span', { className: 'track' }, bars.get(span.id).map((bar) =>
          h('i', {
            className: human ? 'pause' : bar.retry ? 'retry' : '',
            style: { left: `min(${bar.left}%, 100% - ${human ? 12 : 4}px)`, width: `${bar.width}%` },
          }))));
    }
    drawDetail();
  };
  const auto = () => {
    const tools = spans.filter((s) => s.kind === 'tool' && s.end !== null);
    return (tools.findLast((s) => s.failed || s.attempts.length) ?? tools.at(-1) ?? spans.at(-1))?.id;
  };
  const drawDetail = () => {
    const id = chosen ?? (stacked.matches ? '' : auto());
    const span = spans.find((s) => s.id === id);
    const text = JSON.stringify([span, stacked.matches]);
    if (text === detailText) return; // Keep scroll position and text selection.
    detailText = text;
    detail?.remove();
    detail = span ? detailCard(span, provider) : null;
    if (detail) (stacked.matches ? rows.get(id) : detailHome).append(detail);
  };
  for (const query of [narrow, stacked]) query.addEventListener('change', draw, { signal });
  return { card, update(next) { spans = next; if (spans.length) draw(); } };
}

const sleep = (ms, signal) =>
  new Promise((resolve) => {
    if (signal.aborted) { resolve(); return; }
    const timer = setTimeout(resolve, ms);
    signal.addEventListener('abort', () => { clearTimeout(timer); resolve(); }, { once: true });
  });

async function runView(main, id, signal) {
  const title = h('div', { className: 'title' }, h('h1', {}, 'Đang tải…'));
  const outcome = h('div', { className: 'outcome', 'aria-live': 'polite' });
  const overview = h('section', { className: 'card overview', hidden: true });
  const inspect = h('div', { className: 'inspect' }, overview);
  const left = h('div', {}, outcome);
  const cards = new Map();
  let line = null;
  let live = null;
  let wake = () => {};
  let first = true;
  fill(main,
    h('div', { className: 'crumb' }, h('a', { href: '#runs' }, 'Lượt chạy'), icon('chevron-right'), h('code', {}, id.slice(0, 12))),
    title, h('div', { className: 'run' }, left, inspect));

  while (!signal.aborted) {
    let run;
    let events;
    try {
      // The run first: if it has ended, the trace read after it is complete.
      run = await api(`/runs/${id}`);
      events = await api(`/runs/${id}/trace`);
    } catch (exc) {
      if (signal.aborted) return;
      if (exc.status === 401) { askKey(); return; }
      if (exc.status === 404) { fill(main, h('div', { className: 'card' }, empty('search', 'Không tìm thấy lượt chạy này.', 'Tạo yêu cầu mới'))); return; }
      await sleep(2000, signal);
      continue;
    }
    if (signal.aborted) return;

    const ended = run.finished_at !== null;
    const act = (label, symbol, action) => h('button', {
      type: 'button',
      onclick: async (e) => {
        e.currentTarget.disabled = true;
        try { await action(); } catch { /* The next refresh shows the real state. */ }
        wake();
      },
    }, icon(symbol), label);
    fill(title, h('div', {}, h('h1', {}, run.objective), status(run.status)),
      h('div', { className: 'row' }, ended
        ? act('Chạy lại', 'rotate-ccw', () => start(run.objective, run.limits))
        : act('Huỷ', 'ban', () => api(`/runs/${id}/cancel`, {}))));
    overview.hidden = false;
    fill(overview, overviewCard(run));

    const pending = new Set(run.pending_approvals.map((a) => a.id));
    for (const [key, card] of cards) if (!pending.has(key)) { card.remove(); cards.delete(key); }
    for (const approval of run.pending_approvals) {
      if (cards.has(approval.id)) continue; // Keep what the person is typing.
      const card = approvalCard(run, approval, () => wake());
      cards.set(approval.id, card);
      outcome.append(card);
    }
    if (run.status === 'running') {
      live ??= h('div', { className: 'card live' }, h('i', { className: 'dot' }), h('span', {}));
      const last = events.at(-1)?.type;
      live.lastChild.textContent = last === 'llm.request' ? 'Model đang suy nghĩ' : last === 'tool.attempt_failed' ? 'Đang thử lại tool' : 'Đang chạy';
      if (!live.isConnected) outcome.append(live);
    } else live?.remove();
    if (ended) {
      const good = run.status === 'completed';
      fill(outcome, h('section', { className: `card answer ${good ? '' : 'bad'}` },
        h('h2', {}, icon(good ? 'check' : 'circle-alert'), good ? 'Trả lời' : REASON[run.stop_reason] ?? run.stop_reason),
        good ? markdown(run.final_answer || '(trống)') : run.error && h('p', { className: 'soft' }, run.error)));
    }

    if (!line) { line = timeline(run.provider, signal, inspect); left.append(line.card); }
    const spans = toSpans(events);
    line.card.hidden = !spans.length;
    line.update(spans);

    if (!first || !ended) refreshLists();
    first = false;
    if (ended) return;
    const pause = new AbortController();
    wake = () => pause.abort();
    signal.addEventListener('abort', wake, { once: true });
    await sleep(run.status === 'running' ? 500 : 2000, pause.signal);
  }
}

// --- API key, theme, routing -----------------------------------------------------------------

function askKey() {
  const wrong = store.get('sessionStorage', 'api-key');
  const key = h('input', { id: 'api-key', type: 'password', required: true, autocomplete: 'off' });
  const form = h('form', {}, h('label', {}, 'Khoá API', key), h('button', { type: 'submit', className: 'primary' }, 'Tiếp tục'));
  form.onsubmit = (e) => { e.preventDefault(); store.set('sessionStorage', 'api-key', key.value); route(); };
  onLists = () => {};
  fill($('main'), h('div', { className: 'card gate' }, h('h1', {}, 'Server này cần khoá'),
    h('p', { className: 'soft' }, 'Nhập giá trị HARNESS_API_KEY của server. Khoá chỉ được giữ tới khi bạn đóng tab.'),
    wrong && h('p', { className: 'error', role: 'alert' }, 'Khoá vừa nhập không đúng.'), form));
  key.focus();
}

const THEMES = { '': ['monitor', 'Giao diện: theo hệ thống', 'light'], light: ['sun', 'Giao diện: sáng', 'dark'], dark: ['moon', 'Giao diện: tối', ''] };
function drawTheme() {
  const [symbol, label] = THEMES[document.documentElement.dataset.theme ?? ''];
  fill($('theme'), icon(symbol));
  $('theme').title = label;
  $('theme').setAttribute('aria-label', label);
}
$('theme').onclick = () => {
  const next = THEMES[document.documentElement.dataset.theme ?? ''][2];
  if (next) document.documentElement.dataset.theme = next;
  else delete document.documentElement.dataset.theme;
  store.set('localStorage', 'theme', next);
  drawTheme();
};

/** Each view gets a signal, so its polling stops when the person leaves it. */
let current = new AbortController();
function route() {
  current.abort();
  current = new AbortController();
  onLists = () => {};
  const main = $('main');
  const view = location.hash.slice(1);
  if (view.startsWith('run_')) runView(main, encodeURIComponent(view), current.signal);
  else if (view.startsWith('runs')) runsView(main, view);
  else if (view === 'incidents') incidentsView(main);
  else newView(main);
  drawNav();
  scrollTo(0, 0);
  refreshLists();
}

addEventListener('hashchange', route);
setInterval(() => { if (!document.hidden) refreshLists(); }, 4000);
api('/health').then(({ provider, model }) => {
  fill($('model'), h('i', { className: 'dot', style: { '--c': provider === 'mock' ? 'var(--soft)' : 'var(--tool)' } }),
    h('span', {}, PROVIDER[provider] ?? provider), h('small', {}, provider === 'mock' ? 'Dữ liệu mô phỏng' : model));
}).catch(() => {});
drawTheme();
route();
