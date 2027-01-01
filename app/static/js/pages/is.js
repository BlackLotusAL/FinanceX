// 利润页：纯粹年度利润表（经常性收入 / 工资减扣 / 消费支出 / 经营结余 / 税后储蓄率 / 已实现投资损益 / 综合净利润）
import { get, qs, go } from '../api.js';
import { esc, fmt, sgn } from '../fmt.js';
import { header, kpiRow, customSelectHtml, bindCustomSelect } from '../ui.js';

export async function render(root) {
  const q = qs();
  const y = /^\d{4}$/.test(q.year || '') ? q.year : '';
  const d = await get(`/api/is${y ? `?year=${y}` : ''}`);
  draw(root, d);
}

function draw(root, d) {
  const ms = d.months;
  const t = d.total;
  const yearOpts = d.years.map(v => ({ value: v, label: `${v} 年` }));

  root.innerHTML = `<div class="pg"><div class="wrap">${header('is', customSelectHtml('year', yearOpts, d.year, '选择年份', true, true))}
${kpiRow(t)}
<div style="margin-top:16px">
${ms.length ? `<div style="display:flex;justify-content:flex-end;margin-bottom:8px"><a class="btn" href="/api/export-is.csv?year=${esc(d.year)}" download style="height:28px;padding:0 11px;font-size:12px">导出利润表 CSV</a></div>${matrixHtml(d)}` : '<div class="empty">这一年暂无流水。</div>'}
</div>
</div></div>`;

  bindCustomSelect(root, 'year', v => go(`#/is?year=${v}`));
}

function matrixHtml(d) {
  const ms = d.months;
  const t = d.total;
  const grid = `grid-template-columns:minmax(144px,1.4fr) repeat(${ms.length},minmax(58px,1fr)) minmax(76px,1.05fr)`;

  const mLink = (m, query) => `#/bills/${d.year}-${String(m).padStart(2, '0')}?${query}`;
  const cell = (v, m, query) => (Math.abs(v) < 0.5 ? '<span></span>' : `<a class="cv" href="${mLink(m, query)}">${fmt(v, 0)}</a>`);
  const totalSpan = v => (Math.abs(v) < 0.5 ? '<span></span>' : `<span>${fmt(v, 0)}</span>`);
  const row = (label, vals, query, style = '', lstyle = '') =>
    `<div class="er" style="${grid};${style}"><span style="${lstyle}">${label}</span>${vals.map((v, i) => cell(v, ms[i], query)).join('')}${totalSpan(vals.reduce((a, b) => a + b, 0))}</div>`;
  const headRow = (label, vals, query) =>
    row(label, vals, query, 'border-bottom:2px solid #141414;padding-top:14px', "font-family:var(--f-serif);font-weight:900;font-size:15px");

  const cats = d.categories;
  const valsOf = id => ms.map(m => (d.cells[id] || [])[m - 1] || 0);
  const hasAny = arr => arr.some(v => Math.abs(v) > 0.004);

  let h = `<div class="er mono" style="${grid};font-size:12px;color:#55524B;border-bottom:2px solid #141414"><span>科目</span>${ms.map(m => `<span>${m} 月</span>`).join('')}<span>${ms.length ? `1–${ms[ms.length - 1]} 月` : '合计'}</span></div>`;

  h += headRow('经常性收入', ms.map(m => d.summary[m].income), 'type=income');
  for (const grp of ['salary', 'invest']) {
    for (const c of cats.filter(x => x.grp === grp)) {
      const vals = valsOf(c.id);
      if (hasAny(vals)) h += row(esc(c.name), vals, `cat=${c.id}`, '', 'padding-left:16px');
    }
  }
  const uInc = ms.map(m => d.uncat.income[m - 1] || 0);
  if (hasAny(uInc)) h += row('未分类收入', uInc, 'uncategorized=1&utype=income', '', 'padding-left:16px;color:#55524B');

  h += headRow('支出', ms.map(m => d.summary[m].expense), 'type=expense');
  const dedVals = ms.map(m => d.summary[m].deduct);
  if (hasAny(dedVals)) {
    h += row('工资减扣', dedVals, 'grp=deduct', '', 'padding-left:14px;font-weight:700');
    for (const c of cats.filter(x => x.grp === 'deduct')) {
      const vals = valsOf(c.id);
      if (hasAny(vals)) h += row(esc(c.name), vals, `cat=${c.id}`, '', 'padding-left:30px;color:#55524B');
    }
  }
  h += row('消费支出', ms.map(m => d.summary[m].consume), 'grp=consume', 'border-top:1px solid #141414', 'padding-left:14px;font-weight:700');
  for (const c of cats.filter(x => x.grp === 'consume')) {
    const vals = valsOf(c.id);
    if (hasAny(vals)) h += row(esc(c.name), vals, `cat=${c.id}`, '', 'padding-left:30px');
  }
  const uExp = ms.map(m => d.uncat.expense[m - 1] || 0);
  if (hasAny(uExp)) h += row('未分类支出', uExp, 'uncategorized=1&utype=expense', '', 'padding-left:30px;color:#55524B');

  h += `<div class="er" style="${grid};border-top:3px solid #141414;border-bottom:1px solid #141414;padding:10px 0"><span style="font-family:var(--f-serif);font-weight:900;font-size:15px">经营结余</span>${ms.map(m => `<span class="${d.summary[m].balance >= 0 ? 'up' : 'dn'}">${fmt(d.summary[m].balance, 0)}</span>`).join('')}<span class="${t.balance >= 0 ? 'up' : 'dn'}">${fmt(t.balance, 0)}</span></div>`;
  h += `<div class="er" style="${grid};border-bottom:1px solid #141414;padding:8px 0"><span style="font-weight:700">储蓄率（税后）</span>${ms.map(m => `<span>${d.summary[m].rate === null ? '—' : (d.summary[m].rate * 100).toFixed(1) + '%'}</span>`).join('')}<span>${t.rate === null ? '—' : (t.rate * 100).toFixed(1) + '%'}</span></div>`;

  // 方案 A：已实现投资损益 + 综合净利润（不计入储蓄率）
  const rVals = ms.map(m => (d.realized?.total || [])[m - 1] || 0);
  const rTot = t.realized_total ?? 0;
  if (hasAny(rVals) || Math.abs(rTot) >= 0.5) {
    const sCell = v => (Math.abs(v) < 0.5 ? '<span></span>' : `<span class="${v >= 0 ? 'up' : 'dn'}">${sgn(v, 0)}</span>`);
    h += `<div class="er" style="${grid};padding:9px 0"><span style="color:#55524B">已实现投资损益</span>${rVals.map(sCell).join('')}${sCell(rTot)}</div>`;
    const compTot = t.comprehensive_net ?? t.balance;
    h += `<div class="er" style="${grid};border-top:1px solid #141414;border-bottom:4px double #141414;padding:10px 0"><span style="font-family:var(--f-serif);font-weight:900;font-size:16px">综合净利润</span>${ms.map(m => {
      const cv = d.summary[m].comprehensive_net ?? d.summary[m].balance;
      return `<span class="${cv >= 0 ? 'up' : 'dn'}">${fmt(cv, 0)}</span>`;
    }).join('')}<span class="${compTot >= 0 ? 'up' : 'dn'}">${fmt(compTot, 0)}</span></div>`;
  } else {
    h = h.replace(/border-bottom:1px solid #141414;padding:8px 0/, 'border-bottom:4px double #141414;padding:9px 0');
  }

  return `<div class="scroll"><div class="is-tbl" style="min-width:${230 + ms.length * 64}px">${h}</div></div>`;
}
