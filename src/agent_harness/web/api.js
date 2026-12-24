// Client for the harness's public HTTP API.

import { t } from './i18n.js';
import { $, store } from './ui.js';

export class ApiError extends Error {
  constructor(status, message) { super(message); this.status = status; }
}

/** Server clock minus browser clock, in ms, so that live timers are right on any machine. */
let skew = 0;
export const serverNow = () => Date.now() + skew;

export async function api(path, body) {
  const headers = {};
  const key = store.get('sessionStorage', 'api-key');
  if (key) headers['X-API-Key'] = key;
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  let response;
  try {
    response = await fetch(path, {
      method: body === undefined ? 'GET' : 'POST',
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    $('offline').hidden = false;
    throw new ApiError(0, t('noConnection'));
  }
  $('offline').hidden = true;
  // The Date header has whole seconds; ignore differences it cannot measure.
  const drift = Date.parse(response.headers.get('date')) + 500 - Date.now();
  skew = Math.abs(drift) > 1500 ? drift : 0;
  const data = await response.json().catch(() => null);
  if (response.ok) return data;
  const detail = data?.detail;
  throw new ApiError(response.status, Array.isArray(detail)
    ? detail.map((d) => `${d.loc?.at(-1)}: ${d.msg}`).join('; ')
    : detail || t('serverError', response.status));
}
