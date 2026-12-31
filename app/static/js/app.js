import { loadMeta } from './api.js';
import { esc } from './fmt.js';

const ROUTES = {
  overview: () => import('./pages/overview.js'),
  bills: () => import('./pages/bills.js'),
  import: () => import('./pages/import.js'),
  is: () => import('./pages/is.js'),
  settings: () => import('./pages/settings.js'),
};

const root = document.getElementById('app');
let seq = 0;
let shown = null;

async function render() {
  const my = ++seq;
  const [path] = (location.hash.replace(/^#\/?/, '') || 'overview').split('?');
  const [name, ...rest] = path.split('/');
  const loader = ROUTES[name] || ROUTES.overview;
  const view = document.createElement('div');
  try {
    const [mod] = await Promise.all([loader(), loadMeta()]);
    if (my !== seq) return;
    await mod.render(view, { name, rest });
    if (my !== seq) {
      if (mod === shown) render();
      return;
    }
    shown = mod;
    root.replaceChildren(view);
    window.scrollTo(0, 0);
  } catch (e) {
    if (my !== seq) return;
    console.error(e);
    root.innerHTML = `<div class="pg"><div class="wrap"><div class="empty">页面出错：<b>${esc(e.message)}</b><br><a href="#/overview">回到总览</a></div></div></div>`;
  }
}

window.addEventListener('hashchange', render);
render();
