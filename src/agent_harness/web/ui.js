// Small building blocks. Text from the model, the tools and other people always becomes a text
// node, never HTML.

export const $ = (id) => document.getElementById(id);

/** Build an element. Strings become text nodes; null, undefined and false children are skipped. */
export function h(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === null || value === undefined || value === false) continue;
    if (key === 'style') for (const [name, v] of Object.entries(value)) node.style.setProperty(name, v);
    else if (key in node) node[key] = value;
    else node.setAttribute(key, value);
  }
  node.append(...present(children));
  return node;
}

/** Replace the children of `node`, with the same rules as `h`. */
export const fill = (node, ...children) => node.replaceChildren(...present(children));
const present = (children) => children.flat(Infinity).filter((c) => c !== null && c !== undefined && c !== false);

export function icon(name) {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  const use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
  use.setAttribute('href', `/web/icons.svg#${name}`);
  svg.setAttribute('aria-hidden', 'true');
  svg.append(use);
  return svg;
}

/** Browser storage can be blocked; the page works without it. */
export const store = {
  get(area, key) { try { return window[area].getItem(key) ?? ''; } catch { return ''; } },
  set(area, key, value) { try { window[area].setItem(key, value); } catch { /* Not saved. */ } },
};

export const number = (n) => n.toLocaleString('vi-VN');
export const duration = (ms) => {
  if (ms > 0 && ms < 1) return '<1 ms';
  const seconds = Math.floor((ms % 60_000) / 1000);
  if (ms >= 60_000) return `${Math.floor(ms / 60_000)} phút${seconds ? ` ${seconds} giây` : ''}`;
  return ms >= 1000 ? `${number(Math.round(ms / 100) / 10)} giây` : `${number(Math.round(ms))} ms`;
};
export function when(iso) {
  const date = new Date(iso);
  const today = date.toDateString() === new Date().toDateString();
  return date.toLocaleString('vi-VN', today
    ? { hour: '2-digit', minute: '2-digit' }
    : { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' });
}

const STATUS = {
  running: 'Đang chạy',
  awaiting_approval: 'Chờ duyệt',
  completed: 'Hoàn thành',
  failed: 'Thất bại',
  limit_exceeded: 'Chạm giới hạn',
  cancelled: 'Đã huỷ',
};
export const status = (name) => h('span', { className: `status ${name}` }, h('i', { className: 'dot' }), STATUS[name] ?? name);
export const severity = (level) => h('span', { className: `sev ${level}` }, level);

/** The small part of Markdown that models use in answers: lists, headings, bold and code. */
export function markdown(text) {
  const inline = (line) =>
    line.split(/(\*\*[^*]+\*\*|`[^`]+`)/).map((part) => {
      if (/^\*\*.+\*\*$/.test(part)) return h('strong', {}, part.slice(2, -2).replaceAll('`', ''));
      if (/^`.+`$/.test(part)) return h('code', {}, part.slice(1, -1));
      return part;
    });
  const blocks = [];
  let list = null;
  for (const line of text.split('\n')) {
    const item = line.match(/^\s*(?:[-*•]|\d+[.)])\s+(.*)/);
    if (item) {
      if (!list) blocks.push((list = h('ul')));
      list.append(h('li', {}, inline(item[1])));
    } else if (line.trim()) {
      list = null;
      const heading = line.match(/^#+\s+(.*)/);
      blocks.push(h('p', {}, heading ? h('strong', {}, heading[1].replaceAll('**', '')) : inline(line)));
    }
  }
  return blocks;
}

/** Pretty-printed JSON with coloured keys, strings and numbers. */
export function json(value) {
  const text = JSON.stringify(value, null, 2);
  const pre = h('pre', { tabIndex: 0 });
  let end = 0;
  for (const match of text.matchAll(/("(?:\\.|[^"\\])*")(\s*:)?|\b(?:-?\d+(?:\.\d+)?(?:e[+-]?\d+)?|true|false|null)\b/gi)) {
    pre.append(text.slice(end, match.index));
    const [whole, string, colon] = match;
    pre.append(h('span', { className: colon ? 'k' : string ? 's' : 'n' }, string ?? whole), colon ?? '');
    end = match.index + whole.length;
  }
  pre.append(text.slice(end));
  return pre;
}
