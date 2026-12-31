// 年度利润表：扁平单级分类按月矩阵，点击单月格子直跳账单页对应分类筛选
import { get, qs, go } from '../api.js';
import { esc, fmt } from '../fmt.js';
import { mainStrip, header } from '../ui.js';

export async function render(root) {
  const q = qs();
  const y = /^\d{4}$/.test(q.year || '') ? q.year : '';
  const d = await get(`/api/is${y ? `?year=${y}` : ''}`);
  draw(root, d);
}

function draw(root, d) {
  const ms = d.months;
  const t = d.total;
  const period = ms.length ? `${esc(d.year)} 年 ${ms.length === 1 ? '1' : `1–${ms[ms.length - 1]}`} 月` : `${esc(d.year)} 年`;
  const yearOpts = d.years.map(v => `<option${v === d.year ? ' selected' : ''}>${esc(v)}</option>`).join('');
  const grid = `grid-template-columns:minmax(150px,1.5fr) repeat(${ms.length},minmax(64px,1fr)) minmax(82px,1.1fr)`;

  const mLink = (m, query) => `#/bills/${d.year}-${String(m).padStart(2, '0')}?${query}`;
  const cell = (v, m, query) => {
    if (Math.abs(v) < 0.5) return '<span></span>';
    return `<a class="cv" href="${mLink(m, query)}">${fmt(v, 0)}</a>`;
  };
  const totalSpan = v => (Math.abs(v) < 0.5 ? '<span></span>' : `<span>${fmt(v, 0)}</span>`);
  const row = (label, vals, query, style = '', lstyle = '') =>
    `<div class="er" style="${grid};${style}"><span style="${lstyle}">${label}</span>${vals.map((v, i) => cell(v, ms[i], query)).join('')}${totalSpan(vals.reduce((a, b) => a + b, 0))}</div>`;
  const headRow = (label, vals, query) =>
    row(label, vals, query, 'border-bottom:2px solid #141414;padding-top:16px', "font-family:var(--f-serif);font-weight:900;font-size:15px");

  const cats = d.categories;
  const valsOf = id => ms.map(m => (d.cells[id] || [])[m - 1] || 0);
  const hasAny = arr => arr.some(v => Math.abs(v) > 0.004);

  let h = `<div class="er mono" style="${grid};font-size:12px;color:#4A4740;border-bottom:2px solid #141414"><span>科目</span>${ms.map(m => `<span>${m} 月</span>`).join('')}<span>${ms.length ? `1–${ms[ms.length - 1]} 月` : '合计'}</span></div>`;

  // 收入
  h += headRow('收入', ms.map(m => d.summary[m].income), 'type=income');
  for (const grp of ['salary', 'invest']) {
    for (const c of cats.filter(x => x.grp === grp)) {
      const vals = valsOf(c.id);
      if (hasAny(vals)) h += row(esc(c.name), vals, `cat=${c.id}`, '', 'padding-left:16px');
    }
  }
  const uInc = ms.map(m => d.uncat.income[m - 1] || 0);
  if (hasAny(uInc)) h += row('未分类收入', uInc, 'uncategorized=1&utype=income', '', 'padding-left:16px;color:#4A4740');

  // 支出
  h += headRow('支出', ms.map(m => d.summary[m].expense), 'type=expense');
  const dedVals = ms.map(m => d.summary[m].deduct);
  if (hasAny(dedVals)) {
    h += row('工资减扣', dedVals, 'grp=deduct', '', 'padding-left:14px;font-weight:700');
    for (const c of cats.filter(x => x.grp === 'deduct')) {
      const vals = valsOf(c.id);
      if (hasAny(vals)) h += row(esc(c.name), vals, `cat=${c.id}`, '', 'padding-left:30px;color:#4A4740');
    }
  }
  h += row('消费支出', ms.map(m => d.summary[m].consume), 'grp=consume', 'border-top:1px solid #141414', 'padding-left:14px;font-weight:700');
  for (const c of cats.filter(x => x.grp === 'consume')) {
    const vals = valsOf(c.id);
    if (hasAny(vals)) h += row(esc(c.name), vals, `cat=${c.id}`, '', 'padding-left:30px');
  }
  const uExp = ms.map(m => d.uncat.expense[m - 1] || 0);
  if (hasAny(uExp)) h += row('未分类支出', uExp, 'uncategorized=1&utype=expense', '', 'padding-left:30px;color:#4A4740');

  // 结余与储蓄率
  h += `<div class="er" style="${grid};border-top:3px solid #141414;border-bottom:1px solid #141414;padding:10px 0"><span style="font-family:var(--f-serif);font-weight:900;font-size:16px">结余</span>${ms.map(m => `<span class="${d.summary[m].balance >= 0 ? 'up' : 'dn'}">${fmt(d.summary[m].balance, 0)}</span>`).join('')}<span class="${t.balance >= 0 ? 'up' : 'dn'}">${fmt(t.balance, 0)}</span></div>`;
  h += `<div class="er" style="${grid};border-bottom:4px double #141414;padding:9px 0"><span style="font-weight:700">储蓄率</span>${ms.map(m => `<span>${d.summary[m].rate === null ? '—' : (d.summary[m].rate * 100).toFixed(1) + '%'}</span>`).join('')}<span>${t.rate === null ? '—' : (t.rate * 100).toFixed(1) + '%'}</span></div>`;

  root.innerHTML = `<div class="pg">${mainStrip()}<div class="wrap">${header('is')}
<div style="display:flex;flex-wrap:wrap;justify-content:space-between;align-items:flex-end;gap:14px;padding:20px 0 14px">
<div style="display:flex;flex-direction:column;gap:8px"><span class="kick">${period}</span>
<h1 class="h1" style="font-size:40px;line-height:1.1">${d.year === String(new Date().getFullYear()) ? '今年' : esc(d.year) + ' 年'}结余 ${fmt(t.balance, 0)}${t.rate !== null ? `，储蓄率 ${(t.rate * 100).toFixed(1)}%` : ''}</h1>
<p class="dek">收入 <b>${fmt(t.income, 0)}</b> · 工资减扣 ${fmt(t.deduct, 0)} · 消费支出 ${fmt(t.consume, 0)}</p></div>
<select name="year" class="ul" aria-label="选择年份" style="font-size:13px;font-weight:700">${yearOpts}</select>
</div>
<div style="border-top:5px solid #141414"></div>
${ms.length ? `<div class="scroll"><div style="min-width:${280 + ms.length * 76}px">${h}</div></div>` : '<div class="empty">这一年暂无流水。</div>'}
<p class="mut" style="font-size:12px;margin:12px 0 0">点击单月数字查看对应账单。</p>
</div></div>`;

  root.querySelector('[name="year"]').addEventListener('change', e => go(`#/is?year=${e.target.value}`));
}
