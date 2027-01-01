// 数字、日期、类型格式化与 HTML 转义
import { state } from './api.js';

export function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[c]));
}

const MINUS = '−';

export function fmt(n, dp = 2) {
  if (n === null || n === undefined || Number.isNaN(n)) return '—';
  const v = Math.abs(n) < 0.5 * 10 ** -dp ? 0 : n;
  const s = Math.abs(v).toLocaleString('en-US', { minimumFractionDigits: dp, maximumFractionDigits: dp });
  return v < 0 ? MINUS + s : s;
}

export function sgn(n, dp = 2) {
  if (n === null || n === undefined || Number.isNaN(n)) return '—';
  const s = fmt(Math.abs(n), dp);
  if (Math.abs(n) < 0.5 * 10 ** -dp) return s;
  return (n > 0 ? '+' : MINUS) + s;
}

export const wan = (n, dp = 2) => fmt(n / 10000, dp);
export const cls = n => (n > 1e-9 ? 'up' : n < -1e-9 ? 'dn' : 'mut');

export function parseNum(s) {
  if (s === null || s === undefined) return null;
  const t = String(s).replace(/,/g, '').replace(/[−–]/g, '-').replace(/[¥￥$\s]/g, '').replace(/^\+/, '');
  if (t === '') return null;
  const v = Number(t);
  return Number.isFinite(v) ? v : NaN;
}

const WEEK = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'];
const CN_NUM = ['', '一', '二', '三', '四', '五', '六', '七', '八', '九', '十', '十一', '十二'];

export function today() { return state.meta?.today || new Date().toISOString().slice(0, 10); }
export function stripDate() {
  const d = new Date(today() + 'T00:00:00');
  return `${today().replace(/-/g, '.')} ${WEEK[d.getDay()]}`;
}
export const monthLabel = m => (m ? `${+m.slice(0, 4)} 年 ${+m.slice(5, 7)} 月` : '');
export const mShort = m => `${+m.slice(5, 7)} 月`;
export const cnMonth = m => CN_NUM[+m.slice(5, 7)] + '月';
export const dShort = d => (d ? `${d.slice(5, 7)}.${d.slice(8, 10)}` : '');
export const dDot = d => (d ? d.replace(/-/g, '.') : '');

export function monthAdd(m, n) {
  let y = +m.slice(0, 4), mo = +m.slice(5, 7) + n;
  y += Math.floor((mo - 1) / 12);
  mo = ((mo - 1) % 12 + 12) % 12 + 1;
  return `${y}-${String(mo).padStart(2, '0')}`;
}

export const SRC_NAME = {
  alipay: '支付宝',
  wechat: '微信',
  credit_card: '信用卡',
  manual: '手动',
  template: '固定收支',
};
export const CCY_SYM = { CNY: '¥', USD: '$', HKD: 'HK$' };

export function fmtCcy(n, ccy = 'CNY', dp = 2) {
  if (n === null || n === undefined || Number.isNaN(n)) return '—';
  const sym = CCY_SYM[ccy] || `${ccy} `;
  const v = Math.abs(n) < 0.5 * 10 ** -dp ? 0 : n;
  const s = Math.abs(v).toLocaleString('en-US', { minimumFractionDigits: dp, maximumFractionDigits: dp });
  return v < 0 ? `${MINUS}${sym}${s}` : `${sym}${s}`;
}

export function sgnCcy(n, ccy = 'CNY', dp = 2) {
  if (n === null || n === undefined || Number.isNaN(n)) return '—';
  const sym = CCY_SYM[ccy] || `${ccy} `;
  const s = fmt(Math.abs(n), dp);
  if (Math.abs(n) < 0.5 * 10 ** -dp) return `${sym}${s}`;
  return `${n > 0 ? '+' : MINUS}${sym}${s}`;
}
export const TYPE_NAME = { income: '收入', expense: '支出' };
export const GRP_NAME = { salary: '工资收入', invest: '投资与其他收入', deduct: '工资减扣', consume: '消费支出' };

export function flowAmount(f) {
  const v = f.type === 'income' ? f.amount : -f.amount;
  return { text: sgn(v), cls: cls(v) };
}

export function editAmountText(type, stored) {
  return type === 'income' ? sgn(stored) : sgn(-stored);
}

export function parseFlowAmount(type, raw) {
  raw = String(raw ?? '').trim();
  const num = parseNum(raw);
  if (num === null || Number.isNaN(num)) return null;
  if (type === 'expense') return raw.startsWith('+') ? -Math.abs(num) : Math.abs(num);
  return Math.abs(num);
}
