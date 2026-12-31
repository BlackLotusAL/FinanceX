// 分类与备份页：扁平分类管理、只读自动备份清单与手动回滚说明、CSV 导出
import { get, post, put, del, state, loadMeta, once } from '../api.js';
import { esc } from '../fmt.js';
import { backStrip, toast, fail, confirmBox } from '../ui.js';

let S = null;

export async function render(root) {
  const backups = await get('/api/backups');
  S = { root, backups, edit: null, adding: null };
  draw();
}

function chips(grp) {
  const cats = state.meta.categories.filter(c => c.grp === grp);
  let h = cats.map(c => {
    if (S.edit === c.id) {
      return `<span class="cchip ed"><input class="f" type="text" data-rename="${c.id}" value="${esc(c.name)}" aria-label="重命名分类" style="width:${Math.max(84, c.name.length * 16)}px;height:30px;border:0"><button type="button" class="x" data-save="${c.id}" aria-label="保存">✓</button></span>`;
    }
    return `<span class="cchip"><button type="button" class="nm" data-edit="${c.id}" title="点击重命名">${esc(c.name)}</button><button type="button" class="x" data-del="${c.id}" aria-label="删除 ${esc(c.name)}">×</button></span>`;
  }).join('');
  h += S.adding === grp
    ? `<span class="cchip ed"><input class="f" type="text" data-new="${esc(grp)}" placeholder="新分类名" aria-label="新分类名" style="width:110px;height:30px;border:0"><button type="button" class="x" data-addsave="${esc(grp)}" aria-label="添加">✓</button></span>`
    : `<button type="button" class="cchip add" data-add="${esc(grp)}">+ 添加</button>`;
  return h;
}

function draw() {
  const groups = state.meta.groups;
  const bk = S.backups.items;
  S.root.innerHTML = `<div class="pg">${backStrip('#/overview', '总览', '分类与备份')}<div class="wrap">
<div class="lhd"><h1 class="h1">分类与备份</h1></div>
<div class="cols" style="gap:48px;padding-top:20px">
<section class="main">
<div class="sec"><b>收支分类</b><span class="mono mut" style="font-size:12px">${state.meta.categories.length} 个</span></div>
<p class="mut" style="margin:8px 0 6px;font-size:13px">点击名称重命名，有流水的分类需改类后再删。</p>
${groups.map(g => `<div class="c1"><span class="n">${esc(g.label)}</span><div style="display:flex;flex-wrap:wrap;gap:6px">${chips(g.id)}</div></div>`).join('')}
</section>
<aside class="side" style="flex:1 1 380px;gap:26px">
<div class="panel"><div class="sec s3"><b>自动备份</b><span class="mono mut" style="font-size:12px">保留最近 10 份</span></div>
<p style="margin:8px 0 6px;font-size:13px;line-height:1.6">回滚时关闭窗口，将备份覆盖 <code>data/finance.db</code> 即可。</p>
${bk.map(b => `<div class="bk"><span class="mono">${b.time.slice(0, 16).replace(/-/g, '.')}</span><span>${esc(b.label)}</span><span class="mono mut" style="text-align:right">${(b.size / 1048576).toFixed(2)} MB</span></div>`).join('') || '<div class="mut" style="font-size:13px">暂无备份</div>'}
<span class="mut mono" style="font-size:11px;margin-top:8px;word-break:break-all">${esc(S.backups.dir)}</span></div>
<div class="panel" style="gap:10px"><div class="sec s3"><b>导出</b></div>
<a class="btn" href="/api/export.csv" download style="align-self:flex-start">导出全部流水 CSV</a></div>
<div class="panel" style="gap:6px"><div class="sec s3"><b>数据文件</b></div>
<span class="mut mono" style="font-size:12px;word-break:break-all">${esc(state.meta.db)}</span></div>
<div style="border-top:2px solid #141414"></div></aside></div></div></div>`;
  bind();
}

async function reload() { await loadMeta(); draw(); }

function bind() {
  const r = S.root;
  r.querySelectorAll('[data-edit]').forEach(b => b.addEventListener('click', () => {
    S.edit = +b.dataset.edit;
    S.adding = null;
    draw();
    const inp = r.querySelector('[data-rename]');
    inp?.focus();
    inp?.select();
  }));
  const saveRename = async id => {
    const v = r.querySelector(`[data-rename="${id}"]`).value.trim();
    try { await put(`/api/categories/${id}`, { name: v }); S.edit = null; toast('已重命名'); await reload(); } catch (e) { fail(e); }
  };
  r.querySelectorAll('[data-save]').forEach(b => b.addEventListener('click', () => saveRename(+b.dataset.save)));
  r.querySelector('[data-rename]')?.addEventListener('keydown', e => {
    if (e.key === 'Enter') saveRename(+e.target.dataset.rename);
    if (e.key === 'Escape') { S.edit = null; draw(); }
  });
  r.querySelectorAll('[data-del]').forEach(b => b.addEventListener('click', async () => {
    const c = state.meta.categories.find(x => x.id === +b.dataset.del);
    if (!await confirmBox(`删除「${c.name}」`, '仅可删除没有关联流水与固定模板的分类。', '删除', true)) return;
    try { await del(`/api/categories/${c.id}`); toast('已删除'); await reload(); } catch (e) { fail(e); }
  }));
  r.querySelectorAll('[data-add]').forEach(b => b.addEventListener('click', () => {
    S.adding = b.dataset.add;
    S.edit = null;
    draw();
    r.querySelector('[data-new]')?.focus();
  }));
  const saveNew = once('cat-add', async grp => {
    const v = r.querySelector('[data-new]').value.trim();
    if (!v) { S.adding = null; draw(); return; }
    try { await post('/api/categories', { grp, name: v }); S.adding = null; toast('已添加'); await reload(); } catch (e) { fail(e); }
  });
  r.querySelector('[data-addsave]')?.addEventListener('click', e => saveNew(e.currentTarget.dataset.addsave));
  r.querySelector('[data-new]')?.addEventListener('keydown', e => {
    if (e.key === 'Enter') saveNew(e.target.dataset.new);
    if (e.key === 'Escape') { S.adding = null; draw(); }
  });
}
