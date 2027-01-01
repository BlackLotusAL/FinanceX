// 统一单层顶栏、统一 KPI 条、扁平分类下拉、Toast 与确认弹层
import { state } from './api.js';
import { esc, fmt, TYPE_NAME } from './fmt.js';

export function header(active, rightHtml = '') {
  const a = k => (k === active ? ' class="on"' : '');
  return `<header class="topbar">
<div class="topbar-l">
<a class="logo" href="#/overview">FinanceX<i>.</i></a>
<nav class="nav" aria-label="主导航">
<a${a('overview')} href="#/overview">总览</a>
<a${a('bills')} href="#/bills">收支</a>
<a${a('is')} href="#/is">利润</a>
<a${a('trading')} href="#/trading">资产</a>
<a${a('settings')} href="#/settings">设置</a>
</nav>
</div>
${rightHtml ? `<div class="topbar-r">${rightHtml}</div>` : ''}
</header>`;
}

export function kpiRow(s) {
  const rate = s.rate !== null && s.rate !== undefined ? `${(s.rate * 100).toFixed(1)}%` : '<span class="mut">—</span>';
  const expSub = Math.abs(s.deduct || 0) > 0.005
    ? `<span class="sub">减扣 <b class="mono">${fmt(s.deduct, 0)}</b> · 消费 <b class="mono">${fmt(s.consume, 0)}</b></span>`
    : '';
  return `<div class="kpi-row">
<div class="kpi"><span class="l">收入</span><span class="v">${fmt(s.income, 0)}</span></div>
<div class="kpi"><span class="l">支出</span><span class="v">${fmt(s.expense, 0)}</span>${expSub}</div>
<div class="kpi"><span class="l">结余</span><span class="v ${s.balance >= 0 ? 'up' : 'dn'}">${fmt(s.balance, 0)}</span></div>
<div class="kpi"><span class="l">储蓄率</span><span class="v">${rate}</span></div>
</div>`;
}

export function catsByType(type) {
  const grps = type === 'income' ? ['salary', 'invest', 'realized'] : ['deduct', 'consume'];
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

// 统一报刊风自定义下拉选择框（稳定向下展开、单箭头、键盘 Esc/点击外部关闭）
export function customSelectHtml(name, options, selected, ariaLabel = '', compact = false, alignRight = false) {
  const cur = options.find(o => String(o.value) === String(selected)) || options[0] || { value: '', label: '—' };
  const items = options.map(o => {
    const on = String(o.value) === String(cur.value);
    return `<button type="button" class="csel-opt${on ? ' on' : ''}" role="option" aria-selected="${on}" data-val="${esc(o.value)}">${esc(o.label)}</button>`;
  }).join('');
  return `<div class="csel${compact ? ' sm' : ''}${alignRight ? ' right' : ''}" data-csel="${esc(name)}">
<button type="button" class="csel-btn" aria-haspopup="listbox" aria-expanded="false" aria-label="${esc(ariaLabel)}">
<span>${esc(cur.label)}</span>
<svg class="csel-ico" width="10" height="6" viewBox="0 0 10 6" aria-hidden="true"><path d="M1 1l4 4 4-4" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="square"></path></svg>
</button>
<div class="csel-menu" role="listbox">${items}</div>
</div>`;
}

let cselDocBound = false;
function closeAllCustomSelects(except = null) {
  document.querySelectorAll('.csel.open').forEach(el => {
    if (el !== except) {
      el.classList.remove('open');
      el.querySelector('.csel-btn')?.setAttribute('aria-expanded', 'false');
    }
  });
}

export function bindCustomSelect(root, name, onChange) {
  const el = root.querySelector(`[data-csel="${name}"]`);
  if (!el) return;
  if (!cselDocBound) {
    cselDocBound = true;
    document.addEventListener('click', e => {
      if (!e.target.closest('.csel')) closeAllCustomSelects();
    });
    document.addEventListener('keydown', e => {
      if (e.key === 'Escape') closeAllCustomSelects();
    });
  }
  const btn = el.querySelector('.csel-btn');
  btn.addEventListener('click', e => {
    e.stopPropagation();
    const opening = !el.classList.contains('open');
    closeAllCustomSelects(opening ? el : null);
    el.classList.toggle('open', opening);
    btn.setAttribute('aria-expanded', String(opening));
    if (opening) {
      el.querySelector('.csel-opt.on')?.scrollIntoView({ block: 'nearest' });
    }
  });
  el.querySelectorAll('.csel-opt').forEach(opt => {
    opt.addEventListener('click', e => {
      e.stopPropagation();
      const val = opt.dataset.val;
      closeAllCustomSelects();
      onChange(val);
    });
  });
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

// 即时悬浮图表数值卡片（供 SVG 柱状图/折线图共用）
function getChartTipEl() {
  let el = document.getElementById('fx-tip');
  if (!el) {
    el = document.createElement('div');
    el.id = 'fx-tip';
    el.className = 'fx-tip';
    document.body.appendChild(el);
  }
  return el;
}

export function encodeTip(title, rows) {
  return esc(JSON.stringify({ title, rows }));
}

export function bindChartTips(root) {
  const tip = getChartTipEl();
  tip.style.display = 'none';

  const position = e => {
    const pad = 14;
    const tw = tip.offsetWidth || 168;
    const th = tip.offsetHeight || 96;
    let x = e.clientX + pad;
    let y = e.clientY - th / 2;
    if (x + tw + 8 > window.innerWidth) x = e.clientX - tw - pad;
    if (y < 8) y = 8;
    if (y + th + 8 > window.innerHeight) y = window.innerHeight - th - 8;
    tip.style.left = `${x}px`;
    tip.style.top = `${y}px`;
  };

  root.querySelectorAll('[data-ctip]').forEach(el => {
    el.addEventListener('mouseenter', e => {
      try {
        const d = JSON.parse(el.dataset.ctip);
        tip.innerHTML = `<div class="t-hd">${esc(d.title)}</div>` +
          (d.rows || []).map(r => `<div class="t-r"><span class="t-k">${esc(r.k)}</span><span class="t-v${r.c ? ' ' + esc(r.c) : ''}">${esc(r.v)}</span></div>`).join('');
        tip.style.display = 'block';
        position(e);
      } catch { /* ignore */ }
    });
    el.addEventListener('mousemove', position);
    el.addEventListener('mouseleave', () => { tip.style.display = 'none'; });
  });
}

export function bindDonutHover(root) {
  root.querySelectorAll('.donut-wrap').forEach(wrap => {
    const arcs = [...wrap.querySelectorAll('.donut-arc[data-seg]')];
    const rows = [...wrap.querySelectorAll('.drow[data-seg]')];
    if (!arcs.length) return;
    const setHi = seg => {
      wrap.classList.toggle('has-hi', seg !== null);
      arcs.forEach(a => a.classList.toggle('hi', a.dataset.seg === seg));
      rows.forEach(r => r.classList.toggle('hi', r.dataset.seg === seg));
    };
    [...arcs, ...rows].forEach(el => {
      el.addEventListener('mouseenter', () => setHi(el.dataset.seg));
      el.addEventListener('mouseleave', () => setHi(null));
    });
  });
}
