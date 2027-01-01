// 总览页：全貌 KPI（净资产 + 年度收支 + 储蓄率）+ 月度收支与结余 + 近 12 月 + 收入流向桑基图 + 消费结构 + 储蓄率走势
import { get, qs, go } from '../api.js';
import { esc, fmt, sgn, wan, cls } from '../fmt.js';
import { header, customSelectHtml, bindCustomSelect, encodeTip, bindChartTips, bindDonutHover, fail } from '../ui.js';
import { openImportDrawer } from '../drawers/import_drawer.js';

const PALETTE = ['#141414', '#24399A', '#1B7A3E', '#7A6F5D', '#B3261E', '#5E7188', '#9A8C78', '#B8B3A8'];
const STEPS = [1, 1.25, 1.5, 2, 2.5, 3, 4, 5, 6, 7.5, 10];
const ROLE_COLOR = {
  income: '#1B7A3E',
  hub: '#141414',
  deduct: '#7A6F5D',
  consume: '#B3261E',
  invest: '#24399A',
  save: '#2D6A4F',
  deficit: '#9A8C78',
};

function niceStep(v) {
  if (v <= 0) return 5000;
  const mag = 10 ** Math.floor(Math.log10(v));
  for (const s of STEPS) if (s * mag >= v) return s * mag;
  return 10 * mag;
}

let S = null;

export async function render(root) {
  const q = qs();
  const y = /^\d{4}$/.test(q.year || '') ? q.year : '';
  const [d, bs] = await Promise.all([
    get(`/api/overview${y ? `?year=${y}` : ''}`),
    get(`/api/balance-sheet${y ? `?year=${y}` : ''}`),
  ]);
  let sk = null;
  let skMode = '';
  if (!d.empty) {
    const salMonths = d.monthly.filter(m => m.rate !== null);
    const incMonths = d.monthly.filter(m => m.income > 0.01);
    const defaultMonth = salMonths.length
      ? salMonths[salMonths.length - 1].month
      : (incMonths.length ? incMonths[incMonths.length - 1].month : '');
    skMode = defaultMonth || 'year';
    sk = await get(defaultMonth ? `/api/sankey?month=${defaultMonth}` : `/api/sankey?year=${d.year}`);
  }
  S = { root, d, bs, sk, skMode };
  draw();
}

function draw() {
  const { root, d, bs } = S;
  const yearOpts = d.years.map(v => ({ value: v, label: `${v} 年` }));
  const right = d.empty ? '' : customSelectHtml('year', yearOpts, d.year, '选择年份', true, true);
  root.innerHTML = `<div class="pg"><div class="wrap">${header('overview', right)}
${d.empty ? emptyView() : dashboardView(d, bs, S.sk, S.skMode)}
</div></div>`;

  bindCustomSelect(root, 'year', v => go(`#/overview?year=${v}`));
  root.querySelector('#ov-empty-imp')?.addEventListener('click', () => {
    openImportDrawer({ onImported: () => render(root) });
  });
  bindSankey(root);
  bindChartTips(root);
  bindDonutHover(root);
}

function emptyView() {
  return `<div class="card" style="padding:40px 28px;align-items:flex-start">
<h2 class="h1" style="font-size:26px">还没有记账记录</h2>
<button type="button" class="btn pri" id="ov-empty-imp" style="margin-top:6px">导入账单</button>
</div>`;
}

function execKpiRow(t, bs) {
  const nw = bs?.summary?.net_worth ?? null;
  const ytd = bs?.summary?.ytd_delta ?? null;
  const ytdPct = bs?.summary?.ytd_pct ?? null;
  const nwSub = ytd !== null
    ? `<span class="sub">年内 <b class="mono ${cls(ytd)}">${sgn(ytd, 0)}</b>${ytdPct !== null ? ` (${ytdPct >= 0 ? '+' : ''}${(ytdPct * 100).toFixed(1)}%)` : ''}</span>`
    : '';
  const expSub = Math.abs(t.deduct || 0) > 0.005
    ? `<span class="sub">减扣 <b class="mono">${fmt(t.deduct, 0)}</b> · 消费 <b class="mono">${fmt(t.consume, 0)}</b></span>`
    : '';
  const rate = t.rate !== null && t.rate !== undefined ? `${(t.rate * 100).toFixed(1)}%` : '<span class="mut">—</span>';

  return `<div class="kpi-row">
<a class="kpi" href="#/trading?year=${esc(bs?.year || '')}" style="text-decoration:none;color:inherit"><span class="l">净资产</span><span class="v ${nw !== null && nw < 0 ? 'dn' : (nw > 0 ? 'up' : '')}">${nw !== null && !bs?.empty ? (nw < 0 ? `−¥${fmt(Math.abs(nw), 0)}` : `¥${fmt(nw, 0)}`) : '—'}</span>${nwSub}</a>
<div class="kpi"><span class="l">年度收入</span><span class="v">${fmt(t.income, 0)}</span></div>
<div class="kpi"><span class="l">年度支出</span><span class="v">${fmt(t.expense, 0)}</span>${expSub}</div>
<div class="kpi"><span class="l">储蓄率</span><span class="v">${rate}</span></div>
</div>`;
}

function dashboardView(d, bs, sk, skMode) {
  return `${execKpiRow(d.total, bs)}
<div style="display:flex;flex-direction:column;gap:20px;margin-top:20px">
<section class="card">
<div class="card-hd">
<b>月度收支与结余</b>
<div class="legend">
<span><i style="background:#141414"></i>收入</span>
<span><i style="background:#B5B0A5"></i>支出</span>
<span><i style="background:#24399A;border-radius:50%"></i>结余</span>
</div>
</div>
${comboChart(d.monthly)}
</section>
<section>
<div class="sec s3" style="margin-bottom:10px"><b>最近 12 个月</b></div>
${recent12(d.recent_12)}
</section>
<section class="card" id="sankey-card">
${sankeyCardInner(sk, skMode, d.year)}
</section>
<div class="chart-grid">
<section class="card">
<div class="card-hd"><b>消费结构</b></div>
${donutChart(d.consume_breakdown, d.total.consume, d.year)}
</section>
<section class="card">
<div class="card-hd"><b>储蓄率走势</b></div>
${rateChart(d.monthly, d.total.rate)}
</section>
</div>
</div>`;
}

// ---------- 月度收入流向桑基图（4 列纯原生 SVG） ----------

function sankeyCardInner(sk, skMode, year) {
  if (!sk) return '';
  const opts = [
    { value: 'year', label: `${year} 年全年` },
    ...(sk.months || []).slice().reverse().map(m => ({
      value: m,
      label: `${+m.slice(0, 4)} 年 ${+m.slice(5, 7)} 月`,
    })),
  ];

  return `<div class="card-hd">
<div style="display:flex;align-items:center;gap:12px;flex-wrap:wrap">
<b>月度收入流向</b>
${customSelectHtml('sk-month', opts, skMode, '选择月份', true)}
</div>
<div class="legend">
<span><i style="background:${ROLE_COLOR.income}"></i>收入</span>
<span><i style="background:${ROLE_COLOR.deduct}"></i>工资减扣</span>
<span><i style="background:${ROLE_COLOR.consume}"></i>日常消费</span>
<span><i style="background:${ROLE_COLOR.invest}"></i>投资净入金</span>
<span><i style="background:${ROLE_COLOR.save}"></i>现金留存</span>
</div>
</div>
<div class="sk-info" id="sk-info"></div>
${sk.empty ? '<div class="empty" style="padding:28px 0">该周期暂无数据。</div>' : sankeySvg(sk)}`;
}

function sankeySvg(sk) {
  const nodes = sk.nodes || [];
  const links = sk.links || [];
  const W = 1120;
  const padT = 24, padB = 20;
  const nodeW = 14;
  const colX = [184, 430, 656, 892];

  const cols = [[], [], [], []];
  for (const n of nodes) cols[n.col].push(n);

  const maxNodes = Math.max(...cols.map(c => c.length), 1);
  const gap = 14;
  const minNodeH = 10;
  const H = Math.max(360, maxNodes * 32 + padT + padB);
  const innerH = H - padT - padB;

  const hubVal = Math.max(...cols.map(c => c.reduce((a, n) => a + n.value, 0)), 1);
  const maxGapSpace = Math.max(...cols.map(c => Math.max(0, c.length - 1) * gap));
  const scale = Math.max(0.0001, (innerH - maxGapSpace) / hubVal);

  const pos = {};
  cols.forEach((list, cIdx) => {
    const rawH = list.map(n => Math.max(minNodeH, n.value * scale));
    const gapsTotal = Math.max(0, list.length - 1) * gap;
    const sumH = rawH.reduce((a, b) => a + b, 0);
    const availH = Math.max(list.length * 8, innerH - gapsTotal);
    const shrink = sumH > availH ? availH / sumH : 1;
    const adjH = rawH.map(h => Math.max(6, h * shrink));
    const usedH = adjH.reduce((a, b) => a + b, 0) + gapsTotal;
    let y = padT + (innerH - usedH) / 2;
    list.forEach((n, i) => {
      pos[n.id] = {
        ...n,
        x: colX[cIdx],
        y,
        h: adjH[i],
        outOff: 0,
        inOff: 0,
        lblY: y + adjH[i] / 2,
        twoLine: adjH[i] >= 26,
      };
      y += adjH[i] + gap;
    });

    const colNodes = list.map(n => pos[n.id]);
    for (let i = 1; i < colNodes.length; i++) {
      const prev = colNodes[i - 1], cur = colNodes[i];
      const minSep = (prev.twoLine ? 16 : 9) + (cur.twoLine ? 16 : 9);
      if (cur.lblY - prev.lblY < minSep) cur.lblY = prev.lblY + minSep;
    }
    if (colNodes.length) {
      const maxY = H - padB + 4;
      const overflow = colNodes[colNodes.length - 1].lblY - maxY;
      if (overflow > 0) {
        colNodes[colNodes.length - 1].lblY -= overflow;
        for (let i = colNodes.length - 2; i >= 0; i--) {
          const cur = colNodes[i], nxt = colNodes[i + 1];
          const minSep = (cur.twoLine ? 16 : 9) + (nxt.twoLine ? 16 : 9);
          if (nxt.lblY - cur.lblY < minSep) cur.lblY = nxt.lblY - minSep;
        }
      }
    }
  });

  const orderedLinks = [...links].sort((a, b) => {
    const sa = pos[a.source], sb = pos[b.source];
    const ta = pos[a.target], tb = pos[b.target];
    return (sa.col - sb.col) || (sa.y - sb.y) || (ta.y - tb.y);
  });

  let linkSvg = '';
  for (const l of orderedLinks) {
    const s = pos[l.source], t = pos[l.target];
    if (!s || !t) continue;
    const sh = Math.max(1.5, (l.value / Math.max(s.value, 1e-6)) * s.h);
    const th = Math.max(1.5, (l.value / Math.max(t.value, 1e-6)) * t.h);
    const y0 = s.y + s.outOff;
    const y1 = t.y + t.inOff;
    s.outOff += sh;
    t.inOff += th;

    const x0 = s.x + nodeW;
    const x1 = t.x;
    const xm = (x0 + x1) / 2;
    const color = ROLE_COLOR[l.role] || '#55524B';
    const dPath = `M ${x0.toFixed(1)} ${y0.toFixed(1)} `
      + `C ${xm.toFixed(1)} ${y0.toFixed(1)}, ${xm.toFixed(1)} ${y1.toFixed(1)}, ${x1.toFixed(1)} ${y1.toFixed(1)} `
      + `L ${x1.toFixed(1)} ${(y1 + th).toFixed(1)} `
      + `C ${xm.toFixed(1)} ${(y1 + th).toFixed(1)}, ${xm.toFixed(1)} ${(y0 + sh).toFixed(1)}, ${x0.toFixed(1)} ${(y0 + sh).toFixed(1)} Z`;
    const pct = (l.value / hubVal * 100).toFixed(1);
    const tip = `${s.label} → ${t.label}：¥${fmt(l.value, 0)}（${pct}%）`;
    linkSvg += `<path class="sk-link" data-src="${esc(l.source)}" data-dst="${esc(l.target)}" data-tip="${esc(tip)}" d="${dPath}" fill="${color}" fill-opacity="0.28"><title>${esc(tip)}</title></path>`;
  }

  let nodeSvg = '';
  for (const n of Object.values(pos)) {
    const color = ROLE_COLOR[n.role] || '#141414';
    const pct = (n.pct * 100).toFixed(1);
    const tip = `${n.label}：¥${fmt(n.value, 0)}（占当期可用资金 ${pct}%）`;
    const cy = n.lblY;
    const amtTxt = n.value >= 10000 ? `¥${wan(n.value, 2)}万` : `¥${fmt(n.value, 0)}`;
    const shortName = n.label.length > 13 ? `${n.label.slice(0, 12)}…` : n.label;

    let lbl = '';
    if (n.col === 0) {
      const tx = (n.x - 8).toFixed(1);
      lbl = n.twoLine
        ? `<text x="${tx}" y="${(cy - 2).toFixed(1)}" text-anchor="end" font-size="12" font-weight="700" fill="#141414">${esc(shortName)}</text>`
          + `<text x="${tx}" y="${(cy + 12).toFixed(1)}" text-anchor="end" font-size="11" fill="#55524B" font-family="var(--f-mono)">${amtTxt} · ${pct}%</text>`
        : `<text x="${tx}" y="${(cy + 4).toFixed(1)}" text-anchor="end" font-size="11.5" fill="#141414"><tspan font-weight="700">${esc(shortName)}</tspan> <tspan fill="#55524B" font-family="var(--f-mono)">${amtTxt}</tspan></text>`;
    } else if (n.col === 3) {
      const tx = (n.x + nodeW + 8).toFixed(1);
      lbl = n.twoLine
        ? `<text x="${tx}" y="${(cy - 2).toFixed(1)}" text-anchor="start" font-size="12" font-weight="700" fill="#141414">${esc(shortName)}</text>`
          + `<text x="${tx}" y="${(cy + 12).toFixed(1)}" text-anchor="start" font-size="11" fill="#55524B" font-family="var(--f-mono)">${amtTxt} · ${pct}%</text>`
        : `<text x="${tx}" y="${(cy + 4).toFixed(1)}" text-anchor="start" font-size="11.5" fill="#141414"><tspan font-weight="700">${esc(shortName)}</tspan> <tspan fill="#55524B" font-family="var(--f-mono)">${amtTxt} (${pct}%)</tspan></text>`;
    } else if (n.col === 1) {
      const tx = (n.x + nodeW / 2).toFixed(1);
      const ty = Math.max(14, n.y - 7).toFixed(1);
      lbl = `<text x="${tx}" y="${ty}" text-anchor="middle" font-size="12" font-weight="700" fill="#141414">${esc(n.label)} ${amtTxt}</text>`;
    } else {
      const tx = (n.x + nodeW + 8).toFixed(1);
      lbl = n.twoLine
        ? `<text x="${tx}" y="${(cy - 2).toFixed(1)}" text-anchor="start" font-size="12" font-weight="700" fill="#141414">${esc(shortName)}</text>`
          + `<text x="${tx}" y="${(cy + 12).toFixed(1)}" text-anchor="start" font-size="11" fill="#55524B" font-family="var(--f-mono)">${amtTxt} · ${pct}%</text>`
        : `<text x="${tx}" y="${(cy + 4).toFixed(1)}" text-anchor="start" font-size="11.5" fill="#141414"><tspan font-weight="700">${esc(shortName)}</tspan> <tspan fill="#55524B" font-family="var(--f-mono)">${amtTxt}</tspan></text>`;
    }

    const inner = `<rect x="${n.x.toFixed(1)}" y="${n.y.toFixed(1)}" width="${nodeW}" height="${n.h.toFixed(1)}" fill="${color}" rx="1"><title>${esc(tip)}</title></rect>${lbl}`;
    if (n.href) {
      nodeSvg += `<a class="sk-node" data-nid="${esc(n.id)}" data-tip="${esc(tip)}" href="${esc(n.href)}">${inner}</a>`;
    } else {
      nodeSvg += `<g class="sk-node" data-nid="${esc(n.id)}" data-tip="${esc(tip)}">${inner}</g>`;
    }
  }

  return `<div class="sk-wrap"><svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto;display:block" role="img" aria-label="月度收入流向桑基图">${linkSvg}${nodeSvg}</svg></div>`;
}

function bindSankey(root) {
  const card = root.querySelector('#sankey-card');
  if (!card) return;

  bindCustomSelect(card, 'sk-month', async val => {
    S.skMode = val;
    try {
      S.sk = await get(val === 'year' ? `/api/sankey?year=${S.d.year}` : `/api/sankey?month=${val}`);
      card.innerHTML = sankeyCardInner(S.sk, S.skMode, S.d.year);
      bindSankey(root);
    } catch (err) { fail(err); }
  });

  const info = card.querySelector('#sk-info');
  const defaultInfo = info ? info.innerHTML : '';
  const allLinks = [...card.querySelectorAll('.sk-link')];
  const allNodes = [...card.querySelectorAll('.sk-node')];

  const reset = () => {
    allLinks.forEach(el => { el.classList.remove('sk-dim', 'sk-hi'); });
    allNodes.forEach(el => { el.classList.remove('sk-dim'); });
    if (info) info.innerHTML = defaultInfo;
  };

  allLinks.forEach(l => {
    l.addEventListener('mouseenter', () => {
      const s = l.dataset.src, d = l.dataset.dst;
      allLinks.forEach(x => x.classList.toggle('sk-dim', x !== l));
      l.classList.add('sk-hi');
      allNodes.forEach(n => n.classList.toggle('sk-dim', n.dataset.nid !== s && n.dataset.nid !== d));
      if (info) info.innerHTML = `<b>${esc(l.dataset.tip)}</b>`;
    });
    l.addEventListener('mouseleave', reset);
  });

  allNodes.forEach(n => {
    n.addEventListener('mouseenter', () => {
      const id = n.dataset.nid;
      const connectedNodes = new Set([id]);
      const connectedLinks = new Set();
      allLinks.forEach(l => {
        if (l.dataset.src === id || l.dataset.dst === id) {
          connectedLinks.add(l);
          connectedNodes.add(l.dataset.src);
          connectedNodes.add(l.dataset.dst);
        }
      });
      allLinks.forEach(l => {
        const hit = connectedLinks.has(l);
        l.classList.toggle('sk-dim', !hit);
        l.classList.toggle('sk-hi', hit);
      });
      allNodes.forEach(x => x.classList.toggle('sk-dim', !connectedNodes.has(x.dataset.nid)));
      if (info) info.innerHTML = `<b>${esc(n.dataset.tip)}</b>`;
    });
    n.addEventListener('mouseleave', reset);
  });
}

// ---------- 收支与储蓄核心图表 ----------

function comboChart(monthly) {
  let hi = 0, lo = 0;
  for (const m of monthly) {
    hi = Math.max(hi, m.income, m.expense, m.balance);
    lo = Math.min(lo, m.balance, 0);
  }
  const step = niceStep((hi - lo) / 4);
  const top = Math.max(step, Math.ceil((hi * 1.06) / step - 1e-9) * step);
  const bottom = lo < 0 ? -Math.ceil((-lo * 1.08) / step - 1e-9) * step : 0;
  const W = 1080, H = 260, padL = 56, padR = 16, padT = 14, padB = 26;
  const plotW = W - padL - padR, plotH = H - padT - padB;
  const slot = plotW / 12;
  const y = v => padT + ((top - v) / (top - bottom)) * plotH;
  const y0 = y(0);

  let svg = '';
  const ticks = [];
  for (let v = bottom; v <= top + step / 2; v += step) ticks.push(Math.round(v * 100) / 100);
  for (const v of ticks) {
    const yy = y(v).toFixed(1);
    const isZero = Math.abs(v) < 1e-6;
    svg += `<line x1="${padL}" y1="${yy}" x2="${W - padR}" y2="${yy}" stroke="${isZero ? '#141414' : '#CFCBC2'}" stroke-width="${isZero ? 1.5 : 1}"${isZero ? '' : ' stroke-dasharray="2 3"'}></line>`;
    const lbl = Math.abs(v) >= 10000 ? `${v < 0 ? '−' : ''}${fmt(Math.abs(v) / 10000, top >= 100000 ? 0 : 1)}万` : fmt(v, 0);
    svg += `<text x="${padL - 8}" y="${(+yy + 4).toFixed(1)}" text-anchor="end" font-size="11" fill="#55524B" font-family="var(--f-mono)">${lbl}</text>`;
  }

  const linePts = [];
  monthly.forEach((m, i) => {
    const cx = padL + (i + 0.5) * slot;
    const bw = Math.min(20, slot * 0.27);
    if (m.has_data) {
      const incH = Math.max(0, y0 - y(m.income));
      const expH = Math.max(0, y0 - y(m.expense));
      const tipRows = [
        { k: '收入', v: `¥${fmt(m.income, 0)}` },
        { k: '支出', v: `¥${fmt(m.expense, 0)}` },
        { k: '结余', v: sgn(m.balance, 0), c: m.balance >= 0 ? 'up' : 'dn' },
      ];
      if (m.rate !== null && m.rate !== undefined) {
        tipRows.push({ k: '储蓄率', v: `${(m.rate * 100).toFixed(1)}%` });
      }
      const ctip = encodeTip(`${m.month.slice(0, 4)} 年 ${m.m} 月`, tipRows);
      svg += `<a href="#/bills/${m.month}" aria-label="${m.month} 收支">`;
      if (incH > 0.3) svg += `<rect x="${(cx - bw - 2).toFixed(1)}" y="${y(m.income).toFixed(1)}" width="${bw.toFixed(1)}" height="${incH.toFixed(1)}" fill="#141414"></rect>`;
      if (expH > 0.3) svg += `<rect x="${(cx + 2).toFixed(1)}" y="${y(m.expense).toFixed(1)}" width="${bw.toFixed(1)}" height="${expH.toFixed(1)}" fill="#B5B0A5"></rect>`;
      svg += `<rect class="chart-hit" data-ctip="${ctip}" x="${(cx - slot * 0.48).toFixed(1)}" y="${padT}" width="${(slot * 0.96).toFixed(1)}" height="${plotH}"></rect>`;
      svg += `</a>`;
      linePts.push({ cx, cy: y(m.balance), m, ctip });
    }
    svg += `<text x="${cx.toFixed(1)}" y="${H - 6}" text-anchor="middle" font-size="11" fill="${m.has_data ? '#141414' : '#8A877F'}" font-family="var(--f-mono)">${m.m}月</text>`;
  });

  if (linePts.length > 1) {
    svg += `<polyline points="${linePts.map(p => `${p.cx.toFixed(1)},${p.cy.toFixed(1)}`).join(' ')}" fill="none" stroke="#24399A" stroke-width="2.2" pointer-events="none"></polyline>`;
  }
  for (const p of linePts) {
    svg += `<a href="#/bills/${p.m.month}"><circle cx="${p.cx.toFixed(1)}" cy="${p.cy.toFixed(1)}" r="4" fill="#F3F1EC" stroke="#24399A" stroke-width="2.2" data-ctip="${p.ctip}"></circle></a>`;
  }

  return `<div class="scroll"><svg viewBox="0 0 ${W} ${H}" style="width:100%;min-width:640px;height:auto;display:block" role="img" aria-label="月度收支与结余趋势图">${svg}</svg></div>`;
}

function donutChart(items, consumeTotal, year) {
  const pos = items.filter(x => x.amount > 0);
  if (!pos.length) return `<div class="empty" style="padding:28px 0">暂无消费支出记录。</div>`;

  const R = 68, C = 2 * Math.PI * R;
  let offset = 0;
  let segs = '';
  pos.forEach((it, idx) => {
    const len = it.share * C;
    const color = PALETTE[idx % PALETTE.length];
    const ctip = encodeTip(it.name, [
      { k: '金额', v: `¥${fmt(it.amount, 0)}` },
      { k: '占比', v: `${(it.share * 100).toFixed(1)}%` },
    ]);
    segs += `<circle class="donut-arc" data-seg="${idx}" data-ctip="${ctip}" cx="90" cy="90" r="${R}" fill="none" stroke="${color}" stroke-width="24" stroke-dasharray="${len.toFixed(2)} ${(C - len).toFixed(2)}" stroke-dashoffset="${(-offset).toFixed(2)}" transform="rotate(-90 90 90)"></circle>`;
    offset += len;
  });

  const centerVal = consumeTotal >= 10000 ? `${wan(consumeTotal, 1)}万` : fmt(consumeTotal, 0);
  const svg = `<svg width="180" height="180" viewBox="0 0 180 180" style="flex:none" role="img" aria-label="消费分类占比环形图">
<circle cx="90" cy="90" r="${R}" fill="none" stroke="#DCD8CF" stroke-width="24"></circle>
${segs}
<text x="90" y="86" text-anchor="middle" font-size="11" fill="#55524B">消费支出</text>
<text x="90" y="106" text-anchor="middle" font-size="18" font-weight="700" fill="#141414" font-family="var(--f-serif)">${centerVal}</text>
</svg>`;

  const list = pos.map((it, idx) => {
    const color = PALETTE[idx % PALETTE.length];
    const pct = (it.share * 100).toFixed(1);
    return `<a class="drow" data-seg="${idx}" href="#/is?year=${esc(year)}">
<i style="background:${color}"></i>
<span>${esc(it.name)}</span>
<span class="mono" style="text-align:right">${fmt(it.amount, 0)}</span>
<span class="mono mut" style="text-align:right;font-size:12px">${pct}%</span>
<span class="dbar"><b style="width:${Math.min(100, it.share * 100).toFixed(1)}%;background:${color}"></b></span>
</a>`;
  }).join('');

  return `<div class="donut-wrap">${svg}<div class="donut-list">${list}</div></div>`;
}

function rateChart(monthly, avgRate) {
  const pts = monthly.filter(m => m.rate !== null);
  if (!pts.length) return `<div class="empty" style="padding:28px 0">暂无含工资收入月份，无法绘制储蓄率。</div>`;

  const W = 520, H = 200, padL = 44, padR = 16, padT = 22, padB = 26;
  const plotW = W - padL - padR, plotH = H - padT - padB;
  const vals = pts.map(p => p.rate * 100);
  const hi = Math.max(80, Math.ceil(Math.max(...vals, 0) / 20) * 20);
  const lo = Math.min(0, Math.floor(Math.min(...vals, 0) / 20) * 20);
  const x = m => padL + ((m - 0.5) / 12) * plotW;
  const y = v => padT + ((hi - v) / (hi - lo)) * plotH;

  let svg = '';
  for (let v = lo; v <= hi; v += 20) {
    const yy = y(v).toFixed(1);
    svg += `<line x1="${padL}" y1="${yy}" x2="${W - padR}" y2="${yy}" stroke="${v === 0 ? '#141414' : '#CFCBC2'}" stroke-width="1"${v === 0 ? '' : ' stroke-dasharray="2 3"'}></line>`;
    svg += `<text x="${padL - 6}" y="${(+yy + 4).toFixed(1)}" text-anchor="end" font-size="11" fill="#55524B" font-family="var(--f-mono)">${v}%</text>`;
  }

  if (avgRate !== null) {
    const ay = y(avgRate * 100).toFixed(1);
    svg += `<line x1="${padL}" y1="${ay}" x2="${W - padR}" y2="${ay}" stroke="#1B7A3E" stroke-width="1.2" stroke-dasharray="4 3"></line>`;
  }

  const coords = pts.map(p => ({ cx: x(p.m), cy: y(p.rate * 100), p }));
  if (coords.length > 1) {
    const area = [...coords.map(c => `${c.cx.toFixed(1)},${c.cy.toFixed(1)}`), `${coords[coords.length - 1].cx.toFixed(1)},${y(0).toFixed(1)}`, `${coords[0].cx.toFixed(1)},${y(0).toFixed(1)}`];
    svg += `<polygon points="${area.join(' ')}" fill="#24399A" fill-opacity="0.10"></polygon>`;
    svg += `<polyline points="${coords.map(c => `${c.cx.toFixed(1)},${c.cy.toFixed(1)}`).join(' ')}" fill="none" stroke="#24399A" stroke-width="2.2"></polyline>`;
  }
  for (const c of coords) {
    const pct = (c.p.rate * 100).toFixed(0) + '%';
    const ctip = encodeTip(`${c.p.month.slice(0, 4)} 年 ${c.p.m} 月`, [
      { k: '储蓄率', v: `${(c.p.rate * 100).toFixed(1)}%`, c: 'up' },
      { k: '经营结余', v: sgn(c.p.balance, 0), c: c.p.balance >= 0 ? 'up' : 'dn' },
      { k: '消费支出', v: `¥${fmt(c.p.consume, 0)}` },
    ]);
    const sw = plotW / 12;
    svg += `<a href="#/bills/${c.p.month}"><rect class="chart-hit" data-ctip="${ctip}" x="${(c.cx - sw * 0.45).toFixed(1)}" y="${padT}" width="${(sw * 0.9).toFixed(1)}" height="${plotH}"></rect><circle cx="${c.cx.toFixed(1)}" cy="${c.cy.toFixed(1)}" r="4" fill="#F3F1EC" stroke="#24399A" stroke-width="2" data-ctip="${ctip}"></circle></a>`;
    svg += `<text x="${c.cx.toFixed(1)}" y="${(c.cy - 8).toFixed(1)}" text-anchor="middle" font-size="10.5" font-weight="600" fill="#141414" font-family="var(--f-mono)" pointer-events="none">${pct}</text>`;
  }
  for (let m = 1; m <= 12; m++) {
    svg += `<text x="${x(m).toFixed(1)}" y="${H - 6}" text-anchor="middle" font-size="11" fill="#55524B" font-family="var(--f-mono)">${m}</text>`;
  }
  return `<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto;display:block" role="img" aria-label="储蓄率走势图">${svg}</svg>`;
}

function recent12(list) {
  const cells = list.map(m => {
    const inner = `<span class="mono mut" style="font-size:11.5px">${m.month.slice(2).replace('-', '.')}</span>
<span class="num ${m.has_data ? cls(m.balance) : 'mut'}" style="font-size:16px">${m.has_data ? sgn(m.balance, 0) : '—'}</span>
<span class="mono mut" style="font-size:11px">${m.rate !== null ? `储蓄 ${(m.rate * 100).toFixed(0)}%` : (m.has_data ? `支 ${fmt(m.expense, 0)}` : '无记录')}</span>`;
    return m.has_data
      ? `<a class="mcell" href="#/bills/${m.month}">${inner}</a>`
      : `<div class="mcell">${inner}</div>`;
  }).join('');
  return `<div class="scroll"><div class="mgrid">${cells}</div></div>`;
}
