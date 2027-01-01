// 流水页：纯顶栏月份切换 + 卡片化流水表（内置分段筛选、搜索、工资单、记一笔、导入抽屉）
import { get, post, put, del, qs, go, state, once, busyAttr } from '../api.js';
import {
  esc, fmt, today, monthAdd, mShort, dShort,
  SRC_NAME, TYPE_NAME, GRP_NAME, flowAmount, editAmountText, parseFlowAmount,
} from '../fmt.js';
import { header, kpiRow, catOptions, typeOptions, customSelectHtml, bindCustomSelect, toast, fail, confirmBox } from '../ui.js';
import { openImportDrawer } from '../drawers/import_drawer.js';
import { openSalaryDrawer } from '../drawers/salary_drawer.js';

let S = null;

export async function render(root, { rest }) {
  const q = qs();
  const fallback = state.meta?.latest_month || today().slice(0, 7);
  const month = rest[0] && /^\d{4}-\d{2}$/.test(rest[0]) ? rest[0] : (S?.month || fallback);
  const ext = parseExtFilter(q);
  const data = await get(`/api/bills?month=${month}`);
  S = {
    root,
    month,
    data,
    tab: ext ? 'all' : (S?.month === month ? S.tab : 'all'),
    query: S?.month === month ? (S.query || '') : '',
    scope: S?.month === month ? (S.scope || 'month') : 'month',
    yearRes: null,
    batchMode: false,
    selected: new Set(),
    ext,
    edit: null,
  };
  if (S.scope === 'year') {
    await fetchYearSearch();
  }
  draw();
}

let searchTimer;
async function fetchYearSearch() {
  const y = S.month.slice(0, 4);
  S.yearRes = await get(`/api/flows/search?year=${encodeURIComponent(y)}&q=${encodeURIComponent(S.query || '')}`);
}

function parseExtFilter(q) {
  if (q.cat && /^\d+$/.test(q.cat)) return { kind: 'cat', value: +q.cat };
  if (q.grp && ['salary', 'invest', 'deduct', 'consume'].includes(q.grp)) return { kind: 'grp', value: q.grp };
  if (q.type && ['income', 'expense'].includes(q.type)) return { kind: 'type', value: q.type };
  if (q.uncategorized === '1') return { kind: 'uncat', value: q.utype || '' };
  return null;
}

function extLabel(ext) {
  if (!ext) return '';
  if (ext.kind === 'cat') {
    const c = state.meta.categories.find(x => x.id === ext.value);
    return c ? c.name : `分类 #${ext.value}`;
  }
  if (ext.kind === 'grp') return GRP_NAME[ext.value] || ext.value;
  if (ext.kind === 'type') return TYPE_NAME[ext.value];
  return ext.value ? `未分类${TYPE_NAME[ext.value]}` : '未分类';
}

function visibleFlows() {
  if (S.scope === 'year' && S.yearRes) {
    let list = S.yearRes.flows || [];
    if (S.tab === 'income') list = list.filter(f => f.type === 'income');
    else if (S.tab === 'expense') list = list.filter(f => f.type === 'expense');
    else if (S.tab === 'uncategorized') list = list.filter(f => !f.category_id);
    return list;
  }
  let list = S.data.flows;
  if (S.ext) {
    const e = S.ext;
    if (e.kind === 'cat') list = list.filter(f => f.category_id === e.value);
    else if (e.kind === 'grp') list = list.filter(f => e.value === 'consume' ? (f.type === 'expense' && f.grp !== 'deduct') : f.grp === e.value);
    else if (e.kind === 'type') list = list.filter(f => f.type === e.value);
    else if (e.kind === 'uncat') list = list.filter(f => !f.category_id && (!e.value || f.type === e.value));
  } else {
    if (S.tab === 'income') list = list.filter(f => f.type === 'income');
    else if (S.tab === 'expense') list = list.filter(f => f.type === 'expense');
    else if (S.tab === 'uncategorized') list = list.filter(f => !f.category_id);
  }
  const kw = (S.query || '').trim().toLowerCase();
  if (kw) {
    list = list.filter(f =>
      (f.merchant || '').toLowerCase().includes(kw)
      || (f.description || '').toLowerCase().includes(kw)
      || (f.cat_name || '').toLowerCase().includes(kw)
    );
  }
  return list;
}

async function refresh() {
  S.data = await get(`/api/bills?month=${S.month}`);
  if (S.scope === 'year') await fetchYearSearch();
  S.selected.clear();
  draw();
}

function draw() {
  const { data, month } = S;
  const rows = visibleFlows();

  S.root.innerHTML = `<div class="pg"><div class="wrap">${header('bills')}
${kpiRow(data.summary)}
${S.ext ? `<div class="fbar"><span>筛选：<b>${esc(extLabel(S.ext))}</b> · ${rows.length} 笔</span><span style="flex:1"></span><button type="button" class="lk" data-act="clear-ext">清除 ×</button></div>` : ''}
<div class="cols" style="padding-top:20px">
<section class="main">${flowCard(rows)}</section>
<aside class="side" style="border-left:0;padding-left:0">${summaryCard()}</aside>
</div></div></div>`;
  bind();
}

function monthSwitcherHtml(month) {
  const y = month.slice(0, 4);
  const opts = [];
  for (let m = 12; m >= 1; m--) {
    const ym = `${y}-${String(m).padStart(2, '0')}`;
    opts.push({ value: ym, label: `${y} 年 ${m} 月` });
  }
  const prevSvg = '<svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"><path d="M7.5 2.5L4 6l3.5 3.5" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="square"/></svg>';
  const nextSvg = '<svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"><path d="M4.5 2.5L8 6l-3.5 3.5" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="square"/></svg>';
  return `<div class="mstep">
<a class="mstep-arr" href="#/bills/${monthAdd(month, -1)}" aria-label="上一月">${prevSvg}</a>
${customSelectHtml('bill-ym', opts, month, '选择月份', true)}
<a class="mstep-arr" href="#/bills/${monthAdd(month, 1)}" aria-label="下一月">${nextSvg}</a>
</div>`;
}

function batchBarHtml() {
  if (!S.batchMode) return '';
  const n = S.selected.size;
  const allCats = state.meta.categories || [];
  const opts = `<option value="">选择目标分类…</option><option value="__clear__">清除分类（设为未分类）</option>` +
    allCats.map(c => `<option value="${c.id}">${esc(c.name)}</option>`).join('');
  return `<div class="batch-bar">
<b>${n ? `已选 ${n} 笔` : '批量模式：勾选下方流水'}</b>
${n ? `<select id="batch-cat" aria-label="批量设置分类">${opts}</select>
<button type="button" class="btn" data-act="batch-cat">应用分类</button>
<button type="button" class="btn" data-act="batch-del" style="border-color:#FF948D;color:#FF948D">批量删除</button>` : ''}
<span style="flex:1"></span>
${n ? '<button type="button" class="lk" data-act="batch-clear">清空勾选</button>' : ''}
<button type="button" class="lk" data-act="batch-exit">退出批量</button>
</div>`;
}

function flowCard(rows) {
  const isYear = S.scope === 'year';
  const c = isYear && S.yearRes
    ? {
      all: S.yearRes.flows.length,
      income: S.yearRes.flows.filter(f => f.type === 'income').length,
      expense: S.yearRes.flows.filter(f => f.type === 'expense').length,
      uncategorized: S.yearRes.flows.filter(f => !f.category_id).length,
    }
    : S.data.counts;
  const seg = (k, lbl, n) => `<button type="button" data-tab="${k}" class="${!S.ext && S.tab === k ? 'on' : ''}">${lbl}<span class="cnt">${n}</span></button>`;
  const allChecked = rows.length > 0 && rows.every(r => S.selected.has(r.id));
  const yearBanner = isYear && S.yearRes
    ? `<div style="display:flex;flex-wrap:wrap;align-items:center;gap:12px;padding:7px 16px;background:var(--bg);border-bottom:1px solid var(--line);font-size:12.5px">
<b>${esc(S.yearRes.year)} 年全年检索</b>
<span class="mono mut">${rows.length} 笔 · 收入 ¥${fmt(S.yearRes.summary.income, 0)} · 支出 ¥${fmt(S.yearRes.summary.expense, 0)}</span>
<span style="flex:1"></span>
<button type="button" class="lk" id="exit-year-scope" style="font-size:12px;min-height:22px">返回本月</button>
</div>`
    : '';
  return `<div class="bill-card">
<div class="bill-tb">
<div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">
${monthSwitcherHtml(S.month)}
<div class="seg-tabs" role="tablist" aria-label="流水筛选">
${seg('all', '全部', c.all)}${seg('income', '收入', c.income)}${seg('expense', '支出', c.expense)}${seg('uncategorized', '未分类', c.uncategorized)}
</div>
</div>
<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
<div class="search-grp">
<input class="bill-search" type="search" id="bill-q" value="${esc(S.query)}" placeholder="${isYear ? '全年搜索商户/说明…' : '搜索商户 / 说明…'}" aria-label="搜索流水">
<button type="button" class="scope-btn${isYear ? ' on' : ''}" id="bill-scope" title="切换本月或全年跨月搜索">${isYear ? '全年' : '本月'}</button>
</div>
<button type="button" class="btn${S.batchMode ? ' pri' : ''}" data-act="batch-toggle" style="height:30px;padding:0 10px;font-size:12.5px">批量</button>
<button type="button" class="btn" data-act="salary" style="height:30px;padding:0 11px;font-size:12.5px">工资单</button>
<button type="button" class="btn" data-act="new" style="height:30px;padding:0 11px;font-size:12.5px">+ 记一笔</button>
<button type="button" class="btn pri" data-act="import" style="height:30px;padding:0 11px;font-size:12.5px">导入</button>
</div>
</div>
${yearBanner}
${batchBarHtml()}
<div class="scroll"><div style="min-width:${S.batchMode ? 670 : 640}px">
<div class="tx hd${S.batchMode ? ' batch' : ''}">${S.batchMode ? `<input type="checkbox" id="sel-all" aria-label="全选"${allChecked ? ' checked' : ''}>` : ''}<span>日期</span><span>商户 / 说明</span><span>类型</span><span>分类</span><span>来源</span><span>金额</span></div>
${S.edit === 'new' ? editorHtml(null) : ''}
${rows.length ? rows.map(f => (S.edit === f.id ? editorHtml(f) : rowHtml(f))).join('') : `<div class="empty" style="padding:36px 16px">${S.ext || S.query ? '没有符合条件的流水。' : '本月暂无流水。'}</div>`}
</div></div>
</div>`;
}

function rowHtml(f) {
  const a = flowAmount(f);
  const tags = [];
  if (f.type === 'expense' && f.amount < 0) tags.push('<span class="tag">退款</span>');
  if (f.verify_status === 'verified') tags.push('<span class="tag" style="color:var(--up)">✓ 已卡对账</span>');
  if (f.tag && f.tag !== '工资单') tags.push(`<span class="tag">${esc(f.tag)}</span>`);
  const desc = f.description && f.description !== f.merchant ? f.description : '';
  const chk = S.selected.has(f.id) ? ' checked' : '';
  return `<div class="tx row${S.batchMode ? ' batch' : ''}" data-id="${f.id}">
${S.batchMode ? `<input type="checkbox" data-sel="${f.id}" aria-label="选择"${chk}>` : ''}
<span class="mono mut" style="font-size:12.5px">${dShort(f.date)}</span>
<span style="min-width:0"><b style="font-weight:600">${esc(f.merchant || '—')}</b>${tags.join('')}${desc ? `<br><span class="mut" style="font-size:12px">${esc(desc)}</span>` : ''}</span>
<span class="mut" style="font-size:12.5px">${TYPE_NAME[f.type]}</span>
<span><select data-qcat="${f.id}" aria-label="切换分类" class="${f.category_id ? '' : 'need'}">${catOptions(f.type, f.category_id, '未分类')}</select></span>
<span><span class="src-pill">${esc(SRC_NAME[f.source] || f.source)}</span></span>
<span class="${a.cls}" style="font-weight:600">${a.text}</span>
</div>`;
}

function editorHtml(f) {
  const typ = f ? f.type : 'expense';
  const amt = f ? editAmountText(f.type, f.amount) : '';
  return `<div class="tx edit" data-editor="${f ? f.id : 'new'}">
<input class="f" type="date" name="date" value="${f ? f.date : (S.month === today().slice(0, 7) ? today() : S.month + '-01')}" aria-label="日期" style="font-size:12px">
<span style="display:flex;flex-direction:column;gap:2px"><input class="f" type="text" name="merchant" value="${esc(f?.merchant || '')}" placeholder="商户" aria-label="商户"><input class="f" type="text" name="description" value="${esc(f?.description || '')}" placeholder="说明" aria-label="说明" style="height:26px;font-size:12px"></span>
<select name="type" aria-label="类型" class="ul">${typeOptions(typ)}</select>
<select name="category_id" aria-label="分类" class="ul">${catOptions(typ, f?.category_id || null, '未分类')}</select>
<span class="mut">${f ? (SRC_NAME[f.source] || f.source) : '手动'}</span>
<input class="f r" type="text" name="amount" value="${amt}" placeholder="${typ === 'expense' ? '−0.00' : '0.00'}" aria-label="金额">
</div>
<div class="editbar">
${f ? '<button type="button" class="lk" data-act="del-one" style="color:#B3261E;margin-right:auto">删除</button>' : ''}
<button type="button" class="lk" data-act="cancel" style="color:#55524B">取消</button>
<button type="button" class="lk" data-act="save" data-once="flow-save"${busyAttr('flow-save')}>保存</button></div>`;
}

function summaryCard() {
  const cats = state.meta.categories;
  const byId = S.data.totals.by_id;
  const ui = S.data.totals.uncat_income;
  const ue = S.data.totals.uncat_expense;
  const realizedCats = cats.filter(c => c.grp === 'realized');
  const realizedSum = realizedCats.reduce((a, c) => a + (byId[c.id] || 0), 0);
  const groups = [
    ['收入', cats.filter(c => c.grp === 'salary' || c.grp === 'invest'), ui, 'income'],
    ['工资减扣', cats.filter(c => c.grp === 'deduct'), 0, 'expense'],
    ['消费支出', cats.filter(c => c.grp === 'consume'), ue, 'expense'],
  ];
  if (Math.abs(realizedSum) > 0.004) {
    groups.push(['已实现投资损益', realizedCats, 0, 'income']);
  }
  const activeCat = S.ext?.kind === 'cat' ? S.ext.value : null;
  const activeUncat = S.ext?.kind === 'uncat' ? S.ext.value : null;

  let html = `<div class="card" style="gap:6px"><div class="card-hd" style="margin-bottom:4px"><b>分类汇总</b></div>`;
  for (const [title, list, uncat, utype] of groups) {
    const sum = list.reduce((a, c) => a + (byId[c.id] || 0), 0) + uncat;
    html += `<div class="cgrp"><span>${title}</span><span class="mono">${fmt(sum)}</span></div>`;
    const active = list.filter(c => Math.abs(byId[c.id] || 0) > 0.004);
    for (const c of active) {
      const on = activeCat === c.id ? ' on' : '';
      html += `<button type="button" class="cl1 clk${on}" data-fcat="${c.id}"><span>${esc(c.name)}</span><span class="mono">${fmt(byId[c.id])}</span></button>`;
    }
    if (Math.abs(uncat) > 0.004) {
      const on = activeUncat === utype ? ' on' : '';
      html += `<button type="button" class="cl1 clk${on}" data-funcat="${utype}"><span class="mut">未分类</span><span class="mono mut">${fmt(uncat)}</span></button>`;
    }
    if (!active.length && Math.abs(uncat) <= 0.004) {
      html += `<div class="cl1"><span class="mut">—</span><span class="mono mut">—</span></div>`;
    }
  }
  return html + '</div>';
}

const saveEditor = once('flow-save', async () => {
  const box = S.root.querySelector('[data-editor]');
  if (!box) return;
  try {
    const v = n => box.querySelector(`[name="${n}"]`)?.value ?? '';
    const type = v('type');
    const amount = parseFlowAmount(type, v('amount'));
    if (amount === null) throw new Error('请填写有效金额');
    const body = {
      date: v('date'),
      merchant: v('merchant'),
      description: v('description'),
      type,
      category_id: v('category_id') ? +v('category_id') : null,
      amount,
    };
    const id = box.dataset.editor;
    if (id === 'new') await post('/api/flows', body);
    else await put(`/api/flows/${id}`, body);
    toast('已保存');
    S.edit = null;
    if (body.date.slice(0, 7) !== S.month) go(`#/bills/${body.date.slice(0, 7)}`);
    else await refresh();
  } catch (e) { fail(e); }
});

function bind() {
  const r = S.root;
  bindCustomSelect(r, 'bill-ym', v => go(`#/bills/${v}`));
  r.querySelectorAll('[data-tab]').forEach(b => b.addEventListener('click', () => {
    S.tab = b.dataset.tab;
    S.ext = null;
    if (location.hash.includes('?')) go(`#/bills/${S.month}`);
    else draw();
  }));
  const qInp = r.querySelector('#bill-q');
  if (qInp) {
    qInp.addEventListener('input', e => {
      S.query = e.target.value;
      const pos = e.target.selectionStart;
      if (S.scope === 'year') {
        clearTimeout(searchTimer);
        searchTimer = setTimeout(async () => {
          try {
            await fetchYearSearch();
            draw();
            const next = S.root.querySelector('#bill-q');
            if (next) { next.focus(); next.setSelectionRange(pos, pos); }
          } catch (err) { fail(err); }
        }, 160);
      } else {
        draw();
        const next = S.root.querySelector('#bill-q');
        if (next) { next.focus(); next.setSelectionRange(pos, pos); }
      }
    });
  }
  const toggleScope = async toYear => {
    S.scope = toYear ? 'year' : 'month';
    S.ext = null;
    S.selected.clear();
    if (S.scope === 'year') {
      try { await fetchYearSearch(); } catch (err) { fail(err); return; }
    } else {
      S.yearRes = null;
    }
    draw();
    S.root.querySelector('#bill-q')?.focus();
  };
  r.querySelector('#bill-scope')?.addEventListener('click', () => toggleScope(S.scope !== 'year'));
  r.querySelector('#exit-year-scope')?.addEventListener('click', () => toggleScope(false));

  // 多选与批量操作
  r.querySelector('[data-act="batch-toggle"]')?.addEventListener('click', () => {
    S.batchMode = !S.batchMode;
    S.selected.clear();
    S.edit = null;
    draw();
  });
  r.querySelector('[data-act="batch-exit"]')?.addEventListener('click', () => {
    S.batchMode = false;
    S.selected.clear();
    draw();
  });
  r.querySelector('#sel-all')?.addEventListener('change', e => {
    const rows = visibleFlows();
    if (e.target.checked) rows.forEach(x => S.selected.add(x.id));
    else S.selected.clear();
    draw();
  });
  r.querySelectorAll('[data-sel]').forEach(cb => {
    cb.addEventListener('click', e => e.stopPropagation());
    cb.addEventListener('change', e => {
      const id = +cb.dataset.sel;
      if (e.target.checked) S.selected.add(id);
      else S.selected.delete(id);
      draw();
    });
  });
  r.querySelector('[data-act="batch-clear"]')?.addEventListener('click', () => { S.selected.clear(); draw(); });
  r.querySelector('[data-act="batch-cat"]')?.addEventListener('click', async () => {
    const val = r.querySelector('#batch-cat')?.value;
    if (!val) { toast('请先选择目标分类', true); return; }
    const cid = val === '__clear__' ? null : +val;
    try {
      const res = await post('/api/flows/batch', { ids: [...S.selected], action: 'categorize', category_id: cid });
      toast(`已更新 ${res.count} 笔流水分类`);
      await refresh();
    } catch (err) { fail(err); }
  });
  r.querySelector('[data-act="batch-del"]')?.addEventListener('click', async () => {
    const n = S.selected.size;
    if (!await confirmBox(`批量删除 ${n} 笔流水`, '删除后不可直接撤销（可在「设置 → 恢复」回滚备份）。', '确认删除', true)) return;
    try {
      const res = await post('/api/flows/batch', { ids: [...S.selected], action: 'delete' });
      toast(`已删除 ${res.count} 笔流水`);
      await refresh();
    } catch (err) { fail(err); }
  });
  r.querySelector('[data-act="clear-ext"]')?.addEventListener('click', () => go(`#/bills/${S.month}`));
  r.querySelectorAll('[data-fcat]').forEach(b => b.addEventListener('click', () => {
    const cid = +b.dataset.fcat;
    if (S.ext?.kind === 'cat' && S.ext.value === cid) {
      S.ext = null;
    } else {
      S.ext = { kind: 'cat', value: cid };
    }
    draw();
  }));
  r.querySelectorAll('[data-funcat]').forEach(b => b.addEventListener('click', () => {
    const ut = b.dataset.funcat;
    if (S.ext?.kind === 'uncat' && S.ext.value === ut) {
      S.ext = null;
    } else {
      S.ext = { kind: 'uncat', value: ut };
    }
    draw();
  }));
  r.querySelector('[data-act="salary"]')?.addEventListener('click', () => {
    openSalaryDrawer({ month: S.month, onSaved: () => refresh() });
  });
  r.querySelector('[data-act="import"]')?.addEventListener('click', () => {
    openImportDrawer({ onImported: () => refresh() });
  });
  r.querySelector('[data-act="new"]')?.addEventListener('click', () => {
    S.edit = 'new';
    S.tab = 'all';
    S.ext = null;
    draw();
    r.querySelector('[data-editor] [name="merchant"]')?.focus();
  });

  r.querySelectorAll('[data-qcat]').forEach(sel => {
    sel.addEventListener('click', e => e.stopPropagation());
    sel.addEventListener('change', async e => {
      const id = +sel.dataset.qcat;
      const cid = e.target.value ? +e.target.value : null;
      try {
        await put(`/api/flows/${id}`, { category_id: cid });
        toast('分类已更新');
        await refresh();
      } catch (err) { fail(err); draw(); }
    });
  });

  r.querySelectorAll('.tx.row').forEach(el => el.addEventListener('click', e => {
    if (e.target.closest('select, input[type="checkbox"]')) return;
    const id = +el.dataset.id;
    if (S.batchMode) {
      if (S.selected.has(id)) S.selected.delete(id);
      else S.selected.add(id);
      draw();
      return;
    }
    S.edit = id;
    draw();
    r.querySelector('[data-editor] [name="amount"]')?.focus();
  }));

  const box = r.querySelector('[data-editor]');
  if (box) {
    let prevType = box.querySelector('[name="type"]').value;
    box.querySelector('[name="type"]').addEventListener('change', e => {
      const t = e.target.value;
      const amtEl = box.querySelector('[name="amount"]');
      const stored = parseFlowAmount(prevType, amtEl.value);
      if (stored !== null) amtEl.value = editAmountText(t, stored);
      amtEl.placeholder = t === 'expense' ? '−0.00' : '0.00';
      prevType = t;
      box.querySelector('[name="category_id"]').innerHTML = catOptions(t, null, '未分类');
    });
    box.addEventListener('keydown', e => {
      if (e.key === 'Enter') { e.preventDefault(); saveEditor(); }
      if (e.key === 'Escape') { S.edit = null; draw(); }
    });
  }
  r.querySelector('[data-act="save"]')?.addEventListener('click', saveEditor);
  r.querySelector('[data-act="cancel"]')?.addEventListener('click', () => { S.edit = null; draw(); });
  r.querySelector('[data-act="del-one"]')?.addEventListener('click', async () => {
    if (!await confirmBox('删除这笔流水', '删除后不可直接撤销。', '删除', true)) return;
    try { await del(`/api/flows/${S.edit}`); S.edit = null; toast('已删除'); await refresh(); } catch (e) { fail(e); }
  });
}
