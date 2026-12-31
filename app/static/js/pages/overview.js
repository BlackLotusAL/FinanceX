// 总览页：净资产走势、最近 12 个月数字条、任意月账户明细占比 + 内嵌「记余额」抽屉
import { get, post, put, del, qs, go, once, busyAttr, loadMeta } from '../api.js';
import { esc, fmt, sgn, wan, cls, parseNum, today, monthLabel, monthAdd, mShort, cnMonth, dDot } from '../fmt.js';
import { mainStrip, header, toast, fail, confirmBox } from '../ui.js';

let S = null;

export async function render(root) {
  const q = qs();
  const m = /^\d{4}-\d{2}$/.test(q.month || '') ? q.month : '';
  const data = await get(`/api/overview${m ? `?month=${m}` : ''}`);
  S = { root, data, drawer: null };
  draw();
}

async function reload(month = '') {
  S.data = await get(`/api/overview${month ? `?month=${month}` : ''}`);
  await loadMeta();
  draw();
}

function draw() {
  const d = S.data;
  S.root.innerHTML = `<div class="pg">${mainStrip()}<div class="wrap">${header('overview')}
${d.empty ? emptyView(d) : bodyView(d)}</div>${S.drawer ? drawerHtml() : ''}</div>`;
  bind();
}

function emptyView(d) {
  return `<main class="cols" style="padding-top:28px">
<article class="main" style="gap:14px"><span class="kick">净资产</span>
<h1 class="h1" style="font-size:52px;line-height:1.08">还没有记录过余额</h1>
<p class="dek">每月记一次各账户余额，即可生成净资产走势。也可以先 <a href="#/import">导入账单</a>。</p></article>
<aside class="side" style="gap:8px"><div class="sec"><b>记余额</b></div>
<p style="margin:8px 0 0;font-size:15px;line-height:1.6">默认记录 <b>${monthLabel(d.default_month)}</b>。</p>
<button type="button" class="btn pri" data-open-st="${d.default_month}" style="margin-top:12px;height:48px;font-size:15px">记余额</button></aside></main>`;
}

function bodyView(d) {
  const det = d.detail;
  const delta = d.prev ? det.net - d.prev.net : null;
  const pct = d.prev && d.prev.net ? delta / Math.abs(d.prev.net) : null;
  const ytd = d.base ? det.net - d.base.net : null;
  const ytdPct = d.base && d.base.net ? ytd / Math.abs(d.base.net) : null;
  const mname = cnMonth(d.month);
  const head = delta === null
    ? `净资产 ${wan(det.net)} 万元`
    : `净资产 ${wan(det.net)} 万元，<br>${mname}${delta >= 0 ? '再添' : '减少'} ${wan(Math.abs(delta))} 万`;
  const arrow = v => (v >= 0 ? '▲' : '▼');
  const next = monthAdd(d.latest, 1);
  const monthOpts = [...d.months].reverse().map(m =>
    `<option value="${m}"${m === d.month ? ' selected' : ''}>${monthLabel(m)}</option>`
  ).join('');

  return `<main class="cols" style="gap:44px;padding-top:24px">
<article class="main" style="gap:14px">
<div style="display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:12px">
<span class="kick">${monthLabel(d.month)}</span>
<select data-pick-month class="ul" aria-label="切换快照月份" style="font-size:13px;font-weight:700">${monthOpts}</select>
</div>
<h1 class="h1" style="font-size:62px;line-height:1.06">${head}</h1>
<div style="display:flex;flex-wrap:wrap;gap:6px 32px;align-items:baseline;font-size:13px;border-top:5px solid #141414;padding-top:12px">
${delta === null ? '<span class="mut">上月无记录</span>' : `<span><span class="mut">较上月</span> <span class="${cls(delta)}" style="font-size:16px;font-weight:700">${arrow(delta)} ${wan(Math.abs(delta))} 万</span> <span class="mono ${cls(delta)}" style="font-size:12px">${pct === null ? '' : (pct >= 0 ? '+' : '−') + Math.abs(pct * 100).toFixed(2) + '%'}</span></span>`}
${ytd === null ? '' : `<span><span class="mut">${d.month.slice(0, 4)} 年以来</span> <span class="${cls(ytd)}" style="font-size:16px;font-weight:700">${arrow(ytd)} ${wan(Math.abs(ytd))} 万</span> <span class="mono ${cls(ytd)}" style="font-size:12px">${ytdPct === null ? '' : (ytdPct >= 0 ? '+' : '−') + Math.abs(ytdPct * 100).toFixed(2) + '%'}</span> <span class="mut" style="font-size:12px">较 ${d.base.month.replace('-', '.')}</span></span>`}
</div>
<div class="sec" style="margin-top:20px"><b>净资产走势</b><span class="mono mut" style="font-size:12px">万元</span></div>
${chart(d.series, d.month)}
<div class="sec s3" style="margin-top:16px"><b>最近 12 个月</b><span class="mono mut" style="font-size:12px">万元</span></div>
${last12(d.series, d.month)}
</article>
<aside class="side" style="gap:6px">
<div class="sec"><b>${mShort(d.month)}快照</b><span class="mono" style="font-size:12px">${dDot(det.date)}</span></div>
<p style="margin:6px 0 0;font-size:13px" class="mut">${det.accounts} 个账户${det.missing ? ` · ${det.missing} 格未填` : ''}</p>
<div style="display:flex;gap:12px;align-items:center;margin-top:10px">
<button type="button" class="btn pri" data-open-st="${d.default_month}" style="flex:1;height:46px;font-size:14px">记余额</button>
<button type="button" class="lk" data-open-st="${d.month}">修改 ${mShort(d.month)}</button>
</div>
<div class="sec s3" style="margin-top:26px"><b>账户明细</b><span class="mono mut" style="font-size:12px">较上月</span></div>
${det.items.map(it => {
    const sharePct = it.share > 0 ? (it.share * 100).toFixed(1) + '%' : '';
    return `<div class="acc-row">
<span style="min-width:0"><b>${esc(it.name)}</b>${it.note ? ` <span class="mut" style="font-size:12px">${esc(it.note)}</span>` : ''}${sharePct ? `<div class="bar"><i style="width:${Math.min(100, it.share * 100).toFixed(1)}%"></i></div>` : ''}</span>
<span class="mono${it.balance !== null && it.balance < 0 ? ' dn' : ''}" style="text-align:right;font-size:14px;font-weight:600">${it.balance === null ? '<span class="mut">未填</span>' : fmt(it.balance)}</span>
<span class="mono ${it.delta === null ? 'mut' : cls(it.delta)}" style="text-align:right;font-size:12px">${it.delta === null ? (sharePct || '—') : sgn(it.delta, 0)}</span>
</div>`;
  }).join('') || '<div class="empty">暂无账户记录。</div>'}
<div style="display:grid;grid-template-columns:minmax(0,1fr) auto;padding:12px 0;border-bottom:4px double #141414;font-weight:700"><span>净资产</span><span class="num" style="font-size:22px">¥ ${fmt(det.net)}</span></div>
</aside></main>`;
}

const STEPS = [1, 1.25, 1.5, 2, 2.5, 3, 4, 5, 6, 7.5, 10];
function niceStep(v) {
  if (v <= 0) return 2500;
  const mag = 10 ** Math.floor(Math.log10(v));
  for (const s of STEPS) if (s * mag >= v) return s * mag;
  return 10 * mag;
}

function chart(series, activeMonth) {
  const n = series.length;
  let hi = 0, lo = 0;
  for (const s of series) {
    if (s.net === null) continue;
    hi = Math.max(hi, s.net * 1.05);
    lo = Math.min(lo, s.net * 1.05);
  }
  const step = niceStep((hi - lo) / 4);
  const top = Math.max(step, Math.ceil(hi / step - 1e-9) * step);
  const bottom = lo < 0 ? -Math.ceil(-lo / step - 1e-9) * step : 0;
  const W = 1000, H = 260;
  const x = i => (n === 1 ? W / 2 : (i * W) / (n - 1));
  const y = v => H - ((v - bottom) / (top - bottom)) * H;

  const ticks = [];
  for (let v = bottom; v <= top + step / 2; v += step) ticks.push(Math.round(v * 100) / 100);
  let svg = '';
  for (const v of ticks) {
    if (v === bottom || v === top) continue;
    svg += v === 0
      ? `<line x1="0" y1="${y(0).toFixed(1)}" x2="${W}" y2="${y(0).toFixed(1)}" stroke="#141414" stroke-width="1" vector-effect="non-scaling-stroke"></line>`
      : `<line x1="0" y1="${y(v).toFixed(1)}" x2="${W}" y2="${y(v).toFixed(1)}" stroke="#8A877F" stroke-width="1" stroke-dasharray="1 3" vector-effect="non-scaling-stroke"></line>`;
  }

  const segs = [];
  let cur = [];
  series.forEach((s, i) => { if (s.net !== null) cur.push(i); else { if (cur.length) segs.push(cur); cur = []; } });
  if (cur.length) segs.push(cur);

  const y0 = y(0).toFixed(1);
  for (const seg of segs) {
    const pts = seg.length === 1 ? [{ i: seg[0], dx: -8 }, { i: seg[0], dx: 8 }] : seg.map(i => ({ i, dx: 0 }));
    const px = p => (x(p.i) + p.dx).toFixed(1);
    const topPts = pts.map(p => `${px(p)},${y(series[p.i].net).toFixed(1)}`);
    const basePts = pts.map(p => `${px(p)},${y0}`).reverse();
    svg += `<polygon points="${[...topPts, ...basePts].join(' ')}" fill="#141414" fill-opacity="0.14"></polygon>`;
    svg += `<polyline points="${topPts.join(' ')}" fill="none" stroke="#141414" stroke-width="2" vector-effect="non-scaling-stroke"></polyline>`;
  }
  svg += `<line x1="0" y1="${H - 0.5}" x2="${W}" y2="${H - 0.5}" stroke="#141414" stroke-width="2" vector-effect="non-scaling-stroke"></line>`;

  // 高亮当前选中月份竖线
  const ai = series.findIndex(s => s.month === activeMonth && s.net !== null);
  if (ai >= 0) {
    const ax = x(ai).toFixed(1);
    svg += `<line x1="${ax}" y1="0" x2="${ax}" y2="${H}" stroke="#24399A" stroke-width="1.5" stroke-dasharray="3 3" vector-effect="non-scaling-stroke"></line>`;
  }

  const big = Math.max(top, -bottom) >= 400000;
  const yl = ticks.filter(v => v !== bottom || bottom < 0).map(v =>
    `<span class="mut mono" style="position:absolute;right:0;top:calc(${(100 * (top - v) / (top - bottom)).toFixed(2)}% - 9px);font-size:12px">${v < 0 ? '−' : ''}${fmt(Math.abs(v) / 10000, big ? 0 : 1)} 万</span>`
  ).join('');

  const gaps = [];
  series.forEach((s, i) => { if (s.net === null) gaps.push(i); });
  const gapGroups = [];
  gaps.forEach(i => { const last = gapGroups[gapGroups.length - 1]; if (last && last[last.length - 1] === i - 1) last.push(i); else gapGroups.push([i]); });
  const gl = gapGroups.slice(0, 6).map(g => {
    const mid = (g[0] + g[g.length - 1]) / 2;
    const lbl = g.length === 1 ? `${series[g[0]].month.slice(2).replace('-', '.')} 未盘点` : `${series[g[0]].month.slice(2).replace('-', '.')}–${series[g[g.length - 1]].month.slice(2).replace('-', '.')} 未盘点`;
    return `<span style="position:absolute;left:calc((100% - 56px) * ${(n === 1 ? 0.5 : mid / (n - 1)).toFixed(4)});top:46%;transform:translateX(-50%);font-size:12px;background:#E9E7E1;padding:2px 4px;border:1px dashed #141414;white-space:nowrap">${lbl}</span>`;
  }).join('');

  const xl = [];
  series.forEach((s, i) => {
    const mm = s.month.slice(5);
    if (i === 0 || i === n - 1 || ((mm === '01' || mm === '07') && i > 1 && i < n - 2)) {
      const left = n === 1 ? 50 : (i / (n - 1)) * 100;
      const tr = i === 0 ? '0' : i === n - 1 ? '-100%' : '-50%';
      xl.push(`<span style="position:absolute;left:${left.toFixed(2)}%;transform:translateX(${tr});font-size:12px" class="mono mut">${s.month.replace('-', '.')}</span>`);
    }
  });
  return `<div style="position:relative;height:${H}px;margin-top:8px">
<svg width="100%" height="${H}" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img" aria-label="${esc(series[0].month)} 至 ${esc(series[n - 1].month)} 净资产走势" style="width:calc(100% - 56px);display:block">${svg}</svg>
${yl}${gl}</div>
<div style="position:relative;height:22px;margin-right:56px">${xl.join('')}</div>`;
}

function last12(series, activeMonth) {
  const tail = series.slice(-12);
  const cells = tail.map((s, k) => {
    const idx = series.length - tail.length + k;
    const prev = idx > 0 ? series[idx - 1] : null;
    const d = s.net !== null && prev && prev.net !== null ? s.net - prev.net : null;
    const has = s.net !== null;
    const on = s.month === activeMonth;
    const inner = `<span class="mono mut" style="font-size:12px">${s.month.slice(2).replace('-', '.')}</span>
<span class="num" style="font-size:${k === tail.length - 1 ? 18 : 16}px">${!has ? '<span class="mut">—</span>' : wan(s.net)}</span>
<span class="mono ${d === null ? 'mut' : cls(d)}" style="font-size:12px">${d === null ? (!has ? '未盘点' : '—') : (d >= 0 ? '+' : '−') + wan(Math.abs(d))}</span>`;
    return has
      ? `<button type="button" class="mcell pick${on ? ' on' : ''}" data-pick="${s.month}">${inner}</button>`
      : `<div class="mcell">${inner}</div>`;
  }).join('');
  return `<div class="scroll"><div class="mgrid" style="grid-template-columns:repeat(${tail.length},minmax(68px,1fr));min-width:${tail.length * 68}px">${cells}</div></div>`;
}

// ---------- 内嵌「记余额」抽屉 ----------

async function openDrawer(month) {
  try {
    const st = await get(`/api/stocktake?month=${month}`);
    S.drawer = {
      month: st.month,
      date: st.snapshot ? st.snapshot.date : today(),
      snapshot: st.snapshot,
      prev_month: st.prev_month,
      acc: st.accounts.map(a => ({ ...a, input: a.value === null || a.value === undefined ? '' : fmt(a.value) })),
      menu: null,
      adding: st.accounts.length === 0,
      newAcc: { name: '', note: '', balance: '' },
    };
    draw();
  } catch (e) { fail(e); }
}

function calcDrawer() {
  let net = 0, todo = 0;
  for (const a of S.drawer.acc) {
    const v = parseNum(a.input);
    if (v === null || Number.isNaN(v)) { todo++; continue; }
    net += v;
  }
  return { net, todo };
}

function drawerHtml() {
  const dr = S.drawer;
  const c = calcDrawer();
  return `<div class="sheet-bg" id="sheet-bg"><aside class="sheet" role="dialog" aria-modal="true" aria-label="记余额">
<div class="sheet-hd">
<h2 class="h1" style="font-size:28px">记余额 · ${monthLabel(dr.month)}</h2>
<button type="button" class="x-close" data-close-st aria-label="关闭">×</button>
</div>
<div class="sheet-bd">
<div style="display:flex;flex-wrap:wrap;gap:16px 28px;align-items:flex-end">
<label style="display:flex;flex-direction:column;gap:4px;font-size:12px" class="mut">月份<input class="f" type="month" name="st-month" value="${dr.month}" style="width:154px;font-size:15px;font-weight:600"></label>
<label style="display:flex;flex-direction:column;gap:4px;font-size:12px" class="mut">日期<input class="f" type="date" name="st-date" value="${dr.date}" style="width:150px;font-size:15px;font-weight:600"></label>
<span style="flex:1"></span>
<button type="button" class="lk" data-st="copy-prev"${dr.prev_month ? '' : ' disabled'}>复制上月值</button>
</div>
${dr.snapshot ? `<div class="banner"><span>已有 ${mShort(dr.month)}快照，保存将自动备份后覆盖。</span></div>` : ''}
<div>
<div class="mr mono" style="font-size:12px;color:#4A4740;border-bottom:2px solid #141414"><span>账户</span><span style="text-align:right">上月</span><span style="text-align:right">本月余额</span><span style="text-align:right">较上月</span><span></span></div>
${dr.acc.map(a => {
    const v = parseNum(a.input);
    const d = a.prev !== null && a.prev !== undefined && v !== null && !Number.isNaN(v) ? v - a.prev : null;
    return `<div class="mr rel" data-acc="${a.id}">
<span><b>${esc(a.name)}</b>${a.note ? `<br><span class="mut" style="font-size:12px">${esc(a.note)}</span>` : ''}</span>
<span class="mono mut" style="text-align:right">${a.prev === null || a.prev === undefined ? '—' : fmt(a.prev)}</span>
<input class="f r${a.input === '' ? ' todo' : ''}" type="text" inputmode="decimal" data-bal="${a.id}" value="${esc(a.input)}" placeholder="待填" aria-label="${esc(a.name)} 余额">
<span class="mono ${d === null ? '' : cls(d)}" style="font-size:12px;text-align:right" data-delta="${a.id}">${d === null ? '' : sgn(d, 0)}</span>
<button type="button" class="lk plain" data-menu="${a.id}" aria-label="${esc(a.name)} 操作" style="justify-content:center;min-width:30px">⋯</button>
${dr.menu === a.id ? accMenu(a) : ''}
</div>`;
  }).join('') || '<div class="empty">添加常用账户（如银行卡、货币基金、交易账户），负债填负数。</div>'}
${dr.adding ? `<div class="mr new">
<span style="display:flex;flex-direction:column;gap:4px"><input class="f" type="text" name="na-name" value="${esc(dr.newAcc.name)}" placeholder="账户名称"><input class="f" type="text" name="na-note" value="${esc(dr.newAcc.note)}" placeholder="备注" style="height:26px;font-size:12px"></span>
<span class="mono mut" style="text-align:right">—</span>
<input class="f r" type="text" name="na-bal" value="${esc(dr.newAcc.balance)}" placeholder="余额">
<span></span>
<button type="button" class="lk" data-st="add" data-once="acc-add"${busyAttr('acc-add')} style="justify-content:center">加</button>
</div>` : ''}
</div>
<div style="display:flex;gap:18px;align-items:center"><button type="button" class="lk" data-st="toggle-add">${dr.adding ? '收起' : '+ 新增账户'}</button><span class="mut" style="font-size:12px">负债填负数</span></div>
</div>
<div class="sheet-ft">
<div style="display:flex;gap:28px">
<div><span class="mut" style="display:block;font-size:12px">净资产</span><span class="num" id="st-net" style="font-size:24px">${wan(c.net)} 万</span></div>
<div><span class="mut" style="display:block;font-size:12px">待填</span><span class="num" id="st-todo" style="font-size:24px">${c.todo} 格</span></div>
</div>
<div style="display:flex;gap:10px"><button type="button" class="btn" data-close-st>取消</button><button type="button" class="btn pri" data-st="save" data-once="st-save"${busyAttr('st-save')}>保存</button></div>
</div></aside></div>`;
}

function accMenu(a) {
  return `<div class="menu" role="menu">
<span class="mut" style="font-size:12px;padding:4px 14px">改名称</span>
<input class="f" type="text" name="m-name" value="${esc(a.name)}" aria-label="账户名称">
<span class="mut" style="font-size:12px;padding:8px 14px 0">备注</span>
<input class="f" type="text" name="m-note" value="${esc(a.note || '')}" aria-label="备注">
<button type="button" data-m="save" style="font-weight:700">保存</button>
<button type="button" data-m="remove" style="color:#B3261E">移除账户</button>
<button type="button" data-m="close" class="mut">关闭</button></div>`;
}

function liveDrawer() {
  const c = calcDrawer();
  const nEl = S.root.querySelector('#st-net');
  const tEl = S.root.querySelector('#st-todo');
  if (nEl) nEl.textContent = `${wan(c.net)} 万`;
  if (tEl) tEl.textContent = `${c.todo} 格`;
  for (const a of S.drawer.acc) {
    const el = S.root.querySelector(`[data-delta="${a.id}"]`);
    if (!el) continue;
    const v = parseNum(a.input);
    const d = a.prev !== null && a.prev !== undefined && v !== null && !Number.isNaN(v) ? v - a.prev : null;
    el.textContent = d === null ? '' : sgn(d, 0);
    el.className = `mono ${d === null ? '' : cls(d)}`;
  }
}

const saveDrawer = once('st-save', async () => {
  const dr = S.drawer;
  if (!dr) return;
  for (const a of dr.acc) {
    if (a.input !== '' && Number.isNaN(parseNum(a.input))) return toast(`「${a.name}」的余额不是有效数字`, true);
  }
  const c = calcDrawer();
  if (dr.snapshot && !await confirmBox(`覆盖 ${mShort(dr.month)}快照`, `${mShort(dr.month)}已有快照。保存前会自动备份，再用当前余额覆盖。`, '覆盖')) return;
  if (c.todo && !await confirmBox('还有待填的格', `还有 <b>${c.todo}</b> 个账户未填，未填的不计入净资产，存档后仍可回来补。`, '仍然保存')) return;
  try {
    await post('/api/stocktake', {
      month: dr.month,
      date: dr.date,
      balances: dr.acc.map(a => ({ account_id: a.id, balance: a.input === '' ? null : parseNum(a.input) })),
    });
    const savedMonth = dr.month;
    S.drawer = null;
    toast(`已保存 ${mShort(savedMonth)}余额快照`);
    await reload(savedMonth);
  } catch (e) { fail(e); }
});

function bind() {
  const r = S.root;
  r.querySelector('[data-pick-month]')?.addEventListener('change', e => go(`#/overview?month=${e.target.value}`));
  r.querySelectorAll('[data-pick]').forEach(b => b.addEventListener('click', () => go(`#/overview?month=${b.dataset.pick}`)));
  r.querySelectorAll('[data-open-st]').forEach(b => b.addEventListener('click', () => openDrawer(b.dataset.openSt)));

  const dr = S.drawer;
  if (!dr) return;
  r.querySelector('#sheet-bg')?.addEventListener('click', e => { if (e.target.id === 'sheet-bg') { S.drawer = null; draw(); } });
  r.querySelectorAll('[data-close-st]').forEach(b => b.addEventListener('click', () => { S.drawer = null; draw(); }));
  r.querySelector('[name="st-month"]')?.addEventListener('change', e => { if (e.target.value) openDrawer(e.target.value); });
  r.querySelector('[name="st-date"]')?.addEventListener('change', e => { dr.date = e.target.value; });
  r.querySelector('[data-st="copy-prev"]')?.addEventListener('click', () => {
    let n = 0;
    dr.acc.forEach(a => { if (a.input === '' && a.prev !== null && a.prev !== undefined) { a.input = fmt(a.prev); n++; } });
    toast(n ? `已将 ${n} 个空格填为上月值` : '没有需要填充的空格');
    draw();
  });
  r.querySelectorAll('[data-bal]').forEach(el => el.addEventListener('input', () => {
    dr.acc.find(a => a.id === +el.dataset.bal).input = el.value;
    el.classList.toggle('todo', el.value === '');
    liveDrawer();
  }));
  r.querySelector('[data-st="toggle-add"]')?.addEventListener('click', () => {
    dr.adding = !dr.adding;
    draw();
    r.querySelector('[name="na-name"]')?.focus();
  });
  if (dr.adding) {
    r.querySelector('[name="na-name"]')?.addEventListener('input', e => { dr.newAcc.name = e.target.value; });
    r.querySelector('[name="na-note"]')?.addEventListener('input', e => { dr.newAcc.note = e.target.value; });
    r.querySelector('[name="na-bal"]')?.addEventListener('input', e => { dr.newAcc.balance = e.target.value; });
    r.querySelector('[data-st="add"]')?.addEventListener('click', once('acc-add', async () => {
      if (!dr.newAcc.name.trim()) return toast('请填写账户名称', true);
      try {
        const res = await post('/api/accounts', { name: dr.newAcc.name.trim(), note: dr.newAcc.note.trim() });
        dr.acc.push({ id: res.id, name: dr.newAcc.name.trim(), note: dr.newAcc.note.trim(), prev: null, input: dr.newAcc.balance });
        dr.newAcc = { name: '', note: '', balance: '' };
        toast('已添加账户');
        draw();
      } catch (e) { fail(e); }
    }));
  }
  r.querySelectorAll('[data-menu]').forEach(b => b.addEventListener('click', e => {
    e.stopPropagation();
    const id = +b.dataset.menu;
    dr.menu = dr.menu === id ? null : id;
    draw();
  }));
  const menu = r.querySelector('.menu');
  if (menu) {
    const acc = dr.acc.find(a => a.id === dr.menu);
    menu.querySelector('[data-m="close"]')?.addEventListener('click', () => { dr.menu = null; draw(); });
    menu.querySelector('[data-m="save"]')?.addEventListener('click', async () => {
      const body = { name: menu.querySelector('[name="m-name"]').value.trim(), note: menu.querySelector('[name="m-note"]').value.trim() };
      try {
        await put(`/api/accounts/${acc.id}`, body);
        Object.assign(acc, body);
        dr.menu = null;
        toast('已保存');
        draw();
      } catch (e) { fail(e); }
    });
    menu.querySelector('[data-m="remove"]')?.addEventListener('click', async () => {
      if (!await confirmBox(`移除「${acc.name}」`, '无历史快照将直接删除；已有历史快照则从新盘点隐藏，历史月份记录完整保留。', '移除', true)) return;
      try {
        await del(`/api/accounts/${acc.id}`);
        dr.acc = dr.acc.filter(x => x.id !== acc.id);
        dr.menu = null;
        toast('已移除账户');
        draw();
      } catch (e) { fail(e); }
    });
  }
  r.querySelector('[data-st="save"]')?.addEventListener('click', saveDrawer);
}
