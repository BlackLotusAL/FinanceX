// 全局统一导入抽屉：支持多文件与整个文件夹拖拽/选择上传，按需解锁加密 PDF，入账后原地刷新当前页
import { post } from '../api.js';
import { esc, fmt, sgn, dShort, SRC_NAME, fmtCcy, sgnCcy, cls } from '../fmt.js';
import { catOptions, typeOptions, toast, fail } from '../ui.js';

let D = null;

export function openImportDrawer({ onImported } = {}) {
  closeImportDrawer();
  const bg = document.createElement('div');
  bg.className = 'sheet-bg';
  bg.id = 'imp-bg';
  document.body.appendChild(bg);
  D = {
    bg,
    onImported,
    phase: 'pick',
    tab: 'todo',
    data: null,
    errors: null,
    busy: false,
    lastFiles: [],
    passwords: '',
    showRevDiff: false,
  };
  document.addEventListener('keydown', onEsc);
  draw();
}

export function closeImportDrawer() {
  if (!D) return;
  document.removeEventListener('keydown', onEsc);
  D.bg.remove();
  D = null;
}

function onEsc(e) {
  if (e.key === 'Escape' && D && !D.busy) closeImportDrawer();
}

function draw() {
  if (!D) return;
  const isPreview = D.phase === 'preview' && D.data;
  const checkedFlows = isPreview ? D.data.rows.filter(r => r.checked) : [];
  const checkedTr = isPreview ? (D.data.trading?.accounts || []).filter(a => a.checked) : [];
  const canConfirm = isPreview && (checkedFlows.length > 0 || checkedTr.length > 0) && !D.busy;
  const confirmText = D.busy
    ? '正在入账…'
    : `确认入账${checkedFlows.length ? ` ${checkedFlows.length} 笔流水` : ''}${checkedFlows.length && checkedTr.length ? ' +' : ''}${checkedTr.length ? ` ${checkedTr.length} 个平台` : ''}`;

  D.bg.innerHTML = `<aside class="sheet wide" role="dialog" aria-modal="true" aria-label="导入账单">
<div class="sheet-hd">
<div style="display:flex;align-items:baseline;gap:14px">
<h2 class="h1" style="font-size:22px">${isPreview ? '导入预览' : '导入账单'}</h2>
${isPreview ? '<button type="button" class="lk" data-imp="back" style="font-size:12.5px">重新选择</button>' : ''}
</div>
<button type="button" class="x-close" data-imp="close" aria-label="关闭">×</button>
</div>
<div class="sheet-bd">${isPreview ? previewHtml() : pickHtml()}</div>
${isPreview ? `<div class="sheet-ft">
<span class="mut" style="font-size:12.5px">${checkedFlows.filter(r => !r.category_id).length ? `${checkedFlows.filter(r => !r.category_id).length} 笔待分类` : ''}</span>
<div style="display:flex;gap:10px">
<button type="button" class="btn" data-imp="close">取消</button>
<button type="button" class="btn pri" data-imp="confirm"${canConfirm ? '' : ' disabled'}>${confirmText}</button>
</div>
</div>` : ''}
</aside>`;
  bind();
}

function pickHtml() {
  return `<div style="display:flex;flex-direction:column;gap:14px">
<div class="dz" id="imp-dz">
<input type="file" id="imp-file" multiple accept=".csv,.xlsx,.pdf" style="display:none">
<input type="file" id="imp-folder" webkitdirectory multiple style="display:none">
<svg width="38" height="38" viewBox="0 0 22 22" aria-hidden="true"><path d="M11 2v13M5 10l6 6 6-6M3 20h16" fill="none" stroke="#24399A" stroke-width="2"></path></svg>
<b style="font-size:16px">${D.busy ? '正在解析…' : '拖入账单文件或整个文件夹'}</b>
<span class="mut" style="font-size:12.5px">支持支付宝、微信、信用卡、东方财富、ZA Bank、Binance、OKX（CSV / XLSX / PDF）</span>
<div style="display:flex;gap:10px;margin-top:6px;flex-wrap:wrap;justify-content:center">
<button type="button" class="btn pri" id="imp-pick-file"${D.busy ? ' disabled' : ''}>选择文件</button>
<button type="button" class="btn" id="imp-pick-folder"${D.busy ? ' disabled' : ''}>选择文件夹</button>
</div>
</div>

${D.errors?.length ? `<div style="border:2px solid #B3261E;padding:10px 14px;font-size:13px">${D.errors.map(e => `<div><b>${esc(e.file)}</b>：${esc(e.error)}</div>`).join('')}</div>` : ''}
</div>`;
}

function inTab(r) {
  if (D.tab === 'todo') return r.state === 'ok';
  if (D.tab === 'verified_dup') return r.state === 'verified_dup';
  if (D.tab === 'non_io') return r.state === 'non_io';
  return r.state === 'skipped' || r.state === 'duplicate';
}

function ordered(rows) {
  const list = rows.filter(inTab);
  if (D.tab === 'todo') {
    return [...list].sort((a, b) => {
      const ua = a.category_id ? 1 : 0;
      const ub = b.category_id ? 1 : 0;
      return ua - ub || (b.date + b.time).localeCompare(a.date + a.time) || a.id - b.id;
    });
  }
  return [...list].sort((a, b) => (b.date + b.time).localeCompare(a.date + a.time) || a.id - b.id);
}

function previewHtml() {
  const d = D.data;
  const rows = ordered(d.rows);
  const trAccounts = d.trading?.accounts || [];

  const todoCount = d.rows.filter(r => r.state === 'ok').length;
  const vdupCount = d.rows.filter(r => r.state === 'verified_dup').length;
  const nonIoCount = d.rows.filter(r => r.state === 'non_io').length;
  const skipCount = d.stats.skipped + d.stats.duplicate;
  const seg = (k, lbl, n) => `<button type="button" data-tab="${k}" class="${D.tab === k ? 'on' : ''}">${lbl}<span class="cnt">${n}</span></button>`;

  const byLbl = {};
  for (const f of d.files) {
    const k = f.label || f.source;
    byLbl[k] = (byLbl[k] || 0) + 1;
  }
  const filePills = Object.entries(byLbl).map(([k, n]) => `<span class="pill"><b>${esc(k)}</b><span class="mono mut">${n}</span></span>`).join('');
  const liveInTab = rows.filter(r => r.state !== 'skipped' && r.state !== 'duplicate' && r.state !== 'verified_dup');
  const allChecked = liveInTab.length > 0 && liveInTab.every(r => r.checked);

  return `<div style="display:flex;flex-direction:column;gap:14px">
<div class="pill-list">${filePills}</div>
${d.locked_files?.length ? lockedHtml(d.locked_files) : ''}
${d.errors.length ? `<div style="border:2px solid #B3261E;padding:10px 14px;font-size:13px">${d.errors.map(e => `<div><b>${esc(e.file)}</b>：${esc(e.error)}</div>`).join('')}</div>` : ''}
${d.reconciliation ? reconHtml(d.reconciliation) : ''}
${trAccounts.length ? tradingPreviewHtml(trAccounts) : ''}

${d.rows.length ? `<div class="bill-card">
<div class="bill-tb">
<div class="seg-tabs">${seg('todo', '待导入', todoCount)}${vdupCount ? seg('verified_dup', '已核销', vdupCount) : ''}${seg('non_io', '非收支', nonIoCount)}${seg('skipped', '跳过/重复', skipCount)}</div>
</div>
<div class="scroll"><div style="min-width:780px">
<div class="pv mono" style="font-size:11.5px;color:#55524B;border-bottom:1.5px solid #141414;background:var(--bg)">
${D.tab !== 'skipped' && D.tab !== 'verified_dup' ? `<input type="checkbox" data-imp="all" aria-label="全选"${allChecked ? ' checked' : ''}>` : '<span></span>'}
<span>状态</span><span>日期</span><span>来源</span><span>商户 / 说明</span><span>类型</span><span>分类</span><span style="text-align:right">金额</span>
</div>
${rows.length ? rows.map(rowHtml).join('') : '<div class="empty" style="padding:28px 16px">暂无条目。</div>'}
</div></div>
</div>` : ''}
</div>`;
}

function lockedHtml(locked) {
  return `<div class="lock-bar">
<span><b>🔒 需密码解锁：</b>${locked.map(x => esc(x.file)).join('、')}</span>
<input class="f" type="password" id="imp-unlock-pwd" value="${esc(D.passwords)}" placeholder="输入 PDF 密码" style="width:160px;height:30px">
<button type="button" class="btn pri" data-imp="unlock" style="height:30px;padding:0 12px;font-size:12.5px">解锁</button>
</div>`;
}

function reconHtml(rec) {
  const rev = rec.reverse_unmatched_samples || [];
  return `<div class="recon-box">
<div class="card-hd"><b>信用卡交叉验证</b><span class="mono mut" style="font-size:12px">尾号 ${esc((rec.cards || []).join('/'))}</span></div>
<div class="recon-grid">
<div class="recon-stat"><span class="l">信用卡消费</span><span class="v">${rec.cc_total_count} 笔 · ¥${fmt(rec.cc_total_amount, 2)}</span></div>
<div class="recon-stat"><span class="l">已核销去重</span><span class="v up">${rec.matched_count} 笔 · ¥${fmt(rec.matched_amount, 2)}</span></div>
<div class="recon-stat"><span class="l">信用卡独有</span><span class="v" style="color:var(--blue)">${rec.unique_count} 笔 · ¥${fmt(rec.unique_amount, 2)}</span></div>
<div class="recon-stat"><span class="l">未匹配差异</span><span class="v">${rec.unmatched_channel_count} / ${rec.reverse_unmatched_count}</span></div>
</div>
${rec.reverse_unmatched_count ? `<div>
<button type="button" class="lk" data-imp="toggle-rev" style="font-size:12px">${D.showRevDiff ? '收起' : '查看'}反向未匹配（${rec.reverse_unmatched_count} 笔）</button>
${D.showRevDiff ? `<div style="margin-top:6px;font-size:12px">${rev.map(x => `<div class="mono">${esc(x.date)} · ${esc(SRC_NAME[x.source] || x.source)} · ${esc(x.merchant)} · ¥${fmt(x.amount, 2)}</div>`).join('')}</div>` : ''}
</div>` : ''}
</div>`;
}

function tradingPreviewHtml(accounts) {
  return `<div class="card" style="gap:8px;padding:14px 16px">
<div class="card-hd"><b>投资账户汇总</b></div>
<div class="scroll"><table class="tr-tbl">
<thead><tr><th style="width:24px"></th><th>平台</th><th>币种</th><th>区间</th><th class="r">期末资产</th><th class="r">净入金</th><th class="r">盈亏</th><th class="r">利息/分红</th></tr></thead>
<tbody>
${accounts.map(a => `<tr>
<td><input type="checkbox" data-tr-acct="${esc(a.account_id)}"${a.checked ? ' checked' : ''} aria-label="导入 ${esc(a.name)}"></td>
<td><b>${esc(a.name)}</b></td>
<td class="mono">${esc(a.currency)}</td>
<td class="mono">${esc(a.month_from)} ~ ${esc(a.month_to)}</td>
<td class="r"><b>${a.latest_equity !== null ? fmtCcy(a.latest_equity, a.currency) : '—'}</b></td>
<td class="r ${cls(a.total_net_inflow)}">${sgnCcy(a.total_net_inflow, a.currency)}</td>
<td class="r ${cls(a.total_realized_pnl)}">${a.total_realized_pnl ? sgnCcy(a.total_realized_pnl, a.currency) : '—'}</td>
<td class="r ${a.total_yield > 0 ? 'up' : ''}">${a.total_yield ? sgnCcy(a.total_yield, a.currency) : '—'}</td>
</tr>`).join('')}
</tbody></table></div>
</div>`;
}

function rowHtml(r) {
  const dead = r.state === 'skipped' || r.state === 'duplicate' || r.state === 'verified_dup';
  const amt = r.type === 'income'
    ? { t: sgn(r.amount), c: 'up' }
    : { t: sgn(-r.amount), c: r.amount > 0 ? 'dn' : 'up' };
  if (dead) {
    const st = r.state === 'verified_dup'
      ? '<span class="up">✓ 已核销</span>'
      : (r.state === 'skipped' ? '已跳过' : '重复');
    return `<div class="pv skip"><span></span><span class="st">${st}</span><span class="mono">${dShort(r.date)}</span><span>${SRC_NAME[r.source] || r.source}</span>
<span><s>${esc(r.merchant)}</s><br><span style="font-size:12px">${esc(r.skip_reason || r.description || '')}</span></span><span>—</span><span>—</span><span class="mono" style="text-align:right">${amt.t}</span></div>`;
  }
  const st = r.state === 'non_io'
    ? (r.checked ? '<b>已选入</b>' : '非收支')
    : (r.tag === '信用卡独有'
      ? '<b style="color:var(--blue)">★ 独有</b>'
      : (!r.category_id ? '<b>● 未分类</b>' : '已预填'));
  const vBadge = r.verify_status === 'verified' ? '<span class="tag" style="color:var(--up)">✓</span>' : '';
  return `<div class="pv${r.checked ? '' : ' off'}" data-id="${r.id}">
<input type="checkbox" data-f="checked"${r.checked ? ' checked' : ''} aria-label="导入 ${dShort(r.date)} ${esc(r.merchant)}">
<span class="st">${st}</span><span class="mono">${dShort(r.date)}</span><span>${SRC_NAME[r.source] || r.source}</span>
<span style="min-width:0">${esc(r.merchant)}${vBadge}<br><span class="mut" style="font-size:12px">${esc(r.description || '—')}</span></span>
<select data-f="type" aria-label="类型">${typeOptions(r.type)}</select>
<select data-f="category_id" aria-label="分类" class="${r.category_id ? '' : 'need'}">${catOptions(r.type, r.category_id, '未分类')}</select>
<span class="mono ${amt.c}" style="text-align:right">${amt.t}</span>
</div>`;
}

// 递归读取拖拽进来的文件夹或文件
async function collectFromDataTransfer(dt) {
  const items = [...(dt.items || [])];
  if (!items.length || typeof items[0].webkitGetAsEntry !== 'function') {
    return [...(dt.files || [])];
  }
  const out = [];
  async function walk(entry, prefix = '') {
    if (!entry) return;
    if (entry.isFile) {
      const f = await new Promise((res, rej) => entry.file(res, rej));
      if (prefix && !f.webkitRelativePath) {
        Object.defineProperty(f, '_relPath', { value: `${prefix}${f.name}` });
      }
      out.push(f);
    } else if (entry.isDirectory) {
      const reader = entry.createReader();
      const readAll = () => new Promise((res, rej) => {
        const acc = [];
        const step = () => reader.readEntries(batch => {
          if (!batch.length) return res(acc);
          acc.push(...batch);
          step();
        }, rej);
        step();
      });
      const children = await readAll();
      for (const ch of children) await walk(ch, `${prefix}${entry.name}/`);
    }
  }
  for (const it of items) {
    const entry = it.webkitGetAsEntry();
    if (entry) await walk(entry);
  }
  return out;
}

async function readFiles(list) {
  const files = [];
  for (const f of list) {
    const low = f.name.toLowerCase();
    if (!low.endsWith('.csv') && !low.endsWith('.xlsx') && !low.endsWith('.pdf')) continue;
    if (f.size === 0) continue;
    const data = await new Promise((res, rej) => {
      const fr = new FileReader();
      fr.onload = () => res(String(fr.result).split(',')[1] || '');
      fr.onerror = () => rej(fr.error);
      fr.readAsDataURL(f);
    });
    files.push({ name: f._relPath || f.webkitRelativePath || f.name, data });
  }
  return files;
}

function applyResult(d) {
  const hasAny = d.rows.length > 0 || (d.trading?.accounts?.length || 0) > 0 || (d.locked_files?.length || 0) > 0;
  if (!hasAny) {
    D.errors = d.errors.length ? d.errors : [{ file: '账单', error: '未解析出有效记录' }];
    D.phase = 'pick';
    draw();
    return;
  }
  D.data = d;
  D.phase = 'preview';
  D.tab = d.stats.ok ? 'todo' : (d.stats.verified_dup ? 'verified_dup' : (d.stats.non_io ? 'non_io' : 'skipped'));
  D.errors = null;
  draw();
}

async function handleFileList(list) {
  if (!list.length) return;
  D.busy = true;
  draw();
  try {
    const files = await readFiles(list);
    if (!files.length) throw new Error('未找到有效的 CSV / XLSX / PDF 文件');
    D.lastFiles = files;
    const d = await post('/api/import/preview', { files, passwords: D.passwords });
    D.busy = false;
    applyResult(d);
  } catch (e) { D.busy = false; draw(); fail(e); }
}

async function retryUnlock(pwd) {
  D.passwords = pwd;
  D.busy = true;
  draw();
  try {
    const d = await post('/api/import/preview', { files: D.lastFiles, passwords: D.passwords });
    D.busy = false;
    applyResult(d);
  } catch (e) { D.busy = false; draw(); fail(e); }
}

function bind() {
  const bg = D.bg;
  bg.addEventListener('click', e => { if (e.target === bg && !D.busy) closeImportDrawer(); });
  bg.querySelectorAll('[data-imp="close"]').forEach(b => b.addEventListener('click', closeImportDrawer));

  if (D.phase === 'pick') {
    const dz = bg.querySelector('#imp-dz');
    const fInp = bg.querySelector('#imp-file');
    const dInp = bg.querySelector('#imp-folder');
    bg.querySelector('#imp-pick-file')?.addEventListener('click', () => fInp.click());
    bg.querySelector('#imp-pick-folder')?.addEventListener('click', () => dInp.click());
    fInp.addEventListener('change', e => handleFileList([...e.target.files]));
    dInp.addEventListener('change', e => handleFileList([...e.target.files]));
    dz.addEventListener('dragover', e => { e.preventDefault(); dz.classList.add('over'); });
    dz.addEventListener('dragleave', () => dz.classList.remove('over'));
    dz.addEventListener('drop', async e => {
      e.preventDefault();
      dz.classList.remove('over');
      const list = await collectFromDataTransfer(e.dataTransfer);
      handleFileList(list);
    });
    return;
  }

  const byId = id => D.data.rows.find(x => x.id === id);
  bg.querySelector('[data-imp="back"]')?.addEventListener('click', () => { D.phase = 'pick'; D.data = null; draw(); });
  bg.querySelectorAll('[data-tab]').forEach(b => b.addEventListener('click', () => { D.tab = b.dataset.tab; draw(); }));
  bg.querySelector('[data-imp="toggle-rev"]')?.addEventListener('click', () => { D.showRevDiff = !D.showRevDiff; draw(); });
  bg.querySelector('[data-imp="unlock"]')?.addEventListener('click', () => {
    const pwd = bg.querySelector('#imp-unlock-pwd')?.value || '';
    if (!pwd.trim()) return toast('请输入密码', true);
    retryUnlock(pwd);
  });
  bg.querySelector('#imp-unlock-pwd')?.addEventListener('keydown', e => { if (e.key === 'Enter') retryUnlock(e.target.value); });
  bg.querySelectorAll('[data-tr-acct]').forEach(cb => cb.addEventListener('change', e => {
    const acct = (D.data.trading?.accounts || []).find(a => a.account_id === cb.dataset.trAcct);
    if (acct) acct.checked = e.target.checked;
    draw();
  }));
  bg.querySelector('[data-imp="all"]')?.addEventListener('change', e => {
    ordered(D.data.rows).filter(x => x.state !== 'skipped' && x.state !== 'duplicate' && x.state !== 'verified_dup')
      .forEach(x => { x.checked = e.target.checked; });
    draw();
  });
  bg.querySelectorAll('.pv[data-id]').forEach(el => {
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

  bg.querySelector('[data-imp="confirm"]')?.addEventListener('click', async () => {
    const rows = D.data.rows.filter(x => x.checked).map(x => ({
      source: x.source, date: x.date, merchant: x.merchant, description: x.description,
      amount: x.amount, type: x.type, category_id: x.category_id || null, order_no: x.order_no,
      tag: x.tag || '', payment_method: x.payment_method || '', verify_status: x.verify_status || '',
    }));
    const pickedAccts = new Set((D.data.trading?.accounts || []).filter(a => a.checked).map(a => a.account_id));
    const trading = {
      monthly: (D.data.trading?.monthly || []).filter(m => pickedAccts.has(m.account_id)),
      holdings: (D.data.trading?.holdings || []).filter(h => pickedAccts.has(h.account_id)),
    };
    D.busy = true;
    draw();
    try {
      const res = await post('/api/import/confirm', {
        rows,
        trading,
        verified_db_ids: D.data.verified_db_ids || [],
      });
      const cb = D.onImported;
      closeImportDrawer();
      const parts = [];
      if (res.count) parts.push(`${res.count} 笔流水`);
      if (res.trading_months) parts.push(`${res.trading_months} 条投资月汇总`);
      toast(`已入账：${parts.join(' · ') || '已完成'}`);
      if (cb) cb(res);
    } catch (e) { D.busy = false; draw(); fail(e); }
  });
}
