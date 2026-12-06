/* 书架管家 · 前端逻辑（无框架，单文件） */
'use strict';

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
const esc = (s) => String(s == null ? '' : s)
  .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
  .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
const enc = encodeURIComponent;

const S = {
  items: [], counts: {}, cats: { groups: [] }, catstat: { groups: [], uncat: 0 },
  config: {}, library: {}, quota: {}, account: {}, jobs: [], run: {},
};

const UI = {
  filter: { status: 'all', cat: '', q: '' },
  sort: 'added-desc',
  view: 'list',
  page: 0,
  size: 100,
  sel: new Set(),
  jobMap: {},
  logs: [],
  prevRunning: false,
  addSel: new Set(),
  addCats: new Set(),
  tagCats: new Set(),
  cacheCats: null,
  lastStateAt: 0,
  bookPool: {},
};

/* ---------------- 基础 ---------------- */
async function api(path, body) {
  const opt = body === undefined ? {} : {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  };
  const r = await fetch(path, opt);
  if (!r.ok && r.status !== 200) {
    let msg = 'HTTP ' + r.status;
    try { msg = (await r.json()).msg || msg; } catch (e) { /* ignore */ }
    throw new Error(msg);
  }
  return r.json();
}

let toastTimer = 0;
function toast(msg, err) {
  const t = $('#toast');
  t.textContent = msg || '';
  t.className = 'toast show' + (err ? ' err' : '');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { t.className = 'toast'; }, 2600);
}

function fmtItem(it) {
  return it || {};
}

function prettyUrl(u) {
  try { return decodeURI(String(u || '')); } catch (e) { return String(u || ''); }
}

function fmtSize(s) {
  const m = /^\s*([\d.]+)\s*(KB|MB|GB)\s*$/i.exec(String(s || ''));
  if (!m) return esc(s || '');
  let n = parseFloat(m[1]);
  let u = m[2].toUpperCase();
  if (u === 'KB' && n >= 1024) { n /= 1024; u = 'MB'; }
  if (u === 'MB' && n >= 1024) { n /= 1024; u = 'GB'; }
  const digits = u === 'GB' ? 2 : n >= 100 ? 1 : 2;
  return `<span title="${esc(s)}">${n.toFixed(digits)} ${u}</span>`;
}

function mbOf(size) {
  const m = /([\d.]+)\s*(KB|MB|GB)/i.exec(size || '');
  if (!m) return 1e9;
  const n = parseFloat(m[1]);
  return m[2].toUpperCase() === 'KB' ? n / 1024 : m[2].toUpperCase() === 'GB' ? n * 1024 : n;
}

function flatCats() {
  const out = [];
  (S.cats.groups || []).forEach(g => (g.cats || []).forEach(c => out.push(g.name + '/' + c)));
  return out;
}

function catColor(tag) {
  const g = (S.cats.groups || []).find(x => tag.startsWith(x.name + '/'));
  return (g && g.color) || '#a9542f';
}

/* ---------------- 状态 ---------------- */
async function refresh(keepPage) {
  const st = await api('/api/state');
  Object.assign(S, st);
  UI.cacheCats = null;
  S.items.forEach(x => {
    x.cats = x.cats || [];
    x.have = !!x.have;
  });
  UI.sel = new Set([...UI.sel].filter(k => S.items.some(x => x.key === k)));
  if (!keepPage && UI.page > 0 && UI.page >= pageCount()) UI.page = 0;
  UI.lastStateAt = Date.now();
  renderAll();
}

async function poll() {
  let l;
  try { l = await api('/api/live'); } catch (e) { return; }
  S.run = l.run || {};
  S.jobs = l.jobs || [];
  S.counts = l.counts || S.counts;
  S.quota = l.quota || S.quota;
  S.library = l.library || S.library;
  UI.jobMap = {};
  S.jobs.forEach(j => { UI.jobMap[j.key] = j; });
  renderQuota();
  renderDeck();
  renderLibInfo();
  paintRowProgress();
  if (S.run.running !== UI.prevRunning) {
    UI.prevRunning = !!S.run.running;
    if (S.run.running) { $('#deck').classList.add('open'); $('#deck-toggle').textContent = '收起'; }
    else setTimeout(() => refresh(true), 500);
  }
}

/* ---------------- 过滤 / 排序 ---------------- */
const STATUS_NAME = { all: '全部', pending: '待获取', done: '已有', read: '已读', missing: '未找到' };

function filtered() {
  const f = UI.filter;
  let rows = S.items;
  if (f.status === 'pending') rows = rows.filter(x => x.status === 'pending');
  else if (f.status === 'done') rows = rows.filter(x => x.status === 'done');
  else if (f.status === 'read') rows = rows.filter(x => x.status === 'read');
  else if (f.status === 'missing') rows = rows.filter(x => x.status === 'missing');
  if (f.cat === '__none__') rows = rows.filter(x => !(x.cats || []).length);
  else if (f.cat) rows = rows.filter(x => (x.cats || []).includes(f.cat));
  if (f.q) {
    const q = f.q.toLowerCase();
    rows = rows.filter(x => [x.title, x.author, x.note, (x.cats || []).join(' ')].join(' ').toLowerCase().includes(q));
  }
  const sorted = rows.slice();
  const s = UI.sort;
  if (s === 'size-desc') sorted.sort((a, b) => mbOf(b.size) - mbOf(a.size));
  else if (s === 'size-asc') sorted.sort((a, b) => mbOf(a.size) - mbOf(b.size));
  else if (s === 'title-asc') sorted.sort((a, b) => String(a.title).localeCompare(String(b.title), 'zh'));
  else if (s === 'author-asc') sorted.sort((a, b) => String(a.author).localeCompare(String(b.author), 'zh'));
  else sorted.sort((a, b) => String(b.added).localeCompare(String(a.added)) || String(a.title).localeCompare(String(b.title), 'zh'));
  return sorted;
}

function pageCount() {
  if (UI.view === 'group') return 1;
  return Math.max(1, Math.ceil(filtered().length / UI.size));
}

/* ---------------- 渲染 ---------------- */
function renderAll() {
  renderNav();
  renderTree();
  renderCrumb();
  renderList();
  renderQuota();
  renderLibInfo();
  renderDeck();
}

function renderNav() {
  const c = S.counts || {};
  const rows = [
    ['all', '▦', '全部', c.total || 0],
    ['pending', '↓', '待获取', c.pending || 0],
    ['done', '✓', '已有', c.done || 0],
    ['read', '◐', '已读', c.read || 0],
    ['missing', '?', '未找到', c.missing || 0],
  ];
  $('#nav').innerHTML = rows.map(([k, ico, name, n]) =>
    `<div class="nav-item${UI.filter.status === k ? ' on' : ''}" data-status="${k}">
       <span class="ico">${ico}</span><span>${name}</span><span class="n">${n.toLocaleString()}</span></div>`).join('');
}

function renderTree() {
  const stat = S.catstat || { groups: [] };
  const groups = (S.cats.groups || []).map(g => {
    const cs = (stat.groups || []).find(x => x.name === g.name) || { cats: [] };
    const items = g.cats.map(c => {
      const tag = g.name + '/' + c;
      const n = ((cs.cats || []).find(x => x.name === c) || {}).count || 0;
      return `<div class="tree-c${UI.filter.cat === tag ? ' on' : ''}${n ? '' : ' zero'}" data-cat="${esc(tag)}">
        <span>${esc(c)}</span><span class="n">${n}</span></div>`;
    }).join('');
    return `<div class="tree-group"><div class="tree-g" data-g="${esc(g.name)}">
      <span class="sw" style="background:${esc(g.color || '#a9542f')}"></span>
      <span>${esc(g.name)}</span><span class="n">${(cs.count || 0).toLocaleString()}</span></div>
      <div class="tree-cats">${items}</div></div>`;
  }).join('');
  const uncat = (stat.uncat || 0);
  $('#tree').innerHTML = groups +
    `<div class="tree-group"><div class="tree-c${UI.filter.cat === '__none__' ? ' on' : ''}" data-cat="__none__" style="padding-left:10px">
      <span>未分类</span><span class="n">${uncat.toLocaleString()}</span></div></div>`;
}

function renderCrumb() {
  const f = UI.filter;
  const n = filtered().length;
  let ctx = '';
  if (f.cat === '__none__') ctx = '分类 <b>未分类</b>';
  else if (f.cat) ctx = '分类 <b>' + esc(f.cat) + '</b>';
  if (f.q) ctx += (ctx ? ' · ' : '') + '搜索 “' + esc(f.q) + '”';
  $('#crumb').innerHTML = `<h2>${STATUS_NAME[f.status] || '全部'}</h2>
    <span class="n">${n.toLocaleString()} 本</span>
    ${ctx ? `<span class="ctx">${ctx}</span>` : ''}`;
  const bar = $('#filterbar');
  const chips = [];
  if (f.cat) chips.push(`<span class="chip" data-clear="cat">${esc(f.cat === '__none__' ? '未分类' : f.cat)} <span class="x">×</span></span>`);
  if (f.q) chips.push(`<span class="chip" data-clear="q">“${esc(f.q)}”<span class="x">×</span></span>`);
  bar.hidden = !chips.length;
  bar.innerHTML = chips.length ? `<span class="lbl">筛选：</span>${chips.join('')}` : '';
}

function rowHTML(it) {
  const cats = (it.cats || []).slice(0, 2).map(c =>
    `<span class="chip" style="border-color:${catColor(c)}33;background:${catColor(c)}14;color:${catColor(c)}" title="${esc(c)}">${esc(c.split('/').pop())}</span>`).join('');
  const more = (it.cats || []).length > 2 ? `<span class="chip">+${it.cats.length - 2}</span>` : '';
  const badge = it.status === 'done' ? '<span class="badge b-done">已有</span>'
    : it.status === 'read' ? '<span class="badge b-read">已读</span>'
    : it.status === 'missing' ? '<span class="badge b-miss">未找到</span>'
      : '<span class="badge b-pending">待获取</span>';
  const j = UI.jobMap[it.key];
  const running = j && (j.state === 'downloading' || j.state === 'resolve' || j.state === 'queue');
  const isSearch = String(it.url || '').includes('/s/');
  const localPath = it.path || it.have_path || '';
  const actDl = (it.status === 'read' || it.status === 'missing')
    ? `<button class="act" data-act="edit" data-key="${esc(it.key)}" title="编辑书名/作者">✎</button>`
    : localPath
      ? `<button class="act" data-act="open" data-key="${esc(it.key)}" title="打开所在文件夹">📂</button>`
      : it.status === 'done'
        ? `<button class="act" data-act="edit" data-key="${esc(it.key)}" title="编辑书名/作者">✎</button>`
        : `<button class="act" data-act="dl" data-key="${esc(it.key)}" title="获取这一本">⬇</button>`;
  return `<div class="row${UI.sel.has(it.key) ? ' sel' : ''}" data-key="${esc(it.key)}">
    <label class="cb"><input type="checkbox" data-pick="${esc(it.key)}"${UI.sel.has(it.key) ? ' checked' : ''}></label>
    <div class="t-main">
      <button class="tlink t-title" data-open="${esc(it.key)}" title="${esc(it.title)}">${esc(it.title)}</button>
      <div class="t-sub">${it.author ? `<span class="w">${esc(it.author)}</span>` : ''}${it.year && String(it.year) !== '0' ? `<span>${esc(it.year)}</span>` : ''}${it.pages ? `<span>${esc(it.pages)} 页</span>` : ''}${running ? '<span style="color:var(--accent)">下载中…</span>' : ''}</div>
    </div>
    <div class="c-cat">${cats}${more}</div>
    <div class="c-size">${fmtSize(it.size)}</div>
    <div class="c-state">${badge}</div>
    <div class="c-act">
      ${actDl}
      <button class="act" data-act="page" data-key="${esc(it.key)}" title="${isSearch ? '在 Z-Library 搜索这本书' : '打开书籍页'}">↗</button>
      <button class="act" data-act="more" data-key="${esc(it.key)}" title="详情">⋯</button>
    </div>
    ${running ? `<div class="rowp${j.pct ? '' : ' indet'}" data-p="${esc(it.key)}"><i style="width:${j.pct || 0}%"></i></div>` : ''}
  </div>`;
}

function renderList() {
  const rows = filtered();
  const box = $('#rows');
  if (!rows.length) {
    const empty = UI.filter.status === 'missing'
      ? '<b>还没有「未找到」的书</b>在「加书 → 书名列表」里搜不到的书会自动记到这里；也可以批量勾选后点「标为未找到」。'
      : UI.filter.status === 'read'
        ? '<b>还没有登记已读的书</b>点右上角「＋ 已读」手动登记，或批量粘贴导入。'
        : '<b>没有匹配的书</b>换个筛选条件，或点右上角「加书」添加。';
    box.innerHTML = `<div class="empty">${empty}</div>`;
    $('#pager').hidden = true;
    $('#selbar').hidden = true;
    return;
  }
  if (UI.view === 'group') {
    const limit = 240;
    const shown = rows.slice(0, limit);
    let html = '';
    let last = null;
    const order = (S.cats.groups || []).map(g => g.name).concat(['未分类']);
    const groupOf = (it) => {
      const t = (it.cats || [])[0];
      return t ? t.split('/')[0] : '未分类';
    };
    const sorted = shown.slice().sort((a, b) => {
      const ia = order.indexOf(groupOf(a)), ib = order.indexOf(groupOf(b));
      return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib);
    });
    sorted.forEach(it => {
      const g = groupOf(it);
      if (g !== last) {
        if (last !== null) html += '</div>';
        html += `<div class="group-head"><b>${esc(g)}</b><span class="n">${rows.filter(x => groupOf(x) === g).length}</span></div><div>`;
        last = g;
      }
      html += rowHTML(it);
    });
    html += '</div>';
    if (rows.length > limit) html += `<div class="empty"><b>只显示前 ${limit} 本</b>用左侧分类或搜索缩小范围。</div>`;
    box.innerHTML = html;
    $('#pager').hidden = true;
  } else {
    const start = UI.page * UI.size;
    box.innerHTML = rows.slice(start, start + UI.size).map(rowHTML).join('');
    $('#pager').hidden = false;
    renderPager(rows.length);
  }
  const all = $('#all');
  if (all) {
    const keys = pageKeys();
    all.checked = keys.length > 0 && keys.every(k => UI.sel.has(k));
    all.indeterminate = !all.checked && keys.some(k => UI.sel.has(k));
  }
  renderSelBar();
}

function pageKeys() {
  if (UI.view === 'group') return filtered().slice(0, 240).map(x => x.key);
  const start = UI.page * UI.size;
  return filtered().slice(start, start + UI.size).map(x => x.key);
}

function renderPager(total) {
  const pages = Math.max(1, Math.ceil(total / UI.size));
  const cur = Math.min(UI.page, pages - 1);
  const nums = [];
  const win = 2;
  for (let i = 0; i < pages; i++) {
    if (i === 0 || i === pages - 1 || Math.abs(i - cur) <= win) nums.push(i);
    else if (nums[nums.length - 1] !== '…') nums.push('…');
  }
  $('#pager').innerHTML = `
    <span>共 ${total.toLocaleString()} 本</span>
    <div class="pg">
      <button data-page="${Math.max(0, cur - 1)}" ${cur === 0 ? 'disabled' : ''}>‹</button>
      ${nums.map(i => i === '…' ? '<button disabled>…</button>'
        : `<button data-page="${i}" class="${i === cur ? 'on' : ''}">${i + 1}</button>`).join('')}
      <button data-page="${Math.min(pages - 1, cur + 1)}" ${cur === pages - 1 ? 'disabled' : ''}>›</button>
    </div>
    <select id="pagesize">
      ${[50, 100, 200, 500].map(n => `<option value="${n}"${n === UI.size ? ' selected' : ''}>${n} / 页</option>`).join('')}
    </select>`;
}

function renderSelBar() {
  const n = UI.sel.size;
  $('#selbar').hidden = n === 0;
  $('#selcount').textContent = `已选 ${n} 本`;
}

function renderQuota() {
  const q = S.quota || {};
  const el = $('#quota');
  const rem = q.remaining;
  const allowed = q.allowed || 0;
  if (rem == null || rem === undefined) {
    el.innerHTML = '<b>—</b><span>额度未知</span>';
    el.className = 'quota';
    return;
  }
  const pct = allowed ? Math.max(0, Math.min(100, (rem / allowed) * 100)) : 0;
  el.className = 'quota' + (rem <= 0 ? ' zero' : rem <= 2 ? ' low' : '');
  el.innerHTML = `<span class="qlbl">额度</span><b>${rem}</b><span>/ ${allowed}</span><span class="bar"><i style="width:${pct}%"></i></span>`;
  el.title = `今日剩余 ${rem} 本${q.used != null ? `，已用 ${q.used}` : ''}`;
}

function renderLibInfo() {
  const l = S.library || {};
  const el = $('#libinfo');
  if (!el) return;
  if (!l.count) {
    el.innerHTML = `本地书库未建立<br><span style="color:var(--ink2)">点右上角「扫描书库」建立已有资源索引</span>`;
    return;
  }
  el.innerHTML = `本地书库 <b>${(l.count || 0).toLocaleString()}</b> 个文件${l.size ? ' · ' + (l.size / 1073741824).toFixed(1) + ' GB' : ''}<br>
    <span style="color:var(--ink2)">上次扫描 ${esc(l.updated || '—')}</span>`;
}

function paintRowProgress() {
  $$('.rowp').forEach(el => {
    const j = UI.jobMap[el.dataset.p];
    if (!j) return;
    el.classList.toggle('indet', !j.pct && j.state !== 'done');
    const bar = el.querySelector('i');
    if (bar) bar.style.width = (j.pct || 0) + '%';
  });
}

/* ---------------- 获取台 ---------------- */
const KIND_NAME = { bulk: '批量获取', single: '单本获取', booklist: '书单导入', titles: '批量搜书' };

function renderDeck() {
  const run = S.run || {};
  const jobs = S.jobs || [];
  const active = jobs.filter(j => ['downloading', 'resolve', 'queue'].includes(j.state));
  $('#deckdot').className = 'dot' + (run.running ? ' run' : '');
  $('#decktitle').textContent = run.running ? (KIND_NAME[run.kind] || '进行中') : '获取台';
  const cap = run.cap || 0, done = run.done || 0;
  $('#deckmeta').textContent = run.running
    ? `${active.length} 个进行中 · 完成 ${done}${cap ? '/' + cap : ''} · 成功 ${run.ok || 0} 失败 ${run.fail || 0}${run.skip ? ' 跳过 ' + run.skip : ''}`
    : cap
      ? `上轮 成功 ${run.ok || 0} · 失败 ${run.fail || 0}${run.skip ? ' · 跳过 ' + run.skip : ''} · 待获取 ${(S.counts.pending || 0).toLocaleString()} 本`
      : `待获取 ${(S.counts.pending || 0).toLocaleString()} 本`;
  const pct = run.running && cap ? Math.round(done / cap * 100) : (run.running ? 30 : 0);
  $('#deckprog').innerHTML = run.running
    ? `<div class="pbar${!cap ? ' indet' : ''}"><i style="width:${pct}%"></i></div>` : '';
  $('#deck-stop').hidden = !run.running;
  $('#deck-run').hidden = !!run.running;
  $('#deck-run').textContent = `开始获取${S.quota && S.quota.remaining != null ? ` · 剩 ${S.quota.remaining}` : ''}`;

  const rows = jobs.slice(0, 60).map(j => {
    const p = ['done'].includes(j.state) ? 100 : (j.pct || 0);
    return `<div class="job ${j.state}">
      <div class="jt"><b>${esc(j.title || j.key)}</b><small>${esc(j.msg || '')}</small></div>
      <div class="pbar${j.state === 'downloading' && !p ? ' indet' : ''}"><i style="width:${p}%"></i></div>
      <div class="jr">${j.state === 'done' ? '完成' : j.state === 'fail' ? '失败' : j.state === 'skip' ? '跳过' : p + '%'}</div>
    </div>`;
  }).join('');
  $('#jobs').innerHTML = rows || `<div class="empty" style="padding:28px 0"><b>还没有任务</b>选中条目点「获取」，或点上面的「开始获取」。</div>`;

  const logs = (run.log || []);
  if (logs.length !== UI.logs.length) {
    UI.logs = logs;
    const el = $('#logs');
    el.innerHTML = logs.slice(-300).map(x => `<div>${esc(x)}</div>`).join('');
    el.scrollTop = el.scrollHeight;
  }
}

/* ---------------- 详情抽屉 ---------------- */
function openDrawer(key) {
  const it = S.items.find(x => x.key === key);
  if (!it) return;
  const d = $('#drawer');
  const pageUrl = it.url || '';
  const dlUrl = it.dl || '';
  const cats = (it.cats || []).map(c =>
    `<span class="chip human" data-rmcat="${esc(c)}" title="点击移除这个分类">${esc(c)} <span class="x">×</span></span>`).join('') || '<span class="lbl">还没有分类</span>';
  const st = { done: '已有', read: '已读', missing: '未找到' }[it.status] || '待获取';
  const isRead = it.status === 'read';
  const isMissing = it.status === 'missing';
  const isDone = it.status === 'done';
  const localPath = it.path || it.have_path || '';
  const stSrc = isDone
    ? (it.path ? ' · 已下载' : it.have_kind === 'library' ? ' · 来自本地书库' : '')
    : '';
  d.innerHTML = `<div class="drawer-head"><span class="kicker">条目详情</span><button class="x" id="drawer-x">×</button></div>
  <div class="drawer-body">
    <h2 class="d-title">${esc(it.title)}</h2>
    <div class="d-author">${esc(it.author || '作者不详')}${it.year && String(it.year) !== '0' ? ' · ' + esc(it.year) : ''}</div>
    <dl class="d-meta">
      <dt>状态</dt><dd>${st}${stSrc}</dd>
      <dt>体积</dt><dd>${fmtSize(it.size)}${it.pages ? ' · ' + esc(it.pages) + ' 页' : ''}</dd>
      <dt>格式</dt><dd>${esc(it.ext || ((it.have_path || '').split('.').pop() || '—'))}${it.lang ? ' · ' + esc(it.lang) : ''}</dd>
      <dt>加入</dt><dd>${esc(it.added || '—')}</dd>
      ${it.downloaded ? `<dt>下载</dt><dd>${esc(it.downloaded)}</dd>` : ''}
      ${it.have_path ? `<dt>本地文件</dt><dd>${esc(it.have_path)}</dd>` : ''}
      ${it.note ? `<dt>备注</dt><dd>${esc(it.note)}</dd>` : ''}
    </dl>
    <div class="d-sec"><h4>分类</h4><div class="chips">${cats}</div>
      <div class="d-actions"><button class="btn sm" data-act="tag-one" data-key="${esc(it.key)}">编辑分类…</button></div></div>
    <div class="d-sec"><h4>书目信息</h4>
      <div class="d-actions">
        <button class="btn sm" data-act="edit" data-key="${esc(it.key)}">编辑书名 / 作者…</button>
      </div>
    </div>
    <div class="d-sec"><h4>获取</h4>
      ${isRead ? '<div class="hint">已登记为已读，不会再进入获取队列。需要重新获取可先「放回待获取」。</div>' : ''}
      ${isMissing ? '<div class="hint">这本书还没找到：先点上面的搜索链接继续找，找到后用「加书 → 书籍链接」加入；有了资源也可以「标为已有」。</div>' : ''}
      ${pageUrl ? `<div class="linkbtn"><span title="${esc(pageUrl)}">${esc(prettyUrl(pageUrl))}</span><a href="${esc(pageUrl)}" target="_blank" rel="noreferrer">${pageUrl.includes('/s/') ? '在 Z-Library 搜索 ↗' : '打开书页 ↗'}</a></div>` : '<div class="hint">没有书籍页链接，可用「搜索书名」找到对应版本。</div>'}
      ${dlUrl ? `<div class="linkbtn"><span title="${esc(dlUrl)}">${esc(prettyUrl(dlUrl))}</span><a href="${esc(dlUrl)}" target="_blank" rel="noreferrer">直接下载 ↗</a></div>` : ''}
      <div class="d-actions">
        ${isRead || isMissing ? '' : `<button class="btn primary sm" data-act="dl-force" data-key="${esc(it.key)}">${it.have ? '仍然获取这本' : '获取这本'}</button>`}
        ${isRead || isMissing ? `<button class="btn sm" data-act="retry-one" data-key="${esc(it.key)}">放回待获取</button>` : ''}
        ${localPath ? `<button class="btn sm" data-act="open" data-key="${esc(it.key)}">打开文件夹</button>` : ''}
        <button class="btn sm" data-act="copy-page" data-url="${esc(pageUrl)}">复制书页链接</button>
      </div>
    </div>
    <div class="d-sec"><h4>危险操作</h4>
      <div class="d-actions">
        ${isRead ? '' : `<button class="btn sm" data-act="read-one" data-key="${esc(it.key)}">标为已读</button>`}
        ${isDone ? '' : `<button class="btn sm" data-act="done-one" data-key="${esc(it.key)}">标为已有</button>`}
        ${isMissing ? '' : `<button class="btn sm" data-act="missing-one" data-key="${esc(it.key)}">标为未找到</button>`}
        <button class="btn sm danger" data-act="del-one" data-key="${esc(it.key)}">从资源库删除</button>
      </div>
    </div>
  </div>`;
  d.hidden = false;
  d.dataset.key = key;
}
function closeDrawer() { $('#drawer').hidden = true; }

/* ---------------- 已读 / 编辑信息 ---------------- */
function openReadDialog() {
  $('#readmsg').textContent = '';
  $('#read-title').value = '';
  $('#read-author').value = '';
  $('#read-year').value = '';
  $('#read-note').value = '';
  $('#dlg-read').showModal();
  setTimeout(() => $('#read-title').focus(), 30);
}

function readLine(t, a, y, n) {
  return [t, a, y, n].map(x => String(x || '').trim()).join(' | ');
}

async function postRead(text, closeAfter) {
  try {
    const r = await api('/api/read/add', { text });
    $('#readmsg').textContent = r.msg || '';
    toast(r.msg || '已登记');
    await refresh(true);
    if (closeAfter && r.added) $('#dlg-read').close();
    return r;
  } catch (e) {
    $('#readmsg').textContent = e.message;
    toast(e.message, true);
    return null;
  }
}

async function addReadOne() {
  const t = $('#read-title').value.trim();
  const a = $('#read-author').value.trim();
  if (!t || !a) { $('#readmsg').textContent = '书名和作者都要填'; return; }
  const r = await postRead(readLine(t, a, $('#read-year').value, $('#read-note').value), false);
  if (r && r.added) {
    $('#read-title').value = '';
    $('#read-author').value = '';
    $('#read-year').value = '';
    $('#read-note').value = '';
    $('#read-title').focus();
  }
}

async function importRead() {
  const text = $('#read-lines').value.trim();
  if (!text) { $('#readmsg').textContent = '先填几行，或选一个 CSV/TXT 文件'; return; }
  const r = await postRead(text, true);
  if (r && r.added) {
    $('#read-lines').value = '';
    const sk = (r.skipped || []).slice(0, 3).map(x => x.title).join('、');
    if (sk) toast('已登记 ' + r.added + ' 本；重复跳过：' + sk);
  }
}

let EDIT_KEY = '';
function openEditDialog(key) {
  const it = S.items.find(x => x.key === key);
  if (!it) return;
  EDIT_KEY = key;
  $('#edit-title').value = it.title || '';
  $('#edit-author').value = it.author || '';
  $('#edit-year').value = it.year && String(it.year) !== '0' ? it.year : '';
  $('#edit-note').value = it.note || '';
  $('#editmsg').textContent = '';
  $('#dlg-edit').showModal();
  setTimeout(() => $('#edit-title').focus(), 30);
}

async function saveEdit() {
  const title = $('#edit-title').value.trim();
  if (!title) { $('#editmsg').textContent = '书名不能为空'; return; }
  try {
    const r = await api('/api/item/update', {
      key: EDIT_KEY,
      title,
      author: $('#edit-author').value.trim(),
      year: $('#edit-year').value.trim(),
      note: $('#edit-note').value.trim(),
    });
    toast(r.msg || '已保存');
    $('#dlg-edit').close();
    await refresh(true);
    if (!$('#drawer').hidden && $('#drawer').dataset.key === EDIT_KEY) openDrawer(EDIT_KEY);
  } catch (e) { $('#editmsg').textContent = e.message; }
}

/* ---------------- 加书 ---------------- */
function ensureCatsCache() {
  if (!UI.cacheCats) UI.cacheCats = { tags: flatCats(), counts: catCounts() };
  return UI.cacheCats;
}
function catCounts() {
  const m = {};
  S.items.forEach(x => (x.cats || []).forEach(c => { m[c] = (m[c] || 0) + 1; }));
  return m;
}

function renderCatPicker(el, selected, clickable = true) {
  const tags = flatCats();
  el.innerHTML = tags.map(t =>
    `<span class="chip${selected.has(t) ? ' on' : ''}" data-tag="${esc(t)}"${clickable ? '' : ' style="cursor:default"'}>${esc(t)}</span>`).join('')
    || '<span class="lbl">还没有分类</span>';
}

function openAdd(pane) {
  $('#addmsg').textContent = '';
  UI.addSel = new Set();
  UI.addCats = new Set();
  renderCatPicker($('#addcats'), UI.addCats);
  $('#addcount').textContent = '0';
  switchPane(pane || 'search');
  $('#dlg-add').showModal();
}
function switchPane(name) {
  $$('#addtabs button').forEach(b => b.classList.toggle('on', b.dataset.t === name));
  $$('#dlg-add [data-pane]').forEach(p => { p.hidden = p.dataset.pane !== name; });
  const selBtn = $('#btn-add-selected');
  if (selBtn) selBtn.hidden = (name === 'titles' || name === 'list');
}

function renderResults(box, books, meta) {
  if (!books || !books.length) {
    box.innerHTML = `<div class="hint">${esc(meta || '没有结果')}</div>`;
    return;
  }
  box.innerHTML = books.map((b, i) => {
    const k = `${b.id}:${b.hash}`;
    const on = UI.addSel.has(k);
    return `<div class="res" data-i="${i}">
      <label class="cb"><input type="checkbox" data-add="${esc(k)}"${on ? ' checked' : ''}></label>
      <div class="rt"><b>${esc(b.name)}</b><small>${esc((b.authors || []).join(', ') || '作者不详')}${b.year && String(b.year) !== '0' ? ' · ' + esc(b.year) : ''}${b.size ? ' · ' + esc(b.size) : ''}${b.ext ? ' · ' + esc(b.ext) : ''}</small></div>
      <div class="rs">${b.score != null ? Math.round(b.score * 100) + '%' : ''}</div>
      ${b.has ? '<span class="badge b-have rb">本地已有</span>' : '<span class="rb"></span>'}
    </div>`;
  }).join('');
  box._books = books;
  books.forEach(b => { UI.bookPool[`${b.id}:${b.hash}`] = b; });
}

async function doSearch() {
  const q = $('#sq').value.trim();
  if (!q) return;
  const box = $('#results');
  box.innerHTML = '<div class="hint">正在搜索 Z-Library…（首次可能十几秒）</div>';
  try {
    const r = await api('/api/search', { q, count: 24 });
    UI.addSel = new Set();
    renderResults(box, r.books, '没有搜到');
    $('#addcount').textContent = '0';
  } catch (e) { box.innerHTML = `<div class="hint err">搜索失败：${esc(e.message)}</div>`; }
}

async function addSelected() {
  const books = [...UI.addSel].map(k => UI.bookPool[k]).filter(Boolean);
  if (!books.length) { $('#addmsg').textContent = '先勾选要加入的书'; return; }
  try {
    const r = await api('/api/add', { books, cats: [...UI.addCats] });
    $('#addmsg').textContent = r.msg;
    UI.addSel = new Set();
    renderResults(box, box._books || [], '');
    await refresh(true);
    toast(r.msg);
  } catch (e) { $('#addmsg').textContent = '失败：' + e.message; }
}

/* ---------------- 批量操作 ---------------- */
async function batch(path, body, done) {
  try {
    const r = await api(path, body);
    toast(r.msg || '完成');
    if (done) done();
    await refresh(true);
  } catch (e) { toast('失败：' + e.message, true); }
}

function openTagDialog(keys, cats) {
  UI.tagKeys = keys;
  UI.tagCats = new Set(cats || []);
  $('#tagcount').textContent = keys.length;
  renderCatPicker($('#tagcats'), UI.tagCats);
  $('#dlg-tag').showModal();
}

/* ---------------- 设置 / 分类管理 ---------------- */
function openSettings() {
  const c = S.config || {};
  $('#set-dir').value = c.download_dir || '';
  $('#set-libs').value = (c.library_dirs || []).join('\n');
  $('#set-workers').value = c.workers || 3;
  $('#set-domain').value = c.domain || 'https://zlib.bz';
  $('#set-skip').checked = c.skip_existing !== false;
  $('#set-validate').checked = c.validate_pdf !== false;
  $('#set-organize').checked = c.organize !== false;
  $('#setmsg').textContent = '';
  $('#dlg-set').showModal();
}

function openCatManager() {
  renderCatManager();
  $('#catmsg').textContent = '';
  $('#dlg-cats').showModal();
}

let CATDRAFT = null;
function renderCatManager() {
  const src = CATDRAFT || { groups: JSON.parse(JSON.stringify(S.cats.groups || [])) };
  CATDRAFT = src;
  const counts = catCounts();
  $('#catman').innerHTML = src.groups.map((g, gi) => `
    <div class="cm-group">
      <div class="cm-head"><b>${esc(g.name)}</b><span class="n">${g.cats.length} 类</span><div class="spacer"></div>
        <button class="mini" data-delgroup="${gi}">删除组</button></div>
      <div class="cm-cats">
        ${g.cats.map((c, ci) => `<span class="cm-cat">${esc(c)} <span class="n">${counts[g.name + '/' + c] || 0}</span>
          <button data-delcat="${gi}:${ci}" title="删除分类">×</button></span>`).join('')}
      </div>
      <div class="cm-add"><input placeholder="新增到「${esc(g.name)}」，如 中译本" data-newcat="${gi}">
        <button class="btn sm" data-addcat="${gi}">添加</button></div>
    </div>`).join('') || '<div class="hint">还没有分类组</div>';
}

/* ---------------- 事件绑定 ---------------- */
function bind() {
  /* 导航 */
  $('#nav').addEventListener('click', e => {
    const el = e.target.closest('[data-status]');
    if (!el) return;
    UI.filter.status = el.dataset.status;
    UI.page = 0;
    renderAll();
  });
  $('#tree').addEventListener('click', e => {
    const c = e.target.closest('[data-cat]');
    if (c) {
      UI.filter.cat = UI.filter.cat === c.dataset.cat ? '' : c.dataset.cat;
      UI.page = 0;
      renderAll();
      return;
    }
    const g = e.target.closest('[data-g]');
    if (g) {
      const cats = g.parentElement.querySelector('.tree-cats');
      if (cats) cats.hidden = !cats.hidden;
    }
  });
  $('#filterbar').addEventListener('click', e => {
    const c = e.target.closest('[data-clear]');
    if (!c) return;
    if (c.dataset.clear === 'cat') UI.filter.cat = '';
    if (c.dataset.clear === 'q') { UI.filter.q = ''; $('#q').value = ''; }
    UI.page = 0;
    renderAll();
  });

  /* 搜索 */
  let qtimer = 0;
  $('#q').addEventListener('input', e => {
    clearTimeout(qtimer);
    qtimer = setTimeout(() => {
      UI.filter.q = e.target.value.trim();
      UI.page = 0;
      renderAll();
    }, 140);
  });
  document.addEventListener('keydown', e => {
    if (e.key === '/' && !/input|textarea|select/i.test(document.activeElement.tagName)) {
      e.preventDefault();
      $('#q').focus();
    }
    if (e.key === 'Escape') {
      if (!$('#drawer').hidden) { closeDrawer(); return; }
      $$('dialog[open]').forEach(d => d.close());
    }
  });

  /* 列表交互 */
  $('#rows').addEventListener('click', e => {
    const pick = e.target.closest('[data-pick]');
    if (pick) {
      const k = pick.dataset.pick;
      if (UI.sel.has(k)) UI.sel.delete(k); else UI.sel.add(k);
      const row = pick.closest('.row');
      if (row) row.classList.toggle('sel', UI.sel.has(k));
      renderSelBar();
      const all = $('#all');
      const keys = pageKeys();
      all.checked = keys.length > 0 && keys.every(x => UI.sel.has(x));
      all.indeterminate = !all.checked && keys.some(x => UI.sel.has(x));
      return;
    }
    const open = e.target.closest('[data-open]');
    if (open) { openDrawer(open.dataset.open); return; }
    const act = e.target.closest('[data-act]');
    if (act) { rowAction(act.dataset.act, act.dataset.key, act); }
  });
  $('#all').addEventListener('change', e => {
    const keys = pageKeys();
    if (e.target.checked) keys.forEach(k => UI.sel.add(k)); else keys.forEach(k => UI.sel.delete(k));
    renderList();
  });
  $('#pager').addEventListener('click', e => {
    const b = e.target.closest('[data-page]');
    if (!b) return;
    UI.page = parseInt(b.dataset.page, 10);
    renderList();
    $('#rows').scrollTop = 0;
  });
  $('#pager').addEventListener('change', e => {
    if (e.target.id === 'pagesize') { UI.size = parseInt(e.target.value, 10) || 100; UI.page = 0; renderList(); }
  });
  $('#sort').addEventListener('change', e => { UI.sort = e.target.value; UI.page = 0; renderList(); });
  $('#viewseg').addEventListener('click', e => {
    const b = e.target.closest('[data-v]');
    if (!b) return;
    UI.view = b.dataset.v;
    $$('#viewseg button').forEach(x => x.classList.toggle('on', x.dataset.v === UI.view));
    renderList();
  });

  /* 批量 */
  $('#sel-clear').onclick = () => { UI.sel.clear(); renderList(); };
  $('#sel-tag').onclick = () => openTagDialog([...UI.sel], []);
  $('#sel-auto').onclick = () => batch('/api/autocat', { keys: [...UI.sel] });
  $('#sel-dl').onclick = () => batch('/api/download', { keys: [...UI.sel] });
  $('#sel-retry').onclick = () => batch('/api/status', { keys: [...UI.sel], status: 'pending' });
  $('#sel-done').onclick = () => batch('/api/status', { keys: [...UI.sel], status: 'done' });
  $('#sel-read').onclick = () => batch('/api/status', { keys: [...UI.sel], status: 'read' });
  $('#sel-missing').onclick = () => batch('/api/status', { keys: [...UI.sel], status: 'missing' });
  $('#sel-del').onclick = () => {
    if (!confirm(`从资源库删除选中的 ${UI.sel.size} 本？（不会删本地文件）`)) return;
    batch('/api/remove', { keys: [...UI.sel] }, () => UI.sel.clear());
  };

  /* 获取台 */
  $('#deck-run').onclick = async () => {
    try {
      const r = await api('/api/run', { max: 0, order: 'size', workers: S.config.workers || 3 });
      toast(r.msg);
    } catch (e) { toast(e.message, true); }
  };
  $('#deck-stop').onclick = async () => {
    try { const r = await api('/api/run/stop', {}); toast(r.msg); } catch (e) { toast(e.message, true); }
  };
  $('#deck-toggle').onclick = () => {
    const d = $('#deck');
    d.classList.toggle('open');
    $('#deck-toggle').textContent = d.classList.contains('open') ? '收起' : '展开';
  };

  /* 顶栏 */
  $('#btn-add').onclick = () => openAdd('search');
  $('#btn-read').onclick = openReadDialog;
  $('#btn-read-one').onclick = addReadOne;
  $('#btn-read-import').onclick = importRead;
  $('#read-author').addEventListener('keydown', e => {
    if (e.key === 'Enter') { e.preventDefault(); addReadOne(); }
  });
  $('#read-file').addEventListener('change', async e => {
    const f = e.target.files && e.target.files[0];
    if (!f) return;
    try {
      const text = await f.text();
      const old = $('#read-lines').value.trim();
      $('#read-lines').value = (old ? old + '\n' : '') + text;
      $('#readmsg').textContent = `已读取 ${f.name}，点「导入这些行」登记`;
    } catch (err) { $('#readmsg').textContent = '读文件失败：' + err.message; }
    e.target.value = '';
  });
  $('#edit-title').addEventListener('keydown', e => {
    if (e.key === 'Enter') { e.preventDefault(); saveEdit(); }
  });
  $('#btn-edit-save').onclick = saveEdit;
  $('#btn-settings').onclick = openSettings;
  $('#btn-cats').onclick = openCatManager;
  $('#btn-scan').onclick = async () => {
    const old = $('#btn-scan').textContent;
    $('#btn-scan').disabled = true;
    $('#btn-scan').textContent = '扫描中…';
    try {
      const r = await api('/api/library/scan', {});
      toast(r.msg);
      await refresh(true);
    } catch (e) { toast('扫描失败：' + e.message, true); }
    $('#btn-scan').disabled = false;
    $('#btn-scan').textContent = old;
  };

  /* 加书对话框 */
  $('#addtabs').addEventListener('click', e => {
    const b = e.target.closest('[data-t]');
    if (b) switchPane(b.dataset.t);
  });
  $('#btn-search').onclick = doSearch;
  $('#sq').addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); doSearch(); } });
  $('#results').addEventListener('change', e => {
    const cb = e.target.closest('[data-add]');
    if (!cb) return;
    if (cb.checked) UI.addSel.add(cb.dataset.add); else UI.addSel.delete(cb.dataset.add);
    $('#addcount').textContent = UI.addSel.size;
  });
  $('#results').addEventListener('click', e => {
    const res = e.target.closest('.res');
    if (!res || e.target.closest('input')) return;
    const cb = res.querySelector('input[type=checkbox]');
    cb.checked = !cb.checked;
    cb.dispatchEvent(new Event('change', { bubbles: true }));
  });
  $('#addcats').addEventListener('click', e => {
    const c = e.target.closest('[data-tag]');
    if (!c) return;
    const t = c.dataset.tag;
    if (UI.addCats.has(t)) UI.addCats.delete(t); else UI.addCats.add(t);
    renderCatPicker($('#addcats'), UI.addCats);
  });
  $('#btn-add-selected').onclick = addSelected;
  $('#btn-titles').onclick = async () => {
    const lines = $('#titles').value.trim();
    if (!lines) { toast('先填书名'); return; }
    try {
      const r = await api('/api/addtitles', { lines, cats: [...UI.addCats] });
      toast(r.msg);
      $('#dlg-add').close();
      $('#deck').classList.add('open');
      $('#deck-toggle').textContent = '收起';
    } catch (e) { toast(e.message, true); }
  };
  $('#btn-list').onclick = async () => {
    const url = $('#listurl').value.trim();
    if (!url) { toast('先填链接'); return; }
    try {
      const r = await api('/api/addbooklist', { url, cats: [...UI.addCats] });
      toast(r.msg);
      $('#dlg-add').close();
      $('#deck').classList.add('open');
      $('#deck-toggle').textContent = '收起';
    } catch (e) { toast(e.message, true); }
  };
  $('#btn-url').onclick = async () => {
    const url = $('#bookurl').value.trim();
    if (!url) return;
    const box = $('#urlresults');
    box.innerHTML = '<div class="hint">反查中…</div>';
    try {
      const r = await api('/api/addurl', { url });
      renderResults(box, r.books || [], r.msg || '没有结果');
      UI.addSel = new Set();
      $('#addcount').textContent = '0';
    } catch (e) { box.innerHTML = `<div class="hint">反查失败：${esc(e.message)}</div>`; }
  };
  $('#urlresults').addEventListener('click', e => {
    const res = e.target.closest('.res');
    if (!res || e.target.closest('input')) return;
    res.querySelector('input[type=checkbox]').click();
  });
  $('#urlresults').addEventListener('change', e => {
    const cb = e.target.closest('[data-add]');
    if (!cb) return;
    if (cb.checked) UI.addSel.add(cb.dataset.add); else UI.addSel.delete(cb.dataset.add);
    $('#addcount').textContent = UI.addSel.size;
  });

  /* 打标签 */
  $('#tagcats').addEventListener('click', e => {
    const c = e.target.closest('[data-tag]');
    if (!c) return;
    const t = c.dataset.tag;
    if (UI.tagCats.has(t)) UI.tagCats.delete(t); else UI.tagCats.add(t);
    renderCatPicker($('#tagcats'), UI.tagCats);
  });
  $('#btn-newtag').onclick = async () => {
    const t = $('#newtag').value.trim();
    if (!t.includes('/')) { toast('格式应为 组/类，如 人物/Tommy Wonder', true); return; }
    const db = JSON.parse(JSON.stringify(S.cats));
    const [g, c] = t.split('/');
    let grp = (db.groups || []).find(x => x.name === g);
    if (!grp) { grp = { name: g, color: '#a9542f', cats: [] }; db.groups.push(grp); }
    if (!grp.cats.includes(c)) grp.cats.push(c);
    try {
      await api('/api/cats', { db });
      await refresh(true);
      UI.cacheCats = null;
      renderCatPicker($('#tagcats'), UI.tagCats);
      $('#newtag').value = '';
      toast('已新建分类 ' + t);
    } catch (e) { toast(e.message, true); }
  };
  $('#btn-tag-ok').onclick = async () => {
    const mode = ($('input[name=tagmode]:checked') || {}).value || 'add';
    await batch('/api/assign', { keys: UI.tagKeys || [...UI.sel], cats: [...UI.tagCats], mode });
    $('#dlg-tag').close();
  };

  /* 设置 */
  $('#btn-save-set').onclick = async () => {
    const body = {
      download_dir: $('#set-dir').value.trim(),
      library_dirs: $('#set-libs').value.split('\n').map(x => x.trim()).filter(Boolean),
      workers: parseInt($('#set-workers').value, 10) || 3,
      domain: $('#set-domain').value.trim(),
      skip_existing: $('#set-skip').checked,
      validate_pdf: $('#set-validate').checked,
      organize: $('#set-organize').checked,
    };
    try {
      const r = await api('/api/config', body);
      S.config = r.config || S.config;
      toast(r.msg);
      $('#dlg-set').close();
    } catch (e) { $('#setmsg').textContent = '保存失败：' + e.message; }
  };
  $('#btn-export-links').onclick = () => { window.location.href = '/api/links.csv'; };
  $('#btn-export-list').onclick = () => { window.location.href = '/api/export.csv'; };

  /* 分类管理 */
  $('#catman').addEventListener('click', e => {
    if (!CATDRAFT) return;
    const dg = e.target.closest('[data-delgroup]');
    if (dg) { CATDRAFT.groups.splice(+dg.dataset.delgroup, 1); renderCatManager(); return; }
    const dc = e.target.closest('[data-delcat]');
    if (dc) {
      const [gi, ci] = dc.dataset.delcat.split(':').map(Number);
      CATDRAFT.groups[gi].cats.splice(ci, 1);
      renderCatManager();
      return;
    }
    const ac = e.target.closest('[data-addcat]');
    if (ac) {
      const gi = +ac.dataset.addcat;
      const inp = $(`[data-newcat="${gi}"]`);
      const v = (inp.value || '').trim();
      if (!v) return;
      if (!CATDRAFT.groups[gi].cats.includes(v)) CATDRAFT.groups[gi].cats.push(v);
      inp.value = '';
      renderCatManager();
    }
  });
  $('#btn-newgroup').onclick = () => {
    if (!CATDRAFT) CATDRAFT = { groups: JSON.parse(JSON.stringify(S.cats.groups || [])) };
    const v = $('#newgroup').value.trim();
    if (!v) return;
    if (CATDRAFT.groups.some(g => g.name === v)) { toast('组已存在', true); return; }
    CATDRAFT.groups.push({ name: v, color: '#3f5f7d', cats: [] });
    $('#newgroup').value = '';
    renderCatManager();
  };
  $('#btn-cats-save').onclick = async () => {
    if (!CATDRAFT) return;
    try {
      await api('/api/cats', { db: CATDRAFT });
      CATDRAFT = null;
      await refresh(true);
      UI.cacheCats = null;
      toast('分类已保存');
      $('#dlg-cats').close();
    } catch (e) { $('#catmsg').textContent = e.message; }
  };

  /* 抽屉 */
  $('#drawer').addEventListener('click', async e => {
    if (e.target.id === 'drawer-x') { closeDrawer(); return; }
    const rm = e.target.closest('[data-rmcat]');
    if (rm) {
      const key = $('#drawer').dataset.key;
      if (key) {
        await batch('/api/assign', { keys: [key], cats: [rm.dataset.rmcat], mode: 'remove' });
        openDrawer(key);
      }
      return;
    }
    const act = e.target.closest('[data-act]');
    if (!act) return;
    const key = act.dataset.key;
    if (act.dataset.act === 'copy-page') {
      if (!act.dataset.url) return;
      try { await navigator.clipboard.writeText(act.dataset.url); toast('链接已复制'); }
      catch (err) { toast('复制失败，请手动选择', true); }
      return;
    }
    if (act.dataset.act === 'tag-one') { openTagDialog([key], (S.items.find(x => x.key === key) || {}).cats || []); return; }
    await rowAction(act.dataset.act.replace('-one', '').replace('dl-force', 'dl'), key, act, true);
  });

  /* 分组视图滚动：sticky 头 */
}

/* —— 抽屉动作 */
async function rowAction(act, key, el, fromDrawer) {
  const it = S.items.find(x => x.key === key) || {};
  try {
    if (act === 'page') {
      if (it.url) window.open(it.url, '_blank', 'noopener');
      else toast('这本书没有书页链接，先用「补齐链接」', true);
      return;
    }
    if (act === 'more') { openDrawer(key); return; }
    if (act === 'edit') { openEditDialog(key); return; }
    if (act === 'read') { await batch('/api/status', { keys: [key], status: 'read' }); if (fromDrawer) closeDrawer(); return; }
    if (act === 'open') {
      const r = await api('/api/open', { key, path: it.path || it.have_path || '' });
      toast(r.msg);
      return;
    }
    if (act === 'dl') {
      const r = await api('/api/download', { keys: [key], force: !!fromDrawer });
      toast(r.msg);
      $('#deck').classList.add('open');
      $('#deck-toggle').textContent = '收起';
      return;
    }
    if (act === 'retry') { await batch('/api/status', { keys: [key], status: 'pending' }); if (fromDrawer) closeDrawer(); return; }
    if (act === 'missing') { await batch('/api/status', { keys: [key], status: 'missing' }); if (fromDrawer) closeDrawer(); return; }
    if (act === 'done') { await batch('/api/status', { keys: [key], status: 'done' }); if (fromDrawer) closeDrawer(); return; }
    if (act === 'del') {
      if (!confirm('从资源库删除这一本？')) return;
      await batch('/api/remove', { keys: [key] });
      if (fromDrawer) closeDrawer();
      return;
    }
  } catch (e) { toast(e.message, true); }
}

/* ---------------- 启动 ---------------- */
async function boot() {
  bind();
  await refresh();
  setInterval(poll, 1200);
}
boot().catch(e => {
  document.body.innerHTML = `<div class="empty" style="padding-top:120px"><b>界面加载失败</b>
    确认本地服务在运行：<code>python zlibui.py</code><br><small>${esc(e.message)}</small></div>`;
});


