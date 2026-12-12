/* 自选股雷达 · 前端
 *
 * 双模式：
 *   server —— 本地跑 server.py 时，走 /api/*，可增删自选、已读写回数据库
 *   static —— GitHub Pages 上，只读 web/data/feed.json，已读状态存 localStorage
 *
 * 启动时探测一次 /api/health 决定用哪种，页面代码本身不区分。
 */
const S = {
  mode: 'static',
  view: 'all', kind: 'all', days: 7, unread: false,
  stocks: [], items: [], generated: null, refreshing: false,
};

const SEEN_KEY = 'radar.seen.v1';
const KIND_LABEL = { ann: '公告', news: '资讯', report: '研报' };
const SEEN = loadSeen();

const $ = (sel) => document.querySelector(sel);
const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) =>
  ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

/* ---------------------------------------------------------------- 工具 */
function loadSeen() {
  try { return new Set(JSON.parse(localStorage.getItem(SEEN_KEY) || '[]')); }
  catch (e) { return new Set(); }
}

function saveSeen() {
  try { localStorage.setItem(SEEN_KEY, JSON.stringify([...SEEN])); }
  catch (e) { /* 隐私模式下写不进去，忽略 */ }
}

function cutoffText(days) {
  if (!days) return '';
  const d = new Date(Date.now() - days * 864e5);
  const p = (n) => String(n).padStart(2, '0');
  return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate()) + ' '
    + p(d.getHours()) + ':' + p(d.getMinutes()) + ':' + p(d.getSeconds());
}

async function api(path, opts) {
  const res = await fetch(path, Object.assign({ headers: { 'Content-Type': 'application/json' } }, opts || {}));
  if (!res.ok) throw new Error('HTTP ' + res.status);
  return res.json();
}

async function detectMode() {
  try {
    const res = await fetch('api/health', { cache: 'no-store' });
    if (res.ok) {
      const d = await res.json();
      if (d && d.mode === 'server') return 'server';
    }
  } catch (e) { /* 静态站没有这个接口，正常 */ }
  return 'static';
}

/* ---------------------------------------------------------------- 数据 */
async function loadStatic() {
  const res = await fetch('data/feed.json?t=' + Date.now(), { cache: 'no-store' });
  if (!res.ok) throw new Error('还没有 feed.json，先去跑一次采集');
  const d = await res.json();
  S.generated = d.generated_at || null;
  S.stocks = d.stocks || [];
  S.items = d.items || [];
}

async function loadServerState() {
  const d = await api('/api/state?days=' + S.days);
  S.stocks = d.stocks || [];
  S.generated = d.last_refresh || null;
  S.refreshing = !!d.refreshing;
}

async function loadServerFeed() {
  const p = new URLSearchParams();
  if (S.view !== 'all') p.set('stock', S.view);
  if (S.kind !== 'all') p.set('kind', S.kind);
  if (S.days) p.set('days', S.days);
  if (S.unread) p.set('unread', '1');
  const d = await api('/api/feed?' + p.toString());
  return d.items || [];
}

function staticFeed() {
  const cut = cutoffText(S.days);
  return S.items.filter((it) => {
    if (S.view !== 'all' && it.stock_code !== S.view) return false;
    if (S.kind !== 'all' && it.kind !== S.kind) return false;
    if (cut && (it.published_at || '') < cut) return false;
    if (S.unread && SEEN.has(it.uid)) return false;
    return true;
  }).slice(0, 500);
}

function staticRows() {
  const agg = {};
  for (const it of S.items) {
    const a = agg[it.stock_code] || (agg[it.stock_code] = {
      unread: 0, unread_ann: 0, unread_news: 0,
      count_ann: 0, count_news: 0, count_report: 0,
    });
    if (!SEEN.has(it.uid)) {
      a.unread += 1;
      if (it.kind === 'ann') a.unread_ann += 1;
      if (it.kind === 'news') a.unread_news += 1;
    }
    if (it.kind === 'ann') a.count_ann += 1;
    else if (it.kind === 'news') a.count_news += 1;
    else a.count_report += 1;
  }
  return S.stocks.map((s) => Object.assign({}, s, agg[s.code] || {}));
}

function withSeen(items) {
  return items.map((it) => {
    const key = S.mode === 'server' ? 's' + it.id : it.uid;
    return Object.assign({}, it, {
      _key: key,
      seen: S.mode === 'server' ? !!it.seen : SEEN.has(it.uid),
    });
  });
}

/* ---------------------------------------------------------------- 侧栏 */
function renderSidebar() {
  const rows = S.mode === 'server' ? S.stocks : staticRows();
  const totalUnread = rows.reduce((n, r) => n + (r.unread || 0), 0);
  const box = $('#stockList');
  const out = [];

  out.push(`<div class="srow ${S.view === 'all' ? 'active' : ''}" data-view="all">
    <div class="sname"><div class="nm">全部动态</div><div class="cd">${rows.length} 只自选</div></div>
    ${totalUnread ? `<div class="badge">${totalUnread > 99 ? '99+' : totalUnread}</div>` : ''}
  </div>`);

  for (const s of rows) {
    const chg = s.change_pct;
    const cls = chg == null ? 'flat' : chg > 0 ? 'up' : chg < 0 ? 'down' : 'flat';
    const chgText = chg == null ? '—' : (chg > 0 ? '+' : '') + chg.toFixed(2) + '%';
    const del = S.mode === 'server'
      ? `<button class="del" title="移出自选" data-del="${esc(s.code)}">×</button>` : '';
    out.push(`<div class="srow ${S.view === s.code ? 'active' : ''}" data-view="${esc(s.code)}" data-code="${esc(s.code)}">
      <div class="sname">
        <div class="nm">${esc(s.name)}<span class="mkt">${s.market === 'HK' ? '港' : 'A'}</span></div>
        <div class="cd">${esc(s.code)}${s.unread_ann ? ' · 公告 ' + s.unread_ann : ''}</div>
      </div>
      <div class="px"><div class="p ${cls}">${s.price == null ? '—' : s.price.toFixed(2)}</div>
        <div class="c ${cls}">${chgText}</div></div>
      ${s.unread ? `<div class="badge">${s.unread > 99 ? '99+' : s.unread}</div>` : ''}
      ${del}
    </div>`);
  }

  box.innerHTML = out.join('');
}

/* ---------------------------------------------------------------- 列表 */
function fmtTime(t, kind) {
  if (!t) return '';
  const now = new Date();
  const y = now.getFullYear();
  const year = t.slice(0, 4);
  const md = t.slice(5, 10);
  const hm = t.slice(11, 16);
  const date = (year === String(y) ? md : t.slice(0, 10));
  if (kind === 'ann' && hm === '00:00') return date;
  return hm ? date + ' ' + hm : date;
}

function renderFeed(items) {
  const list = $('#list');
  if (!items.length) {
    if (!S.stocks.length) {
      list.innerHTML = `<div class="empty">
        <div class="big">还没有自选股</div>
        <div>${S.mode === 'server'
          ? '在左上角输入名称或代码添加，比如：'
          : '在仓库的 <code>config/watchlist.json</code> 里加股票，下一次采集后出现。'}</div>
        ${S.mode === 'server' ? `<div class="quick">
          <button data-quick="贵州茅台">贵州茅台</button>
          <button data-quick="腾讯控股">腾讯控股</button>
          <button data-quick="宁德时代">宁德时代</button>
          <button data-quick="小米集团">小米集团</button>
        </div>` : ''}</div>`;
    } else {
      list.innerHTML = `<div class="empty"><div class="big">这个范围没有内容</div>
        <div>先把时间放宽到「近 30 天」看看，或者等下一次采集。</div></div>`;
    }
    return;
  }

  list.innerHTML = items.map((it) => {
    const lv = it.level || 0;
    const icon = lv >= 2 ? '<span class="star">★</span>' : lv === 1 ? '<span class="dot1">●</span>' : '';
    const tags = (it.tags || []).map((t) =>
      `<span class="tag ${lv >= 2 ? '' : 'k1'}">${esc(t)}</span>`).join('');
    const stockChip = S.view === 'all' && it.stock_name
      ? `<span class="chip-stock">${esc(it.stock_name)}</span>`
      : S.view === 'all' ? `<span class="chip-stock">${esc(stockName(it.stock_code))}</span>` : '';
    const kindChip = `<span class="tag kind">${KIND_LABEL[it.kind] || it.kind}</span>`;
    const href = it.url || it.pdf || '#';
    const pdfLink = it.pdf && it.pdf !== it.url
      ? `<a href="${esc(it.pdf)}" target="_blank" rel="noopener">PDF</a>` : '';
    const ai = it.ai && it.ai.note
      ? `<div class="ai"><span class="ai-side ${aiClass(it.ai.side)}">${esc(it.ai.side)}</span>${esc(it.ai.note)}</div>`
      : '';

    return `<article class="item lv${lv} ${it.seen ? '' : 'unread'}" data-key="${esc(it._key)}">
      <div class="time">${esc(fmtTime(it.published_at, it.kind))}</div>
      <div class="ic">${icon}</div>
      <div class="body">
        <div class="title"><a href="${esc(href)}" target="_blank" rel="noopener"
          data-open="${esc(it._key)}">${esc(it.title)}</a></div>
        <div class="sub">${kindChip}${stockChip}${tags}
          <span class="src">${esc(it.source || '')}</span></div>
        ${ai}
      </div>
      <div class="acts">${pdfLink}</div>
    </article>`;
  }).join('');
}

function aiClass(side) {
  if (side === '利好') return 'up';
  if (side === '利空') return 'down';
  return 'flat';
}

function stockName(code) {
  const s = S.stocks.find((x) => x.code === code);
  return s ? s.name : code;
}

function renderTitle(items) {
  const stock = S.stocks.find((s) => s.code === S.view);
  $('#viewTitle').textContent = stock ? stock.name : '全部动态';
  $('#viewCount').textContent = items.length ? `共 ${items.length} 条` : '';
}

function renderStamp() {
  const el = $('#lastRefresh');
  if (!S.generated) { el.textContent = S.mode === 'server' ? '尚未抓取' : '尚无快照'; return; }
  const t = S.generated.slice(5, 16);
  el.textContent = S.mode === 'server' ? '更新于 ' + t : '快照 ' + t + ' · 只读';
}

/* ---------------------------------------------------------------- 刷新 */
async function doRefresh() {
  const btn = $('#btnRefresh');
  if (S.refreshing) return;

  if (S.mode === 'static') {
    btn.disabled = true;
    try {
      await loadStatic();
      renderAll();
      toast('已重新载入快照');
    } catch (e) {
      toast('载入失败：' + e.message);
    } finally {
      btn.disabled = false;
    }
    return;
  }

  btn.disabled = true;
  btn.textContent = '抓取中…';
  try {
    await api('/api/refresh', { method: 'POST' });
    pollProgress();
  } catch (e) {
    btn.disabled = false;
    btn.textContent = '刷新';
    toast('刷新失败：' + e.message);
  }
}

function pollProgress() {
  const btn = $('#btnRefresh');
  setTimeout(async () => {
    try {
      const p = await api('/api/progress');
      if (p.running) {
        btn.textContent = `抓取中 ${p.done}/${p.total || '…'}`;
        pollProgress();
        return;
      }
      btn.disabled = false;
      btn.textContent = '刷新';
      S.refreshing = false;
      if (p.errors && p.errors.length) {
        toast(`完成，新增 ${p.added} 条；${p.errors.length} 处源异常`);
        console.warn('数据源异常', p.errors);
      } else {
        toast(`刷新完成，新增 ${p.added} 条`);
      }
      await loadServerState();
      renderAll(await loadServerFeed());
    } catch (e) {
      btn.disabled = false;
      btn.textContent = '刷新';
    }
  }, 900);
}

/* ---------------------------------------------------------------- 添加 */
let suggestTimer = null;

function bindAdder() {
  const input = $('#q');
  const panel = $('#suggest');

  if (S.mode === 'static') {
    input.disabled = true;
    input.placeholder = '云端只读 · 在 config/watchlist.json 添加';
    input.title = '部署版是静态快照，自选股写在仓库的 config/watchlist.json 里';
    return;
  }

  input.addEventListener('input', () => {
    clearTimeout(suggestTimer);
    const q = input.value.trim();
    if (!q) { panel.classList.add('hidden'); return; }
    suggestTimer = setTimeout(async () => {
      try {
        const d = await api('/api/search?q=' + encodeURIComponent(q));
        const rows = d.results || [];
        if (!rows.length) {
          panel.innerHTML = '<div class="empty">没找到，换个关键字试试</div>';
        } else {
          panel.innerHTML = rows.map((r) => `<div class="opt" data-add="${esc(r.code)}">
            <span>${esc(r.name)}</span>
            <span class="mkt">${r.market === 'HK' ? '港' : 'A'}</span>
            <span class="code">${esc(r.code)}</span></div>`).join('');
        }
        panel.classList.remove('hidden');
      } catch (e) { /* 静默 */ }
    }, 260);
  });

  input.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') panel.classList.add('hidden');
  });

  document.addEventListener('click', async (e) => {
    const opt = e.target.closest('[data-add]');
    if (opt) {
      await addStock(opt.dataset.add);
      input.value = '';
      panel.classList.add('hidden');
      return;
    }
    if (!e.target.closest('.adder')) panel.classList.add('hidden');

    const quick = e.target.closest('[data-quick]');
    if (quick) await addStock(quick.dataset.quick);
  });
}

async function addStock(q) {
  try {
    const d = await api('/api/watchlist', {
      method: 'POST', body: JSON.stringify({ action: 'add', query: q }),
    });
    toast(d.message || (d.ok ? '已添加' : '添加失败'));
    await loadServerState();
    if (d.ok && d.stock) { S.view = d.stock.code; renderSidebar(); }
    renderAll(await loadServerFeed());
  } catch (e) {
    toast('添加失败：' + e.message);
  }
}

/* ---------------------------------------------------------------- 已读 */
async function markOne(item) {
  if (S.mode === 'server') {
    try { await api('/api/seen', { method: 'POST', body: JSON.stringify({ ids: [item.id] }) }); }
    catch (e) { /* 静默 */ }
  } else {
    SEEN.add(item.uid);
    saveSeen();
  }
}

async function markAllVisible(items) {
  if (!items.length) return;
  if (S.mode === 'server') {
    await api('/api/seen', {
      method: 'POST',
      body: JSON.stringify(S.view === 'all' ? {} : { stock: S.view }),
    });
    await loadServerState();
    renderAll(await loadServerFeed());
  } else {
    items.forEach((it) => SEEN.add(it.uid));
    saveSeen();
    await renderAll();
  }
}

/* ---------------------------------------------------------------- 渲染 */
async function renderAll(feedItems) {
  renderStamp();
  renderSidebar();
  const items = withSeen(feedItems || (S.mode === 'server' ? await loadServerFeed() : staticFeed()));
  renderFeed(items);
  renderTitle(items);
}

/* ---------------------------------------------------------------- 事件 */
function closeNav() { document.body.classList.remove('nav-open'); }

function bindEvents() {
  $('#btnMenu').addEventListener('click', () => document.body.classList.toggle('nav-open'));
  $('#btnNavClose').addEventListener('click', closeNav);
  $('#scrim').addEventListener('click', closeNav);

  $('#stockList').addEventListener('click', async (e) => {
    const del = e.target.closest('[data-del]');
    if (del) {
      e.stopPropagation();
      const code = del.dataset.del;
      if (!confirm('确定移出这个自选股？')) return;
      await api('/api/watchlist', { method: 'POST', body: JSON.stringify({ action: 'remove', code }) });
      if (S.view === code) S.view = 'all';
      await loadServerState();
      renderAll(await loadServerFeed());
      return;
    }
    const row = e.target.closest('[data-view]');
    if (!row) return;
    S.view = row.dataset.view;
    closeNav();
    renderSidebar();
    renderAll();
  });

  $('#tabs').addEventListener('click', async (e) => {
    const b = e.target.closest('button[data-kind]');
    if (!b) return;
    S.kind = b.dataset.kind;
    [...$('#tabs').children].forEach((x) => x.classList.toggle('active', x === b));
    await renderAll();
  });

  $('#days').addEventListener('change', async (e) => {
    S.days = Number(e.target.value);
    if (S.mode === 'server') await loadServerState();
    await renderAll();
  });

  $('#unreadOnly').addEventListener('change', async (e) => {
    S.unread = e.target.checked;
    await renderAll();
  });

  $('#btnSeen').addEventListener('click', async () => {
    const items = withSeen(S.mode === 'server' ? await loadServerFeed() : staticFeed());
    await markAllVisible(items);
    toast('已标记为已读');
  });

  $('#btnRefresh').addEventListener('click', doRefresh);

  $('#list').addEventListener('click', async (e) => {
    const a = e.target.closest('a[data-open]');
    if (!a) return;
    const item = withSeen(S.mode === 'server' ? await loadServerFeed() : S.items)
      .find((x) => x._key === a.dataset.open);
    if (item) {
      await markOne(item);
      if (S.mode === 'server') {
        await loadServerState();
        renderSidebar();
      } else {
        renderSidebar();
      }
      const art = a.closest('.item');
      if (art) art.classList.remove('unread');
    }
  });
}

/* ---------------------------------------------------------------- toast */
let toastTimer = null;

function toast(msg) {
  const el = $('#toast');
  el.textContent = msg;
  el.classList.remove('hidden');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.add('hidden'), 3200);
}

/* ---------------------------------------------------------------- 启动 */
function applyUrlParams() {
  const p = new URLSearchParams(location.search);
  if (p.get('days') !== null && p.get('days') !== '') {
    const d = Number(p.get('days'));
    if (!Number.isNaN(d)) S.days = d;
  }
  const kind = p.get('kind');
  if (['ann', 'news', 'report'].includes(kind)) S.kind = kind;
  if (p.get('stock')) S.view = p.get('stock');
  if (p.get('unread') === '1') S.unread = true;
}

function syncControls() {
  $('#days').value = String(S.days);
  $('#unreadOnly').checked = S.unread;
  $('#tabs').querySelectorAll('button').forEach((b) =>
    b.classList.toggle('active', b.dataset.kind === S.kind));
}

async function boot() {
  S.mode = await detectMode();
  document.body.dataset.mode = S.mode;

  bindEvents();
  bindAdder();
  applyUrlParams();
  syncControls();

  if (S.mode === 'server') {
    await loadServerState();
    S.refreshing = !!S.refreshing;
  } else {
    await loadStatic();
  }

  if (S.view !== 'all' && !S.stocks.some((s) => s.code === S.view)) S.view = 'all';
  await renderAll();

  if (S.mode === 'server' && !S.stocks.length) $('#q').focus();
}

boot().catch((e) => {
  $('#list').innerHTML = `<div class="empty"><div class="big">加载失败</div>
    <div>${esc(e.message)}</div>
    <div style="margin-top:10px">如果这是部署版，先去 Actions 里手动跑一次采集。</div></div>`;
});
