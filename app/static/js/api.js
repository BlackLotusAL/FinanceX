// HTTP 请求封装、防重复提交与全局元数据缓存
export const state = { meta: null };

export async function api(method, path, body) {
  const opt = { method, headers: {} };
  if (body !== undefined) {
    opt.headers['Content-Type'] = 'application/json';
    opt.body = JSON.stringify(body);
  }
  const r = await fetch(path, opt);
  let data = null;
  try { data = await r.json(); } catch { /* empty */ }
  if (!r.ok) throw new Error((data && data.error) || `请求失败（${r.status}）`);
  return data;
}

export const get = p => api('GET', p);
export const post = (p, b) => api('POST', p, b ?? {});
export const put = (p, b) => api('PUT', p, b ?? {});
export const del = p => api('DELETE', p);

export async function loadMeta() {
  state.meta = await get('/api/meta');
  return state.meta;
}

const pending = new Set();
export const busyAttr = key => (pending.has(key) ? ' disabled aria-busy="true"' : '');
export function once(key, fn) {
  return async (...args) => {
    if (pending.has(key)) return;
    pending.add(key);
    document.querySelectorAll(`[data-once="${key}"]`).forEach(b => { b.disabled = true; });
    try { return await fn(...args); } finally {
      pending.delete(key);
      document.querySelectorAll(`[data-once="${key}"]`).forEach(b => { b.disabled = false; });
    }
  };
}

export function qs() {
  const h = location.hash.split('?')[1] || '';
  return Object.fromEntries(new URLSearchParams(h));
}

export function go(hash) {
  if (location.hash === hash) window.dispatchEvent(new HashChangeEvent('hashchange'));
  else location.hash = hash;
}
