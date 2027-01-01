// 设置页：共享统一单层顶栏，扁平分类管理、只读自动备份与 CSV 导出
import { get, post, put, del, state, loadMeta, once } from '../api.js';
import { esc } from '../fmt.js';
import { header, toast, fail, confirmBox } from '../ui.js';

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
  const groups = state.meta.groups.filter(g => g.id !== 'realized');
  const bk = S.backups.items;
  S.root.innerHTML = `<div class="pg"><div class="wrap">${header('settings')}
<div style="display:flex;flex-direction:column;gap:28px">
<section class="panel">
<div class="sec"><b>收支分类</b></div>
${groups.map(g => `<div class="c1"><span class="n">${esc(g.label)}</span><div style="display:flex;flex-wrap:wrap;gap:6px">${chips(g.id)}</div></div>`).join('')}
</section>
<section class="panel">
<div class="sec s3" style="align-items:center"><b>数据与备份</b><div style="display:flex;gap:8px;align-items:center"><button type="button" class="btn" id="set-bk-now" style="height:28px;padding:0 10px;font-size:12px">立即备份</button><a class="btn" href="/api/export.csv" download style="height:28px;padding:0 10px;font-size:12px">导出流水 CSV</a></div></div>
${bk.map(b => `<div class="bk" style="grid-template-columns:156px minmax(0,1fr) 74px auto;padding:7px 0"><span class="mono">${b.time.slice(0, 16).replace(/-/g, '.')}</span><span>${esc(b.label)}</span><span class="mono mut" style="text-align:right">${(b.size / 1048576).toFixed(2)} MB</span><span class="bk-acts" style="display:inline-flex;gap:16px;align-items:center;white-space:nowrap"><a class="lk" href="/api/backups/${encodeURIComponent(b.file)}" download style="font-size:12px;min-height:22px">下载</a><button type="button" class="lk" data-restore="${esc(b.file)}" style="font-size:12px;min-height:22px;color:var(--blue)">恢复</button></span></div>`).join('') || '<div class="mut" style="font-size:13px">暂无备份</div>'}
</section>
</div></div></div>`;
  bind();
}

async function reload() { await loadMeta(); draw(); }

function bind() {
  const r = S.root;
  r.querySelector('#set-bk-now')?.addEventListener('click', async e => {
    const btn = e.currentTarget;
    btn.disabled = true;
    btn.textContent = '备份中…';
    try {
      const res = await post('/api/backups', {});
      S.backups = res;
      toast('已完成手动备份');
      draw();
    } catch (err) {
      btn.disabled = false;
      btn.textContent = '立即备份';
      fail(err);
    }
  });
  r.querySelectorAll('[data-restore]').forEach(btn => btn.addEventListener('click', async () => {
    const fname = btn.dataset.restore;
    const item = S.backups.items.find(x => x.file === fname);
    const label = item ? `${item.time.slice(0, 16).replace(/-/g, '.')}（${item.label}）` : fname;
    const ok = await confirmBox(
      '恢复历史备份',
      `将使用 ${esc(label)} 覆盖当前数据库。恢复前系统会自动为当前数据留一份「恢复前自动备份」，随时可再切回。`,
      '确认恢复',
      true,
    );
    if (!ok) return;
    try {
      const res = await post('/api/backups/restore', { file: fname });
      S.backups = res;
      await loadMeta();
      toast('已恢复至所选备份');
      draw();
    } catch (err) { fail(err); }
  }));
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
    if (!await confirmBox(`删除「${c.name}」`, '仅可删除没有关联流水的分类。', '删除', true)) return;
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
