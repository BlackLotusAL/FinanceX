// 资产盘点侧滑抽屉：维护银行卡/支付宝/微信活期、UUYP 饰品、信用卡/花呗负债，并实时合并 5 大交易账户自动余额
import { get, post } from '../api.js';
import { esc, fmt, fmtCcy, parseNum, mShort, monthAdd, today } from '../fmt.js';
import { customSelectHtml, bindCustomSelect, toast, fail } from '../ui.js';

let D = null;

export async function openAssetDrawer({ month, onSaved } = {}) {
  closeAssetDrawer();
  try {
    const data = await get(`/api/balance-sheet/snapshot?month=${encodeURIComponent(month)}`);
    const bg = document.createElement('div');
    bg.className = 'sheet-bg';
    bg.id = 'ast-bg';
    document.body.appendChild(bg);
    D = {
      bg,
      month: data.month,
      onSaved,
      buckets: data.buckets,
      items: data.items.map(x => ({ ...x })),
      trading: data.trading_accounts || [],
      tradingTotalCny: data.trading_total_cny || 0,
      fx: data.fx_rates || { CNY: 1, USD: 7.2, HKD: 0.92 },
      prev: data.prev,
      busy: false,
    };
    document.addEventListener('keydown', onEsc);
    draw();
  } catch (e) { fail(e); }
}

export function closeAssetDrawer() {
  if (!D) return;
  document.removeEventListener('keydown', onEsc);
  D.bg.remove();
  D = null;
}

function onEsc(e) {
  if (e.key === 'Escape' && D && !D.busy) closeAssetDrawer();
}

function numVal(v) {
  const n = parseNum(v);
  return n !== null && !Number.isNaN(n) && n > 0 ? n : 0;
}

function calcSummary() {
  let mAssets = 0, mLiab = 0;
  for (const it of D.items) {
    const cny = numVal(it.amount) * (D.fx[it.currency] || 1);
    if (it.bucket === 'liability') mLiab += cny;
    else mAssets += cny;
  }
  const totalAssets = D.tradingTotalCny + mAssets;
  const netWorth = totalAssets - mLiab;
  return { mAssets, mLiab, totalAssets, netWorth };
}

function buildMonthOptions(curMonth) {
  const set = new Set([curMonth]);
  const curY = today().slice(0, 7);
  let cursor = monthAdd(curY > curMonth ? curY : curMonth, 1);
  for (let i = 0; i < 18; i++) {
    set.add(cursor);
    cursor = monthAdd(cursor, -1);
  }
  return [...set].sort().reverse().map(ym => ({
    value: ym,
    label: `${ym.slice(0, 4)} 年 ${+ym.slice(5, 7)} 月`,
  }));
}

function draw() {
  if (!D) return;
  const s = calcSummary();
  const mOpts = buildMonthOptions(D.month);
  D.bg.innerHTML = `<aside class="sheet" style="width:min(620px,95vw)" role="dialog" aria-modal="true" aria-label="资产盘点">
<div class="sheet-hd">
<div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">
<h2 class="h1" style="font-size:22px">资产盘点</h2>
${customSelectHtml('ast-ym', mOpts, D.month, '选择盘点月份', true)}
${D.prev ? `<button type="button" class="btn" id="ast-copy-prev" style="height:30px;padding:0 10px;font-size:12px">引用 ${esc(D.prev.month)}</button>` : ''}
</div>
<button type="button" class="x-close" data-ast="close" aria-label="关闭">×</button>
</div>
<div class="sheet-bd" style="gap:16px">
<section class="card" style="gap:8px;padding:14px 16px">
<div class="card-hd">
<b>非交易资产与负债</b>
<span class="mono mut" id="ast-manual-sum" style="font-size:13px">净计入 ¥${fmt(s.mAssets - s.mLiab, 0)}</span>
</div>
<div class="as-head"><span>项目</span><span>类别</span><span class="r">金额 (CNY)</span><span></span></div>
<div>${D.items.map((r, i) => rowHtml(r, i)).join('')}</div>
<div><button type="button" class="lk" id="ast-add" style="font-size:12px">+ 添加项目</button></div>
</section>

<section class="card" style="gap:8px;padding:14px 16px;background:rgba(20,20,20,.02)">
<div class="card-hd">
<b>交易账户（账单自动同步）</b>
<span class="num" style="font-size:16px">¥${fmt(D.tradingTotalCny, 0)}</span>
</div>
<div>${D.trading.map(t => `<div style="display:grid;grid-template-columns:1fr auto auto;gap:12px;padding:6px 0;border-bottom:1px dotted var(--dot);font-size:13px;align-items:center">
<span><b>${esc(t.name)}</b> <span class="mono mut" style="font-size:11px">${esc(t.as_of)}</span></span>
<span class="mono mut">${fmtCcy(t.amount_orig, t.currency)}</span>
<span class="mono" style="font-weight:600;min-width:86px;text-align:right">¥${fmt(t.amount_cny, 0)}</span>
</div>`).join('') || '<div class="mut" style="font-size:13px">暂无交易账户快照</div>'}</div>
</section>
</div>
<div class="sheet-ft">
<div style="display:flex;align-items:baseline;gap:12px;flex-wrap:wrap">
<span class="mut" style="font-size:12px">总净资产</span>
<span class="num" id="ast-net" style="font-size:24px">¥${fmt(s.netWorth, 0)}</span>
</div>
<div style="display:flex;gap:10px">
<button type="button" class="btn" data-ast="close">取消</button>
<button type="button" class="btn pri" id="ast-save"${D.busy ? ' disabled' : ''}>${D.busy ? '保存中…' : '保存'}</button>
</div>
</div>
</aside>`;
  bind();
}

function rowHtml(r, i) {
  const val = r.amount !== null && r.amount !== undefined && r.amount !== '' ? String(r.amount) : '';
  const opts = D.buckets.map(b => `<option value="${esc(b.id)}"${b.id === r.bucket ? ' selected' : ''}>${esc(b.label)}</option>`).join('');
  return `<div class="as-row" data-idx="${i}">
<input class="f" type="text" data-f="name" value="${esc(r.name || '')}" placeholder="账户或资产名称">
<select class="f" data-f="bucket" style="height:30px;font-size:12.5px">${opts}</select>
<input class="f r" type="text" data-f="amount" value="${esc(val)}" placeholder="0.00">
<button type="button" class="x-del" data-del="${i}" aria-label="删除">×</button>
</div>`;
}

function updateLive() {
  const s = calcSummary();
  const m = D.bg.querySelector('#ast-manual-sum');
  const n = D.bg.querySelector('#ast-net');
  if (m) m.textContent = `净计入 ¥${fmt(s.mAssets - s.mLiab, 0)}`;
  if (n) n.textContent = `¥${fmt(s.netWorth, 0)}`;
}

function bind() {
  const bg = D.bg;
  bg.addEventListener('click', e => { if (e.target === bg && !D.busy) closeAssetDrawer(); });
  bg.querySelectorAll('[data-ast="close"]').forEach(b => b.addEventListener('click', closeAssetDrawer));
  bindCustomSelect(bg, 'ast-ym', async newMonth => {
    if (newMonth === D.month || D.busy) return;
    D.busy = true;
    draw();
    try {
      const data = await get(`/api/balance-sheet/snapshot?month=${encodeURIComponent(newMonth)}`);
      D.month = data.month;
      D.buckets = data.buckets;
      D.items = data.items.map(x => ({ ...x }));
      D.trading = data.trading_accounts || [];
      D.tradingTotalCny = data.trading_total_cny || 0;
      D.fx = data.fx_rates || D.fx;
      D.prev = data.prev;
      D.busy = false;
      draw();
    } catch (e) {
      D.busy = false;
      draw();
      fail(e);
    }
  });

  bg.querySelector('#ast-copy-prev')?.addEventListener('click', () => {
    if (!D.prev) return;
    D.items = D.prev.items.map(x => ({ ...x }));
    toast(`已引用 ${D.prev.month} 盘点快照`);
    draw();
  });

  bg.querySelectorAll('.as-row').forEach(el => {
    const idx = +el.dataset.idx;
    el.querySelector('[data-f="name"]').addEventListener('input', e => { D.items[idx].name = e.target.value; });
    el.querySelector('[data-f="bucket"]').addEventListener('change', e => {
      D.items[idx].bucket = e.target.value;
      updateLive();
    });
    el.querySelector('[data-f="amount"]').addEventListener('input', e => {
      D.items[idx].amount = e.target.value;
      updateLive();
    });
  });

  bg.querySelectorAll('[data-del]').forEach(b => b.addEventListener('click', () => {
    D.items.splice(+b.dataset.del, 1);
    draw();
  }));

  bg.querySelector('#ast-add')?.addEventListener('click', () => {
    D.items.push({ id: null, name: '', bucket: 'cash', currency: 'CNY', amount: null });
    draw();
  });

  bg.querySelector('#ast-save')?.addEventListener('click', async () => {
    D.busy = true;
    draw();
    try {
      const res = await post('/api/balance-sheet/snapshot', {
        month: D.month,
        items: D.items.map(x => ({
          id: x.id,
          name: x.name,
          bucket: x.bucket,
          currency: x.currency || 'CNY',
          amount: numVal(x.amount),
        })),
      });
      const cb = D.onSaved;
      const mo = D.month;
      closeAssetDrawer();
      toast(`已保存 ${mShort(mo)} 资产盘点 · 净资产 ¥${fmt(res.summary.net_worth, 0)}`);
      if (cb) cb(res);
    } catch (e) {
      D.busy = false;
      draw();
      fail(e);
    }
  });
}
