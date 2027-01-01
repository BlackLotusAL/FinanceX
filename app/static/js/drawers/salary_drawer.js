// 工资单侧滑抽屉：上下两块（收入项 + 五险一金/个税扣款项），无冗余分类列，一键引用上月
import { get, post, loadMeta } from '../api.js';
import { esc, fmt, parseNum, mShort } from '../fmt.js';
import { toast, fail } from '../ui.js';

let D = null;

export async function openSalaryDrawer({ month, onSaved } = {}) {
  closeSalaryDrawer();
  try {
    const data = await get(`/api/salary?month=${month}`);
    const bg = document.createElement('div');
    bg.className = 'sheet-bg';
    bg.id = 'sal-bg';
    document.body.appendChild(bg);
    D = {
      bg,
      month,
      onSaved,
      date: data.date,
      prev: data.prev,
      income: data.income_items.map(x => ({
        label: x.label,
        amount: x.amount,
        category_id: x.category_id ?? null,
        origLabel: x.label,
        origCatId: x.category_id ?? null,
      })),
      deduct: data.deduct_items.map(x => ({
        label: x.label,
        amount: x.amount,
        category_id: x.category_id ?? null,
        origLabel: x.label,
        origCatId: x.category_id ?? null,
      })),
      oldSocialHint: null,
      busy: false,
    };
    document.addEventListener('keydown', onEsc);
    draw();
  } catch (e) { fail(e); }
}

export function closeSalaryDrawer() {
  if (!D) return;
  document.removeEventListener('keydown', onEsc);
  D.bg.remove();
  D = null;
}

function onEsc(e) {
  if (e.key === 'Escape' && D && !D.busy) closeSalaryDrawer();
}

function numVal(v) {
  const n = parseNum(v);
  return n !== null && !Number.isNaN(n) ? n : 0;
}

function calcTotals() {
  const gross = D.income.reduce((a, r) => a + numVal(r.amount), 0);
  const ded = D.deduct.reduce((a, r) => a + numVal(r.amount), 0);
  return { gross, ded, net: gross - ded };
}

function draw() {
  if (!D) return;
  const { gross, ded, net } = calcTotals();
  D.bg.innerHTML = `<aside class="sheet" style="width:min(580px,95vw)" role="dialog" aria-modal="true" aria-label="工资单">
<div class="sheet-hd">
<div style="display:flex;align-items:center;gap:12px;flex-wrap:wrap">
<h2 class="h1" style="font-size:22px">工资单 · ${mShort(D.month)}</h2>
${D.prev ? `<button type="button" class="btn" id="sal-copy-prev" style="height:28px;padding:0 10px;font-size:12px">引用 ${esc(D.prev.month)}</button>` : ''}
</div>
<button type="button" class="x-close" data-sal="close" aria-label="关闭">×</button>
</div>
<div class="sheet-bd" style="gap:16px">
<div style="display:flex;align-items:center;justify-content:space-between;gap:10px">
<label class="ps-date"><span>发薪日</span><input class="f" type="date" id="sal-date" value="${esc(D.date)}" style="width:136px;height:30px;font-size:13px"></label>
</div>

<section class="card" style="gap:8px;padding:14px 16px">
<div class="card-hd">
<b>收入项</b>
<span class="num up" id="sal-gross" style="font-size:17px">+¥${fmt(gross, 2)}</span>
</div>
<div class="ps-head"><span>项目</span><span class="r">金额 (CNY)</span><span></span></div>
<div>${D.income.map((r, i) => rowHtml('income', r, i)).join('')}</div>
<div><button type="button" class="lk" data-add="income" style="font-size:12px">+ 添加收入项</button></div>
</section>

<section class="card" style="gap:8px;padding:14px 16px">
<div class="card-hd">
<b>扣款项</b>
<span class="num dn" id="sal-ded" style="font-size:17px">−¥${fmt(ded, 2)}</span>
</div>
${D.oldSocialHint ? `<div class="mut" style="font-size:12px">上月社保合计 ¥${fmt(D.oldSocialHint, 2)}，请拆分填入养老、医疗、失业保险</div>` : ''}
<div class="ps-head"><span>项目</span><span class="r">金额 (CNY)</span><span></span></div>
<div>${D.deduct.map((r, i) => rowHtml('deduct', r, i)).join('')}</div>
<div><button type="button" class="lk" data-add="deduct" style="font-size:12px">+ 添加扣款项</button></div>
</section>
</div>
<div class="sheet-ft">
<div style="display:flex;align-items:baseline;gap:10px;flex-wrap:wrap">
<span class="mut" style="font-size:12px">实发到手</span>
<span class="num" id="sal-net" style="font-size:24px">¥${fmt(net, 2)}</span>
</div>
<div style="display:flex;gap:10px">
<button type="button" class="btn" data-sal="close">取消</button>
<button type="button" class="btn pri" id="sal-save"${D.busy ? ' disabled' : ''}>${D.busy ? '保存中…' : '保存'}</button>
</div>
</div>
</aside>`;
  bind();
}

function rowHtml(sec, r, i) {
  const val = r.amount !== null && r.amount !== undefined && r.amount !== '' ? String(r.amount) : '';
  return `<div class="ps-row" data-sec="${sec}" data-idx="${i}">
<input class="f" type="text" data-f="label" value="${esc(r.label || '')}" placeholder="项目名称">
<input class="f r" type="text" data-f="amount" value="${esc(val)}" placeholder="0.00">
<button type="button" class="x-del" data-del="${sec}:${i}" aria-label="删除">×</button>
</div>`;
}

function updateLiveTotals() {
  const { gross, ded, net } = calcTotals();
  const q = id => D.bg.querySelector(`#${id}`);
  if (q('sal-gross')) q('sal-gross').textContent = `+¥${fmt(gross, 2)}`;
  if (q('sal-ded')) q('sal-ded').textContent = `−¥${fmt(ded, 2)}`;
  if (q('sal-net')) q('sal-net').textContent = `¥${fmt(net, 2)}`;
}

function bind() {
  const bg = D.bg;
  bg.addEventListener('click', e => { if (e.target === bg && !D.busy) closeSalaryDrawer(); });
  bg.querySelectorAll('[data-sal="close"]').forEach(b => b.addEventListener('click', closeSalaryDrawer));
  bg.querySelector('#sal-date')?.addEventListener('change', e => { D.date = e.target.value; });

  bg.querySelector('#sal-copy-prev')?.addEventListener('click', () => {
    if (!D.prev) return;
    D.date = D.prev.date;
    D.income = D.prev.income_items.map(x => ({
      label: x.label,
      amount: x.amount,
      category_id: x.category_id ?? null,
      origLabel: x.label,
      origCatId: x.category_id ?? null,
    }));
    D.deduct = D.prev.deduct_items.map(x => ({
      label: x.label,
      amount: x.amount,
      category_id: x.category_id ?? null,
      origLabel: x.label,
      origCatId: x.category_id ?? null,
    }));
    D.oldSocialHint = D.prev.old_social_total || null;
    toast(`已引用 ${D.prev.month} 工资单`);
    draw();
  });

  bg.querySelectorAll('.ps-row').forEach(el => {
    const sec = el.dataset.sec;
    const idx = +el.dataset.idx;
    const arr = sec === 'income' ? D.income : D.deduct;
    el.querySelector('[data-f="label"]').addEventListener('input', e => {
      const val = e.target.value;
      arr[idx].label = val;
      if (arr[idx].origLabel !== undefined) {
        arr[idx].category_id = val === arr[idx].origLabel ? arr[idx].origCatId : null;
      }
    });
    el.querySelector('[data-f="amount"]').addEventListener('input', e => {
      arr[idx].amount = e.target.value;
      updateLiveTotals();
    });
  });

  bg.querySelectorAll('[data-del]').forEach(b => b.addEventListener('click', () => {
    const [sec, idxS] = b.dataset.del.split(':');
    (sec === 'income' ? D.income : D.deduct).splice(+idxS, 1);
    draw();
  }));

  bg.querySelectorAll('[data-add]').forEach(b => b.addEventListener('click', () => {
    (b.dataset.add === 'income' ? D.income : D.deduct).push({ label: '', amount: null, category_id: null });
    draw();
  }));

  bg.querySelector('#sal-save')?.addEventListener('click', async () => {
    D.busy = true;
    draw();
    try {
      const res = await post('/api/salary', {
        month: D.month,
        date: D.date,
        income_items: D.income.map(x => ({ label: x.label, amount: numVal(x.amount), category_id: x.category_id ?? null })),
        deduct_items: D.deduct.map(x => ({ label: x.label, amount: numVal(x.amount), category_id: x.category_id ?? null })),
      });
      await loadMeta();
      const cb = D.onSaved;
      const mo = D.month;
      closeSalaryDrawer();
      toast(`已保存 ${mShort(mo)} 工资单 · 实发 ¥${fmt(res.net_pay, 2)}`);
      if (cb) cb(res);
    } catch (e) {
      D.busy = false;
      draw();
      fail(e);
    }
  });
}
