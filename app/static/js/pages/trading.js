// 资产页：全口径资产负债总览（净值走势 + 三维度切换资产分布 + 账户资产明细 + 资产盘点）+ 交易账户原币种详情（含 UUYP）
import { get, qs, go } from '../api.js';
import { esc, fmt, sgn, wan, cls, fmtCcy, sgnCcy } from '../fmt.js';
import { header, customSelectHtml, bindCustomSelect, encodeTip, bindChartTips, bindDonutHover } from '../ui.js';
import { openImportDrawer } from '../drawers/import_drawer.js';
import { openAssetDrawer } from '../drawers/asset_drawer.js';

const PALETTE = ['#141414', '#24399A', '#1B7A3E', '#7A6F5D', '#B3261E', '#5E7188', '#9A8C78'];
const BUCKET_COLOR = {
  cash: '#1B7A3E',
  invest: '#24399A',
  alt: '#7A6F5D',
  liability: '#B3261E',
};
const CCY_COLOR = {
  CNY: '#141414',
  HKD: '#24399A',
  USD: '#1B7A3E',
  CRYPTO: '#7A6F5D',
};
const CLASS_LABEL = {
  stock_a: 'A股',
  etf: 'ETF',
  stock_hk: '港股',
  stock_us: '美股',
  fund: '基金',
  crypto: '加密',
  cash: '现金',
  earn: '理财',
};

let S = null;

export async function render(root) {
  const q = qs();
  const y = /^\d{4}$/.test(q.year || '') ? q.year : '';
  let [d, bs] = await Promise.all([
    get(`/api/trading${y ? `?year=${y}` : ''}`),
    get(`/api/balance-sheet${y ? `?year=${y}` : ''}`),
  ]);
  const targetY = y || bs.year || d.year;
  if (targetY && d.year !== targetY) {
    d = await get(`/api/trading?year=${targetY}`);
  }
  S = { root, d, bs, tab: q.acct || 'all', distMode: S?.distMode || 'platform' };
  draw();
}

function draw() {
  const { root, d, bs, tab, distMode } = S;
  const years = [...new Set([...(d.years || []), ...(bs.years || [])])].sort((a, b) => b.localeCompare(a));
  const curY = bs.year || d.year;
  const yearOpts = years.map(v => ({ value: v, label: `${v} 年` }));
  const isEmpty = d.empty && bs.empty;
  const right = isEmpty ? '' : customSelectHtml('year', yearOpts, curY, '选择年份', true, true);

  root.innerHTML = `<div class="pg"><div class="wrap">${header('trading', right)}
${isEmpty ? emptyView() : bodyView(d, bs, tab, distMode)}
</div></div>`;

  bind();
}

function emptyView() {
  return `<div class="card" style="padding:40px 28px;align-items:flex-start">
<h2 class="h1" style="font-size:26px">尚未导入资产与投资账单</h2>
<div style="display:flex;gap:10px;margin-top:8px">
<button type="button" class="btn pri" id="tr-imp-btn">导入账单</button>
<button type="button" class="btn" data-act="snapshot">资产盘点</button>
</div>
</div>`;
}

function buildPlatformAlloc(d, bs) {
  // 合并 5 大交易平台 + 非零手动资产（含 UUYP 饰品、银行卡活期等），统一按折合人民币降序
  const items = [];
  for (const a of (d.allocation || [])) {
    items.push({
      key: a.account_id,
      kind: 'trading',
      name: a.name,
      currency: a.currency,
      orig: a.equity_orig,
      cny: a.equity_cny,
    });
  }
  for (const m of (bs.accounts || [])) {
    if (m.kind === 'manual' && m.bucket !== 'liability' && m.amount_cny > 0.01) {
      items.push({
        key: `manual:${m.id}`,
        kind: 'manual',
        name: m.name,
        currency: m.currency,
        orig: m.amount_orig,
        cny: m.amount_cny,
      });
    }
  }
  const tot = items.reduce((acc, x) => acc + x.cny, 0);
  items.sort((a, b) => b.cny - a.cny);
  return items.map(x => ({ ...x, share: tot > 0 ? x.cny / tot : 0 }));
}

function bodyView(d, bs, tab, distMode) {
  const s = d.summary;
  const bss = bs.summary;
  const fx = d.fx_rates || bs.fx_rates || { USD: 7.2, HKD: 0.92 };
  const fxTip = `实时汇率：1 USD = ${fmt(fx.USD, 4)} CNY · 1 HKD = ${fmt(fx.HKD, 4)} CNY`;

  const nwSub = bss.total_liabilities > 0.01
    ? `<span class="sub">总资产 <b class="mono">¥${fmt(bss.total_assets, 0)}</b> · 负债 <b class="mono dn">−¥${fmt(bss.total_liabilities, 0)}</b></span>`
    : (bss.ytd_delta !== null
      ? `<span class="sub">年内 <b class="mono ${cls(bss.ytd_delta)}">${sgn(bss.ytd_delta, 0)}</b>${bss.ytd_pct !== null ? ` (${bss.ytd_pct >= 0 ? '+' : ''}${(bss.ytd_pct * 100).toFixed(1)}%)` : ''}</span>`
      : '');

  const netWorth = bss.net_worth ?? s.total_equity_cny ?? 0;
  const nwCls = netWorth > 0 ? 'up' : (netWorth < 0 ? 'dn' : '');
  const curY = bs.year || d.year;

  const kpis = `<div class="kpi-row">
<div class="kpi" title="${esc(fxTip)}"><span class="l">总净资产</span><span class="v ${nwCls}">${netWorth < 0 ? `−¥${fmt(Math.abs(netWorth), 0)}` : `¥${fmt(netWorth, 0)}`}</span>${nwSub}</div>
<div class="kpi"><span class="l">${esc(curY)} 年净入金</span><span class="v ${cls(s.net_inflow_cny)}">${sgn(s.net_inflow_cny, 0)}</span></div>
<div class="kpi"><span class="l">已实现盈亏 & 收益</span><span class="v ${cls(s.total_return_cny)}">${sgn(s.total_return_cny, 0)}</span><span class="sub">交易 <b class="mono">${sgn(s.realized_pnl_cny, 0)}</b> · 利息/分红 <b class="mono">${sgn(s.yield_income_cny, 0)}</b></span></div>
<div class="kpi"><span class="l">手续费 & 资金费</span><span class="v dn">−${fmt(s.fees_cny, 0)}</span>${Math.abs(s.funding_fee_cny) > 0.5 ? `<span class="sub">资金费 <b class="mono ${cls(s.funding_fee_cny)}">${sgn(s.funding_fee_cny, 0)}</b></span>` : ''}</div>
</div>`;

  const platAlloc = buildPlatformAlloc(d, bs);
  const distBtn = (k, lbl) => `<button type="button" data-dist="${k}" class="${distMode === k ? 'on' : ''}">${lbl}</button>`;
  const distTabs = `<div class="seg-tabs" role="tablist" aria-label="资产分布维度">${distBtn('platform', '按平台')}${distBtn('bucket', '按类别')}${distBtn('currency', '按币种')}</div>`;

  let distBody = '';
  if (distMode === 'platform') {
    distBody = allocationView(platAlloc);
  } else if (distMode === 'bucket') {
    distBody = bucketBars(bs.by_bucket || []);
  } else {
    distBody = ccyDonut(bs.by_currency || [], netWorth);
  }

  // 非交易资产/负债（如 UUYP 饰品、银行卡活期）纳入分平台卡片展示
  const extraAccounts = (bs.accounts || []).filter(
    m => m.kind === 'manual' && Math.abs(m.amount_cny) > 0.01
  );

  const tabBtn = (id, label) => `<button type="button" data-tab="${esc(id)}" class="${tab === id ? 'on' : ''}">${esc(label)}</button>`;
  const tabsHtml = `<div class="tabs">${tabBtn('all', '全部')}${d.accounts.map(a => tabBtn(a.id, `${a.name} (${a.currency})`)).join('')}</div>`;

  const detailHtml = tab === 'all'
    ? allAccountsGrid(d.accounts, extraAccounts)
    : accountDetail(d.accounts.find(a => a.id === tab) || d.accounts[0], d.year);

  return `${kpis}
<div style="display:flex;flex-direction:column;gap:20px;margin-top:20px">
<div class="chart-grid">
<section class="card">
<div class="card-hd">
<b>净值走势</b>
<button type="button" class="btn" data-act="snapshot" style="height:28px;padding:0 12px;font-size:12px">资产盘点</button>
</div>
<div class="dist-body">${netWorthTrendSvg(bs.trend, d.monthly_series, distMode, platAlloc)}</div>
</section>
<section class="card">
<div class="card-hd">
<b>资产分布</b>
${distTabs}
</div>
<div class="dist-body">${distBody}</div>
</section>
</div>

<section class="card">
<div class="card-hd">
<b>月度净入金与损益</b>
<div class="legend">
<span><i style="background:#24399A"></i>净入金</span>
<span><i style="background:#1B7A3E"></i>净收益</span>
</div>
</div>
${inflowReturnSvg(d.monthly_series)}
</section>

<section style="display:flex;flex-direction:column;gap:14px">
<div class="sec" style="align-items:center">
<div style="display:flex;align-items:center;gap:20px;flex-wrap:wrap"><b>分平台详情</b>${tabsHtml}</div>
<button type="button" class="btn" id="tr-imp-btn" style="height:30px;padding:0 12px;font-size:12.5px">导入账单</button>
</div>
${detailHtml}
</section>
</div>`;
}

// ---------- 总览层图表（仅此处统一折算 CNY） ----------

function netWorthTrendSvg(bsTrend, trSeries, distMode = 'platform', platAlloc = []) {
  // 优先使用全口径净资产走势（含 5 平台 + UUYP + 活期），联动右侧资产分布维度绘制堆叠色带
  const bsPts = (bsTrend || []).filter(p => p.net_worth !== null && p.net_worth > 0);
  const pts = bsPts.length
    ? bsPts.map(p => ({
      m: p.m,
      month: p.month,
      val: p.net_worth,
      isLive: p.source === 'live',
      bucket: p.bucket || {},
      currency: p.currency || {},
      platform: p.platform || {},
    }))
    : (trSeries || []).filter(x => x.equity_cny !== null && x.equity_cny > 0)
        .map(p => ({
          m: p.m, month: p.month, val: p.equity_cny,
          isLive: p.equity_source !== '历史盘点快照',
          bucket: {}, currency: {}, platform: {},
        }));

  if (!pts.length) return `<div class="empty" style="padding:28px 0">暂无月度净资产快照。</div>`;

  // 与右侧「资产分布」保持严格同色的堆叠层定义（自下而上）
  let layers = [];
  if (distMode === 'bucket') {
    layers = [
      { key: 'cash', label: '货币资金', color: BUCKET_COLOR.cash },
      { key: 'invest', label: '金融资产', color: BUCKET_COLOR.invest },
      { key: 'alt', label: '另类资产', color: BUCKET_COLOR.alt },
    ];
  } else if (distMode === 'currency') {
    layers = [
      { key: 'CNY', label: '人民币 CNY', color: CCY_COLOR.CNY },
      { key: 'CRYPTO', label: '加密货币', color: CCY_COLOR.CRYPTO },
      { key: 'USD', label: '美元 USD', color: CCY_COLOR.USD },
      { key: 'HKD', label: '港币 HKD', color: CCY_COLOR.HKD },
    ];
  } else {
    layers = (platAlloc || []).map((it, i) => ({
      key: it.name,
      label: it.name,
      color: PALETTE[i % PALETTE.length],
    }));
  }

  const getMap = p => (distMode === 'bucket' ? p.bucket : (distMode === 'currency' ? p.currency : p.platform));
  const layerVals = p => {
    const mp = getMap(p) || {};
    const raw = layers.map(l => Math.max(0, Number(mp[l.key] || 0)));
    const s = raw.reduce((a, b) => a + b, 0);
    if (s <= 0.01) return null;
    // 归一化贴合总净资产，确保堆叠顶边严格与总净资产折线重合
    const k = p.val / s;
    return raw.map(v => v * k);
  };

  const W = 520, H = 216, padL = 52, padR = 20, padT = 22, padB = 24;
  const plotW = W - padL - padR, plotH = H - padT - padB;
  const rawMax = Math.max(...pts.map(p => p.val));
  // 堆叠面积图纵轴从 0 起算，保证各色带厚度严格按真实比例呈现
  const stepWan = Math.max(10, Math.ceil((rawMax / 10000 * 1.12) / 3 / 5) * 5);
  const hi = Math.max(rawMax * 1.12, stepWan * 3 * 10000);
  const lo = 0;
  const x = m => padL + ((m - 0.5) / 12) * plotW;
  const y = v => padT + ((hi - v) / Math.max(hi - lo, 1)) * plotH;

  let svg = '';
  for (let i = 0; i <= 3; i++) {
    const v = lo + ((hi - lo) * i) / 3;
    const yy = y(v).toFixed(1);
    svg += `<line x1="${padL}" y1="${yy}" x2="${W - padR}" y2="${yy}" stroke="${i === 0 ? '#141414' : '#CFCBC2'}" stroke-width="${i === 0 ? '1.2' : '1'}"${i === 0 ? '' : ' stroke-dasharray="2 3"'}></line>`;
    svg += `<text x="${padL - 6}" y="${(+yy + 4).toFixed(1)}" text-anchor="end" font-size="11" fill="#55524B" font-family="var(--f-mono)">${i === 0 ? '0' : `${wan(v, 0)}万`}</text>`;
  }

  const coords = pts.map(p => ({ cx: x(p.m), cy: y(p.val), p, lv: layerVals(p) }));

  // 逐段绘制堆叠色带 + 顶边总净资产线
  if (coords.length > 1) {
    for (let i = 0; i < coords.length - 1; i++) {
      const a = coords[i], b = coords[i + 1];
      const gap = b.p.m - a.p.m > 1;
      if (a.lv && b.lv) {
        let cumA = 0, cumB = 0;
        for (let j = 0; j < layers.length; j++) {
          const nextA = cumA + a.lv[j];
          const nextB = cumB + b.lv[j];
          if (a.lv[j] > 0.5 || b.lv[j] > 0.5) {
            const poly = `${a.cx.toFixed(1)},${y(nextA).toFixed(1)} ${b.cx.toFixed(1)},${y(nextB).toFixed(1)} ${b.cx.toFixed(1)},${y(cumB).toFixed(1)} ${a.cx.toFixed(1)},${y(cumA).toFixed(1)}`;
            svg += `<polygon points="${poly}" fill="${layers[j].color}" fill-opacity="${gap ? '0.15' : '0.34'}"></polygon>`;
            if (j < layers.length - 1) {
              svg += `<line x1="${a.cx.toFixed(1)}" y1="${y(nextA).toFixed(1)}" x2="${b.cx.toFixed(1)}" y2="${y(nextB).toFixed(1)}" stroke="#F3F1EC" stroke-width="0.8" stroke-opacity="${gap ? '0.45' : '0.8'}"></line>`;
            }
          }
          cumA = nextA;
          cumB = nextB;
        }
      } else {
        const poly = `${a.cx.toFixed(1)},${a.cy.toFixed(1)} ${b.cx.toFixed(1)},${b.cy.toFixed(1)} ${b.cx.toFixed(1)},${(H - padB).toFixed(1)} ${a.cx.toFixed(1)},${(H - padB).toFixed(1)}`;
        svg += `<polygon points="${poly}" fill="#141414" fill-opacity="${gap ? '0.03' : '0.08'}"></polygon>`;
      }
      svg += `<line x1="${a.cx.toFixed(1)}" y1="${a.cy.toFixed(1)}" x2="${b.cx.toFixed(1)}" y2="${b.cy.toFixed(1)}" stroke="${gap ? '#7A6F5D' : '#141414'}" stroke-width="${gap ? '1.8' : '2.1'}"${gap ? ' stroke-dasharray="5 4"' : ''}></line>`;
    }
  }

  coords.forEach((c, idx) => {
    const stroke = c.p.isLive ? '#24399A' : '#141414';
    const tipRows = [{ k: '总净资产', v: `¥${fmt(c.p.val, 0)}`, c: 'up' }];
    const mp = getMap(c.p) || {};
    const detailRows = layers
      .map(l => ({ label: l.label, val: Number(mp[l.key] || 0) }))
      .filter(r => r.val >= 1)
      .sort((u, v) => v.val - u.val);
    for (const dr of detailRows.slice(0, 6)) {
      const pct = c.p.val > 0 ? `${(dr.val / c.p.val * 100).toFixed(1)}%` : '';
      tipRows.push({ k: dr.label, v: `¥${fmt(dr.val, 0)} (${pct})` });
    }
    const ctip = encodeTip(`${c.p.month.slice(0, 4)} 年 ${c.p.m} 月`, tipRows);
    const sw = plotW / 12;
    svg += `<rect class="chart-hit" data-ctip="${ctip}" x="${(c.cx - sw * 0.45).toFixed(1)}" y="${padT}" width="${(sw * 0.9).toFixed(1)}" height="${plotH}"></rect>`;
    svg += `<circle cx="${c.cx.toFixed(1)}" cy="${c.cy.toFixed(1)}" r="${idx === coords.length - 1 ? 4.3 : 3.5}" fill="#F3F1EC" stroke="${stroke}" stroke-width="2" data-ctip="${ctip}"></circle>`;
  });

  const last = coords[coords.length - 1];
  svg += `<text x="${Math.min(W - padR, last.cx).toFixed(1)}" y="${Math.max(14, last.cy - 8).toFixed(1)}" text-anchor="end" font-size="11" font-weight="700" fill="#141414" font-family="var(--f-mono)" pointer-events="none">¥${wan(last.p.val, 1)}万</text>`;
  for (let m = 1; m <= 12; m++) {
    svg += `<text x="${x(m).toFixed(1)}" y="${H - 5}" text-anchor="middle" font-size="11" fill="#55524B" font-family="var(--f-mono)">${m}</text>`;
  }
  return `<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto;display:block" role="img" aria-label="资产净值走势">${svg}</svg>`;
}

function allocationView(list) {
  if (!list.length) return `<div class="empty" style="padding:28px 0">暂无持仓资产快照。</div>`;
  const segs = list.map((it, i) => `<div style="width:${(it.share * 100).toFixed(2)}%;background:${PALETTE[i % PALETTE.length]}" title="${esc(it.name)} ¥${fmt(it.cny, 0)}"></div>`).join('');
  const rows = list.map((it, i) => {
    const color = PALETTE[i % PALETTE.length];
    const orig = it.currency !== 'CNY' ? `<span class="mut mono" style="font-size:11.5px">(${fmtCcy(it.orig, it.currency, 0)})</span>` : '';
    const attr = it.kind === 'trading' ? `data-jump-acct="${esc(it.key)}"` : 'data-act="snapshot"';
    return `<div class="drow" style="cursor:pointer" ${attr}>
<i style="background:${color}"></i>
<span><b>${esc(it.name)}</b> ${orig}</span>
<span class="mono" style="text-align:right">¥${fmt(it.cny, 0)}</span>
<span class="mono mut" style="text-align:right;font-size:12px">${(it.share * 100).toFixed(1)}%</span>
</div>`;
  }).join('');
  return `<div style="display:flex;flex-direction:column;gap:12px"><div class="seg-bar">${segs}</div><div class="donut-list">${rows}</div></div>`;
}

function bucketBars(list) {
  if (!list.length) return '<div class="empty" style="padding:20px 0">暂无资产类别数据。</div>';
  return `<div style="display:flex;flex-direction:column;gap:14px;padding-top:6px">${list.map(b => {
    const color = BUCKET_COLOR[b.id] || '#141414';
    const pct = (b.share * 100).toFixed(1);
    const isLiab = b.id === 'liability';
    return `<div style="display:flex;flex-direction:column;gap:6px">
<div style="display:flex;justify-content:space-between;align-items:baseline;font-size:13px">
<span style="display:inline-flex;align-items:center;gap:8px;font-weight:700"><i style="display:inline-block;width:10px;height:10px;background:${color}"></i>${esc(b.name)}</span>
<span><span class="mono${isLiab ? ' dn' : ''}" style="font-weight:600">${isLiab ? '−' : ''}¥${fmt(b.amount, 0)}</span> <span class="mono mut" style="font-size:12px;margin-left:6px">${pct}%</span></span>
</div>
<div style="height:9px;background:#E5E2DA;overflow:hidden"><div style="height:100%;width:${Math.min(100, b.share * 100).toFixed(1)}%;background:${color}"></div></div>
</div>`;
  }).join('')}</div>`;
}

function ccyDonut(items, netWorth) {
  const pos = items.filter(x => x.amount > 0);
  if (!pos.length) return `<div class="empty" style="padding:24px 0">暂无币种数据。</div>`;

  const R = 64, C = 2 * Math.PI * R;
  let offset = 0;
  let segs = '';
  pos.forEach((it, idx) => {
    const len = it.share * C;
    const color = CCY_COLOR[it.id] || '#55524B';
    const ctip = encodeTip(it.name, [
      { k: '折合人民币', v: `¥${fmt(it.amount, 0)}` },
      { k: '占比', v: `${(it.share * 100).toFixed(1)}%` },
    ]);
    segs += `<circle class="donut-arc" data-seg="${idx}" data-ctip="${ctip}" cx="86" cy="86" r="${R}" fill="none" stroke="${color}" stroke-width="20" stroke-dasharray="${len.toFixed(2)} ${(C - len).toFixed(2)}" stroke-dashoffset="${(-offset).toFixed(2)}" transform="rotate(-90 86 86)"></circle>`;
    offset += len;
  });

  const centerVal = netWorth >= 10000 ? `${wan(netWorth, 1)}万` : fmt(netWorth, 0);
  const svg = `<svg width="168" height="168" viewBox="0 0 172 172" style="flex:none" role="img" aria-label="币种资产占比环形图">
<circle cx="86" cy="86" r="${R}" fill="none" stroke="#DCD8CF" stroke-width="20"></circle>
${segs}
<text x="86" y="82" text-anchor="middle" font-size="11" fill="#55524B">净资产</text>
<text x="86" y="102" text-anchor="middle" font-size="17" font-weight="700" fill="#141414" font-family="var(--f-serif)">${centerVal}</text>
</svg>`;

  const list = pos.map((it, idx) => {
    const color = CCY_COLOR[it.id] || '#55524B';
    const pct = (it.share * 100).toFixed(1);
    return `<div class="drow" data-seg="${idx}" style="cursor:pointer">
<i style="background:${color}"></i>
<span>${esc(it.name)}</span>
<span class="mono" style="text-align:right">¥${fmt(it.amount, 0)}</span>
<span class="mono mut" style="text-align:right;font-size:12px">${pct}%</span>
<span class="dbar"><b style="width:${Math.min(100, it.share * 100).toFixed(1)}%;background:${color}"></b></span>
</div>`;
  }).join('');

  return `<div class="donut-wrap">${svg}<div class="donut-list">${list}</div></div>`;
}

function inflowReturnSvg(series) {
  let hi = 0, lo = 0;
  for (const m of series) {
    hi = Math.max(hi, m.net_inflow_cny, m.net_return_cny, 0);
    lo = Math.min(lo, m.net_inflow_cny, m.net_return_cny, 0);
  }
  if (hi - lo < 1) return `<div class="empty" style="padding:20px 0">暂无月度资金流与损益数据。</div>`;

  const W = 1080, H = 210, padL = 58, padR = 16, padT = 14, padB = 24;
  const plotW = W - padL - padR, plotH = H - padT - padB;
  const top = hi * 1.12 || 1000;
  const bottom = lo * 1.12 || 0;
  const y = v => padT + ((top - v) / Math.max(top - bottom, 1)) * plotH;
  const y0 = y(0);
  const slot = plotW / 12;

  let svg = `<line x1="${padL}" y1="${y0.toFixed(1)}" x2="${W - padR}" y2="${y0.toFixed(1)}" stroke="#141414" stroke-width="1.4"></line>`;
  for (const v of [top, bottom].filter(x => Math.abs(x) > 1)) {
    const yy = y(v).toFixed(1);
    svg += `<line x1="${padL}" y1="${yy}" x2="${W - padR}" y2="${yy}" stroke="#CFCBC2" stroke-dasharray="2 3"></line>`;
    const lbl = Math.abs(v) >= 10000 ? `${v < 0 ? '−' : ''}${wan(Math.abs(v), 1)}万` : fmt(v, 0);
    svg += `<text x="${padL - 8}" y="${(+yy + 4).toFixed(1)}" text-anchor="end" font-size="11" fill="#55524B" font-family="var(--f-mono)">${lbl}</text>`;
  }

  series.forEach((m, i) => {
    const cx = padL + (i + 0.5) * slot;
    const bw = Math.min(18, slot * 0.25);
    const bar = (val, x0, color) => {
      if (Math.abs(val) < 1) return;
      const topY = Math.min(y0, y(val));
      const h = Math.max(2, Math.abs(y(val) - y0));
      svg += `<rect x="${x0.toFixed(1)}" y="${topY.toFixed(1)}" width="${bw.toFixed(1)}" height="${h.toFixed(1)}" fill="${color}" pointer-events="none"></rect>`;
    };
    bar(m.net_inflow_cny, cx - bw - 1.5, '#24399A');
    bar(m.net_return_cny, cx + 1.5, m.net_return_cny >= 0 ? '#1B7A3E' : '#B3261E');
    if (Math.abs(m.net_inflow_cny) >= 1 || Math.abs(m.net_return_cny) >= 1) {
      const ctip = encodeTip(`${m.month.slice(0, 4)} 年 ${m.m} 月`, [
        { k: '净入金', v: sgn(m.net_inflow_cny, 0), c: m.net_inflow_cny >= 0 ? 'up' : 'dn' },
        { k: '净收益', v: sgn(m.net_return_cny, 0), c: m.net_return_cny >= 0 ? 'up' : 'dn' },
      ]);
      svg += `<rect class="chart-hit" data-ctip="${ctip}" x="${(cx - slot * 0.48).toFixed(1)}" y="${padT}" width="${(slot * 0.96).toFixed(1)}" height="${plotH}"></rect>`;
    }
    svg += `<text x="${cx.toFixed(1)}" y="${H - 5}" text-anchor="middle" font-size="11" fill="#55524B" font-family="var(--f-mono)">${m.m}月</text>`;
  });

  return `<div class="scroll"><svg viewBox="0 0 ${W} ${H}" style="width:100%;min-width:640px;height:auto;display:block" role="img" aria-label="月度净入金与收益柱图">${svg}</svg></div>`;
}

// ---------- 分平台视图（全程原币种，不折算人民币；含 UUYP 等手工投资资产卡片） ----------

function allAccountsGrid(accounts, extraInvest = []) {
  const trCards = accounts.map(a => {
    const t = a.year_totals;
    const ccy = a.currency;
    const eqText = a.latest_equity !== null ? fmtCcy(a.latest_equity, ccy, 2) : '—';
    const ret = t.realized_pnl + t.yield_income + t.funding_fee;
    return `<button type="button" class="tr-card" data-jump-acct="${esc(a.id)}">
<div class="tr-card-hd">
<b>${esc(a.name)}</b>
<span class="mono mut" style="font-size:12px">${esc(ccy)}</span>
</div>
<div class="num" style="font-size:24px">${eqText}</div>
<div class="tr-kv">
<div><span class="l">年度净入金</span><span class="mono ${cls(t.net_inflow)}">${sgnCcy(t.net_inflow, ccy, 0)}</span></div>
<div><span class="l">盈亏 + 利息</span><span class="mono ${cls(ret)}">${sgnCcy(ret, ccy, 2)}</span></div>
<div><span class="l">手续费</span><span class="mono dn">−${fmtCcy(t.fees, ccy, 2)}</span></div>
<div><span class="l">成交</span><span class="mono">${t.trade_count} 笔</span></div>
</div>
</button>`;
  }).join('');

  const extraCards = extraInvest.map(m => `<button type="button" class="tr-card" data-act="snapshot">
<div class="tr-card-hd">
<b>${esc(m.name)}</b>
<span class="mono mut" style="font-size:12px">${esc(m.currency)}</span>
</div>
<div class="num" style="font-size:24px">${fmtCcy(m.amount_orig, m.currency, 2)}</div>
<div class="tr-kv">
<div><span class="l">资产类别</span><span>${esc(m.bucket_label)}</span></div>
<div><span class="l">盘点月份</span><span class="mono">${esc(m.as_of || '—')}</span></div>
</div>
</button>`).join('');

  return `<div class="tr-cards">${trCards}${extraCards}</div>`;
}

function accountDetail(a, year) {
  if (!a || !a.has_data) return `<div class="empty">该平台暂无账单数据，请点击「导入账单」导入对应文件。</div>`;
  const ccy = a.currency;
  const t = a.year_totals;

  const bdEntries = Object.entries(a.breakdown || {}).filter(([, v]) => Math.abs(v) > 0.01);
  const bdTotal = bdEntries.reduce((acc, [, v]) => acc + Math.max(0, v), 0);
  const bdHtml = bdEntries.length ? `<div style="display:flex;flex-direction:column;gap:8px">
<div class="seg-bar">${bdEntries.map(([k, v], i) => `<div style="width:${(Math.max(0, v) / Math.max(bdTotal, 1) * 100).toFixed(1)}%;background:${PALETTE[i % PALETTE.length]}" title="${esc(k)} ${fmtCcy(v, ccy)}"></div>`).join('')}</div>
<div class="pill-list">${bdEntries.map(([k, v], i) => `<span class="pill"><i style="display:inline-block;width:8px;height:8px;background:${PALETTE[i % PALETTE.length]}"></i><span>${esc(k)}</span><b class="mono">${fmtCcy(v, ccy)}</b></span>`).join('')}</div>
</div>` : '';

  let healthHtml = '';
  if (a.health) {
    const h = a.health;
    const pills = [];
    if (h.pos_closed !== undefined) {
      pills.push(`<span>平仓次数 <b class="mono">${h.pos_closed}</b></span>`);
      if (h.win_rate !== null) pills.push(`<span>胜率 <b class="mono">${(h.win_rate * 100).toFixed(1)}%</b> (${h.pos_wins}/${h.pos_closed})</span>`);
      pills.push(`<span>强平次数 <b class="mono ${h.liquidations > 0 ? 'dn' : ''}">${h.liquidations}</b></span>`);
    }
    if (h.futures_trades !== undefined) {
      pills.push(`<span>现货成交 <b class="mono">${h.spot_trades}</b> 笔</span>`);
      pills.push(`<span>合约成交 <b class="mono">${h.futures_trades}</b> 笔</span>`);
      if (h.futures_win_rate !== null) pills.push(`<span>合约平仓胜率 <b class="mono">${(h.futures_win_rate * 100).toFixed(1)}%</b></span>`);
    }
    if (h.funding_net !== undefined) {
      pills.push(`<span>累计资金费 <b class="mono ${cls(h.funding_net)}">${sgnCcy(h.funding_net, ccy)}</b></span>`);
    }
    if (h.internal_in > 0 || h.internal_out > 0) {
      pills.push(`<span>识别跨所互转 <b class="mono">转入 ${fmtCcy(h.internal_in, ccy, 0)} / 转出 ${fmtCcy(h.internal_out, ccy, 0)}</b></span>`);
    }
    healthHtml = `<div class="health-bar">${pills.join('')}</div>`;
  }

  const holdHtml = a.holdings.length ? `<div class="card">
<div class="card-hd">
<b>持仓快照 (${esc(a.as_of || a.latest_equity_month || '')})</b>
${a.total_unrealized_pnl !== null ? `<span class="mono ${cls(a.total_unrealized_pnl)}" style="font-size:12.5px">浮盈亏 ${sgnCcy(a.total_unrealized_pnl, ccy)}</span>` : ''}
</div>
<div class="scroll"><table class="tr-tbl">
<thead><tr><th>类别</th><th>标的</th><th class="r">数量</th><th class="r">市价 / 成本</th><th class="r">市值（原币）</th><th class="r">浮盈亏 / 备注</th></tr></thead>
<tbody>
${a.holdings.map(h => {
    const px = h.price !== null ? fmt(h.price, h.price < 10 ? 4 : 2) : '—';
    const cost = h.cost_price !== null ? ` / ${fmt(h.cost_price, h.cost_price < 10 ? 4 : 2)}` : '';
    const extraNote = h.unrealized_pnl !== null
      ? `<span class="${cls(h.unrealized_pnl)}">${sgnCcy(h.unrealized_pnl, h.currency)}</span>`
      : (h.extra?.market_value_hkd ? `<span class="mut">等值 HK$${fmt(h.extra.market_value_hkd, 2)}</span>` : (h.extra?.basis ? `<span class="mut">${esc(h.extra.basis)}</span>` : '<span class="mut">—</span>'));
    return `<tr>
<td><span class="pill">${esc(CLASS_LABEL[h.asset_class] || h.asset_class)}</span></td>
<td><b>${esc(h.name)}</b>${h.symbol && h.symbol !== h.name ? ` <span class="mono mut" style="font-size:12px">${esc(h.symbol)}</span>` : ''}</td>
<td class="r">${fmt(h.quantity, h.quantity % 1 === 0 ? 0 : 4)}</td>
<td class="r">${px}${cost}</td>
<td class="r"><b>${fmtCcy(h.market_value, h.currency)}</b></td>
<td class="r">${extraNote}</td>
</tr>`;
  }).join('')}
</tbody></table></div></div>` : '';

  const monthRows = [...a.monthly].reverse();
  const monthHtml = `<div class="card">
<div class="card-hd">
<b>${esc(year)} 年按月资金与交易汇总 (${esc(ccy)})</b>
</div>
<div class="scroll"><table class="tr-tbl">
<thead><tr><th>月份</th><th class="r">入金</th><th class="r">出金</th><th class="r">净入金</th><th class="r">已实现盈亏</th><th class="r">利息/分红</th><th class="r">费用</th><th class="r">资金费</th><th class="r">笔数</th><th class="r">月末资产</th></tr></thead>
<tbody>
${monthRows.map(m => `<tr>
<td class="mono"><b>${esc(m.month)}</b></td>
<td class="r">${m.deposit ? fmtCcy(m.deposit, ccy) : '—'}</td>
<td class="r">${m.withdraw ? fmtCcy(m.withdraw, ccy) : '—'}</td>
<td class="r ${cls(m.net_inflow)}">${m.net_inflow ? sgnCcy(m.net_inflow, ccy) : '—'}</td>
<td class="r ${cls(m.realized_pnl)}">${m.realized_pnl ? sgnCcy(m.realized_pnl, ccy) : '—'}</td>
<td class="r ${m.yield_income > 0 ? 'up' : ''}">${m.yield_income ? sgnCcy(m.yield_income, ccy) : '—'}</td>
<td class="r ${m.fees > 0 ? 'dn' : ''}">${m.fees ? `−${fmtCcy(m.fees, ccy)}` : '—'}</td>
<td class="r ${cls(m.funding_fee)}">${m.funding_fee ? sgnCcy(m.funding_fee, ccy) : '—'}</td>
<td class="r">${m.trade_count || '—'}</td>
<td class="r"><b>${m.ending_equity !== null ? fmtCcy(m.ending_equity, ccy) : '—'}</b></td>
</tr>`).join('')}
</tbody></table></div></div>`;

  return `<div style="display:flex;flex-direction:column;gap:16px">
<div class="card">
<div class="card-hd">
<b>${esc(a.name)}</b>
<div class="num" style="font-size:24px">${a.latest_equity !== null ? fmtCcy(a.latest_equity, ccy) : '—'}</div>
</div>
<div class="kpi-row" style="border:1px solid var(--line)">
<div class="kpi"><span class="l">年度净入金 (${esc(ccy)})</span><span class="v ${cls(t.net_inflow)}" style="font-size:22px">${sgnCcy(t.net_inflow, ccy, 2)}</span></div>
<div class="kpi"><span class="l">已实现盈亏 (${esc(ccy)})</span><span class="v ${cls(t.realized_pnl)}" style="font-size:22px">${sgnCcy(t.realized_pnl, ccy, 2)}</span></div>
<div class="kpi"><span class="l">利息 / 分红 / 质押 (${esc(ccy)})</span><span class="v ${t.yield_income > 0 ? 'up' : ''}" style="font-size:22px">${sgnCcy(t.yield_income, ccy, 2)}</span></div>
<div class="kpi"><span class="l">手续费 & 笔数</span><span class="v dn" style="font-size:22px">−${fmtCcy(t.fees, ccy, 2)}</span><span class="sub">${t.trade_count} 笔成交</span></div>
</div>
${bdHtml}
${healthHtml}
</div>
${holdHtml}
${monthHtml}
</div>`;
}

function bind() {
  const r = S.root;
  bindCustomSelect(r, 'year', v => go(`#/trading?year=${v}`));
  bindChartTips(r);
  bindDonutHover(r);
  r.querySelector('#tr-imp-btn')?.addEventListener('click', () => {
    openImportDrawer({
      onImported: () => render(r),
    });
  });
  r.querySelectorAll('[data-act="snapshot"]').forEach(b => b.addEventListener('click', () => {
    openAssetDrawer({
      month: S.bs.as_of_month || `${S.d.year}-12`,
      onSaved: () => render(r),
    });
  }));
  r.querySelectorAll('[data-dist]').forEach(b => b.addEventListener('click', () => {
    S.distMode = b.dataset.dist;
    draw();
  }));
  r.querySelectorAll('[data-tab]').forEach(b => b.addEventListener('click', () => {
    S.tab = b.dataset.tab;
    draw();
  }));
  r.querySelectorAll('[data-jump-acct]').forEach(el => el.addEventListener('click', () => {
    S.tab = el.dataset.jumpAcct;
    draw();
  }));
}
