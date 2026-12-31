// 月度账单页：四联 KPI、行内快编、URL 筛选条 + 内嵌「固定收支」模板抽屉
import { get, post, put, del, qs, go, state, once, busyAttr } from '../api.js';
import {
  esc, fmt, sgn, parseNum, today, monthLabel, monthAdd, mShort, cnMonth, dShort,
  SRC_NAME, TYPE_NAME, GRP_NAME, flowAmount, editAmountText, parseFlowAmount,
} from '../fmt.js';
import { mainStrip, header, catOptions, typeOptions, toast, fail, confirmBox } from '../ui.js';

let S = null;

export async function render(root, { rest }) {
  const q = qs();
  const month = rest[0] && /^\d{4}-\d{2}$/.test(rest[0]) ? rest[0] : (S?.month || today().slice(0, 7));
  const ext = parseExtFilter(q);
  const data = await get(`/api/bills?month=${month}`);
  S = { root, month, data, tab: ext ? 'all' : (S?.month === month ? S.tab : 'all'), ext, edit: null, tpl: null };
  draw();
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
  let list = S.data.flows;
  if (S.ext) {
    const e = S.ext;
    if (e.kind === 'cat') list = list.filter(f => f.category_id === e.value);
    else if (e.kind === 'grp') list = list.filter(f => e.value === 'consume' ? (f.type === 'expense' && f.grp !== 'deduct') : f.grp === e.value);
    else if (e.kind === 'type') list = list.filter(f => f.type === e.value);
    else if (e.kind === 'uncat') list = list.filter(f => !f.category_id && (!e.value || f.type === e.value));
    return list;
  }
  if (S.tab === 'income') return list.filter(f => f.type === 'income');
  if (S.tab === 'expense') return list.filter(f => f.type === 'expense');
  if (S.tab === 'uncategorized') return list.filter(f => !f.category_id);
  return list;
}

async function refresh() {
  S.data = await get(`/api/bills?month=${S.month}`);
  draw();
}

function draw() {
  const { data, month } = S;
  const s = data.summary;
  const rate = s.rate !== null ? `，储蓄率 ${(s.rate * 100).toFixed(1)}%` : '';
  const rows = visibleFlows();
  S.root.innerHTML = `<div class="pg">${mainStrip()}<div class="wrap">${header('bills')}
<div style="display:flex;flex-wrap:wrap;justify-content:space-between;align-items:flex-end;gap:16px;padding:20px 0 14px">
<div style="display:flex;flex-direction:column;gap:8px"><span class="kick">${monthLabel(month)}</span>
<h1 class="h1" style="font-size:44px;line-height:1.1">${cnMonth(month)}结余 ${fmt(s.balance, 0)}${rate}</h1></div>
<div style="display:flex;flex-wrap:wrap;gap:22px;align-items:center;font-size:13px;font-weight:700">
<span style="display:flex;align-items:center;gap:6px"><a href="#/bills/${monthAdd(month, -1)}" aria-label="上一月" class="lk plain" style="font-size:18px;font-weight:400;min-width:30px;justify-content:center">‹</a>${+month.slice(0, 4) !== +today().slice(0, 4) ? month.slice(0, 4) + ' 年 ' : ''}${mShort(month)}<a href="#/bills/${monthAdd(month, 1)}" aria-label="下一月" class="lk plain" style="font-size:18px;font-weight:400;min-width:30px;justify-content:center">›</a></span>
<button type="button" class="lk" data-act="open-tpl">固定收支</button>
<button type="button" class="lk" data-act="new">+ 记一笔</button>
</div></div>
<div style="display:flex;flex-wrap:wrap;border-top:5px solid #141414;border-bottom:1px solid #141414">
<div class="kpi" style="border-left:0;padding-left:0;flex:1 1 150px"><span class="l">收入</span><span class="num" style="font-size:30px">${fmt(s.income, 0)}</span></div>
<div class="kpi" style="flex:2 1 300px"><span class="l">支出</span><span class="num" style="font-size:30px">${fmt(s.expense, 0)}</span><span style="font-size:12px">工资减扣 <b class="mono">${fmt(s.deduct, 0)}</b>　消费支出 <b class="mono">${fmt(s.consume, 0)}</b></span></div>
<div class="kpi" style="flex:1 1 150px"><span class="l">结余</span><span class="num ${s.balance >= 0 ? 'up' : 'dn'}" style="font-size:30px">${fmt(s.balance, 0)}</span></div>
<div class="kpi" style="flex:1 1 150px"><span class="l">储蓄率</span><span class="num" style="font-size:30px">${s.rate !== null ? (s.rate * 100).toFixed(1) + '%' : '<span class="mut">—</span>'}</span></div>
</div>
${S.ext ? `<div class="fbar"><span>筛选：<b>${esc(extLabel(S.ext))}</b> · ${rows.length} 笔</span><span style="flex:1"></span><button type="button" class="lk" data-act="clear-ext">清除 ×</button></div>` : ''}
<div class="cols" style="gap:32px;padding-top:22px">
<section class="main">${flowList(rows)}</section>
<aside class="side">${summaryPanel()}</aside>
</div></div>${S.tpl ? tplDrawerHtml() : ''}</div>`;
  bind();
}

function flowList(rows) {
  const c = S.data.counts;
  const tab = (k, lbl) => `<button type="button" data-tab="${k}" class="${!S.ext && S.tab === k ? 'on' : ''}">${lbl}</button>`;
  return `<div class="sec"><b>流水 · ${c.all} 笔</b><span class="tabs">${tab('all', '全部')}${tab('income', `收入 ${c.income}`)}${tab('expense', `支出 ${c.expense}`)}${tab('uncategorized', `未分类 ${c.uncategorized}`)}</span></div>
<div class="scroll"><div style="min-width:660px">
<div class="tx mono" style="font-size:12px;color:#4A4740;border-bottom:2px solid #141414"><span>日期</span><span>商户 / 说明</span><span>类型</span><span>分类</span><span>来源</span><span>金额</span></div>
${S.edit === 'new' ? editorHtml(null) : ''}
${rows.length ? rows.map(f => (S.edit === f.id ? editorHtml(f) : rowHtml(f))).join('') : `<div class="empty">${S.ext ? '没有符合条件的流水。' : S.tab === 'all' ? '本月暂无流水。可 <a href="#/import">导入账单</a>、生成固定收支或「+ 记一笔」。' : '暂无流水。'}</div>`}
</div></div>`;
}

function rowHtml(f) {
  const a = flowAmount(f);
  const tags = [];
  if (!f.category_id) tags.push('<span class="tag hot">未分类</span>');
  if (f.type === 'expense' && f.amount < 0) tags.push('<span class="tag">退款</span>');
  if (f.tag) tags.push(`<span class="tag">${esc(f.tag)}</span>`);
  return `<div class="tx row" data-id="${f.id}">
<span class="mono">${dShort(f.date)}</span>
<span style="min-width:0"><b style="font-weight:500">${esc(f.merchant || '—')}</b>${tags.join('')}<br><span class="mut" style="font-size:12px">${esc(f.description || '—')}</span></span>
<span>${TYPE_NAME[f.type]}</span>
<span><select data-qcat="${f.id}" aria-label="快捷切换分类" class="${f.category_id ? '' : 'need'}">${catOptions(f.type, f.category_id, '未分类')}</select></span>
<span class="mut">${SRC_NAME[f.source] || f.source}</span>
<span class="${a.cls}">${a.text}</span>
</div>`;
}

function editorHtml(f) {
  const typ = f ? f.type : 'expense';
  const amt = f ? editAmountText(f.type, f.amount) : '';
  return `<div class="tx edit" data-editor="${f ? f.id : 'new'}">
<input class="f" type="date" name="date" value="${f ? f.date : (S.month === today().slice(0, 7) ? today() : S.month + '-01')}" aria-label="日期" style="font-size:12px">
<span style="display:flex;flex-direction:column;gap:2px"><input class="f" type="text" name="merchant" value="${esc(f?.merchant || '')}" placeholder="商户" aria-label="商户"><input class="f" type="text" name="description" value="${esc(f?.description || '')}" placeholder="商品说明" aria-label="商品说明" style="height:26px;font-size:12px"></span>
<select name="type" aria-label="类型" class="ul">${typeOptions(typ)}</select>
<select name="category_id" aria-label="分类" class="ul">${catOptions(typ, f?.category_id || null, '未分类')}</select>
<span class="mut">${f ? (SRC_NAME[f.source] || f.source) : '手动'}</span>
<input class="f r" type="text" name="amount" value="${amt}" placeholder="${typ === 'expense' ? '−0.00' : '0.00'}" aria-label="金额">
</div>
<div class="editbar"><span class="mut" style="font-size:12px;margin-right:auto">退款填 +金额 · Enter 保存 · Esc 取消</span>
${f ? '<button type="button" class="lk" data-act="del-one" style="color:#B3261E">删除</button>' : ''}
<button type="button" class="lk" data-act="cancel" style="color:#4A4740">取消</button>
<button type="button" class="lk" data-act="save" data-once="flow-save"${busyAttr('flow-save')}>保存</button></div>`;
}

function summaryPanel() {
  const cats = state.meta.categories;
  const byId = S.data.totals.by_id;
  const ui = S.data.totals.uncat_income;
  const ue = S.data.totals.uncat_expense;
  const groups = [
    ['收入', cats.filter(c => c.grp === 'salary' || c.grp === 'invest'), ui],
    ['支出 · 工资减扣', cats.filter(c => c.grp === 'deduct'), 0],
    ['支出 · 消费支出', cats.filter(c => c.grp === 'consume'), ue],
  ];
  let html = `<div class="sec s3"><b>分类汇总</b></div>`;
  for (const [title, list, uncat] of groups) {
    const sum = list.reduce((a, c) => a + (byId[c.id] || 0), 0) + uncat;
    html += `<div class="cgrp"><span>${title}</span><span class="mono">${fmt(sum)}</span></div>`;
    const active = list.filter(c => Math.abs(byId[c.id] || 0) > 0.004);
    for (const c of active) {
      html += `<div class="cl1"><span>${esc(c.name)}</span><span class="mono">${fmt(byId[c.id])}</span></div>`;
    }
    if (Math.abs(uncat) > 0.004) {
      html += `<div class="cl1"><span class="mut">未分类</span><span class="mono mut">${fmt(uncat)}</span></div>`;
    }
    if (!active.length && Math.abs(uncat) <= 0.004) {
      html += `<div class="cl1"><span class="mut">—</span><span class="mono mut">—</span></div>`;
    }
  }
  return html + '<div style="border-top:2px solid #141414;margin-top:12px"></div>';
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

// ---------- 内嵌「固定收支」抽屉（单一入口：生成 + 管理模板） ----------

async function openTplDrawer(mode = 'apply') {
  try {
    const res = await get(`/api/templates?month=${S.month}`);
    const items = res.items;
    const sel = new Set(items.filter(it => !it.exists).map(it => it.id));
    S.tpl = {
      mode: items.length ? mode : 'manage',
      items,
      sel,
      amt: {},
      adding: items.length === 0,
      editId: null,
      draft: { day: '15', type: 'income', category_id: '', merchant: '', description: '', amount: '' },
    };
    draw();
  } catch (e) { fail(e); }
}

const tplAmtOf = it => (S.tpl.amt[it.id] !== undefined ? S.tpl.amt[it.id] : it.amount);

function tplDrawerHtml() {
  const t = S.tpl;
  const applyMode = t.mode === 'apply';
  const picked = t.items.filter(it => t.sel.has(it.id));
  const inc = picked.filter(it => it.type === 'income').reduce((a, it) => a + tplAmtOf(it), 0);
  const exp = picked.filter(it => it.type === 'expense').reduce((a, it) => a + tplAmtOf(it), 0);

  return `<div class="sheet-bg" id="tpl-bg"><aside class="sheet" role="dialog" aria-modal="true" aria-label="固定收支">
<div class="sheet-hd">
<div style="display:flex;gap:18px;align-items:baseline">
<h2 class="h1" style="font-size:28px">${applyMode ? `固定收支 · ${mShort(S.month)}` : '编辑固定模板'}</h2>
<button type="button" class="lk" data-tpl="switch">${applyMode ? '编辑模板 →' : '← 返回生成'}</button>
</div>
<button type="button" class="x-close" data-close-tpl aria-label="关闭">×</button>
</div>
<div class="sheet-bd">${applyMode ? tplApplyBody(t) : tplManageBody(t)}</div>
${applyMode ? `<div class="sheet-ft">
<span style="font-size:13px">已选 <b>${picked.length}</b> 笔 · 收入 <b class="up">${sgn(inc)}</b> · 支出 <b class="dn">${sgn(-exp)}</b></span>
<div style="display:flex;gap:10px"><button type="button" class="btn" data-close-tpl>取消</button><button type="button" class="btn pri" data-tpl="apply" data-once="tpl-apply"${picked.length ? busyAttr('tpl-apply') : ' disabled'}>生成 ${picked.length} 笔</button></div>
</div>` : `<div class="sheet-ft"><span></span><button type="button" class="btn pri" data-tpl="switch">返回生成</button></div>`}
</aside></div>`;
}

function tplApplyBody(t) {
  if (!t.items.length) return `<div class="empty">暂无固定模板，点「编辑模板 →」添加工资、社保、房租等。</div>`;
  return `<div>
<div class="tpl-r mono" style="font-size:12px;color:#4A4740;border-bottom:2px solid #141414">
<input type="checkbox" data-tpl="all" aria-label="全选"${t.items.every(i => t.sel.has(i.id)) ? ' checked' : ''}>
<span>日期</span><span>名称 / 说明</span><span>分类</span><span style="text-align:right">金额</span>
</div>
${t.items.map(it => {
    const on = t.sel.has(it.id);
    const val = tplAmtOf(it);
    const chg = t.amt[it.id] !== undefined && Math.abs(t.amt[it.id] - it.amount) > 0.004;
    return `<div class="tpl-r" data-tid="${it.id}"${on ? '' : ' style="color:#4A4740"'}>
<input type="checkbox" data-tf="sel"${on ? ' checked' : ''} aria-label="选择 ${esc(it.merchant)}">
<span class="mono">${dShort(it.target_date)}${it.clamped ? '<br><span style="font-size:11px;font-weight:700">取月末</span>' : ''}</span>
<span><b>${esc(it.merchant)}</b>${it.exists ? '<span class="tag hot">本月已有</span>' : ''}<br><span class="mut" style="font-size:12px">${esc(it.description || '')}</span></span>
<span>${it.cat_name ? esc(it.cat_name) : '<span class="mut">未分类</span>'}</span>
<span><input class="f r${chg ? ' chg' : ''}" type="text" data-tf="amt" value="${editAmountText(it.type, val)}" aria-label="${esc(it.merchant)} 金额">${chg ? `<br><span class="mut" style="font-size:11px">默认 ${editAmountText(it.type, it.amount)}</span>` : ''}</span>
</div>`;
  }).join('')}
</div>`;
}

function tplManageBody(t) {
  const d = t.draft;
  return `<div>
<div class="tpl-ed mono" style="font-size:12px;color:#4A4740;border-bottom:2px solid #141414">
<span>每月日</span><span>类型</span><span>名称 / 说明</span><span>分类</span><span style="text-align:right">默认金额</span><span></span>
</div>
${t.items.map(it => (t.editId === it.id ? tplFormRow(d, it.id) : `<div class="tpl-ed">
<span class="mono">${it.day} 日</span>
<span>${TYPE_NAME[it.type]}</span>
<span><b>${esc(it.merchant)}</b>${it.description ? `<br><span class="mut" style="font-size:12px">${esc(it.description)}</span>` : ''}</span>
<span>${it.cat_name ? esc(it.cat_name) : '<span class="mut">未分类</span>'}</span>
<span class="mono ${it.type === 'income' ? 'up' : 'dn'}" style="text-align:right">${editAmountText(it.type, it.amount)}</span>
<span style="display:flex;gap:8px;justify-content:flex-end"><button type="button" class="lk" data-tedit="${it.id}" style="font-size:12px">改</button><button type="button" class="lk" data-tdel="${it.id}" style="font-size:12px;color:#B3261E">删</button></span>
</div>`)).join('')}
${t.adding && !t.editId ? tplFormRow(d, 'new') : ''}
</div>
<div><button type="button" class="lk" data-tpl="new-row">${t.adding && !t.editId ? '收起新增' : '+ 新增固定项'}</button></div>`;
}

function tplFormRow(d, key) {
  return `<div class="tpl-ed" style="background:var(--light);padding:8px 6px;outline:2px solid #141414;outline-offset:-2px" data-tform="${key}">
<input class="f" type="number" min="1" max="31" name="tf-day" value="${esc(d.day)}" aria-label="每月几日">
<select name="tf-type" class="ul" aria-label="类型">${typeOptions(d.type)}</select>
<span style="display:flex;flex-direction:column;gap:2px"><input class="f" type="text" name="tf-merchant" value="${esc(d.merchant)}" placeholder="名称"><input class="f" type="text" name="tf-desc" value="${esc(d.description)}" placeholder="说明" style="height:24px;font-size:12px"></span>
<select name="tf-cat" class="ul" aria-label="分类">${catOptions(d.type, d.category_id ? +d.category_id : null, '未分类')}</select>
<input class="f r" type="text" name="tf-amount" value="${esc(d.amount)}" placeholder="金额">
<span style="display:flex;flex-direction:column;gap:2px;align-items:flex-end"><button type="button" class="lk" data-tpl="save-row" style="font-size:12px;min-height:22px">存</button><button type="button" class="lk mut" data-tpl="cancel-row" style="font-size:12px;min-height:22px">取消</button></span>
</div>`;
}

function bind() {
  const r = S.root;
  r.querySelectorAll('[data-tab]').forEach(b => b.addEventListener('click', () => {
    S.tab = b.dataset.tab;
    S.ext = null;
    if (location.hash.includes('?')) go(`#/bills/${S.month}`);
    else draw();
  }));
  r.querySelector('[data-act="clear-ext"]')?.addEventListener('click', () => go(`#/bills/${S.month}`));
  r.querySelector('[data-act="new"]')?.addEventListener('click', () => {
    S.edit = 'new';
    S.tab = 'all';
    S.ext = null;
    draw();
    r.querySelector('[data-editor] [name="merchant"]')?.focus();
  });
  r.querySelector('[data-act="open-tpl"]')?.addEventListener('click', () => openTplDrawer('apply'));

  // 行内快捷切换分类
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

  // 点击行进入整行编辑
  r.querySelectorAll('.tx.row').forEach(el => el.addEventListener('click', e => {
    if (e.target.closest('select')) return;
    S.edit = +el.dataset.id;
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
    if (!await confirmBox('删除这笔流水', '删除后不可直接撤销（如需恢复可从自动备份文件回滚）。', '删除', true)) return;
    try { await del(`/api/flows/${S.edit}`); S.edit = null; toast('已删除'); await refresh(); } catch (e) { fail(e); }
  });

  // 固定收支抽屉事件
  const t = S.tpl;
  if (!t) return;
  r.querySelector('#tpl-bg')?.addEventListener('click', e => { if (e.target.id === 'tpl-bg') { S.tpl = null; draw(); } });
  r.querySelectorAll('[data-close-tpl]').forEach(b => b.addEventListener('click', () => { S.tpl = null; draw(); }));
  r.querySelectorAll('[data-tpl="switch"]').forEach(b => b.addEventListener('click', () => {
    t.mode = t.mode === 'apply' ? 'manage' : 'apply';
    t.editId = null;
    draw();
  }));
  r.querySelector('[data-tpl="all"]')?.addEventListener('change', e => {
    t.items.forEach(it => (e.target.checked ? t.sel.add(it.id) : t.sel.delete(it.id)));
    draw();
  });
  r.querySelectorAll('[data-tid]').forEach(el => {
    const it = t.items.find(x => x.id === +el.dataset.tid);
    el.querySelector('[data-tf="sel"]')?.addEventListener('change', e => {
      e.target.checked ? t.sel.add(it.id) : t.sel.delete(it.id);
      draw();
    });
    el.querySelector('[data-tf="amt"]')?.addEventListener('change', e => {
      const v = parseFlowAmount(it.type, e.target.value);
      if (v === null) { toast('金额格式不对', true); draw(); return; }
      t.amt[it.id] = v;
      t.sel.add(it.id);
      draw();
    });
  });
  r.querySelector('[data-tpl="apply"]')?.addEventListener('click', once('tpl-apply', async () => {
    const items = t.items.filter(it => t.sel.has(it.id)).map(it => ({ id: it.id, amount: tplAmtOf(it) }));
    try {
      const res = await post('/api/templates/apply', { month: S.month, items });
      S.tpl = null;
      toast(`已生成 ${res.count} 笔固定收支`);
      await refresh();
    } catch (e) { fail(e); }
  }));

  // 模板编辑
  r.querySelector('[data-tpl="new-row"]')?.addEventListener('click', () => {
    t.editId = null;
    t.adding = !t.adding;
    t.draft = { day: '15', type: 'expense', category_id: '', merchant: '', description: '', amount: '' };
    draw();
  });
  r.querySelectorAll('[data-tedit]').forEach(b => b.addEventListener('click', () => {
    const it = t.items.find(x => x.id === +b.dataset.tedit);
    t.editId = it.id;
    t.adding = false;
    t.draft = {
      day: String(it.day), type: it.type, category_id: it.category_id ? String(it.category_id) : '',
      merchant: it.merchant, description: it.description, amount: String(it.amount),
    };
    draw();
  }));
  r.querySelectorAll('[data-tdel]').forEach(b => b.addEventListener('click', async () => {
    if (!await confirmBox('删除固定模板', '不会影响已经生成的历史流水。', '删除', true)) return;
    try { await del(`/api/templates/${b.dataset.tdel}`); toast('已删除模板'); await openTplDrawer('manage'); } catch (e) { fail(e); }
  }));
  const tform = r.querySelector('[data-tform]');
  if (tform) {
    tform.querySelector('[name="tf-type"]').addEventListener('change', e => {
      t.draft.type = e.target.value;
      t.draft.category_id = '';
      tform.querySelector('[name="tf-cat"]').innerHTML = catOptions(t.draft.type, null, '未分类');
    });
    r.querySelector('[data-tpl="cancel-row"]')?.addEventListener('click', () => { t.editId = null; t.adding = false; draw(); });
    r.querySelector('[data-tpl="save-row"]')?.addEventListener('click', async () => {
      const v = n => tform.querySelector(`[name="${n}"]`).value;
      const amt = parseNum(v('tf-amount'));
      if (amt === null || Number.isNaN(amt)) return toast('请填写有效金额', true);
      const body = {
        day: +v('tf-day'), type: v('tf-type'), category_id: v('tf-cat') ? +v('tf-cat') : null,
        merchant: v('tf-merchant').trim(), description: v('tf-desc').trim(), amount: Math.abs(amt),
      };
      try {
        if (t.editId) await put(`/api/templates/${t.editId}`, body);
        else await post('/api/templates', body);
        toast('模板已保存');
        await openTplDrawer('manage');
      } catch (e) { fail(e); }
    });
  }
}
