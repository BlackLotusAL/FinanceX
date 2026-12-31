// 公共顶栏、报头、扁平分类下拉、Toast 与确认弹层
import { state } from './api.js';
import { esc, stripDate, TYPE_NAME } from './fmt.js';

const DROP_ICON = '<svg width="18" height="18" viewBox="0 0 22 22" aria-hidden="true"><path d="M11 2v13M5 10l6 6 6-6M3 20h16" fill="none" stroke="#24399A" stroke-width="2.4"></path></svg>';

export function strip(left, right) {
  return `<div class="strip"><div><span style="display:flex;align-items:center;gap:14px">${left}</span><span style="display:flex;gap:18px;align-items:center">${right}</span></div></div>`;
}

export function mainStrip() {
  return strip(`<span>${stripDate()}</span>`, `<a href="#/settings">分类与备份</a>`);
}

export function backStrip(href, label, title) {
  return strip(`<a href="${href}" class="back">← ${esc(label)}</a><span>${esc(title)}</span>`, `<span>${stripDate()}</span>`);
}

export function header(active) {
  const a = k => (k === active ? ' class="on"' : '');
  return `<header>
<div class="mast"><a class="logo" href="#/overview">FinanceX<i> Daily</i></a><a class="drop" href="#/import">${DROP_ICON}<span>导入账单</span></a></div>
<nav class="nav"><a${a('overview')} href="#/overview">总览</a><a${a('bills')} href="#/bills">账单</a><a${a('is')} href="#/is">利润表</a></nav>
</header>`;
}

export function catsByType(type) {
  const grps = type === 'income' ? ['salary', 'invest'] : ['deduct', 'consume'];
  return (state.meta?.categories || []).filter(c => grps.includes(c.grp));
}

export function catOptions(type, selected, placeholder = '未分类') {
  const cats = catsByType(type);
  let html = `<option value=""${!selected ? ' selected' : ''}>${esc(placeholder)}</option>`;
  for (const c of cats) {
    html += `<option value="${c.id}"${c.id === selected ? ' selected' : ''}>${esc(c.name)}</option>`;
  }
  return html;
}

export function typeOptions(t) {
  return ['income', 'expense'].map(k => `<option value="${k}"${k === t ? ' selected' : ''}>${TYPE_NAME[k]}</option>`).join('');
}

let toastTimer;
export function toast(msg, err = false) {
  document.querySelector('.toast')?.remove();
  const el = document.createElement('div');
  el.className = 'toast' + (err ? ' err' : '');
  el.setAttribute('role', 'status');
  el.textContent = msg;
  document.body.appendChild(el);
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.remove(), err ? 5000 : 2600);
}

export function fail(e) { toast(e.message || String(e), true); }

export function confirmBox(title, text, ok = '确定', danger = false) {
  return new Promise(resolve => {
    const bg = document.createElement('div');
    bg.className = 'modal-bg';
    bg.innerHTML = `<div class="modal" role="dialog" aria-modal="true" aria-label="${esc(title)}"><h2>${esc(title)}</h2><p>${text}</p>
<div class="acts"><button type="button" class="btn" data-r="0">取消</button><button type="button" class="btn pri" data-r="1"${danger ? ' style="background:#B3261E;border-color:#B3261E"' : ''}>${esc(ok)}</button></div></div>`;
    const done = v => { bg.remove(); document.removeEventListener('keydown', key); resolve(v); };
    const key = e => { if (e.key === 'Escape') done(false); };
    bg.addEventListener('click', e => {
      if (e.target === bg) done(false);
      const r = e.target.closest('[data-r]');
      if (r) done(r.dataset.r === '1');
    });
    document.addEventListener('keydown', key);
    document.body.appendChild(bg);
    bg.querySelector('[data-r="1"]').focus();
  });
}
