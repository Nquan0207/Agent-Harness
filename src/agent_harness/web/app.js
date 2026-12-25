// Views, routing and polling. See trace.js for the timeline logic and ui.js for building blocks.

import { api, serverNow } from './api.js';
import { duration, language, number, setLanguage, t, when } from './i18n.js';
import { layout, toSpans } from './trace.js';
import { $, fill, h, icon, json, markdown, severity, store } from './ui.js';

const EXAMPLES = [['siren', 'human'], ['rotate-ccw', 'llm'], ['circle-alert', 'failed'], ['file-search', 'tool']];
const TABS = [
  ['runs', 'all', () => true],
  ['runs-waiting', 'approvals', (r) => r.status === 'awaiting_approval'],
  ['runs-running', 'running', (r) => r.status === 'running'],
  ['runs-done', 'done', (r) => r.status === 'completed'],
  ['runs-stopped', 'stopped', (r) => ['failed', 'limit_exceeded', 'cancelled'].includes(r.status)],
];
const status = (name) => h('span', { className: `status ${name}` }, h('i', { className: 'dot' }), t(name));

/** What the person typed, kept while the language changes. */
const drafts = {};
const draft = (id) => { const value = drafts[id]; delete drafts[id]; return value; };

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
  const text = JSON.stringify([language, view, waiting, lists.incidents?.length]);
  if (text === navText) return; // Keep focus when nothing changed.
  navText = text;
  document.title = `${waiting ? `(${waiting}) ` : ''}Agent Harness`;
  const link = (id, symbol, label, count, hot, active) =>
    h('a', { href: `#${id}`, 'aria-current': active ? 'page' : null }, icon(symbol), label,
      count ? h('b', { className: hot ? 'hot' : '' }, count) : null);
  fill($('nav'),
    link('new', 'plus', t('new'), 0, false, view === 'new'),
    link('runs-waiting', 'shield-check', t('approvals'), waiting, true, view === 'runs-waiting'),
    link('runs', 'activity', t('runs'), 0, false, view.startsWith('run') && view !== 'runs-waiting'),
    link('incidents', 'siren', t('incidents'), lists.incidents?.length, false, view === 'incidents'));
}

function runRow(run) {
  return h('a', { className: 'item', href: `#${run.id}` },
    h('strong', { title: run.objective }, run.objective), status(run.status),
    h('span', { className: 'num right steps' }, t('steps', run.steps)),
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

/** Show the server's limits as faint text. A request can only lower them, so they are the maximum. */
function drawLimits(panel) {
  if (!server || !panel) return;
  for (const input of panel.querySelectorAll('input')) input.placeholder = input.max = server.limits[input.id];
}

function newView(main) {
  const objective = h('textarea', {
    id: 'objective', required: true, minLength: 3, maxLength: 4000, 'aria-label': t('request'),
    placeholder: t('placeholder'), value: draft('objective'),
  });
  const field = (id, label) => h('label', {}, label, h('input', { id, type: 'number', min: 1, value: draft(id) }));
  const fields = ['max_steps', 'max_seconds', 'max_tool_calls'];
  const limits = h('div', { className: 'limits', id: 'limits', hidden: true },
    field(fields[0], t('maxSteps')), field(fields[1], t('maxSeconds')), field(fields[2], t('maxTools')));
  drawLimits(limits);
  const toggle = h('button', { type: 'button', className: 'ghost', 'aria-expanded': 'false', 'aria-controls': 'limits' }, icon('sliders-horizontal'), t('limits'));
  const open = (yes) => { limits.hidden = !yes; toggle.setAttribute('aria-expanded', String(yes)); };
  toggle.onclick = () => open(limits.hidden);
  const submit = h('button', { type: 'submit', className: 'primary' }, t('start'), icon('arrow-up'));
  const error = h('p', { className: 'error', role: 'alert' });
  const form = h('form', { className: 'composer card' }, objective, limits, h('div', { className: 'bar' }, toggle, submit));
  // The browser cannot point at a wrong number in a closed panel.
  limits.addEventListener('invalid', () => open(true), true);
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
    fill(waiting, h('h2', {}, t('waitingForYou')), h('div', { className: 'card list' }, runs.map(runRow)));
  };
  fill(main, h('div', { className: 'home' },
    h('h1', {}, t('heading')),
    h('p', {}, t('intro')),
    form, error,
    h('div', { className: 'examples' }, EXAMPLES.map(([symbol, kind], i) => {
      const [text, note] = t('examples')[i];
      return h('button', { type: 'button', className: kind, onclick: () => { objective.value = text; objective.focus(); } }, icon(symbol), text, h('small', {}, note));
    })),
    waiting));
  onLists();
  objective.focus({ preventScroll: true });
}

// --- Lists ---------------------------------------------------------------------------------

function runsView(main, view) {
  const [, , match] = TABS.find(([id]) => id === view) ?? TABS[0];
  const search = h('input', { type: 'search', placeholder: t('searchPlaceholder'), 'aria-label': t('searchLabel'), value: draft('search'), id: 'search' });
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
      : words ? empty('search', t('noMatch'))
        : view === 'runs-waiting' ? empty('check', t('nothingWaiting'))
          : empty('activity', t('noRuns'), t('createRequest')));
  };
  search.oninput = () => onLists();
  fill(main,
    h('div', { className: 'head' }, h('h1', {}, t('runs')), h('div', { className: 'search' }, icon('search'), search)),
    h('div', { className: 'head' }, h('div', { className: 'tabs' }, TABS.map(([id, label]) =>
      h('a', { href: `#${id}`, 'aria-current': id === view ? 'page' : null }, t(label))))),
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
      : empty('siren', t('noIncidents'), t('createRequest')));
  };
  fill(main, h('div', { className: 'head' }, h('div', {}, h('h1', {}, t('incidents')), h('p', { className: 'soft' }, t('incidentsNote')))), list);
  onLists();
}

// --- One run -------------------------------------------------------------------------------

const provider = (name) => ({ mock: t('mockModel'), gemini: 'Gemini', anthropic: 'Claude' })[name] ?? name;

/** One line of plain language for a tool result. */
function summary(tool, output) {
  if (tool === 'get_service_status') return `${output.service_name}: ${output.status}. ${output.message}`;
  if (tool === 'search_knowledge_base') return output.results.length ? output.results.map((r) => r.title).join(', ') : t('noArticles');
  if (tool === 'create_incident') return t('created', output.incident_id);
  return t('finished');
}

/** What a span's row says: [icon, class, title, subtitle]. */
function words(span, providerName) {
  if (span.kind === 'llm') {
    const title = provider(providerName);
    if (span.end === null) return ['sparkles', 'llm', title, t('thinking')];
    if (span.failed) return ['sparkles', 'failed', title, span.interrupted ? t('interrupted') : t('badAnswer', span.detail)];
    return ['sparkles', 'llm', title, span.calls.length ? t('calls', span.calls.map((c) => c.name).join(', ')) : t('writesAnswer')];
  }
  if (span.kind === 'human') {
    const title = t('approver');
    if (span.end === null) return ['shield-check', 'human', title, t('waitingFor', span.name)];
    if (!span.decision) return ['shield-check', 'human', title, t('undecided')];
    return ['shield-check', span.decision === 'approved' ? 'human' : 'failed', title,
      t(span.decision === 'approved' ? 'approvedBy' : 'rejectedBy', span.by) + (span.reason ? `: ${span.reason}` : '')];
  }
  const retries = span.attempts.length;
  if (span.end === null) return ['wrench', 'tool', span.name, retries ? t('retrying', retries + 1) : t('runningTool')];
  if (span.failed) return ['wrench', 'failed', span.name, span.error ? span.error.message : t('interrupted')];
  return ['wrench', 'tool', span.name, (retries ? t('succeededOn', retries + 1) : '') + summary(span.name, span.output)];
}

function jsonSection(title, value) {
  const copy = h('button', { type: 'button', className: 'icon', title: t('copy'), 'aria-label': t('copyWhat', title) }, icon('copy'));
  copy.onclick = async () => {
    try { await navigator.clipboard.writeText(JSON.stringify(value, null, 2)); fill(copy, icon('check')); } catch { fill(copy, icon('x')); }
    setTimeout(() => fill(copy, icon('copy')), 1500);
  };
  return h('section', {}, h('div', {}, h('h3', {}, title), copy), json(value));
}

function detailCard(span, providerName) {
  const [symbol, kind, title] = words(span, providerName);
  const facts = [[t('duration'), span.end === null ? t('inProgress') : duration(span.ms ?? span.end - span.start)]];
  const parts = [];
  if (span.kind === 'llm' && span.calls) {
    facts.push([t('tokensIn'), number(span.inputTokens)], [t('tokensOut'), number(span.outputTokens)]);
    if (span.text) parts.push(h('section', {}, h('h3', {}, t('content')), h('p', {}, span.text)));
    for (const call of span.calls) parts.push(jsonSection(call.name, call.arguments));
  }
  if (span.kind === 'human') {
    if (span.decision) facts.push([t('decision'), t(span.decision)], [t('decidedBy'), span.by]);
    if (span.reason) facts.push([t('reason'), span.reason]);
  }
  if (span.kind === 'tool') {
    facts.push([t('attempts'), String(span.attempts.length + (span.failed ? 0 : 1) || 1)]);
    if (span.attempts.length) parts.push(h('section', {}, h('h3', {}, t('failedAttempts')), span.attempts.map((a) => h('p', { className: 'error' }, `${a.number}. ${a.message}`))));
  }
  if (span.error?.outcome_unknown) parts.push(h('p', { className: 'error' }, t('unknownOutcome')));
  if (span.detail) parts.push(h('p', { className: 'error' }, span.detail));
  if (span.interrupted) parts.push(h('p', { className: 'error' }, t(span.interrupted)));
  if (span.arguments) parts.push(jsonSection(t('arguments'), span.arguments));
  if (span.output) parts.push(jsonSection(t('result'), span.output));
  else if (span.error) parts.push(jsonSection(t('error'), span.error));
  return h('section', { className: `card detail ${kind}` },
    h('header', {}, icon(symbol), h('h2', {}, title)),
    h('dl', { className: 'facts' }, facts.map(([k, v]) => [h('dt', {}, k), h('dd', { className: 'num' }, v)])), parts);
}

function approvalCard(run, approval, refresh) {
  const name = h('input', { id: 'approver', value: draft('approver') ?? store.get('localStorage', 'approver'), maxLength: 100, autocomplete: 'name' });
  const reason = h('input', { id: 'reason', maxLength: 1000, value: draft('reason') });
  const error = h('p', { className: 'error', role: 'alert' });
  name.oninput = () => { error.textContent = ''; };
  const decide = async (decision) => {
    if (!name.value.trim()) { error.textContent = t('nameFirst'); name.focus(); return; }
    buttons.forEach((b) => { b.disabled = true; });
    error.textContent = '';
    store.set('localStorage', 'approver', name.value.trim());
    try {
      await api(`/runs/${run.id}/approvals/${approval.id}`, { decision, decided_by: name.value, reason: reason.value.trim() || null });
    } catch (exc) {
      error.textContent = exc.status === 409 ? t('alreadyDecided') : exc.message;
      buttons.forEach((b) => { b.disabled = false; });
    }
    refresh();
  };
  const buttons = [
    h('button', { type: 'button', id: 'approve', className: 'primary', onclick: () => decide('approve') }, icon('check'), approval.tool_name === 'create_incident' ? t('approveIncident') : t('approveTool')),
    h('button', { type: 'button', id: 'reject', onclick: () => decide('reject') }, icon('x'), t('reject')),
  ];
  const args = approval.arguments;
  const ticket = approval.tool_name === 'create_incident'
    ? [severity(args.severity), h('h3', {}, args.title), h('p', {}, args.description)]
    : [h('dl', {}, Object.entries(args).map(([k, v]) => [h('dt', {}, k), h('dd', {}, typeof v === 'string' ? v : JSON.stringify(v))]))];
  return h('section', { className: 'card ask' },
    h('header', {}, icon('shield-check'), h('h2', {}, approval.tool_name === 'create_incident' ? t('askIncident') : t('askTool', approval.tool_name)), h('span', {}, t('expires', when(approval.expires_at)))),
    h('div', { className: 'ticket' }, ticket),
    h('div', { className: 'decide' },
      h('div', { className: 'fields' }, h('label', {}, t('yourName'), name), h('label', {}, t('reasonOptional'), reason)),
      h('div', { className: 'row' }, buttons), error,
      h('p', { className: 'hint' }, t('nameNote'))));
}

function overviewCard(run) {
  const meter = (label, used, limit, text) =>
    h('div', { className: `meter ${used >= limit ? 'full' : ''}` }, h('span', {}, label), h('span', { className: 'num' }, text),
      h('div', {}, h('i', { style: { width: `${Math.min(100, (used / limit) * 100)}%` } })));
  const { limits, usage } = run;
  const facts = [[t('model'), run.model], [t('tokensIn'), number(usage.input_tokens)], [t('tokensOut'), number(usage.output_tokens)], [t('started'), when(run.created_at)], [t('id'), run.id]];
  return [h('h2', {}, t('usage')),
    h('div', { className: 'meters' },
      meter(t('stepMeter'), run.steps, limits.max_steps, `${run.steps} / ${limits.max_steps}`),
      meter(t('timeMeter'), run.active_seconds, limits.max_seconds, `${duration(run.active_seconds * 1000)} / ${duration(limits.max_seconds * 1000)}`),
      meter(t('toolMeter'), run.tool_calls.length, limits.max_tool_calls, `${run.tool_calls.length} / ${limits.max_tool_calls}`)),
    h('dl', { className: 'facts' }, facts.map(([k, v]) => [h('dt', {}, k), h('dd', { className: 'num' }, v)]))];
}

/** The timeline card. `update` redraws it in place, so focus and selection survive polling. */
function timeline(providerName, signal, detailHome) {
  const narrow = matchMedia('(max-width: 820px)');
  const stacked = matchMedia('(max-width: 1180px)');
  const axis = h('div', { className: 'axis num', 'aria-hidden': 'true' });
  const list = h('ol');
  const card = h('section', { className: 'card trace' }, h('header', {}, h('h2', {}, t('timeline')), axis), list);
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
      const [symbol, kind, title, subtitle] = words(span, providerName);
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
    detail = span ? detailCard(span, providerName) : null;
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
  const title = h('div', { className: 'title' }, h('h1', {}, t('loading')));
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
    h('div', { className: 'crumb' }, h('a', { href: '#runs' }, t('runs')), icon('chevron-right'), h('code', {}, id.slice(0, 12))),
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
      if (exc.status === 404) { fill(main, h('div', { className: 'card' }, empty('search', t('notFound'), t('createRequest')))); return; }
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
        ? act(t('runAgain'), 'rotate-ccw', () => start(run.objective, run.limits))
        : act(t('cancel'), 'ban', () => api(`/runs/${id}/cancel`, {}))));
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
      live.lastChild.textContent = last === 'llm.request' ? t('modelThinking') : last === 'tool.attempt_failed' ? t('retryingTool') : t('working');
      if (!live.isConnected) outcome.append(live);
    } else live?.remove();
    if (ended) {
      const good = run.status === 'completed';
      fill(outcome, h('section', { className: `card answer ${good ? '' : 'bad'}` },
        h('h2', {}, icon(good ? 'check' : 'circle-alert'), t(good ? 'answer' : run.stop_reason)),
        good ? markdown(run.final_answer || t('empty')) : run.error && h('p', { className: 'soft' }, run.error)));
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
  const form = h('form', {}, h('label', {}, t('apiKey'), key), h('button', { type: 'submit', className: 'primary' }, t('continue')));
  form.onsubmit = (e) => { e.preventDefault(); store.set('sessionStorage', 'api-key', key.value); route(); };
  onLists = () => {};
  fill($('main'), h('div', { className: 'card gate' }, h('h1', {}, t('needKey')),
    h('p', { className: 'soft' }, t('keyNote')),
    wrong && h('p', { className: 'error', role: 'alert' }, t('wrongKey')), form));
  key.focus();
}

const THEMES = { '': ['monitor', 'themeAuto', 'light'], light: ['sun', 'themeLight', 'dark'], dark: ['moon', 'themeDark', ''] };
function drawTheme() {
  const [symbol, label] = THEMES[document.documentElement.dataset.theme ?? ''];
  fill($('theme'), icon(symbol));
  $('theme').title = t(label);
  $('theme').setAttribute('aria-label', t(label));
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

addEventListener('hashchange', () => {
  for (const id of Object.keys(drafts)) delete drafts[id]; // Never carry a reason over to another run.
  route();
});
setInterval(() => { if (!document.hidden) refreshLists(); }, 4000);

let server = null;
/** The words outside the views: the frame, the theme button and the language button. */
function drawFrame() {
  drawTheme();
  fill($('language'), language === 'en' ? 'VI' : 'EN');
  $('language').title = t('switchLanguage');
  $('language').setAttribute('aria-label', t('switchLanguage'));
  $('language').lang = language === 'en' ? 'vi' : 'en';
  $('docs').textContent = t('apiDocs');
  $('offline').textContent = t('offline');
  $('nav').setAttribute('aria-label', t('mainNav'));
  if (!server) return;
  const mock = server.provider === 'mock';
  fill($('model'), h('i', { className: 'dot', style: { '--c': mock ? 'var(--soft)' : 'var(--tool)' } }),
    h('span', {}, provider(server.provider)), h('small', {}, mock ? t('mockData') : server.model));
}
$('language').onclick = () => {
  for (const field of $('main').querySelectorAll('input[id]:not([type=password]), textarea[id]')) if (field.value) drafts[field.id] = field.value;
  setLanguage(language === 'en' ? 'vi' : 'en');
  drawFrame();
  route();
  for (const id of Object.keys(drafts)) if (!['approver', 'reason'].includes(id)) delete drafts[id];
};

setLanguage(language);
drawFrame();
api('/health').then((health) => { server = health; drawFrame(); drawLimits($('limits')); }).catch(() => {});
route();
