// 导入账单页：全宽居中、支付宝 CSV + 微信 xlsx、3 个 Tab（待导入未分类置顶 / 非收支 / 已跳过）
import { post, go } from '../api.js';
import { esc, fmt, sgn, dShort, today, SRC_NAME } from '../fmt.js';
import { backStrip, catOptions, typeOptions, toast, fail } from '../ui.js';

let S = null;

export async function render(root) {
  S = { root, phase: 'pick', tab: 'todo', data: null, errors: null, busy: false };
  draw();
}

function draw() {
  S.root.innerHTML = `<div class="pg">${backStrip('#/bills', '账单', S.phase === 'pick' ? '导入账单' : '导入预览')}<div class="wrap" style="max-width:1160px">
<div class="lhd"><h1 class="h1">${S.phase === 'pick' ? '导入账单' : '导入预览'}</h1>
${S.phase === 'preview' ? '<button type="button" class="lk" data-act="back">重新选文件</button>' : ''}</div>
${S.phase === 'pick' ? pickHtml() : previewHtml()}
</div></div>`;
  bind();
}

function pickHtml() {
  return `<div style="display:flex;flex-direction:column;gap:18px;padding-top:18px">
<label class="dz" id="dz"><input type="file" id="file" multiple accept=".csv,.xlsx" style="display:none">
<svg width="44" height="44" viewBox="0 0 22 22" aria-hidden="true"><path d="M11 2v13M5 10l6 6 6-6M3 20h16" fill="none" stroke="#24399A" stroke-width="2"></path></svg>
<b style="font-size:17px">${S.busy ? '正在解析…' : '拖入支付宝 CSV 或微信 xlsx，或点此选择'}</b>
<span class="mut">支付宝：我的 → 账单 → 开具交易流水证明 → 用于个人对账<br>微信：我 → 服务 → 钱包 → 账单 → 下载账单 → 用于个人对账</span></label>
${S.errors?.length ? `<div style="border:2px solid #B3261E;padding:10px 14px;font-size:13px">${S.errors.map(e => `<div><b>${esc(e.file)}</b>：${esc(e.error)}</div>`).join('')}</div>` : ''}
<div style="display:flex;justify-content:flex-end;border-top:2px solid #141414;padding-top:14px"><a href="#/bills" class="btn">取消</a></div></div>`;
}

function inTab(r) {
  if (S.tab === 'todo') return r.state === 'ok';
  if (S.tab === 'non_io') return r.state === 'non_io';
  return r.state === 'skipped' || r.state === 'duplicate';
}

function ordered(rows) {
  const list = rows.filter(inTab);
  if (S.tab === 'todo') {
    // 未分类条目自动置顶，同组内按时间倒序
    return [...list].sort((a, b) => {
      const ua = a.category_id ? 1 : 0;
      const ub = b.category_id ? 1 : 0;
      return ua - ub || (b.date + b.time).localeCompare(a.date + a.time) || a.id - b.id;
    });
  }
  return [...list].sort((a, b) => (b.date + b.time).localeCompare(a.date + a.time) || a.id - b.id);
}

function previewHtml() {
  const d = S.data;
  const rows = ordered(d.rows);
  const checked = d.rows.filter(r => r.checked);
  const uncat = checked.filter(r => !r.category_id).length;
  const todoCount = d.rows.filter(r => r.state === 'ok').length;
  const nonIoCount = d.rows.filter(r => r.state === 'non_io').length;
  const skipCount = d.stats.skipped + d.stats.duplicate;
  const tab = (k, lbl, n) => `<button type="button" data-tab="${k}" class="${S.tab === k ? 'on' : ''}">${lbl} ${n}</button>`;
  const fileLine = d.files.map(f => `<span><b>${esc(f.name)}</b> <span class="mut mono">${f.encoding ? f.encoding + ' · ' : ''}${f.count} 条</span></span>`).join('');
  const liveInTab = rows.filter(r => r.state !== 'skipped' && r.state !== 'duplicate');
  const allChecked = liveInTab.length > 0 && liveInTab.every(r => r.checked);

  return `<div style="display:flex;flex-direction:column;gap:16px;padding-top:16px">
<div style="display:flex;flex-wrap:wrap;gap:6px 22px;font-size:13px">${fileLine}</div>
${d.errors.length ? `<div style="border:2px solid #B3261E;padding:10px 14px;font-size:13px">${d.errors.map(e => `<div><b>${esc(e.file)}</b>：${esc(e.error)}</div>`).join('')}</div>` : ''}
<p style="margin:0;padding:12px 0;border-top:2px solid #141414;border-bottom:1px solid #141414;font-size:15px;line-height:1.6">共 <b>${d.stats.parsed}</b> 条 · 待导入 <b>${todoCount}</b> · 非收支 <b>${nonIoCount}</b> · 已跳过 <b>${skipCount}</b></p>
<div class="tabs">${tab('todo', '待导入', todoCount)}${tab('non_io', '非收支', nonIoCount)}${tab('skipped', '已跳过', skipCount)}</div>
<div class="scroll"><div style="min-width:820px;border-top:3px solid #141414">
<div class="pv mono" style="font-size:12px;color:#4A4740;border-bottom:2px solid #141414;background:transparent">
${S.tab !== 'skipped' ? `<input type="checkbox" data-act="all" aria-label="全选"${allChecked ? ' checked' : ''}>` : '<span></span>'}
<span>状态</span><span>日期</span><span>来源</span><span>商户 / 说明</span><span>类型</span><span>分类</span><span style="text-align:right">金额</span>
</div>
${rows.length ? rows.map(rowHtml).join('') : '<div class="empty">暂无条目。</div>'}
</div></div>
<div style="display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:12px;border-top:4px solid #141414;padding-top:14px">
<span class="mut" style="font-size:13px">${uncat ? `${uncat} 条未分类，入账后可在账单页补全` : ''}</span>
<div style="display:flex;gap:10px"><a href="#/bills" class="btn">取消</a><button type="button" class="btn pri" data-act="confirm"${checked.length && !S.busy ? '' : ' disabled'}>${S.busy ? '正在入账…' : `确认入账 ${checked.length} 条`}</button></div>
</div></div>`;
}

function rowHtml(r) {
  const dead = r.state === 'skipped' || r.state === 'duplicate';
  const amt = r.type === 'income'
    ? { t: sgn(r.amount), c: 'up' }
    : { t: sgn(-r.amount), c: r.amount > 0 ? 'dn' : 'up' };
  if (dead) {
    const st = r.state === 'skipped' ? '已跳过' : '重复拦截';
    return `<div class="pv skip"><span></span><span class="st">${st}</span><span class="mono">${dShort(r.date)}</span><span>${SRC_NAME[r.source]}</span>
<span><s>${esc(r.merchant)}</s><br><span style="font-size:12px">${esc(r.skip_reason || r.description || '')}</span></span><span>—</span><span>—</span><span class="mono" style="text-align:right">${amt.t}</span></div>`;
  }
  const st = r.state === 'non_io'
    ? (r.checked ? '<b>已选入</b>' : '非收支')
    : (!r.category_id ? '<b>● 未分类</b>' : '已预填');
  const appstore = /app store|apple\.com|google play|苹果/i.test(r.merchant);
  return `<div class="pv${r.checked ? '' : ' off'}" data-id="${r.id}">
<input type="checkbox" data-f="checked"${r.checked ? ' checked' : ''} aria-label="导入 ${dShort(r.date)} ${esc(r.merchant)}">
<span class="st">${st}</span><span class="mono">${dShort(r.date)}</span><span>${SRC_NAME[r.source]}</span>
<span style="min-width:0">${esc(r.merchant)}<br><span class="mut" style="font-size:12px">${esc(r.description || '—')}${appstore ? '<br><span style="font-weight:700">代扣渠道，请核对商品说明</span>' : ''}</span></span>
<select data-f="type" aria-label="类型">${typeOptions(r.type)}</select>
<select data-f="category_id" aria-label="分类" class="${r.category_id ? '' : 'need'}">${catOptions(r.type, r.category_id, '未分类')}</select>
<span class="mono ${amt.c}" style="text-align:right">${amt.t}</span>
</div>`;
}

async function readFiles(list) {
  const files = [];
  for (const f of list) {
    const data = await new Promise((res, rej) => {
      const fr = new FileReader();
      fr.onload = () => res(String(fr.result).split(',')[1] || '');
      fr.onerror = () => rej(fr.error);
      fr.readAsDataURL(f);
    });
    files.push({ name: f.name, data });
  }
  return files;
}

async function handleFiles(list) {
  if (!list.length) return;
  S.busy = true;
  draw();
  try {
    const files = await readFiles([...list]);
    const d = await post('/api/import/preview', { files });
    S.busy = false;
    if (!d.rows.length) {
      S.errors = d.errors.length ? d.errors : [{ file: '文件', error: '没有解析出任何条目' }];
      draw();
      return;
    }
    S.data = d;
    S.phase = 'preview';
    S.tab = d.stats.ok ? 'todo' : (d.stats.non_io ? 'non_io' : 'skipped');
    S.errors = null;
    draw();
  } catch (e) { S.busy = false; draw(); fail(e); }
}

function bind() {
  const r = S.root;
  if (S.phase === 'pick') {
    const dz = r.querySelector('#dz');
    r.querySelector('#file').addEventListener('change', e => handleFiles(e.target.files));
    dz.addEventListener('dragover', e => { e.preventDefault(); dz.classList.add('over'); });
    dz.addEventListener('dragleave', () => dz.classList.remove('over'));
    dz.addEventListener('drop', e => { e.preventDefault(); dz.classList.remove('over'); handleFiles(e.dataTransfer.files); });
    return;
  }
  const byId = id => S.data.rows.find(x => x.id === id);
  r.querySelectorAll('[data-tab]').forEach(b => b.addEventListener('click', () => { S.tab = b.dataset.tab; draw(); }));
  r.querySelector('[data-act="back"]')?.addEventListener('click', () => { S.phase = 'pick'; S.data = null; draw(); });
  r.querySelector('[data-act="all"]')?.addEventListener('change', e => {
    ordered(S.data.rows).filter(x => x.state !== 'skipped' && x.state !== 'duplicate').forEach(x => { x.checked = e.target.checked; });
    draw();
  });
  r.querySelectorAll('.pv[data-id]').forEach(el => {
    const row = byId(+el.dataset.id);
    el.querySelector('[data-f="checked"]').addEventListener('change', e => { row.checked = e.target.checked; draw(); });
    el.querySelector('[data-f="type"]').addEventListener('change', e => {
      row.type = e.target.value;
      row.category_id = null;
      if (row.state === 'non_io') row.checked = true;
      draw();
    });
    el.querySelector('[data-f="category_id"]').addEventListener('change', e => {
      row.category_id = e.target.value ? +e.target.value : null;
      if (row.state === 'non_io' && row.category_id) row.checked = true;
      draw();
    });
  });
  r.querySelector('[data-act="confirm"]')?.addEventListener('click', async () => {
    const rows = S.data.rows.filter(x => x.checked).map(x => ({
      source: x.source, date: x.date, merchant: x.merchant, description: x.description,
      amount: x.amount, type: x.type, category_id: x.category_id || null, order_no: x.order_no,
    }));
    S.busy = true;
    draw();
    try {
      const res = await post('/api/import/confirm', { rows });
      toast(`已入账 ${res.count} 条`);
      const months = {};
      rows.forEach(x => { months[x.date.slice(0, 7)] = (months[x.date.slice(0, 7)] || 0) + 1; });
      const top = Object.entries(months).sort((a, b) => b[1] - a[1])[0];
      go(`#/bills/${top ? top[0] : today().slice(0, 7)}`);
    } catch (e) { S.busy = false; draw(); fail(e); }
  });
}
