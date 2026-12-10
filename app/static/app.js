/* Music Tag Editor - 前端应用逻辑 */
(() => {
  'use strict';

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  // 中文按拼音排序（浏览器 Intl 的 zh collation 即拼音），数字用自然序
  const zhCompare = (a, b) => String(a ?? '').localeCompare(String(b ?? ''), 'zh', { numeric: true, sensitivity: 'base' });
  const byName = (a, b) => zhCompare(a.name, b.name);

  const state = {
    path: '',
    files: [],
    selected: new Set(),
    current: null,
    tags: null,
    config: null,
    user: null,
    activeSources: [],
    filter: '',
    filters: { artist: '', album: '', cover: '', lyrics: '' },
    sort: { key: '', dir: 'asc' },
    page: 1,
    pageSize: 100,
    dirChildren: new Map(),   // 目录树：path -> 子目录列表（懒加载缓存）
    treeExpanded: new Set(),  // 展开的节点 path
    treeLoading: new Set(),   // 正在加载子目录的节点
    _renderKey: '',
    coverData: null,
    scrape: { results: [], selected: null, keyword: '', target: null },
  };
  let repairRunning = false; // 修复进行中禁止关闭弹窗，避免进度更新访问已移除的 DOM

  // 当前登录账号是否为管理员（普通用户不能整理归档、不能修改刮削源）
  const isAdmin = () => !!state.user && state.user.role === 'admin';

  /* ---------- 通用工具 ---------- */
  async function api(url, options = {}) {
    const opts = { ...options };
    if (opts.body && typeof opts.body !== 'string') {
      opts.headers = { 'Content-Type': 'application/json', ...(opts.headers || {}) };
      opts.body = JSON.stringify(opts.body);
    }
    const resp = await fetch(url, opts);
    const ctype = resp.headers.get('content-type') || '';
    let data;
    if (ctype.includes('application/json')) {
      data = await resp.json();
    } else {
      data = await resp.text();
    }
    if (!resp.ok) {
      const authPath = url.split('?')[0];
      if (resp.status === 401 && authPath !== '/api/auth/login' && authPath !== '/api/auth/logout') {
        location.href = '/login';
        return;
      }
      throw new Error((data && data.detail) || tr(`请求失败 (${resp.status})`, `Request failed (${resp.status})`));
    }
    return data;
  }

  function toast(msg, type = 'info') {
    const el = document.createElement('div');
    el.className = `toast ${type}`;
    el.textContent = msg;
    $('#toastRoot').appendChild(el);
    setTimeout(() => {
      el.style.opacity = '0';
      el.style.transform = 'translateX(12px)';
      setTimeout(() => el.remove(), 250);
    }, 3200);
  }

  function fmtDuration(sec) {
    if (!sec || sec <= 0) return '—';
    const m = Math.floor(sec / 60);
    const s = Math.floor(sec % 60);
    return `${m}:${String(s).padStart(2, '0')}`;
  }

  function fmtSize(n) {
    if (!n) return '—';
    if (n < 1024 * 1024) return `${(n / 1024).toFixed(0)} KB`;
    return `${(n / 1048576).toFixed(1)} MB`;
  }

  function setLoading(btn, loading, text) {
    if (!btn) return;
    if (loading) {
      btn.dataset.orig = btn.textContent;
      btn.textContent = text || tr('处理中…', 'Working…');
      btn.disabled = true;
    } else {
      btn.textContent = btn.dataset.orig || text || btn.textContent;
      btn.disabled = false;
      delete btn.dataset.orig;
    }
  }

  /* ---------- 主题 ---------- */
  function applyTheme(theme) {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem('mte-theme', theme);
  }
  applyTheme(localStorage.getItem('mte-theme') || 'light');
  $('#themeBtn').addEventListener('click', () => {
    applyTheme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark');
  });

  /* ---------- 语言 / 字段标签 ---------- */
  const LANGS = [
    { code: 'zh', name: '中文' },
    { code: 'en', name: 'English' },
  ];
  const FIELD_LABELS = {
    title:       { zh: '标题',       en: 'Title' },
    artist:      { zh: '艺术家',     en: 'Artist' },
    albumartist: { zh: '专辑艺术家', en: 'Album Artist' },
    album:       { zh: '专辑',       en: 'Album' },
    date:        { zh: '年份',       en: 'Year' },
    genre:       { zh: '流派',       en: 'Genre' },
    tracknumber: { zh: '曲目号',     en: 'Track' },
    tracktotal:  { zh: '曲目总数',   en: 'Tracks' },
    discnumber:  { zh: '碟号',       en: 'Disc' },
    disctotal:   { zh: '碟总数',     en: 'Discs' },
    composer:    { zh: '作曲',       en: 'Composer' },
    comment:     { zh: '评论',       en: 'Comment' },
    lyrics:      { zh: '歌词',       en: 'Lyrics' },
    cover:       { zh: '封面',       en: 'Cover' },
    format:      { zh: '格式',       en: 'Format' },
    filename:    { zh: '文件名',     en: 'Filename' },
    size:        { zh: '文件大小',   en: 'File Size' },
    duration:    { zh: '时长',       en: 'Duration' },
    bitrate:     { zh: '码率',       en: 'Bitrate' },
    samplerate:  { zh: '采样率',     en: 'Sample Rate' },
  };
  // 详情查看/编辑共用的可编辑标签字段（顺序即显示顺序），保证两视图布局一致
  const DETAIL_TAG_FIELDS = ['title', 'artist', 'albumartist', 'album', 'date', 'genre',
    'tracknumber', 'tracktotal', 'discnumber', 'disctotal', 'composer', 'comment'];
  let lang = LANGS.some(l => l.code === localStorage.getItem('mte-lang'))
    ? localStorage.getItem('mte-lang') : 'zh';
  document.documentElement.dataset.lang = lang;
  const fieldLabel = (f) => (FIELD_LABELS[f] && FIELD_LABELS[f][lang]) || f;
  const tr = (zh, en) => lang === 'zh' ? zh : en;

  // 主页面静态文案（对应 index.html 的 data-i18n / data-i18n-ph / data-i18n-title / data-i18n-field）
  const UI = {
    subtitle:       { zh: '自托管音乐元数据工作台', en: 'Self-hosted music metadata workspace' },
    scraperStatus:  { zh: '元数据刮削源状态', en: 'Metadata scraper sources' },
    detecting:      { zh: '正在检测数据源…', en: 'Detecting sources…' },
    toggleTheme:    { zh: '切换主题', en: 'Toggle theme' },
    settings:       { zh: '设置', en: 'Settings' },
    about:          { zh: '关于', en: 'About' },
    userManagement: { zh: '用户管理', en: 'User management' },
    logout:         { zh: '退出登录', en: 'Log out' },
    changePassword: { zh: '修改密码', en: 'Change password' },
    library:        { zh: '音乐库', en: 'Library' },
    refresh:        { zh: '刷新', en: 'Refresh' },
    loading:        { zh: '加载中…', en: 'Loading…' },
    scanning:       { zh: '正在扫描音乐文件…', en: 'Scanning music files…' },
    scanningHint:   { zh: '大目录首次扫描可能需要几十秒，请稍候', en: 'First scan of a large folder may take a while' },
    audioFiles:     { zh: '音频文件', en: 'Audio files' },
    selected:       { zh: '已选', en: 'Selected' },
    searchPlaceholder: { zh: '筛选标题、艺术家、专辑…', en: 'Filter title, artist, album…' },
    filterBtn:      { zh: '筛选', en: 'Filter' },
    advancedFilter: { zh: '高级筛选', en: 'Advanced Filters' },
    reset:          { zh: '重置', en: 'Reset' },
    artist:         { zh: '艺术家', en: 'Artist' },
    album:          { zh: '专辑', en: 'Album' },
    cover:          { zh: '封面', en: 'Cover' },
    lyrics:         { zh: '歌词', en: 'Lyrics' },
    all:            { zh: '全部', en: 'All' },
    allArtists:     { zh: '全部艺术家', en: 'All artists' },
    allAlbums:      { zh: '全部专辑', en: 'All albums' },
    none:           { zh: '无', en: 'None' },
    withCover:      { zh: '有封面', en: 'With cover' },
    noCover:        { zh: '无封面', en: 'No cover' },
    withLyrics:     { zh: '有歌词', en: 'With lyrics' },
    noLyrics:       { zh: '无歌词', en: 'No lyrics' },
    done:           { zh: '完成', en: 'Done' },
    batchEdit:      { zh: '批量编辑', en: 'Batch Edit' },
    smartRepair:    { zh: '智能修复', en: 'Smart Repair' },
    organize:       { zh: '整理归档', en: 'Organize' },
    scrapeLibrary:  { zh: '刮削曲库', en: 'Scrape Library' },
    colTitle:       { zh: '标题 / 文件', en: 'Title / File' },
    sortByName:     { zh: '按文件名排序', en: 'Sort by filename' },
    sortByArtist:   { zh: '按艺术家排序', en: 'Sort by artist' },
    sortByAlbum:    { zh: '按专辑排序', en: 'Sort by album' },
    sortAsc:        { zh: '升序', en: 'Ascending' },
    sortDesc:       { zh: '降序', en: 'Descending' },
    format:         { zh: '格式', en: 'Format' },
    tags:           { zh: '标签', en: 'Tags' },
    duration:       { zh: '时长', en: 'Duration' },
    emptyStart:     { zh: '选择左侧目录开始', en: 'Select a folder on the left to begin' },
    emptyHint:      { zh: '浏览音乐库中的文件夹，点击文件行在右侧查看标签，点击歌曲名称打开详情', en: 'Browse folders; click a row to view tags on the right, or click the song name for details' },
    selectTrack:    { zh: '选择一首歌曲以编辑标签', en: 'Select a track to edit its tags' },
    close:          { zh: '关闭', en: 'Close' },
    replaceCover:   { zh: '更换封面', en: 'Replace Cover' },
    fromUrl:        { zh: '从链接获取', en: 'From URL' },
    remove:         { zh: '移除', en: 'Remove' },
    fetchLyrics:    { zh: '刮削歌词', en: 'Fetch Lyrics' },
    lyricsPlaceholder: { zh: '支持 LRC 时间轴歌词…', en: 'LRC timestamped lyrics supported…' },
    moreOptions:    { zh: '更多', en: 'More' },
    saveTags:       { zh: '保存标签', en: 'Save Tags' },
    autoMatch:      { zh: '自动匹配', en: 'Auto Match' },
  };
  const uiText = (k) => (UI[k] && UI[k][lang]) || k;

  function applyStaticI18n() {
    // 普通文字
    $$('[data-i18n]').forEach(el => {
      const key = el.dataset.i18n;
      el.textContent = (UI[key] && UI[key][lang]) || el.textContent;
    });
    // placeholder
    $$('[data-i18n-ph]').forEach(el => {
      const key = el.dataset.i18nPh;
      el.placeholder = (UI[key] && UI[key][lang]) || el.placeholder;
    });
    // title 属性
    $$('[data-i18n-title]').forEach(el => {
      const key = el.dataset.i18nTitle;
      el.title = (UI[key] && UI[key][lang]) || el.title;
    });
    // 右侧字段标签：只显示当前语言
    $$('[data-i18n-field]').forEach(el => {
      const f = el.dataset.i18nField;
      const label = fieldLabel(f);
      // 歌词字段内含工具按钮，只替换第一个文本节点，保留按钮
      if (el.querySelector('.lyrics-tools')) {
        const btn = el.querySelector('.lyrics-tools');
        el.textContent = label + ' ';
        el.appendChild(btn);
      } else {
        el.textContent = label;
      }
    });
    document.documentElement.lang = lang === 'zh' ? 'zh-CN' : 'en';
    // 数据源状态与排序提示是动态内容，重新生成为当前语言
    updateSourceStatus();
    renderSortIndicators();
  }

  function applyLang(code) {
    lang = code;
    localStorage.setItem('mte-lang', code);
    document.documentElement.dataset.lang = code;
    applyStaticI18n();
    // 重绘依赖语言的动态视图（面包屑/目录/筛选选项/文件列表/编辑器信息）
    renderBreadcrumb();
    renderDirTree();
    populateFilterOptions();
    renderFiles();
    if (state.current && state.tags) selectFile(state.current);
  }

  /* ---------- 模态框 ---------- */
  function openModal(title, subtitle, bodyHtml, footHtml, opts = {}) {
    closeModal();
    const back = document.createElement('div');
    back.className = 'modal-backdrop';
    back.id = 'modalBackdrop';
    back.innerHTML = `
      <div class="modal ${opts.wide ? 'wide' : ''}">
        <div class="modal-head">
          <div><h2>${title}</h2>${subtitle ? `<p>${subtitle}</p>` : ''}</div>
          <button class="icon-btn" id="modalCloseBtn">×</button>
        </div>
        <div class="modal-body">${bodyHtml}</div>
        ${footHtml ? `<div class="modal-foot">${footHtml}</div>` : ''}
      </div>`;
    $('#modalRoot').appendChild(back);
    $('#modalCloseBtn').onclick = closeModal;
    back.addEventListener('click', (e) => { if (e.target === back && !repairRunning) closeModal(); });
    return back;
  }
  function closeModal() {
    const el = $('#modalBackdrop');
    if (el) el.remove();
  }
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && !repairRunning) closeModal(); });

  /* ---------- 初始化 ---------- */
  function updateSourceStatus() {
    const list = state.activeSources.length ? state.activeSources : (state.config?.sources || []);
    $('#sourceText').textContent = list.length
      ? list.map(s => sourceName(s)).join(' · ')
      : tr('未启用刮削源', 'No scraper sources enabled');
  }

  async function init() {
    applyStaticI18n();
    try {
      const me = await api('/api/auth/me');
      if (!me) return; // api() 已在未登录时跳转登录页
      state.user = me;
      $('#userTools').hidden = false;
      $('#userChip').textContent = me.username;
      $('#userBtn').hidden = me.role !== 'admin';
      // 整理归档仅管理员可用，普通用户禁用并给出提示
      $('#organizeBtn').title = isAdmin() ? '' : tr('需要管理员权限', 'Admin permission required');
    } catch (e) {
      return;
    }
    try {
      state.config = await api('/api/config');
      state.activeSources = state.config.sources || [];
    } catch (e) {
      state.activeSources = [];
    }
    try {
      const settings = await api('/api/settings');
      if (settings.sources) state.activeSources = settings.sources;
    } catch (e) { /* 使用默认值 */ }
    updateSourceStatus();
    await loadDir('');
  }

  async function loadDir(path) {
    try {
      const data = await api(`/api/browse?path=${encodeURIComponent(path || '')}`);
      state.path = data.current === '.' ? '' : data.current;
      // 树缓存：当前目录的子目录顺便写入，避免再请求一次
      state.dirChildren.set(state.path, data.dirs || []);
      // 展开从根到当前目录的路径，让当前目录在树中可见
      expandPathTo(state.path);
      renderBreadcrumb();
      renderDirTree();
      await loadFiles(state.path);
    } catch (e) {
      toast(e.message, 'error');
    }
  }

  function renderBreadcrumb() {
    const parts = state.path.split('/').filter(Boolean);
    let html = `<button data-path="">${uiText('library')}</button>`;
    let acc = '';
    parts.forEach((p) => {
      acc += (acc ? '/' : '') + p;
      html += `<span>›</span><button data-path="${esc(acc)}">${esc(p)}</button>`;
    });
    $('#breadcrumb').innerHTML = html;
    $$('#breadcrumb button').forEach(b => b.onclick = () => loadDir(b.dataset.path));
  }

  // 展开从根目录到指定路径的所有祖先节点
  function expandPathTo(path) {
    state.treeExpanded.add(''); // 根节点（音乐库）默认展开
    let acc = '';
    path.split('/').filter(Boolean).forEach(p => {
      acc = acc ? acc + '/' + p : p;
      state.treeExpanded.add(acc);
    });
  }

  // 懒加载某个节点的子目录（仅列目录，不扫文件）
  async function ensureDirChildren(path) {
    if (state.dirChildren.has(path) || state.treeLoading.has(path)) return;
    state.treeLoading.add(path);
    try {
      const data = await api(`/api/browse?path=${encodeURIComponent(path)}&dirs_only=1`);
      state.dirChildren.set(path, data.dirs || []);
    } catch (e) {
      state.dirChildren.set(path, []);
    } finally {
      state.treeLoading.delete(path);
    }
  }

  // 渲染目录树：从根开始，逐层展开已加载的子目录
  function renderDirTree() {
    const list = $('#dirList');
    const rootDirs = state.dirChildren.get('') || [];
    if (!rootDirs.length) {
      list.innerHTML = `<div class="empty-mini">${tr('（无子目录）', '(no subfolders)')}</div>`;
      return;
    }
    const node = (d, depth) => {
      const expanded = state.treeExpanded.has(d.path);
      const children = state.dirChildren.get(d.path);
      const hasChildren = children === undefined ? true : children.length > 0; // 未加载时先显示箭头
      const active = state.path === d.path ? ' active' : '';
      const arrow = hasChildren
        ? `<button type="button" class="tree-toggle ${expanded ? 'open' : ''}" data-toggle="${esc(d.path)}" aria-label="${tr('展开/折叠', 'Expand/collapse')}">
             <svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="2.5"><path d="m9 18 6-6-6-6"/></svg>
           </button>`
        : `<span class="tree-toggle-spacer"></span>`;
      let html = `<div class="tree-node">
        <div class="dir-item tree-item${active}" data-path="${esc(d.path)}" style="padding-left:${6 + depth * 15}px">
          ${arrow}
          <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"/></svg>
          <span>${esc(d.name)}</span>
        </div>`;
      if (expanded && children) {
        const sorted = [...children].sort(byName);
        html += `<div class="tree-children">${sorted.map(c => node(c, depth + 1)).join('')}</div>`;
      }
      html += `</div>`;
      return html;
    };
    list.innerHTML = [...rootDirs].sort(byName).map(d => node(d, 0)).join('');
    // 事件委托：整棵树只绑定一次
    $$('.dir-item', list).forEach(el => el.onclick = () => loadDir(el.dataset.path));
    $$('.tree-toggle', list).forEach(btn => btn.onclick = (e) => {
      e.stopPropagation();
      const p = btn.dataset.toggle;
      if (state.treeExpanded.has(p)) state.treeExpanded.delete(p);
      else state.treeExpanded.add(p);
      renderDirTree();
      if (state.treeExpanded.has(p)) {
        ensureDirChildren(p).then(renderDirTree);
      }
    });
  }

  // 扫描提示：超过 200ms 才显示，避免小目录快速加载时闪烁
  let scanLoadingTimer = null;
  function showScanLoading() {
    clearTimeout(scanLoadingTimer);
    scanLoadingTimer = setTimeout(() => { $('#scanOverlay').hidden = false; }, 200);
  }
  function hideScanLoading() {
    clearTimeout(scanLoadingTimer);
    $('#scanOverlay').hidden = true;
  }

  async function loadFiles(path, refresh = false) {
    showScanLoading();
    try {
      const data = await api(`/api/files?path=${encodeURIComponent(path || '')}&recursive=false${refresh ? '&refresh=1' : ''}`);
      state.files = data.files || [];
      state.selected.clear();
      populateFilterOptions();
      renderFiles();
    } catch (e) {
      toast(e.message, 'error');
    } finally {
      hideScanLoading();
    }
  }

  const FILTER_NONE = '__none__';

  function renderSortIndicators() {
    $$('.list-head [data-sort]').forEach(th => {
      const active = state.sort.key === th.dataset.sort;
      const ind = $('.sort-ind', th);
      if (ind) ind.textContent = active ? (state.sort.dir === 'asc' ? '↑' : '↓') : '';
      th.classList.toggle('sorted', active);
      const base = uiText(th.dataset.i18nTitle);
      th.title = active
        ? `${base}（${state.sort.dir === 'asc' ? uiText('sortAsc') : uiText('sortDesc')}）`
        : base;
    });
  }

  $$('.list-head [data-sort]').forEach(th => {
    th.onclick = () => {
      const key = th.dataset.sort;
      if (state.sort.key === key) {
        state.sort.dir = state.sort.dir === 'asc' ? 'desc' : 'asc';
      } else {
        state.sort.key = key;
        state.sort.dir = 'asc';
      }
      renderSortIndicators();
      renderFiles();
    };
  });

  function sortedFiles(files) {
    const { key, dir } = state.sort;
    const sign = dir === 'desc' ? -1 : 1;
    // 未指定排序字段时，默认按文件名拼音升序
    const sortKey = key || 'name';
    const cmp = key ? sign : 1;
    return [...files].sort((a, b) => {
      const av = String(a[sortKey] || '');
      const bv = String(b[sortKey] || '');
      if (!av && bv) return 1;
      if (av && !bv) return -1;
      if (!av && !bv) return 0;
      return zhCompare(av, bv) * cmp;
    });
  }

  function populateFilterOptions() {
    const artists = [...new Set(state.files.map(f => f.artist).filter(Boolean))].sort(zhCompare);
    const albums = [...new Set(state.files.map(f => f.album).filter(Boolean))].sort(zhCompare);
    const artistSel = $('#filterArtist');
    const currentArtist = artistSel.value;
    artistSel.innerHTML = `<option value="${FILTER_NONE}">${uiText('none')}</option>` +
      `<option value="">${uiText('allArtists')}</option>` +
      artists.map(v => `<option value="${esc(v)}">${esc(v)}</option>`).join('');
    if ([...artistSel.options].some(o => o.value === currentArtist)) artistSel.value = currentArtist;
    const albumSel = $('#filterAlbum');
    const currentAlbum = albumSel.value;
    albumSel.innerHTML = `<option value="${FILTER_NONE}">${uiText('none')}</option>` +
      `<option value="">${uiText('allAlbums')}</option>` +
      albums.map(v => `<option value="${esc(v)}">${esc(v)}</option>`).join('');
    if ([...albumSel.options].some(o => o.value === currentAlbum)) albumSel.value = currentAlbum;
  }

  function filterFiles() {
    const kw = state.filter.trim().toLowerCase();
    const f = state.filters;
    return sortedFiles(state.files.filter(file => {
      if (kw && ![file.title, file.artist, file.album, file.name, file.format]
        .some(v => String(v || '').toLowerCase().includes(kw))) return false;
      if (f.artist === FILTER_NONE) {
        if (file.artist) return false;
      } else if (f.artist && file.artist !== f.artist) return false;
      if (f.album === FILTER_NONE) {
        if (file.album) return false;
      } else if (f.album && file.album !== f.album) return false;
      if (f.cover === 'yes' && !file.has_cover) return false;
      if (f.cover === 'no' && file.has_cover) return false;
      if (f.lyrics === 'yes' && !file.has_lyrics) return false;
      if (f.lyrics === 'no' && file.has_lyrics) return false;
      return true;
    }));
  }

  function activeFilterCount() {
    return Object.values(state.filters).filter(Boolean).length;
  }

  function updateFilterUI(total) {
    const count = activeFilterCount();
    const badge = $('#filterCount');
    badge.textContent = count;
    badge.hidden = count === 0;
    $('#filterToggleBtn').classList.toggle('btn-primary', count > 0);
    $('#filterResultCount').textContent = tr(`显示 ${total} / ${state.files.length} 首`, `Showing ${total} / ${state.files.length}`);
  }

  // 缓存当前筛选+排序后的可见列表，避免每次勾选都重新排序 1300 条
  function visibleFiles() {
    if (!state._visible) state._visible = filterFiles();
    return state._visible;
  }

  function invalidateVisible() {
    state._visible = null;
  }

  function renderFiles() {
    const list = $('#fileList');
    const files = filterFiles();
    state._visible = files;
    $('#statFiles').textContent = state.files.length;
    updateSelectionStats();
    updateFilterUI(files.length);

    // 筛选/排序/切换目录时回到第 1 页；同一视图内勾选行保持当前页
    const viewKey = [state.path, state.filter, JSON.stringify(state.filters),
      state.sort.key, state.sort.dir].join('|');
    if (state._renderKey !== viewKey) { state._renderKey = viewKey; state.page = 1; }
    const pageSize = state.pageSize === 'all' ? Math.max(files.length, 1) : state.pageSize;
    const totalPages = Math.max(1, Math.ceil(files.length / pageSize));
    state.page = Math.min(Math.max(1, state.page), totalPages);
    const start = (state.page - 1) * pageSize;
    const pageFiles = files.slice(start, start + pageSize);

    if (!files.length) {
      $('#pagination').hidden = true;
      list.innerHTML = `<div class="empty-state"><div class="empty-icon">
        <svg viewBox="0 0 24 24" width="40" height="40" fill="none" stroke="currentColor" stroke-width="1.5"><path d="M9 18V5l12-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/></svg>
        </div><h3>${state.files.length ? tr('没有匹配的文件', 'No matching files') : tr('当前目录没有音频文件', 'No audio files in this folder')}</h3>
        <p>${state.files.length ? tr('试试调整筛选条件或关键词', 'Try adjusting the filters or keyword') : tr('支持 FLAC / MP3 / M4A / WAV / APE / DSD 等 20+ 格式', 'Supports 20+ formats including FLAC / MP3 / M4A / WAV / APE / DSD')}</p></div>`;
      return;
    }

    list.innerHTML = pageFiles.map(f => `
      <div class="file-row ${state.selected.has(f.path) ? 'selected' : ''} ${state.current === f.path ? 'active' : ''}" data-path="${esc(f.path)}">
        <span><input type="checkbox" class="row-check" ${state.selected.has(f.path) ? 'checked' : ''} /></span>
        <span class="thumb">${f.has_cover ? `<img loading="lazy" src="/api/cover?path=${encodeURIComponent(f.path)}" onerror="this.parentElement.textContent='♪'" />` : '♪'}</span>
        <span class="cell"><div class="cell-title"><button type="button" class="song-name" title="${tr('点击查看歌曲详情', 'Click to view track details')}">${esc(f.title || f.name)}</button></div><div class="cell-sub">${esc(f.name)}</div></span>
        <span class="cell cell-muted">${esc(f.artist || '—')}</span>
        <span class="cell cell-muted">${esc(f.album || '—')}</span>
        <span><span class="fmt">${esc(f.format)}</span></span>
        <span class="tag-badges" title="${uiText('cover')} / ${uiText('lyrics')}">
          <i class="tag-dot ${f.has_cover ? 'on' : ''}" title="${uiText('cover')}"></i>
          <i class="tag-dot ${f.has_lyrics ? 'on' : ''}" title="${uiText('lyrics')}"></i>
        </span>
        <span class="cell-muted">${fmtDuration(f.duration)}</span>
      </div>`).join('');

    // 事件委托：整个列表只绑定一次，避免 1300 行各绑 2 个监听器
    if (!list._delegated) {
      list._delegated = true;
      list.addEventListener('click', (e) => {
        const row = e.target.closest('.file-row');
        if (!row) return;
        if (e.target.classList.contains('row-check')) return;
        const path = row.dataset.path;
        selectFile(path);
        if (e.target.closest('.song-name')) openDetailModal(path);
      });
      list.addEventListener('change', (e) => {
        if (!e.target.classList.contains('row-check')) return;
        const row = e.target.closest('.file-row');
        if (!row) return;
        if (e.target.checked) state.selected.add(row.dataset.path);
        else state.selected.delete(row.dataset.path);
        row.classList.toggle('selected', e.target.checked);
        updateSelectionStats();
      });
    }
    renderPagination(files.length, totalPages, start, pageFiles.length);
  }

  function renderPagination(total, totalPages, start, shown) {
    const bar = $('#pagination');
    bar.hidden = total <= 0;
    $('#pageInfo').textContent = tr(
      `显示 ${start + 1}-${start + shown} / ${total} 首`,
      `Showing ${start + 1}-${start + shown} of ${total}`);
    $('#pageIndicator').textContent = `${state.page} / ${totalPages}`;
    $('#prevPage').disabled = state.page <= 1;
    $('#nextPage').disabled = state.page >= totalPages;
    $('#pageSize').value = String(state.pageSize);
  }

  $('#prevPage').onclick = () => {
    if (state.page <= 1) return;
    state.page -= 1; renderFiles(); $('#fileList').scrollTop = 0;
  };
  $('#nextPage').onclick = () => {
    state.page += 1; renderFiles(); $('#fileList').scrollTop = 0;
  };
  $('#pageSize').onchange = (e) => {
    state.pageSize = e.target.value === 'all' ? 'all' : Number(e.target.value);
    state.page = 1; renderFiles(); $('#fileList').scrollTop = 0;
  };

  function updateSelectionStats() {
    $('#statSelected').textContent = state.selected.size;
    const disabled = state.selected.size === 0;
    $('#batchEditBtn').disabled = disabled;
    $('#repairBtn').disabled = disabled;
    $('#organizeBtn').disabled = disabled || !isAdmin();
    // 全选状态只反映当前筛选后可见的文件（复用缓存，避免重复排序）
    const visible = visibleFiles();
    const visibleSelected = visible.filter(f => state.selected.has(f.path)).length;
    const box = $('#selectAll');
    box.checked = visible.length > 0 && visibleSelected === visible.length;
    box.indeterminate = visibleSelected > 0 && visibleSelected < visible.length;
  }

  $('#selectAll').onchange = (e) => {
    // 全选/取消全选只作用于当前筛选后可见的文件，筛选外已选的保持不变
    const visible = filterFiles();
    if (e.target.checked) visible.forEach(f => state.selected.add(f.path));
    else visible.forEach(f => state.selected.delete(f.path));
    renderFiles();
  };
  $('#filterInput').oninput = (e) => { state.filter = e.target.value; renderFiles(); };
  $('#refreshDirBtn').onclick = async () => {
    // 清空目录树缓存并重新展开到当前路径，使新增/删除的目录可见
    state.dirChildren.clear();
    state.treeExpanded.clear();
    expandPathTo(state.path);
    await loadDir(state.path);
    // 强制重扫文件列表：跳过目录快照，让外部工具修改的标签也能刷新
    await loadFiles(state.path, true);
  };

  /* ---------- 高级筛选 ---------- */
  const filterPopover = $('#filterPopover');
  $('#filterToggleBtn').onclick = (e) => {
    e.stopPropagation();
    filterPopover.hidden = !filterPopover.hidden;
  };
  $('#filterCloseBtn').onclick = () => { filterPopover.hidden = true; };
  $('#filterResetBtn').onclick = () => {
    state.filters = { artist: '', album: '', cover: '', lyrics: '' };
    $('#filterArtist').value = '';
    $('#filterAlbum').value = '';
    $('#filterCover').value = '';
    $('#filterLyrics').value = '';
    renderFiles();
  };
  [['#filterArtist', 'artist'], ['#filterAlbum', 'album'],
   ['#filterCover', 'cover'], ['#filterLyrics', 'lyrics']].forEach(([sel, key]) => {
    $(sel).onchange = (e) => { state.filters[key] = e.target.value; renderFiles(); };
  });
  document.addEventListener('click', (e) => {
    if (!filterPopover.hidden && !e.target.closest('.filter-wrap')) filterPopover.hidden = true;
  });

  /* ---------- 歌曲详情（详情 / 编辑同页切换） ---------- */
  async function openDetailModal(path) {
    try {
      const t = await api(`/api/tags?path=${encodeURIComponent(path)}`);
      renderDetailView(path, t);
    } catch (e) {
      toast(e.message, 'error');
    }
  }

  function renderDetailView(path, t) {
    // 与编辑视图共用 .form-grid + .field 结构，字段位置一一对应
    const cell = (label, value) => `<div class="field"><span>${esc(label)}</span><div class="field-value${value ? '' : ' is-empty'}">${esc(value || '—')}</div></div>`;
    const grid = DETAIL_TAG_FIELDS.map(f => cell(fieldLabel(f), t[f])).join('');

    const body = `
      <div class="detail-layout with-lyrics">
        <div class="detail-cover">
          ${t.cover ? `<img src="/api/cover?path=${encodeURIComponent(path)}&t=${Date.now()}" onerror="this.parentElement.textContent='${tr('封面加载失败', 'Cover failed to load')}'" />` : tr('暂无封面', 'No cover')}
        </div>
        <div class="form-grid detail-fields" style="grid-template-columns:1fr 1fr">${grid}</div>
        <div class="detail-lyrics-wrap">
          <h3>${fieldLabel('lyrics')}</h3>
          <div class="detail-lyrics ${t.lyrics ? '' : 'detail-empty'}">${t.lyrics ? esc(t.lyrics) : tr('暂无歌词，可使用「刮削歌词」获取', 'No lyrics yet — try the scrape function')}</div>
        </div>
      </div>`;
    openModal(tr('歌曲详情', 'Track Details'), path, body,
      `<button class="btn" id="detailClose">${tr('关闭', 'Close')}</button>
       <button class="btn" id="detailScrape">${tr('刮削匹配', 'Scrape')}</button>
       <button class="btn btn-primary" id="detailEdit">${tr('编辑标签', 'Edit Tags')}</button>`, { wide: true });
    $('#detailClose').onclick = closeModal;
    $('#detailEdit').onclick = () => renderDetailEdit(path, t);
    $('#detailScrape').onclick = () => { closeModal(); openScrapeModal(path); };
  }

  function renderDetailEdit(path, t) {
    const grid = DETAIL_TAG_FIELDS.map(f => `
      <label class="field"><span>${fieldLabel(f)}</span><input data-detail-field="${f}" value="${esc(t[f] || '')}" /></label>`).join('');

    const body = `
      <div class="detail-layout with-lyrics">
        <div class="detail-cover-col">
          <div class="detail-cover" id="detailEditCover">
            ${t.cover ? `<img src="/api/cover?path=${encodeURIComponent(path)}&t=${Date.now()}" />` : tr('暂无封面', 'No cover')}
          </div>
          <div class="cover-actions">
            <label class="btn btn-xs">${tr('更换封面', 'Replace Cover')}<input type="file" id="detailCoverFile" accept="image/*" hidden /></label>
            <button class="btn btn-xs btn-danger" id="detailRemoveCover">${tr('移除封面', 'Remove Cover')}</button>
          </div>
        </div>
        <div class="form-grid" style="grid-template-columns:1fr 1fr">${grid}</div>
        <div class="detail-lyrics-wrap">
          <h3>${fieldLabel('lyrics')}</h3>
          <textarea id="detailEditLyrics" class="detail-lyrics" rows="8" placeholder="${tr('支持 LRC 时间轴歌词…', 'LRC timestamped lyrics supported…')}">${esc(t.lyrics || '')}</textarea>
        </div>
      </div>`;
    openModal(tr('编辑标签', 'Edit Tags'), path, body,
      `<button class="btn" id="detailEditCancel">${tr('取消', 'Cancel')}</button>
       <button class="btn btn-primary" id="detailEditSave">${tr('保存标签', 'Save Tags')}</button>`, { wide: true });

    let newCover = null;
    let removeCover = false;

    $('#detailEditCover').querySelector('img')?.addEventListener('error', (e) => {
      e.target.parentElement.textContent = tr('封面加载失败', 'Cover failed to load');
    });
    $('#detailCoverFile').onchange = (e) => {
      const file = e.target.files[0];
      if (!file) return;
      const reader = new FileReader();
      reader.onload = () => {
        newCover = reader.result;
        removeCover = false;
        $('#detailEditCover').innerHTML = `<img src="${reader.result}" />`;
      };
      reader.readAsDataURL(file);
    };
    $('#detailRemoveCover').onclick = () => {
      newCover = null;
      removeCover = true;
      $('#detailEditCover').textContent = tr('暂无封面（保存后移除）', 'No cover (removed on save)');
    };
    $('#detailEditCancel').onclick = () => renderDetailView(path, t);

    $('#detailEditSave').onclick = async () => {
      const btn = $('#detailEditSave');
      setLoading(btn, true, tr('保存中…', 'Saving…'));
      try {
        const tags = {};
        $$('[data-detail-field]').forEach(el => { tags[el.dataset.detailField] = el.value.trim(); });
        tags.lyrics = $('#detailEditLyrics').value;
        const payload = { path, tags, remove_cover: removeCover };
        if (newCover) payload.cover_data = newCover;
        const updated = await api('/api/tags', { method: 'POST', body: payload });
        toast(tr('标签已保存', 'Tags saved'), 'success');
        await loadFiles(state.path);
        // 回到详情视图，展示保存后的最新标签
        renderDetailView(path, updated);
      } catch (e) {
        toast(e.message, 'error');
        setLoading(btn, false);
      }
    };
  }

  /* ---------- 编辑器 ---------- */
  const FIELDS = ['title', 'artist', 'albumartist', 'album', 'date', 'genre',
    'tracknumber', 'tracktotal', 'discnumber', 'disctotal', 'composer', 'comment', 'lyrics'];

  async function selectFile(path) {
    try {
      const tags = await api(`/api/tags?path=${encodeURIComponent(path)}`);
      state.current = path;
      state.tags = tags;
      state.coverData = null;
      FIELDS.forEach(f => { const el = $(`#f_${f}`); if (el) el.value = tags[f] || ''; });
      $('#editorTitle').textContent = tags.title || tags.filename;
      $('#editorSub').textContent = `${tags.artist || tr('未知艺术家', 'Unknown artist')} · ${tags.album || tr('未知专辑', 'Unknown album')}`;
      const cover = $('#coverFrame');
      cover.innerHTML = tags.cover
        ? `<img src="/api/cover?path=${encodeURIComponent(path)}&t=${Date.now()}" onerror="this.parentElement.textContent='${tr('封面加载失败', 'Cover failed to load')}'" />`
        : `<div class="cover-placeholder">${uiText('noCover')}</div>`;
      $('#metaInfo').innerHTML = `
        <span>${fieldLabel('filename')} <b>${esc(tags.filename)}</b></span>
        <span>${fieldLabel('format')} <b>${(tags.format || '').toUpperCase()}</b></span>
        <span>${fieldLabel('size')} <b>${fmtSize(tags.size)}</b></span>
        <span>${fieldLabel('duration')} <b>${fmtDuration(tags.duration)}</b></span>
        <span>${fieldLabel('bitrate')} <b>${tags.bitrate ? Math.round(tags.bitrate / 1000) + ' kbps' : '—'}</b></span>
        <span>${fieldLabel('samplerate')} <b>${tags.samplerate ? (tags.samplerate / 1000).toFixed(1) + ' kHz' : '—'}</b></span>`;
      $('#editorEmpty').hidden = true;
      $('#editorBody').hidden = false;
      $('#editorActions').hidden = false;
      $('#editor').classList.add('open');
      renderFiles();
    } catch (e) {
      toast(e.message, 'error');
    }
  }

  $('#closeEditorBtn').onclick = () => {
    $('#editorBody').hidden = true;
    $('#editorActions').hidden = true;
    $('#editorEmpty').hidden = false;
    state.current = null;
    state.tags = null;
    $('#editor').classList.remove('open');
    renderFiles();
  };

  function collectTags() {
    const out = {};
    FIELDS.forEach(f => {
      const el = $(`#f_${f}`);
      if (el) out[f] = el.value.trim();
    });
    return out;
  }

  $('#saveTagsBtn').onclick = async () => {
    if (!state.current) return;
    const btn = $('#saveTagsBtn');
    setLoading(btn, true, tr('保存中…', 'Saving…'));
    try {
      const payload = {
        path: state.current,
        tags: collectTags(),
        remove_cover: false,
      };
      if (state.coverData) payload.cover_data = state.coverData;
      const result = await api('/api/tags', { method: 'POST', body: payload });
      state.coverData = null;
      toast(tr('标签已保存', 'Tags saved'), 'success');
      await selectFile(state.current);
      await loadFiles(state.path);
    } catch (e) {
      toast(e.message, 'error');
    } finally {
      setLoading(btn, false);
    }
  };

  $('#coverFileInput').onchange = (e) => {
    const file = e.target.files[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      state.coverData = reader.result;
      $('#coverFrame').innerHTML = `<img src="${reader.result}" />`;
      toast(tr('封面已选择，点击「保存标签」生效', 'Cover selected — click "Save Tags" to apply'));
    };
    reader.readAsDataURL(file);
  };

  $('#coverUrlBtn').onclick = () => {
    openModal(tr('从链接获取封面', 'Fetch Cover from URL'), tr('输入图片 URL，保存标签时将自动下载并嵌入', 'Enter an image URL; it will be downloaded and embedded when saving'), `
      <label class="field"><span>${tr('图片地址', 'Image URL')}</span><input id="coverUrlInput" placeholder="https://…" /></label>`,
      `<button class="btn" id="modalCancel">${tr('取消', 'Cancel')}</button><button class="btn btn-primary" id="coverUrlOk">${tr('获取', 'Fetch')}</button>`);
    $('#modalCancel').onclick = closeModal;
    $('#coverUrlOk').onclick = async () => {
      const url = $('#coverUrlInput').value.trim();
      if (!url) return;
      try {
        const resp = await fetch(`/api/proxy-image?url=${encodeURIComponent(url)}`);
        if (!resp.ok) throw new Error(tr('下载失败', 'Download failed'));
        const blob = await resp.blob();
        const reader = new FileReader();
        reader.onload = () => {
          state.coverData = reader.result;
          $('#coverFrame').innerHTML = `<img src="${reader.result}" />`;
          closeModal();
          toast(tr('封面已载入，点击「保存标签」生效', 'Cover loaded — click "Save Tags" to apply'), 'success');
        };
        reader.readAsDataURL(blob);
      } catch (e) { toast(e.message, 'error'); }
    };
  };

  $('#removeCoverBtn').onclick = async () => {
    if (!state.current) return;
    try {
      await api('/api/tags', {
        method: 'POST',
        body: { path: state.current, tags: {}, remove_cover: true },
      });
      toast(tr('封面已移除', 'Cover removed'), 'success');
      await selectFile(state.current);
      await loadFiles(state.path);
    } catch (e) { toast(e.message, 'error'); }
  };

  /* ---------- 刮削匹配 ---------- */
  function sourceName(s) {
    const names = {
      netease: { zh: '网易云', en: 'NetEase' }, qq: { zh: 'QQ音乐', en: 'QQ Music' },
      kugou: { zh: '酷狗', en: 'Kugou' }, kuwo: { zh: '酷我', en: 'Kuwo' },
    };
    return (names[s] && names[s][lang]) || s;
  }

  function renderScrapeResults() {
    const box = $('#scrapeResults');
    if (!box) return;
    if (!state.scrape.results.length) {
      box.innerHTML = `<div class="empty-mini">${tr('没有找到匹配结果，试试其他关键词', 'No matches found — try another keyword')}</div>`;
      return;
    }
    box.innerHTML = state.scrape.results.map((t, i) => `
      <div class="result-card ${state.scrape.selected === i ? 'selected' : ''}" data-i="${i}">
        ${t.cover_url ? `<img class="result-cover" src="/api/proxy-image?url=${encodeURIComponent(t.cover_url)}" onerror="this.style.visibility='hidden'" />` : '<div class="result-cover"></div>'}
        <div class="result-info">
          <h4>${esc(t.title)} <span style="font-weight:400;color:var(--text-muted)">— ${esc(t.artist)}</span></h4>
          <p>${fieldLabel('album')}：${esc(t.album || tr('未知', 'Unknown'))} ${t.year ? '· ' + esc(t.year) : ''} ${t.duration ? '· ' + fmtDuration(t.duration) : ''}</p>
          <div class="result-tags">
            <span class="mini-tag src">${sourceName(t.source)}</span>
            ${t.lyrics ? `<span class="mini-tag ok">${tr('含歌词', 'Lyrics')}</span>` : ''}
            ${t.cover_url ? `<span class="mini-tag ok">${tr('含封面', 'Cover')}</span>` : ''}
          </div>
        </div>
        <button class="btn btn-sm result-apply" data-i="${i}">${tr('应用', 'Apply')}</button>
      </div>`).join('');
    $$('.result-card', box).forEach(card => {
      card.onclick = (e) => {
        if (e.target.classList.contains('result-apply')) return;
        state.scrape.selected = Number(card.dataset.i);
        renderScrapeResults();
      };
    });
    $$('.result-apply', box).forEach(btn => {
      btn.onclick = () => applyScrapeResult(state.scrape.results[Number(btn.dataset.i)], btn);
    });
  }

  async function doScrapeSearch(keyword, path = null) {
    const btn = $('#scrapeSearchBtn');
    if (btn) setLoading(btn, true, tr('搜索中…', 'Searching…'));
    try {
      let data;
      if (path) {
        data = await api('/api/scrape/match', {
          method: 'POST', body: { path, keyword, limit: 20, sources: state.activeSources },
        });
        state.scrape.results = data.results || [];
      } else {
        data = await api('/api/scrape/search', {
          method: 'POST', body: { keyword, limit: 20, sources: state.activeSources },
        });
        state.scrape.results = data.merged || [];
      }
      state.scrape.keyword = keyword;
      renderScrapeResults();
    } catch (e) {
      toast(e.message, 'error');
    } finally {
      if (btn) setLoading(btn, false);
    }
  }

  async function openScrapeModal(path = null, presetKeyword = '') {
    // 固定本次刮削的目标文件，确保「搜索」与「应用」指向同一个文件
    state.scrape.target = path || state.current;
    const target = state.scrape.target;
    let keyword = presetKeyword;
    if (!keyword && target) {
      const f = state.files.find(x => x.path === target);
      keyword = f ? `${f.artist || ''} ${f.title || f.name}`.trim() : target.split('/').pop();
    }
    const body = `
      <div class="search-row">
        <input id="scrapeKeyword" placeholder="${tr('输入歌曲名 / 艺术家，例如：周杰伦 发如雪', 'Enter title / artist, e.g. Jay Chou')}" value="${esc(keyword)}" />
        <button class="btn btn-primary" id="scrapeSearchBtn">${tr('搜索', 'Search')}</button>
      </div>
      <div class="hint" style="margin-bottom:10px">${tr('并发查询网易云 / QQ音乐 / 酷狗 / 酷我，自动去重并按完整度排序；应用时将多渠道兜底补全歌词与封面。', 'Queries NetEase / QQ / Kugou / Kuwo in parallel, deduplicates and sorts by completeness, then fills missing lyrics and covers from multiple sources.')}</div>
      <div class="result-list" id="scrapeResults"><div class="empty-mini">${tr('输入关键词开始搜索', 'Enter a keyword to search')}</div></div>`;
    openModal(tr('刮削曲库元数据', 'Scrape Metadata'), target ? `${tr('目标文件', 'Target')}：${target}` : tr('多源音乐元数据搜索', 'Multi-source metadata search'), body,
      `<button class="btn" id="modalCancel">${tr('关闭', 'Close')}</button>`, { wide: true });
    $('#modalCancel').onclick = closeModal;
    $('#scrapeSearchBtn').onclick = () => doScrapeSearch($('#scrapeKeyword').value.trim(), target);
    $('#scrapeKeyword').onkeydown = (e) => { if (e.key === 'Enter') $('#scrapeSearchBtn').click(); };
    if (keyword) await doScrapeSearch(keyword, target);
  }

  async function applyScrapeResult(track, btn = null) {
    const target = state.scrape.target || state.current;
    if (!target) { toast(tr('请先打开一个音乐文件', 'Open a track first'), 'error'); return; }
    if (btn) setLoading(btn, true, tr('应用中…', 'Applying…'));
    try {
      const result = await api('/api/scrape/apply', {
        method: 'POST',
        body: {
          path: target,
          track,
          fetch_lyrics: true,
          fetch_cover: true,
          write: true,
        },
      });
      toast(tr(`已写入「${result.title || track.title}」 → ${target.split('/').pop()}`, `Applied "${result.title || track.title}" → ${target.split('/').pop()}`), 'success');
      closeModal();
      await selectFile(target);
      await loadFiles(state.path);
    } catch (e) {
      toast(e.message, 'error');
      if (btn) setLoading(btn, false);
    }
  }

  $('#scrapeBtn').onclick = () => openScrapeModal();
  $('#autoMatchBtn').onclick = () => { if (state.current) openScrapeModal(state.current); };
  $('#fetchLyricsBtn').onclick = async () => {
    if (!state.current) return;
    const btn = $('#fetchLyricsBtn');
    setLoading(btn, true, tr('刮削中…', 'Scraping…'));
    try {
      const f = state.files.find(x => x.path === state.current);
      const keyword = `${collectTags().artist || f?.artist || ''} ${collectTags().title || f?.title || ''}`.trim();
      const match = await api('/api/scrape/match', {
        method: 'POST', body: { path: state.current, keyword, limit: 5 },
      });
      if (!match.results.length) { toast(tr('未找到歌词匹配', 'No lyrics match found'), 'error'); return; }
      const result = await api('/api/scrape/apply', {
        method: 'POST',
        body: {
          path: state.current, track: match.results[0],
          fetch_lyrics: true, fetch_cover: false,
          fields: ['lyrics'], write: false,
        },
      });
      if (result.lyrics) {
        $('#f_lyrics').value = result.lyrics;
        toast(tr('歌词已载入，点击「保存标签」写入文件', 'Lyrics loaded — click "Save Tags" to write'), 'success');
      } else {
        toast(tr('该来源未提供歌词', 'This source provided no lyrics'), 'error');
      }
    } catch (e) {
      toast(e.message, 'error');
    } finally {
      setLoading(btn, false);
    }
  };

  /* ---------- 批量编辑 ---------- */
  $('#batchEditBtn').onclick = () => {
    const body = `
      <div class="form-section">
        <h3>${tr('要写入的字段（留空则跳过）', 'Fields to write (leave blank to skip)')}</h3>
        <div class="form-grid">
          ${['artist', 'albumartist', 'album', 'date', 'genre', 'composer'].map(f => `
            <label class="field"><span>${fieldLabel(f)}</span><input data-batch="${f}" /></label>`).join('')}
        </div>
      </div>
      <div class="form-section">
        <h3>${tr('写入方式', 'Write mode')}</h3>
        <label class="field full"><span>${tr('选项', 'Options')}</span>
          <select id="batchMode">
            <option value="fill" selected>${tr('仅填充空字段', 'Only fill empty fields')}</option>
            <option value="overwrite">${tr('覆盖已有值', 'Overwrite existing values')}</option>
          </select>
        </label>
        <div class="hint" style="margin-top:8px">${tr('仅填充空字段：保留已有标签；覆盖已有值：用上方填写的内容替换。', 'Fill empty only keeps existing tags; overwrite replaces them with the values above.')}</div>
      </div>
      <div class="hint">${tr('已选择', 'Selected')} ${state.selected.size} ${tr('个文件', 'files')}：${[...state.selected].slice(0, 4).map(f => `<span class="file-pill">${esc(f.split('/').pop())}</span>`).join('')}${state.selected.size > 4 ? `… ${tr('等', 'and')} ${state.selected.size}` : ''}</div>`;
    openModal(tr('批量编辑标签', 'Batch Edit Tags'), tr('一次性更新多首歌曲的共同字段', 'Update common fields across multiple tracks at once'), body,
      `<button class="btn" id="modalCancel">${tr('取消', 'Cancel')}</button><button class="btn btn-primary" id="batchOk">${tr('应用', 'Apply')}</button>`);
    $('#modalCancel').onclick = closeModal;
    $('#batchOk').onclick = async () => {
      const tags = {};
      $$('[data-batch]').forEach(el => { if (el.value.trim()) tags[el.dataset.batch] = el.value.trim(); });
      if (!Object.keys(tags).length) { toast(tr('请至少填写一个字段', 'Fill in at least one field'), 'error'); return; }
      const btn = $('#batchOk');
      setLoading(btn, true, tr('处理中…', 'Processing…'));
      try {
        const result = await api('/api/tags/batch', {
          method: 'POST',
          body: { files: [...state.selected], tags, merge: $('#batchMode').value === 'fill' },
        });
        toast(tr(`批量更新完成：${result.updated} 个成功${result.failed.length ? `，${result.failed.length} 个失败` : ''}`, `Batch update: ${result.updated} succeeded${result.failed.length ? `, ${result.failed.length} failed` : ''}`), 'success');
        closeModal();
        await loadFiles(state.path);
        if (state.current) await selectFile(state.current);
      } catch (e) { toast(e.message, 'error'); setLoading(btn, false); }
    };
  };

  /* ---------- 智能修复 ---------- */
  $('#repairBtn').onclick = () => {
    const fields = ['title', 'artist', 'album', 'date', 'genre', 'lyrics', 'cover'];
    const labels = Object.fromEntries(fields.map(f => [f, fieldLabel(f)]));
    const storeKey = 'mte-repair-fields';
    const modeKey = 'mte-repair-media-mode';
    let lastFields = ['title', 'artist', 'album', 'date'];
    try {
      const saved = JSON.parse(localStorage.getItem(storeKey) || 'null');
      if (Array.isArray(saved)) {
        const valid = saved.filter(f => fields.includes(f));
        if (valid.length) lastFields = valid;
      }
    } catch (e) { /* 忽略损坏的本地记录 */ }
    const lastMode = localStorage.getItem(modeKey) === 'overwrite' ? 'overwrite' : 'fill';
    const body = `
      <div class="hint" style="margin-bottom:12px">${tr('对选中的', 'For the selected')} <b>${state.selected.size}</b> ${tr('个文件，检测缺失字段并从多源曲库自动补全。文字字段只补全空缺；歌词和封面可配置是否覆盖。', 'files, detect missing fields and auto-fill from multiple sources. Text fields fill gaps only; lyrics and cover can be set to overwrite.')}</div>
      <div class="form-section"><h3>${tr('要修复的字段', 'Fields to repair')}</h3>
        <div class="check-grid">${fields.map(f => `<label class="check-item"><input type="checkbox" data-repair="${f}" ${lastFields.includes(f) ? 'checked' : ''} /> ${labels[f]}</label>`).join('')}</div>
      </div>
      <div class="form-section">
        <h3>${tr('歌词 / 封面处理', 'Lyrics / Cover handling')}</h3>
        <label class="field full"><span>${tr('已有歌词或封面时', 'When lyrics or cover already exist')}</span>
          <select id="repairMediaMode">
            <option value="fill" ${lastMode === 'fill' ? 'selected' : ''}>${tr('保留已有（仅补全空缺）', 'Keep existing (fill gaps only)')}</option>
            <option value="overwrite" ${lastMode === 'overwrite' ? 'selected' : ''}>${tr('用刮削结果覆盖已有', 'Overwrite with scraped results')}</option>
          </select>
        </label>
        <div class="hint" style="margin-top:8px">${tr('此选项仅影响歌词和封面；标题、艺术家等文字字段始终只补全空缺。', 'This option affects only lyrics and cover; text fields such as title and artist always fill gaps only.')}</div>
      </div>
      <div class="repair-progress" id="repairProgress" hidden>
        <div class="repair-progress-head">
          <strong id="repairProgressText">${tr('准备中…', 'Preparing…')}</strong>
          <span class="repair-progress-pct" id="repairProgressPct">0%</span>
        </div>
        <div class="progress-track"><div class="progress-fill" id="repairProgressFill"></div></div>
        <div class="repair-stats">
          <span>${tr('总数', 'Total')} <b id="repairTotal">0</b></span>
          <span>${tr('已处理', 'Processed')} <b id="repairDone">0</b></span>
          <span class="fixed">${tr('已修复', 'Repaired')} <b id="repairFixed">0</b></span>
        </div>
      </div>`;
    openModal(tr('智能修复元数据', 'Smart Repair'), tr('多渠道兜底补全缺失标签', 'Fill missing tags with multi-source fallback'), body,
      `<button class="btn" id="modalCancel">${tr('取消', 'Cancel')}</button><button class="btn btn-primary" id="repairOk">${tr('开始修复', 'Start Repair')}</button>`);
    $('#modalCancel').onclick = closeModal;
    $('#repairOk').onclick = async () => {
      const selectedFields = $$('[data-repair]:checked').map(el => el.dataset.repair);
      if (!selectedFields.length) { toast(tr('请选择要修复的字段', 'Select at least one field'), 'error'); return; }
      const overwriteMedia = $('#repairMediaMode').value === 'overwrite';
      try {
        localStorage.setItem(storeKey, JSON.stringify(selectedFields));
        localStorage.setItem(modeKey, overwriteMedia ? 'overwrite' : 'fill');
      } catch (e) { /* 忽略 */ }
      const files = [...state.selected];
      if (!files.length) { toast(tr('请先选择文件', 'Select files first'), 'error'); return; }

      const btn = $('#repairOk');
      const cancelBtn = $('#modalCancel');
      const closeBtn = $('#modalCloseBtn');
      const total = files.length;
      let done = 0, fixed = 0;

      // 进入进度态：锁定配置与关闭入口
      repairRunning = true;
      if (closeBtn) closeBtn.hidden = true;
      btn.disabled = true;
      btn.textContent = tr('修复中…', 'Repairing…');
      cancelBtn.disabled = true;
      $$('[data-repair]').forEach(el => el.disabled = true);
      $('#repairMediaMode').disabled = true;
      $('#repairProgress').hidden = false;
      $('#repairTotal').textContent = total;

      const paint = () => {
        const fill = $('#repairProgressFill');
        if (!fill) return; // 弹窗意外关闭时安全退出
        const pct = total ? Math.round(done / total * 100) : 0;
        fill.style.width = pct + '%';
        $('#repairProgressPct').textContent = pct + '%';
        $('#repairProgressText').textContent = tr(`正在修复 ${done} / ${total}`, `Repairing ${done} / ${total}`);
        $('#repairDone').textContent = done;
        $('#repairFixed').textContent = fixed;
      };
      paint();

      // 逐文件处理：后端逐首刮削，完成后仅刷新进度统计（不再逐条输出文件日志）
      for (const file of files) {
        let status = 'error';
        try {
          const r = await api('/api/repair', {
            method: 'POST',
            body: { files: [file], fields: selectedFields, write: true, sources: state.activeSources, overwrite_media: overwriteMedia },
          });
          const item = r.results && r.results[0];
          if (item) status = item.status || 'error';
        } catch (e) { status = 'error'; }
        done++;
        if (status === 'repaired') fixed++;
        paint();
      }

      // 完成态
      repairRunning = false;
      if (closeBtn) closeBtn.hidden = false;
      const text = $('#repairProgressText');
      if (text) text.textContent = tr('修复完成', 'Repair complete');
      btn.disabled = false;
      btn.textContent = tr('完成', 'Done');
      cancelBtn.disabled = false;
      btn.onclick = async () => {
        closeModal();
        await loadFiles(state.path);
        if (state.current) await selectFile(state.current);
      };
      toast(tr(`修复完成：${fixed} / ${total} 个文件已更新`, `Repair complete: ${fixed} / ${total} files updated`), 'success');
    };
  };

  /* ---------- 整理归档 ---------- */
  function organizePreviewHtml(results) {
    const groups = new Map();
    const errors = [];
    for (const r of results) {
      if (r.error) { errors.push(r); continue; }
      const parts = String(r.target || '').split('/');
      const dir = parts.length > 1 ? parts.slice(0, -1).join('/') : '';
      const name = parts[parts.length - 1] || r.target || '';
      if (!groups.has(dir)) groups.set(dir, []);
      groups.get(dir).push({ name, source: r.source || '' });
    }
    const total = [...groups.values()].reduce((n, a) => n + a.length, 0);
    const folderSvg = '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg>';
    const tree = [...groups].map(([dir, items]) => `
      <div class="org-dir">
        <div class="org-dir-head">
          <span class="org-dir-icon">${folderSvg}</span>
          <span class="org-dir-path">${esc(dir || tr('（音乐库根目录）', '(Library root)'))}/</span>
          <span class="org-dir-count">${items.length} ${tr('首', 'files')}</span>
        </div>
        ${items.map(it => `<div class="org-file">
          <span class="org-file-target">${esc(it.name)}</span>
          <span class="org-file-source">← ${esc(it.source)}</span>
        </div>`).join('')}
      </div>`).join('');
    const summary = lang === 'zh'
      ? `共 <b>${total}</b> 个文件 → <b>${groups.size}</b> 个目录`
      : `<b>${total}</b> files → <b>${groups.size}</b> directories`;
    const errHtml = errors.length
      ? `<div class="org-errors">${errors.map(e => `<div class="org-error">${esc(e.source)}: ${esc(e.error)}</div>`).join('')}</div>` : '';
    return `
      <div class="org-preview-head">
        <div class="org-summary">${summary}</div>
        <button class="btn btn-primary btn-sm" id="organizeConfirm">${tr('确认执行', 'Confirm & Run')}</button>
      </div>
      <div class="org-preview-note">${tr('预览模式：文件尚未移动，上面是计划生成的归档目录。确认无误后点「确认执行」。', 'Preview only: no files moved. The structure above is planned. Click "Confirm & Run" when ready.')}</div>
      <div class="org-tree">${tree || `<div class="empty-mini">${tr('没有可预览的文件', 'Nothing to preview')}</div>`}</div>
      ${errHtml}`;
  }

  $('#organizeBtn').onclick = () => {
    if (!isAdmin()) { toast(tr('整理归档需要管理员权限', 'Organizing requires admin permission'), 'error'); return; }
    const body = `
      <div class="hint" style="margin-bottom:12px">${tr('按标签将文件移动到规范目录。支持变量：', 'Move files into a tidy directory structure by tags. Variables: ')}<code>{artist}</code> <code>{albumartist}</code> <code>{album}</code> <code>{title}</code> <code>{track:02d}</code> <code>{year}</code> <code>{genre}</code></div>
      <label class="field full"><span>${tr('目录结构模板', 'Directory template')}</span><input id="organizePattern" value="{artist}/{album}/{track:02d} - {title}" /></label>
      <label class="check-item" style="margin-top:12px"><input type="checkbox" id="organizeDry" /> ${tr('预览模式（不移动文件）', 'Preview mode (do not move files)')}</label>
      <div id="organizePreviewSlot"></div>
      <div class="hint" style="margin-top:12px">${tr('已选', 'Selected')} ${state.selected.size} ${tr('个文件', 'files')}</div>`;
    openModal(tr('整理归档', 'Organize Library'), tr('按元数据重组音乐库目录', 'Reorganize the library by metadata'), body,
      `<button class="btn" id="modalCancel">${tr('取消', 'Cancel')}</button><button class="btn btn-primary" id="organizeOk">${tr('执行', 'Run')}</button>`);
    $('#modalCancel').onclick = closeModal;
    const dryChk = $('#organizeDry');
    const okBtn = $('#organizeOk');
    dryChk.onchange = () => { okBtn.textContent = dryChk.checked ? tr('预览', 'Preview') : tr('执行', 'Run'); };

    const run = async (dryRun, btn) => {
      if (btn) setLoading(btn, true, dryRun ? tr('生成预览中…', 'Preparing…') : tr('整理中…', 'Organizing…'));
      try {
        const result = await api('/api/organize', {
          method: 'POST',
          body: { files: [...state.selected], pattern: $('#organizePattern').value.trim(), dry_run: dryRun },
        });
        if (dryRun) {
          const slot = $('#organizePreviewSlot');
          if (slot) {
            slot.innerHTML = organizePreviewHtml(result.results);
            const confirm = $('#organizeConfirm');
            if (confirm) confirm.onclick = () => run(false, confirm);
            slot.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
          }
          if (btn) setLoading(btn, false);
        } else {
          const errors = result.results.filter(r => r.error);
          toast(errors.length
            ? tr(`完成，${errors.length} 个失败：${errors[0].error}`, `Done, ${errors.length} failed: ${errors[0].error}`)
            : tr(`整理完成：${result.results.length} 个文件`, `Organized ${result.results.length} files`), errors.length ? 'error' : 'success');
          closeModal();
          await loadDir(state.path);
        }
      } catch (e) { toast(e.message, 'error'); if (btn) setLoading(btn, false); }
    };

    okBtn.onclick = () => run(dryChk.checked, okBtn);
  };

  /* ---------- 用户管理 ---------- */
  async function openUsers() {
    openModal(tr('用户管理', 'User management'), tr('创建账号、分配角色与重置密码', 'Create accounts, assign roles and reset passwords'),
      `<div class="hint">${tr('加载中…', 'Loading…')}</div>`,
      `<button class="btn" id="modalCancel">${tr('关闭', 'Close')}</button>`);
    $('#modalCancel').onclick = closeModal;
    try {
      const data = await api('/api/auth/users');
      renderUsers(data.users || []);
    } catch (e) {
      toast(e.message, 'error');
    }
  }

  function renderUsers(users) {
    const body = `
      <div class="form-section">
        <h3>${tr('账号列表', 'Accounts')} <span class="about-count">${users.length}</span></h3>
        <div class="user-list">
          ${users.map(u => `
            <div class="user-row">
              <span class="user-name">${esc(u.username)}</span>
              <span class="user-role ${u.role === 'admin' ? '' : 'user'}">${u.role === 'admin' ? tr('管理员', 'Admin') : tr('普通用户', 'User')}</span>
              <span class="user-meta">${esc((u.created_at || '').slice(0, 10))}</span>
              <span class="user-actions">
                <button class="btn btn-xs" data-pwd="${esc(u.username)}">${tr('改密码', 'Password')}</button>
                ${u.username !== state.user.username ? `<button class="btn btn-xs btn-danger" data-del="${esc(u.username)}">${tr('删除', 'Delete')}</button>` : ''}
              </span>
            </div>`).join('')}
        </div>
      </div>
      <div class="form-section">
        <h3>${tr('添加用户', 'Add user')}</h3>
        <div class="user-add">
          <label class="field"><span>${tr('用户名', 'Username')}</span><input id="newUser" /></label>
          <label class="field"><span>${tr('密码', 'Password')}</span><input id="newPass" type="password" /></label>
          <label class="field"><span>${tr('角色', 'Role')}</span><select id="newRole"><option value="user">${tr('普通用户', 'User')}</option><option value="admin">${tr('管理员', 'Admin')}</option></select></label>
          <button class="btn btn-primary" id="addUserBtn">${tr('添加', 'Add')}</button>
        </div>
        <div class="hint" style="margin-top:8px">${tr('密码至少 6 位；不能删除最后一个管理员。', 'Password must be at least 6 characters; the last admin cannot be deleted.')}</div>
      </div>`;
    openModal(tr('用户管理', 'User management'), tr('创建账号、分配角色与重置密码', 'Create accounts, assign roles and reset passwords'), body,
      `<button class="btn btn-primary" id="modalCancel">${tr('完成', 'Done')}</button>`);
    $('#modalCancel').onclick = closeModal;

    $$('[data-pwd]').forEach(btn => { btn.onclick = () => openChangePassword(btn.dataset.pwd, true); });
    $$('[data-del]').forEach(btn => {
      btn.onclick = async () => {
        const name = btn.dataset.del;
        if (!confirm(tr(`确定删除用户「${name}」？`, `Delete user "${name}"?`))) return;
        try {
          await api(`/api/auth/users/${encodeURIComponent(name)}`, { method: 'DELETE' });
          toast(tr('用户已删除', 'User deleted'), 'success');
          openUsers();
        } catch (e) { toast(e.message, 'error'); }
      };
    });
    $('#addUserBtn').onclick = async () => {
      const username = $('#newUser').value.trim();
      const password = $('#newPass').value;
      const role = $('#newRole').value;
      if (!username || !password) { toast(tr('请填写用户名和密码', 'Enter username and password'), 'error'); return; }
      const btn = $('#addUserBtn');
      setLoading(btn, true, tr('添加中…', 'Adding…'));
      try {
        await api('/api/auth/users', { method: 'POST', body: { username, password, role } });
        toast(tr('用户已创建', 'User created'), 'success');
        openUsers();
      } catch (e) { toast(e.message, 'error'); setLoading(btn, false); }
    };
  }

  function openChangePassword(username, fromAdmin = false) {
    openModal(tr('修改密码', 'Change password'), username, `
      <label class="field full"><span>${tr('新密码', 'New password')}</span><input id="newPwdInput" type="password" autocomplete="new-password" /></label>
      <div class="hint" style="margin-top:8px">${tr('密码至少 6 位。', 'Password must be at least 6 characters.')}</div>`,
      `<button class="btn" id="modalCancel">${tr('取消', 'Cancel')}</button><button class="btn btn-primary" id="pwdSave">${tr('保存', 'Save')}</button>`);
    $('#modalCancel').onclick = () => { if (fromAdmin) openUsers(); else closeModal(); };
    $('#pwdSave').onclick = async () => {
      const password = $('#newPwdInput').value;
      if (password.length < 6) { toast(tr('密码至少需要 6 位', 'Password must be at least 6 characters'), 'error'); return; }
      const btn = $('#pwdSave');
      setLoading(btn, true, tr('保存中…', 'Saving…'));
      try {
        await api(`/api/auth/users/${encodeURIComponent(username)}/password`, { method: 'POST', body: { password } });
        toast(tr('密码已修改', 'Password changed'), 'success');
        if (fromAdmin) openUsers(); else closeModal();
      } catch (e) { toast(e.message, 'error'); setLoading(btn, false); }
    };
  }

  $('#userBtn').onclick = openUsers;
  $('#logoutBtn').onclick = async () => {
    try { await api('/api/auth/logout', { method: 'POST' }); } catch (e) { /* 忽略 */ }
    location.href = '/login';
  };

  /* ---------- 设置 ---------- */
  function openSettings() {
    const c = state.config || {};
    const available = c.available_sources || c.sources || [];
    const active = state.activeSources.length ? state.activeSources : available;
    const admin = isAdmin();
    const sourcesBlock = admin
      ? `<div class="check-grid">${available.map(s => `
          <label class="check-item"><input type="checkbox" class="src-check" value="${esc(s)}" ${active.includes(s) ? 'checked' : ''} /> ${sourceName(s)}</label>`).join('')}</div>
        <div class="hint" style="margin-top:8px">${tr('刮削与智能修复将只使用勾选的数据源，至少保留一个。', 'Scraping and smart repair use only the selected sources; keep at least one.')}</div>`
      : `<div class="check-grid">${available.map(s => `
          <label class="check-item"><input type="checkbox" disabled ${active.includes(s) ? 'checked' : ''} /> ${sourceName(s)}</label>`).join('')}</div>
        <div class="hint" style="margin-top:8px">${tr('刮削源为全局设置，仅管理员可修改。', 'Scraper sources are global settings; only administrators can change them.')}</div>`;
    openModal(tr('设置', 'Settings'), tr('自定义应用行为', 'Customize application behavior'), `
      <div class="form-section">
        <h3>${tr('界面语言', 'Interface Language')}</h3>
        <label class="field full"><span>${tr('语言', 'Language')}</span>
          <select id="uiLangSelect">
            ${LANGS.map(l => `<option value="${l.code}" ${l.code === lang ? 'selected' : ''}>${l.name}</option>`).join('')}
          </select>
        </label>
        <div class="hint" style="margin-top:8px">${tr('字段名称与界面文字将按所选语言显示。', 'Field labels and interface text follow the selected language.')}</div>
      </div>
      <div class="form-section">
        <h3>${tr('刮削数据源', 'Scraper Sources')}</h3>
        ${sourcesBlock}
      </div>`,
      admin
        ? `<button class="btn" id="modalCancel">${tr('取消', 'Cancel')}</button><button class="btn btn-primary" id="settingsSave">${tr('保存', 'Save')}</button>`
        : `<button class="btn btn-primary" id="modalCancel">${tr('关闭', 'Close')}</button>`);
    $('#modalCancel').onclick = closeModal;
    $('#uiLangSelect').onchange = (e) => { applyLang(e.target.value); openSettings(); };
    if (!admin) return;
    $('#settingsSave').onclick = async () => {
      const btn = $('#settingsSave');
      const selected = $$('.src-check:checked').map(el => el.value);
      if (!selected.length) { toast(tr('请至少选择一个刮削源', 'Select at least one scraper source'), 'error'); return; }
      setLoading(btn, true, tr('保存中…', 'Saving…'));
      try {
        const saved = await api('/api/settings', { method: 'POST', body: { sources: selected } });
        state.activeSources = saved.sources || selected;
        updateSourceStatus();
        toast(tr('设置已保存', 'Settings saved'), 'success');
        closeModal();
      } catch (e) { toast(e.message, 'error'); setLoading(btn, false); }
    };
  }
  $('#settingsBtn').onclick = openSettings;

  /* ---------- 关于 ---------- */
  function openAbout() {
    const c = state.config || {};
    openModal(tr('关于', 'About'), tr('Music Tag Editor · 自托管音乐元数据工作台', 'Music Tag Editor · Self-hosted music metadata workspace'), `
      <div class="about-hero">
        <div class="about-logo">M</div>
        <div>
          <h3>Music Tag Editor</h3>
          <p>${tr('全格式音频元数据编辑与多源刮削', 'Full-format audio metadata editing with multi-source scraping')}</p>
        </div>
      </div>
      <div class="form-section"><h3>${tr('版本信息', 'Version')}</h3>
        <div class="meta-info" style="grid-template-columns:1fr">
          <span>${tr('服务版本', 'Version')} <b>v${esc(c.version || '—')}</b></span>
        </div>
      </div>
      <div class="form-section"><h3>${tr('支持的音频格式', 'Supported Formats')} <span class="about-count">${(c.supported_formats || []).length}</span></h3>
        <div>${(c.supported_formats || []).map(f => `<span class="file-pill">.${esc(f)}</span>`).join('')}</div>
      </div>`,
      `<button class="btn btn-primary" id="modalCancel">${tr('知道了', 'Got it')}</button>`);
    $('#modalCancel').onclick = closeModal;
  }
  $('#aboutBtn').onclick = openAbout;

  init();
})();
