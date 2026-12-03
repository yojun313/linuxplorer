// The file explorer: folder contents, selection, file operations, uploads, sidebar, trash and share lists.
// Navigation never reloads the page; the address bar always holds a link that reopens the same place.
(function () {
  'use strict';
  const LP = window.LP;
  const { $, $$, el, esc, t, icon, api, fail, toast, menu, form, confirm, prefs, boot, fmtSize, fmtDate, fmtAgo, fmtLeft, actions } = LP;

  const S = {
    mode: 'files', path: boot.root, parent: null, crumbs: [], query: '',
    items: [], total: 0, page: 0, totalPages: 1, truncated: false, loading: false, token: 0, abort: null,
    sort: prefs.get('sort', 'name'), order: prefs.get('order', 'asc'),
    view: prefs.get('view', 'list'), hidden: !!prefs.get('hidden', false),
    selected: new Set(), anchor: -1, clipboard: null,
    previewOpen: !!prefs.get('preview', false),
  };
  const PAGE = 500;
  const itemsEl = $('#items');
  const contentEl = $('#content');
  const q = (path) => encodeURIComponent(path);
  const join = (dir, name) => (dir.endsWith('/') ? dir + name : dir + '/' + name);
  const baseName = (path) => path.split('/').filter(Boolean).pop() || '/';
  const dirName = (path) => path.replace(/\/[^/]*$/, '') || '/';
  const relPath = (path) => (path === boot.root ? '/' : path.startsWith(boot.root + '/') ? path.slice(boot.root.length) : path);

  // ── file types ────────────────────────────────────────────────────────────
  const CODE_EXT = new Set(['.py', '.js', '.ts', '.tsx', '.jsx', '.mjs', '.cjs', '.c', '.cc', '.cpp', '.h', '.hpp', '.java', '.rs', '.go', '.rb', '.php', '.swift', '.kt', '.sh', '.bash', '.zsh', '.html', '.htm', '.css', '.scss', '.json', '.jsonl', '.yaml', '.yml', '.toml', '.xml', '.sql', '.lua', '.vue', '.svelte', '.ipynb']);
  const THUMB_EXT = new Set(['.jpg', '.jpeg', '.png', '.webp', '.gif', '.bmp', '.tif', '.tiff']);
  function kind(item) {
    if (item.is_dir) return 'folder';
    if (item.type === 'image') return 'image';
    if (item.type === 'video') return 'video';
    if (item.type === 'audio') return 'music';
    if (item.type === 'archive') return 'archive';
    if (item.type === 'spreadsheet') return 'table';
    if (CODE_EXT.has(item.ext)) return 'code';
    if (item.type === 'text' || item.type === 'document' || item.type === 'word' || item.type === 'presentation') return 'text';
    return 'file';
  }
  const TYPE_LABEL = { directory: '폴더', image: '이미지', video: '동영상', audio: '오디오', text: '텍스트', archive: '압축 파일', document: 'PDF 문서', spreadsheet: '스프레드시트', presentation: '프레젠테이션', word: '문서', other: '파일' };
  const typeLabel = (item) => (item.is_dir ? t('폴더') : item.ext && !['text', 'other'].includes(item.type) ? `${t(TYPE_LABEL[item.type] || '파일')}` : item.ext ? `${item.ext.slice(1).toUpperCase()} ${t('파일')}` : t(TYPE_LABEL[item.type] || '파일'));
  const hasThumb = (item) => boot.thumbnails && !item.is_dir && THUMB_EXT.has(item.ext);
  const thumbUrl = (item, size) => `/explorer/api/thumb?path=${q(item.path)}&size=${size}&m=${Math.floor(item.mtime)}`;
  const serveUrl = (path) => `/explorer/serve_file?path=${q(path)}`;
  const downloadUrl = (item) => (item.is_dir ? `/explorer/download_dir?path=${q(item.path)}` : `/explorer/download_file?path=${q(item.path)}`);

  // ── routing ───────────────────────────────────────────────────────────────
  function urlFor(mode, path, query) {
    const params = new URLSearchParams();
    if (mode === 'search') { params.set('q', query); if (path && path !== boot.root) params.set('path', path); }
    else if (mode !== 'files') params.set('view', mode);
    else if (path && path !== boot.root) params.set('path', path);
    const text = params.toString();
    return '/explorer/view' + (text ? '?' + text : '');
  }
  function route() {
    const params = new URLSearchParams(location.search);
    const view = params.get('view');
    S.query = (params.get('q') || '').trim();
    S.mode = S.query ? 'search' : ['trash', 'shares', 'recent'].includes(view) ? view : 'files';
    S.path = params.get('path') || boot.root;
    load();
  }
  function go(mode, path, query, replace) {
    const url = urlFor(mode, path, query);
    if (url !== location.pathname + location.search) history[replace ? 'replaceState' : 'pushState']({}, '', url);
    closeSidebar();
    route();
  }
  const navigate = (path) => go('files', path);
  window.addEventListener('popstate', route);

  // ── loading ───────────────────────────────────────────────────────────────
  async function load() {
    const token = ++S.token;
    if (S.abort) S.abort.abort();
    S.abort = new AbortController();
    S.items = []; S.page = 0; S.totalPages = 1; S.total = 0; S.truncated = false;
    S.selected.clear(); S.anchor = -1;
    S.loading = true;
    itemsEl.innerHTML = skeleton();
    renderChrome();
    try {
      if (S.mode === 'trash') await loadTrash(token);
      else if (S.mode === 'shares') await loadShares(token);
      else if (S.mode === 'recent') loadRecent();
      else await loadPage(1, token);
    } catch (error) {
      if (error.name === 'AbortError' || token !== S.token) return;
      S.loading = false;
      itemsEl.innerHTML = emptyState('alert', error.message, S.path !== boot.root ? `<button class="btn" data-act="go-root">${esc(t('처음 폴더로'))}</button>` : '');
      if (!error.silent && error.status !== 404 && error.status !== 403) fail(error);
      renderChrome();
    }
  }
  async function loadPage(page, token) {
    S.loading = true;
    const params = new URLSearchParams({ page: String(page), page_size: String(PAGE), sort: S.sort, order: S.order });
    let data;
    if (S.mode === 'search') {
      params.set('q', S.query); params.set('path', S.path);
      data = await api('/explorer/api/search?' + params, { signal: S.abort.signal });
    } else {
      params.set('path', S.path);
      if (S.hidden) params.set('show_hidden', 'true');
      data = await api('/explorer/api/list?' + params, { signal: S.abort.signal });
    }
    if (token !== S.token) return;
    S.loading = false;
    S.page = data.page; S.totalPages = data.total_pages; S.total = data.total; S.truncated = !!data.truncated;
    if (S.mode === 'files') { S.path = data.path; S.parent = data.parent; S.crumbs = data.breadcrumbs; }
    const start = S.items.length;
    S.items.push(...data.items);
    renderItems(start);
    renderChrome();
    if (S.mode === 'files' && page === 1) { expandTreeTo(S.path); document.title = `${baseName(S.path === boot.root ? t('전체 파일') : S.path)} · Linuxplorer`; }
  }
  const sentinel = new IntersectionObserver((entries) => {
    if (entries.some((e) => e.isIntersecting) && !S.loading && S.page < S.totalPages && ['files', 'search'].includes(S.mode)) {
      loadPage(S.page + 1, S.token).catch(fail);
    }
  }, { root: contentEl, rootMargin: '600px' });
  sentinel.observe($('#sentinel'));

  const refresh = () => load();

  // ── rendering ─────────────────────────────────────────────────────────────
  const skeleton = () => '<div class="skeleton">' + '<span></span>'.repeat(8) + '</div>';
  const emptyState = (name, text, extra = '') => `<div class="empty">${icon(name)}<p>${esc(text)}</p>${extra}</div>`;

  function itemHtml(item, index) {
    const k = kind(item);
    const selected = S.selected.has(item.path) ? ' selected' : '';
    const cut = S.clipboard && S.clipboard.op === 'cut' && S.clipboard.paths.includes(item.path) ? ' cut' : '';
    const sub = S.mode === 'search' ? `<span class="row-sub">${esc(relPath(dirName(item.path)))}</span>` : '';
    if (S.view === 'grid') {
      const art = hasThumb(item)
        ? `<img loading="lazy" decoding="async" alt="" src="${thumbUrl(item, 256)}" data-fallback="${k}">`
        : icon(k, 'big');
      return `<div class="tile ft-${k}${selected}${cut}" data-i="${index}" draggable="true" role="option" aria-selected="${!!selected}" title="${esc(item.name)}">
        <span class="tick">${icon('check')}</span><div class="tile-art">${art}</div>
        <div class="tile-name">${esc(item.name)}</div><div class="tile-meta">${item.is_dir ? esc(t('폴더')) : esc(fmtSize(item.size_raw))}</div></div>`;
    }
    return `<div class="row ft-${k}${selected}${cut}" data-i="${index}" draggable="true" role="option" aria-selected="${!!selected}">
      <div class="c-name"><span class="tick">${icon('check')}</span><span class="ficon">${icon(k)}</span><span class="row-text"><span class="row-name">${esc(item.name)}</span>${sub}</span></div>
      <div class="c-date">${esc(fmtDate(item.mtime))}</div><div class="c-type">${esc(typeLabel(item))}</div>
      <div class="c-size">${item.is_dir ? '' : esc(fmtSize(item.size_raw))}</div>
      <div class="c-more"><button class="ibtn" data-row-menu aria-label="${esc(t('더보기'))}">${icon('more')}</button></div></div>`;
  }
  function renderItems(start = 0) {
    itemsEl.className = 'items ' + (S.view === 'grid' ? 'grid' : 'list');
    if (start === 0) itemsEl.innerHTML = '';
    if (!S.items.length) {
      itemsEl.innerHTML = S.mode === 'search' ? emptyState('search', t('검색 결과가 없습니다.')) : emptyState('folder', t('이 폴더는 비어 있습니다.'), boot.readOnly ? '' : `<p class="empty-hint">${esc(t('파일을 끌어다 놓거나 업로드 버튼을 누르세요.'))}</p>`);
      return;
    }
    let html = '';
    for (let i = start; i < S.items.length; i += 1) html += itemHtml(S.items[i], i);
    itemsEl.insertAdjacentHTML('beforeend', html);
  }
  itemsEl.addEventListener('error', (event) => {
    const img = event.target;
    if (img.tagName === 'IMG' && img.dataset.fallback) img.outerHTML = icon(img.dataset.fallback, 'big');
  }, true);

  function renderChrome() {
    const files = S.mode === 'files';
    const listing = files || S.mode === 'search';
    // breadcrumbs
    const crumbs = $('#crumbs');
    if (files) {
      crumbs.innerHTML = S.crumbs.map((c, i) => {
        const last = i === S.crumbs.length - 1;
        const label = i === 0 ? icon('home') + `<span>${esc(t('전체 파일'))}</span>` : `<span>${esc(c.name)}</span>`;
        return `${i ? icon('chevron-right', 'sep') : ''}<button class="crumb ${last ? 'current' : ''}" data-path="${esc(c.path)}">${label}</button>`;
      }).join('');
      crumbs.scrollLeft = crumbs.scrollWidth;
    } else {
      const titles = { search: t('검색 결과'), trash: t('휴지통'), shares: t('공유 링크'), recent: t('최근 연 파일') };
      const icons = { search: 'search', trash: 'trash', shares: 'share', recent: 'clock' };
      crumbs.innerHTML = `<button class="crumb" data-path="${esc(boot.root)}">${icon('home')}<span>${esc(t('전체 파일'))}</span></button>${icon('chevron-right', 'sep')}<button class="crumb current">${icon(icons[S.mode])}<span>${esc(titles[S.mode])}</span></button>`;
    }
    $('#btnUp').disabled = !(files && S.parent);
    // toolbar
    const writable = files && !boot.readOnly;
    $('#btnNew').hidden = !writable;
    $('#btnUpload').hidden = !writable;
    $('#viewTitle').textContent = S.mode === 'search' ? `"${S.query}"` : '';
    $('#btnSort').hidden = !listing;
    $('#zoom').hidden = !(listing && S.view === 'grid');
    $('#listHead').hidden = !(S.view === 'list' && listing && S.items.length);
    for (const b of $$('.seg [data-view]')) b.classList.toggle('on', b.dataset.view === S.view);
    $('.seg').hidden = !listing;
    const sortNames = { name: t('이름'), date: t('수정한 날짜'), size: t('크기'), type: t('종류'), relevance: t('관련도') };
    $('#sortLabel').textContent = sortNames[S.sort] || '';
    for (const b of $$('#listHead [data-sort]')) { b.classList.toggle('on', b.dataset.sort === S.sort); b.dataset.order = b.dataset.sort === S.sort ? S.order : ''; }
    $('#btnPreview').classList.toggle('on', S.previewOpen);
    // banner
    const notes = [];
    if (boot.readOnly) notes.push(icon('lock') + esc(t('읽기 전용 모드입니다. 파일을 바꿀 수 없습니다.')));
    if (S.truncated) notes.push(icon('alert') + esc(S.mode === 'search' ? t('시간 제한으로 일부 결과만 표시했습니다. 검색어를 더 구체적으로 입력해 보세요.') : t('항목이 너무 많아 일부만 표시했습니다.')));
    if (S.mode === 'search') notes.push(icon('search') + esc(t('{where}에서 찾은 결과', { where: S.path === boot.root ? t('전체 파일') : relPath(S.path) })) + (S.path !== boot.root ? ` <button class="linkbtn" data-act="search-all">${esc(t('전체에서 검색'))}</button>` : ''));
    $('#banner').innerHTML = notes.map((n) => `<div>${n}</div>`).join('');
    $('#banner').hidden = !notes.length;
    for (const a of $$('#sidePlaces [data-mode]')) a.classList.toggle('on', a.dataset.mode === S.mode && (S.mode !== 'files' || S.path === boot.root));
    syncSelection();
  }

  // ── selection ─────────────────────────────────────────────────────────────
  const selectedItems = () => S.items.filter((item) => S.selected.has(item.path));
  function syncSelection() {
    for (const node of itemsEl.children) {
      const item = S.items[node.dataset.i];
      if (!item) continue;
      const on = S.selected.has(item.path);
      if (node.classList.contains('selected') !== on) { node.classList.toggle('selected', on); node.setAttribute('aria-selected', String(on)); }
    }
    const list = selectedItems();
    const bar = $('#selbar');
    const listing = ['files', 'search', 'recent'].includes(S.mode);
    bar.hidden = !(list.length && listing);
    $('#toolbar').classList.toggle('hidden-by-sel', !bar.hidden && LP.isMobile());
    document.body.classList.toggle('selecting', list.length > 0);
    if (!bar.hidden) {
      $('#selCount').textContent = t('{n}개 선택', { n: list.length });
      const acts = itemActions(list).filter((a) => a && a.bar);
      $('#selActions').innerHTML = acts.map((a, i) => `<button class="btn ghost ${a.danger ? 'danger' : ''}" data-sel="${i}" title="${esc(a.label)}">${icon(a.icon)}<span>${esc(a.label)}</span></button>`).join('') + `<button class="ibtn" data-sel="more" aria-label="${esc(t('더보기'))}">${icon('more')}</button>`;
      $('#selActions').onclick = (event) => {
        const button = event.target.closest('[data-sel]');
        if (!button) return;
        if (button.dataset.sel === 'more') menu(button, itemActions(selectedItems()));
        else acts[Number(button.dataset.sel)].onClick();
      };
    }
    const total = S.total || S.items.length;
    $('#statusLeft').textContent = S.loading && !S.items.length ? t('불러오는 중…') : ['trash', 'shares'].includes(S.mode) ? t('{n}개 항목', { n: S.items.length }) : t('{n}개 항목', { n: total }) + (S.items.length < total ? ` · ${t('{n}개 표시됨', { n: S.items.length })}` : '');
    const size = list.reduce((sum, item) => sum + (item.is_dir ? 0 : item.size_raw || 0), 0);
    $('#statusRight').textContent = list.length ? t('{n}개 선택', { n: list.length }) + (size ? ` · ${fmtSize(size)}` : '') : '';
    renderPreview();
  }
  function select(index, { toggle = false, range = false } = {}) {
    const item = S.items[index];
    if (!item) return;
    if (range && S.anchor >= 0) {
      const [a, b] = [Math.min(S.anchor, index), Math.max(S.anchor, index)];
      if (!toggle) S.selected.clear();
      for (let i = a; i <= b; i += 1) S.selected.add(S.items[i].path);
    } else if (toggle) {
      if (S.selected.has(item.path)) S.selected.delete(item.path); else S.selected.add(item.path);
      S.anchor = index;
    } else { S.selected.clear(); S.selected.add(item.path); S.anchor = index; }
    syncSelection();
  }
  const clearSelection = () => { S.selected.clear(); S.anchor = -1; syncSelection(); };

  // ── opening ───────────────────────────────────────────────────────────────
  function open(item) {
    if (S.mode === 'trash' || S.mode === 'shares') return;
    if (item.is_dir) { navigate(item.path); return; }
    remember(item);
    const siblings = S.items.filter((i) => !i.is_dir);
    LP.viewer.open(item, siblings);
  }
  function remember(item) {
    const list = (prefs.get('recent', []) || []).filter((r) => r.path !== item.path);
    list.unshift({ path: item.path, name: item.name, type: item.type, ext: item.ext, size_raw: item.size_raw, mtime: item.mtime, at: Math.floor(Date.now() / 1000) });
    prefs.set('recent', list.slice(0, 40));
  }
  function loadRecent() {
    S.loading = false;
    S.items = (prefs.get('recent', []) || []).map((r) => ({ ...r, is_dir: false, size: fmtSize(r.size_raw) }));
    S.total = S.items.length;
    renderItems(0);
    if (!S.items.length) itemsEl.innerHTML = emptyState('clock', t('최근에 연 파일이 여기에 표시됩니다.'));
    renderChrome();
  }

  // ── pointer interaction on the list ───────────────────────────────────────
  let longPress = null, suppressClick = false;
  const indexOf = (target) => { const node = target.closest('[data-i]'); return node ? Number(node.dataset.i) : -1; };
  itemsEl.addEventListener('pointerdown', (event) => {
    if (event.pointerType !== 'touch') return;
    const index = indexOf(event.target);
    if (index < 0) return;
    clearTimeout(longPress);
    longPress = setTimeout(() => { suppressClick = true; select(index, { toggle: true }); if (navigator.vibrate) navigator.vibrate(12); }, 480);
  });
  for (const name of ['pointerup', 'pointercancel', 'pointermove', 'scroll']) itemsEl.addEventListener(name, (event) => { if (name !== 'pointermove' || Math.abs(event.movementX) + Math.abs(event.movementY) > 6) clearTimeout(longPress); }, { passive: true });
  itemsEl.addEventListener('click', (event) => {
    if (suppressClick) { suppressClick = false; return; }
    const index = indexOf(event.target);
    if (index < 0) { if (!event.target.closest('button')) clearSelection(); return; }
    const item = S.items[index];
    if (event.target.closest('[data-row-menu]')) { if (!S.selected.has(item.path)) select(index); menu(event.target.closest('[data-row-menu]'), itemActions(selectedItems())); return; }
    if (S.mode === 'trash' || S.mode === 'shares') return;
    const touch = event.pointerType === 'touch' || (event.pointerType === '' && LP.isMobile());
    if (event.target.closest('.tick')) { select(index, { toggle: true }); return; }
    if (touch || prefs.get('singleClick', false)) {
      if (S.selected.size && !event.target.closest('.row-name')) { select(index, { toggle: true }); return; }
      if (S.selected.size) { select(index, { toggle: true }); return; }
      open(item);
      return;
    }
    select(index, { toggle: event.ctrlKey || event.metaKey, range: event.shiftKey });
  });
  itemsEl.addEventListener('dblclick', (event) => {
    const index = indexOf(event.target);
    if (index >= 0 && !event.target.closest('button') && !prefs.get('singleClick', false)) open(S.items[index]);
  });
  contentEl.addEventListener('contextmenu', (event) => {
    if (event.target.closest('input, textarea')) return;
    event.preventDefault();
    const index = indexOf(event.target);
    if (S.mode === 'trash' || S.mode === 'shares') return;
    if (index >= 0) {
      if (!S.selected.has(S.items[index].path)) select(index);
      menu({ x: event.clientX, y: event.clientY }, itemActions(selectedItems()));
    } else {
      clearSelection();
      menu({ x: event.clientX, y: event.clientY }, folderActions());
    }
  });

  // ── actions on items ──────────────────────────────────────────────────────
  const favorites = () => prefs.get('favorites', []) || [];
  function itemActions(list) {
    if (!list.length) return folderActions();
    const one = list.length === 1 ? list[0] : null;
    const rw = !boot.readOnly && S.mode !== 'recent';
    const isFav = one && favorites().some((f) => f.path === one.path);
    const zipLike = one && !one.is_dir && /\.(zip|tar|tgz|gz|bz2|xz)$/i.test(one.name);
    return [
      one && { label: t('열기'), icon: one.is_dir ? 'folder' : 'external', onClick: () => open(one) },
      one && S.mode !== 'files' && { label: t('폴더 위치 열기'), icon: 'folder', onClick: () => navigate(dirName(one.path)) },
      { label: t('다운로드'), icon: 'download', bar: true, onClick: () => download(list) },
      boot.sharing && one && { label: t('공유 링크 만들기'), icon: 'share', bar: true, onClick: () => shareDialog(one) },
      { sep: true },
      rw && one && { label: t('이름 바꾸기'), icon: 'edit', hint: 'F2', onClick: () => rename(one) },
      rw && { label: t('복사'), icon: 'copy', hint: 'Ctrl+C', bar: true, onClick: () => setClipboard('copy', list) },
      rw && { label: t('잘라내기'), icon: 'cut', hint: 'Ctrl+X', bar: true, onClick: () => setClipboard('cut', list) },
      rw && one && { label: t('복제'), icon: 'copy', onClick: () => run(t('복제하는 중…'), () => api('/explorer/api/duplicate', { method: 'POST', body: { path: one.path } })) },
      rw && { label: t('압축'), icon: 'zip', onClick: () => compress(list) },
      rw && zipLike && { label: t('압축 풀기'), icon: 'archive', onClick: () => run(t('압축을 푸는 중…'), () => api('/explorer/api/extract?path=' + q(one.path), { method: 'POST', body: {} })) },
      { sep: true },
      one && one.is_dir && { label: isFav ? t('즐겨찾기에서 제거') : t('즐겨찾기에 추가'), icon: 'star', onClick: () => toggleFavorite(one) },
      one && { label: t('경로 복사'), icon: 'link', onClick: () => LP.copyText(one.path, t('경로를 복사했습니다.')) },
      one && { label: t('속성'), icon: 'info', onClick: () => properties(one) },
      rw && { sep: true },
      rw && { label: boot.trash ? t('휴지통으로 이동') : t('삭제'), icon: 'trash', danger: true, hint: 'Del', bar: true, onClick: () => remove(list) },
    ];
  }
  function folderActions() {
    const rw = S.mode === 'files' && !boot.readOnly;
    return [
      rw && { label: t('새 폴더'), icon: 'folder-plus', onClick: () => actions['new-folder']() },
      rw && { label: t('새 파일'), icon: 'file-plus', onClick: () => actions['new-file']() },
      rw && { label: t('파일 업로드'), icon: 'upload', onClick: () => actions.upload() },
      rw && S.clipboard && { label: t('붙여넣기 ({n}개)', { n: S.clipboard.paths.length }), icon: 'paste', hint: 'Ctrl+V', onClick: paste },
      rw && { sep: true },
      { label: t('새로고침'), icon: 'refresh', onClick: refresh },
      S.mode === 'files' && { label: t('모두 선택'), icon: 'check', hint: 'Ctrl+A', onClick: selectAll },
      S.mode === 'files' && { label: t('숨김 파일 표시'), checked: S.hidden, onClick: () => actions['toggle-hidden']() },
      S.mode === 'files' && S.path !== boot.root && { label: t('이 폴더 속성'), icon: 'info', onClick: () => properties({ path: S.path, name: baseName(S.path), is_dir: true, type: 'directory', mtime: 0 }) },
    ];
  }
  const selectAll = () => { for (const item of S.items) S.selected.add(item.path); syncSelection(); };

  // Runs one file operation with a busy toast, then refreshes.
  async function run(message, work, done) {
    const note = el(`<div class="toast info busy"><span class="spinner"></span><span>${esc(message)}</span></div>`);
    $('#toasts').appendChild(note);
    try { const result = await work(); if (done) toast(done, 'success'); refresh(); refreshTree(); return result; }
    catch (error) { fail(error); return null; }
    finally { note.remove(); }
  }
  // The same operation on several items, one after another; reports how many failed.
  async function batch(message, list, work, done) {
    const note = el(`<div class="toast info busy"><span class="spinner"></span><span></span></div>`);
    $('#toasts').appendChild(note);
    let ok = 0, lastError = null;
    for (let i = 0; i < list.length; i += 1) {
      note.lastElementChild.textContent = list.length > 1 ? `${message} (${i + 1}/${list.length})` : message;
      try { await work(list[i]); ok += 1; } catch (error) { if (error.silent) break; lastError = error; }
    }
    note.remove();
    if (lastError) toast(list.length > 1 ? t('{n}개는 처리하지 못했습니다: {why}', { n: list.length - ok, why: lastError.message }) : lastError.message, 'error', 6000);
    else if (done) toast(done, 'success');
    refresh(); refreshTree();
  }

  function download(list) {
    const href = list.length === 1 ? downloadUrl(list[0]) : '/explorer/download_zip?' + list.map((i) => 'paths=' + q(i.path)).join('&');
    const link = el(`<a href="${esc(href)}" download hidden></a>`);
    document.body.appendChild(link); link.click(); link.remove();
    if (list.length > 1 || list[0].is_dir) toast(t('압축해서 내려받습니다. 큰 폴더는 시간이 걸릴 수 있습니다.'));
  }
  const nameField = (label, value, select) => ({ name: 'name', label, value, maxlength: 255, select });
  const checkName = (name) => { if (!name.trim() || /[\\/]/.test(name) || name === '.' || name === '..') throw new Error(t('이름에 / 또는 \\ 를 쓸 수 없습니다.')); return name.trim(); };
  function rename(item) {
    form({ title: t('이름 바꾸기'), fields: [nameField(t('새 이름'), item.name, item.is_dir ? 'all' : 'stem')], submitLabel: t('바꾸기'),
      async onSubmit({ name }) { name = checkName(name); if (name !== item.name) await api('/explorer/api/rename', { method: 'POST', body: { path: item.path, new_name: name } }); } })
      .then((ok) => { if (ok) { refresh(); refreshTree(); } });
  }
  async function remove(list) {
    const names = list.length === 1 ? `'${list[0].name}'` : t('{n}개 항목', { n: list.length });
    const ok = await confirm({ title: boot.trash ? t('휴지통으로 이동') : t('영구 삭제'), danger: true, okLabel: boot.trash ? t('이동') : t('삭제'),
      message: boot.trash ? t('{names}을(를) 휴지통으로 옮길까요?', { names }) : t('{names}을(를) 영구적으로 삭제할까요? 되돌릴 수 없습니다.', { names }) });
    if (!ok) return;
    S.selected.clear();
    batch(t('삭제하는 중…'), list, (item) => api('/explorer/api/delete', { method: 'DELETE', body: { path: item.path } }), boot.trash ? t('휴지통으로 옮겼습니다.') : t('삭제했습니다.'));
  }
  function compress(list) {
    const base = list.length === 1 ? list[0].name.replace(/\.[^.]+$/, '') || list[0].name : baseName(S.path);
    form({ title: t('압축'), subtitle: t('{n}개 항목을 zip 파일 하나로 묶습니다.', { n: list.length }), fields: [nameField(t('압축 파일 이름 (.zip 제외)'), base, 'all')], submitLabel: t('압축'),
      async onSubmit({ name }) { await api('/explorer/api/compress', { method: 'POST', body: { paths: list.map((i) => i.path), output_name: checkName(name), output_dir: S.mode === 'files' ? S.path : dirName(list[0].path) } }); } })
      .then((ok) => { if (ok) { toast(t('압축했습니다.'), 'success'); refresh(); } });
  }
  function setClipboard(op, list) {
    S.clipboard = { op, paths: list.map((i) => i.path) };
    for (const node of itemsEl.children) node.classList.toggle('cut', op === 'cut' && S.clipboard.paths.includes(S.items[node.dataset.i]?.path));
    toast(op === 'cut' ? t('{n}개를 잘라냈습니다. 옮길 폴더에서 붙여넣으세요.', { n: list.length }) : t('{n}개를 복사했습니다. 붙여넣을 폴더로 이동하세요.', { n: list.length }));
  }
  function paste() {
    if (!S.clipboard || S.mode !== 'files') return;
    const { op, paths } = S.clipboard;
    if (op === 'cut') S.clipboard = null;
    moveOrCopy(op === 'cut' ? 'move' : 'copy', paths, S.path);
  }
  function moveOrCopy(op, paths, target) {
    const list = paths.filter((p) => op === 'copy' || dirName(p) !== target);
    if (!list.length) return;
    batch(op === 'move' ? t('옮기는 중…') : t('복사하는 중…'), list, (path) => api(`/explorer/api/${op}`, { method: 'POST', body: { src: path, dst_dir: target } }), op === 'move' ? t('옮겼습니다.') : t('복사했습니다.'));
  }
  function toggleFavorite(item) {
    const list = favorites();
    const next = list.some((f) => f.path === item.path) ? list.filter((f) => f.path !== item.path) : [...list, { path: item.path, name: item.name }].slice(-30);
    prefs.set('favorites', next);
    renderSidebar();
  }

  function properties(item) {
    const rows = [[t('이름'), item.name], [t('위치'), dirName(item.path)], [t('종류'), typeLabel(item)]];
    if (!item.is_dir) rows.push([t('크기'), `${fmtSize(item.size_raw)} (${Number(item.size_raw).toLocaleString()} B)`]);
    if (item.mtime) rows.push([t('수정한 날짜'), fmtDate(item.mtime)]);
    const handle = LP.dialog({ title: t('속성'), body: `<dl class="props">${rows.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join('')}
      ${item.is_dir ? `<dt>${esc(t('크기'))}</dt><dd><button class="btn small" data-calc="size">${esc(t('계산하기'))}</button></dd>` : `<dt>SHA-256</dt><dd><button class="btn small" data-calc="sum">${esc(t('계산하기'))}</button></dd>`}</dl>` });
    handle.body.addEventListener('click', async (event) => {
      const button = event.target.closest('[data-calc]');
      if (!button) return;
      const cell = button.parentElement;
      cell.innerHTML = '<span class="spinner"></span>';
      try {
        if (button.dataset.calc === 'size') { const r = await api('/explorer/api/dir_size?path=' + q(item.path)); cell.textContent = `${fmtSize(r.size_raw)} (${Number(r.size_raw).toLocaleString()} B)`; }
        else { const r = await api('/explorer/api/checksum?path=' + q(item.path)); cell.innerHTML = `<code class="hash">${esc(r.sha256)}</code>`; }
      } catch (error) { cell.textContent = error.message; }
    });
    LP.buttons(handle, [{ label: t('경로 복사'), icon: 'link', onClick: () => LP.copyText(item.path, t('경로를 복사했습니다.')) }, { label: t('닫기'), kind: 'primary', onClick: () => handle.close() }]);
  }

  // Share link: one file or folder can be downloaded without signing in for a set time.
  // The link (and the access code) is shown only once, when created.
  const SHARE_TIMES = () => [[5, t('5분')], [15, t('15분')], [30, t('30분')], [60, t('1시간')], [180, t('3시간')], [720, t('12시간')], [1440, t('1일')], [4320, t('3일')], [10080, t('7일')]];
  function shareDialog(item) {
    const times = SHARE_TIMES().filter(([m]) => m <= boot.shareMaxMinutes);
    if (!times.length) times.push([boot.shareMaxMinutes, t('{minutes}분', { minutes: boot.shareMaxMinutes })]);
    const preset = times.some(([m]) => m === boot.shareDefaultMinutes) ? boot.shareDefaultMinutes : times[Math.min(1, times.length - 1)][0];
    const counts = [[0, t('제한 없음')], [1, t('1번만')], [3, t('3번')], [10, t('10번')]];
    const opts = (list) => list.map(([value, label]) => ({ value, label }));
    form({
      title: t('공유 링크 만들기'), subtitle: relPath(item.path) || item.name,
      fields: [
        { name: 'minutes', label: t('받을 수 있는 시간'), type: 'select', options: opts(times), value: Math.min(preset, boot.shareMaxMinutes) },
        { name: 'count', label: t('받을 수 있는 횟수'), type: 'select', options: opts(counts), value: 0 },
        ...(item.is_dir ? [{ name: 'skip_ignored', type: 'checkbox', label: t('.gitignore 항목 빼기 (node_modules · .venv 등)') }] : []),
        ...(boot.shareRequireCode ? [] : [{ name: 'require_code', type: 'checkbox', label: t('접근 코드도 있어야 받을 수 있게 (링크와 따로 전달할 코드를 만듭니다)') }]),
      ],
      submitLabel: t('링크 만들기'),
      note: item.is_dir
        ? t('링크를 받은 사람은 로그인 없이 이 폴더 하나만 zip으로 받을 수 있습니다. 다른 파일이나 폴더는 볼 수 없고, 시간이 지나면 링크가 사라집니다. 지금 내용을 묶어 두므로 나중에 바뀐 내용은 들어가지 않습니다. .env · 개인 키 · .git은 제외됩니다.')
        : t('링크를 받은 사람은 로그인 없이 이 파일 하나만 받을 수 있습니다. 다른 파일이나 폴더는 볼 수 없고, 시간이 지나면 링크가 사라집니다.'),
      onSubmit: (values) => api('/api/share', { method: 'POST', body: { path: item.path, minutes: Number(values.minutes) || 15, max_downloads: Number(values.count) || 0, skip_ignored: !!values.skip_ignored, require_code: !!values.require_code } }),
    }).then((result) => {
      if (!result || !result.state) return;
      if (result.state === 'done') shareResult(result); else waitShare(item, result.job);
    });
  }
  async function waitShare(item, jobId) {
    const jobUrl = '/api/share/job/' + encodeURIComponent(jobId);
    let cancelled = false;
    const cancel = () => { if (cancelled) return; cancelled = true; api(jobUrl, { method: 'DELETE', body: {} }).catch(() => {}); };
    const handle = LP.dialog({ title: t('공유 준비 중 (압축)'), subtitle: item.name, onClose: cancel,
      body: `<div class="share-prog"><div class="meter"><span></span></div><p>${esc(t('파일 찾는 중…'))}</p></div>` });
    LP.buttons(handle, [{ label: t('취소'), onClick: () => handle.close() }]);
    const bar = $('.meter span', handle.body), text = $('.share-prog p', handle.body);
    const num = (n) => Number(n || 0).toLocaleString(LP.lang);
    for (;;) {
      await new Promise((resolve) => { setTimeout(resolve, 500); });
      let job;
      try { job = await api(jobUrl); } catch (error) { const was = cancelled; cancelled = true; handle.close(); if (!was) fail(error); return; }
      if (job.state === 'running') {
        if (job.stage !== 'zip') text.textContent = t('파일 찾는 중… {count}개', { count: num(job.files) });
        else {
          const ratio = job.total_bytes ? job.done_bytes / job.total_bytes : (job.files_total ? job.files / job.files_total : 0);
          bar.style.width = Math.floor(ratio * 100) + '%';
          text.textContent = t('{pct}% · {done} / {total} · 파일 {files} / {filesTotal}', { pct: Math.floor(ratio * 100), done: fmtSize(job.done_bytes || 0), total: fmtSize(job.total_bytes || 0), files: num(job.files), filesTotal: num(job.files_total) });
        }
        continue;
      }
      const wasCancelled = cancelled;
      cancelled = true; // closing the dialog below must not send a cancel
      handle.close();
      if (job.state === 'error') { toast(wasCancelled ? t('공유를 취소했습니다.') : job.error, wasCancelled ? 'info' : 'error'); return; }
      shareResult(job);
      return;
    }
  }
  const shareWhen = (epoch) => new Date(epoch * 1000).toLocaleString(LP.lang, { month: 'long', day: 'numeric', hour: '2-digit', minute: '2-digit' });
  function shareLeft(share) {
    const minutes = Math.max(0, Math.ceil((share.expires * 1000 - Date.now()) / 60000));
    const time = minutes >= 1440 ? t('{days}일 {hours}시간', { days: Math.floor(minutes / 1440), hours: Math.floor((minutes % 1440) / 60) })
      : minutes >= 60 ? t('{hours}시간 {minutes}분', { hours: Math.floor(minutes / 60), minutes: minutes % 60 }) : t('{minutes}분', { minutes });
    const count = share.max_downloads ? t('{count}/{max}번 받음', { count: share.downloads, max: share.max_downloads }) : t('{count}번 받음', { count: share.downloads });
    return t('{time} 남음 · {count}', { time, count });
  }
  function shareResult({ url, code, share }) {
    const link = location.origin + url;
    const handle = LP.dialog({ title: t('공유 링크를 만들었습니다'), subtitle: `${share.name} · ${fmtSize(share.size)}`,
      body: `${code ? `<div class="share-code-box"><small>${esc(t('접근 코드 (링크와 따로 전달하세요)'))}</small><div><code>${esc(code)}</code><button class="btn small" data-copy-code>${icon('copy')}<span>${esc(t('코드 복사'))}</span></button></div></div>` : ''}
        <div class="copy-box"><input class="input" readonly value="${esc(link)}" aria-label="${esc(t('공유 링크'))}" spellcheck="false"><button class="btn primary" data-copy>${icon('copy')}<span>${esc(t('복사'))}</span></button>${navigator.share ? `<button class="btn" data-send>${icon('share')}<span>${esc(t('보내기'))}</span></button>` : ''}</div>
        <p class="field-hint">${esc(share.max_downloads ? t('{when}까지 받을 수 있습니다 · {count}번만', { when: shareWhen(share.expires), count: share.max_downloads }) : t('{when}까지 받을 수 있습니다 · 횟수 제한 없음', { when: shareWhen(share.expires) }))}</p>
        <p class="field-hint">${esc(code
          ? t('링크와 코드는 지금만 표시됩니다. 링크만으로는 받을 수 없고 코드가 꼭 있어야 합니다. 코드는 링크와 다른 방법(직접 말하기 · 다른 메신저)으로 받을 사람에게만 전달하세요.')
          : t('링크는 지금만 표시됩니다. 링크를 아는 사람은 누구나 받을 수 있으니 받을 사람에게만 보내세요.'))} ${esc(t('왼쪽 메뉴의 공유 링크에서 언제든 끊을 수 있습니다.'))}</p>` });
    const input = $('input', handle.body);
    input.addEventListener('focus', () => input.select());
    $('[data-copy]', handle.body).addEventListener('click', () => LP.copyText(link, t('링크를 복사했습니다.')));
    if (code) $('[data-copy-code]', handle.body).addEventListener('click', () => LP.copyText(code, t('접근 코드를 복사했습니다.')));
    const send = $('[data-send]', handle.body);
    if (send) send.addEventListener('click', () => navigator.share({ title: share.name, url: link }).catch(() => {}));
    LP.buttons(handle, [{ label: t('닫기'), kind: 'primary', onClick: () => handle.close() }]);
    if (S.mode === 'shares') refresh();
  }

  // ── toolbar and global actions ────────────────────────────────────────────
  Object.assign(actions, {
    back: () => history.back(),
    forward: () => history.forward(),
    up: () => { if (S.parent) navigate(S.parent); },
    refresh,
    'go-root': () => navigate(boot.root),
    'search-all': () => go('search', boot.root, S.query),
    'select-none': clearSelection,
    'view-list': () => setView('list'),
    'view-grid': () => setView('grid'),
    'preview-toggle'() { S.previewOpen = !S.previewOpen; prefs.set('preview', S.previewOpen); renderChrome(); },
    'toggle-hidden'() { S.hidden = !S.hidden; prefs.set('hidden', S.hidden); refresh(); },
    'focus-search'() { closeSidebar(); $('#searchInput').focus(); },
    'new-menu': (button) => menu(button, [
      { label: t('새 폴더'), icon: 'folder-plus', onClick: () => actions['new-folder']() },
      { label: t('새 파일'), icon: 'file-plus', onClick: () => actions['new-file']() },
      { sep: true },
      { label: t('파일 업로드'), icon: 'upload', onClick: () => actions.upload() },
    ]),
    'new-folder'() {
      form({ title: t('새 폴더'), fields: [nameField(t('폴더 이름'), t('새 폴더'), 'all')], submitLabel: t('만들기'),
        onSubmit: ({ name }) => api('/explorer/api/mkdir', { method: 'POST', body: { parent: S.path, name: checkName(name) } }) }).then((ok) => { if (ok) { refresh(); refreshTree(); } });
    },
    'new-file'() {
      form({ title: t('새 파일'), fields: [nameField(t('파일 이름'), t('새 파일') + '.txt', 'stem')], submitLabel: t('만들기'),
        onSubmit: ({ name }) => api('/explorer/api/newfile', { method: 'POST', body: { parent: S.path, name: checkName(name) } }) }).then((ok) => { if (ok) refresh(); });
    },
    upload() { if (S.mode !== 'files') { toast(t('폴더를 연 상태에서 업로드하세요.')); return; } $('#fileInput').click(); },
    'sort-menu': (button) => menu(button, [
      ...(S.mode === 'search' ? [['relevance', t('관련도')]] : []), ['name', t('이름')], ['date', t('수정한 날짜')], ['size', t('크기')], ['type', t('종류')],
    ].map(([key, label]) => ({ label, checked: S.sort === key, onClick: () => setSort(key) })).concat([{ sep: true },
      { label: t('오름차순'), checked: S.order === 'asc', onClick: () => setSort(S.sort, 'asc') }, { label: t('내림차순'), checked: S.order === 'desc', onClick: () => setSort(S.sort, 'desc') }])),
    'more-menu': (button) => menu(button, [...folderActions(), { sep: true },
      { label: t('밀도: 넓게'), checked: prefs.get('density', 'cozy') !== 'compact', onClick: () => { prefs.set('density', 'cozy'); LP.applyTheme(); } },
      { label: t('밀도: 좁게'), checked: prefs.get('density', 'cozy') === 'compact', onClick: () => { prefs.set('density', 'compact'); LP.applyTheme(); } },
      { sep: true }, { label: t('키보드 단축키'), icon: 'info', onClick: shortcuts }, { label: t('설정'), icon: 'settings', onClick: () => LP.settings.open() }]),
    settings: () => { closeSidebar(); LP.settings.open(); },
    async logout() { try { const r = await api('/api/auth/logout', { method: 'POST', body: {} }); location.href = r.redirect || '/login'; } catch (error) { fail(error); } },
    'sidebar-toggle'() {
      if (LP.isMobile()) { document.body.classList.toggle('side-open'); $('#scrim').hidden = !document.body.classList.contains('side-open'); }
      else { const collapsed = !document.body.classList.contains('side-collapsed'); document.body.classList.toggle('side-collapsed', collapsed); prefs.set('sidebarCollapsed', collapsed); }
    },
    'sidebar-close': () => closeSidebar(),
  });
  function closeSidebar() { document.body.classList.remove('side-open'); $('#scrim').hidden = true; }
  function setView(view) { S.view = view; prefs.set('view', view); renderItems(0); renderChrome(); }
  function setSort(sort, order) {
    if (order) S.order = order; else if (S.sort === sort) S.order = S.order === 'asc' ? 'desc' : 'asc'; else S.order = sort === 'date' || sort === 'size' ? 'desc' : 'asc';
    S.sort = sort;
    if (sort !== 'relevance') { prefs.set('sort', sort); prefs.set('order', S.order); }
    refresh();
  }
  $('#listHead').addEventListener('click', (event) => { const b = event.target.closest('[data-sort]'); if (b) setSort(b.dataset.sort); });
  const zoom = $('#zoom');
  zoom.value = prefs.get('tile', 144);
  const applyZoom = () => document.documentElement.style.setProperty('--tile', zoom.value + 'px');
  zoom.addEventListener('input', applyZoom);
  zoom.addEventListener('change', () => prefs.set('tile', Number(zoom.value)));
  applyZoom();

  // breadcrumbs and typed paths
  const crumbsEl = $('#crumbs'), pathInput = $('#pathInput');
  crumbsEl.addEventListener('click', (event) => {
    const crumb = event.target.closest('.crumb');
    if (crumb) { if (crumb.dataset.path && !(crumb.classList.contains('current') && S.mode === 'files')) navigate(crumb.dataset.path); return; }
    if (S.mode !== 'files' || LP.isMobile()) return;
    crumbsEl.hidden = true; pathInput.hidden = false; pathInput.value = S.path; pathInput.focus(); pathInput.select();
  });
  const closePathInput = () => { pathInput.hidden = true; crumbsEl.hidden = false; };
  pathInput.addEventListener('blur', closePathInput);
  pathInput.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') { event.stopPropagation(); closePathInput(); }
    if (event.key === 'Enter') { const value = pathInput.value.trim(); closePathInput(); if (value) navigate(value.startsWith('/') ? value : join(boot.root, value)); }
  });

  // search
  const searchInput = $('#searchInput');
  $('#searchForm').addEventListener('submit', (event) => {
    event.preventDefault();
    const text = searchInput.value.trim();
    if (text) go('search', S.mode === 'files' ? S.path : boot.root, text); else if (S.mode === 'search') navigate(S.path);
    searchInput.blur();
  });
  searchInput.addEventListener('search', () => { if (!searchInput.value && S.mode === 'search') navigate(S.path); });

  // ── uploads ───────────────────────────────────────────────────────────────
  const uploads = { queue: [], active: false, done: 0, failed: 0, total: 0 };
  $('#fileInput').addEventListener('change', (event) => { enqueue(Array.from(event.target.files).map((file) => ({ file, dir: S.path }))); event.target.value = ''; });
  function enqueue(entries) {
    if (boot.readOnly) { toast(t('읽기 전용 모드입니다. 파일을 바꿀 수 없습니다.'), 'error'); return; }
    const limit = boot.uploadMaxMb * 1024 * 1024;
    for (const entry of entries) {
      if (entry.file.size > limit) { toast(t("'{name}'은(는) 업로드 제한({mb}MB)보다 큽니다.", { name: entry.file.name, mb: boot.uploadMaxMb }), 'error', 6000); continue; }
      uploads.queue.push(entry); uploads.total += 1;
    }
    renderUploads();
    if (!uploads.active) pump();
  }
  async function pump() {
    uploads.active = true;
    const made = new Set();
    while (uploads.queue.length) {
      const entry = uploads.queue.shift();
      uploads.current = entry; uploads.progress = 0;
      renderUploads();
      try {
        if (entry.mkdirs) for (const [parent, name] of entry.mkdirs) {
          const key = parent + '/' + name;
          if (made.has(key)) continue;
          made.add(key);
          try { await api('/explorer/api/mkdir', { method: 'POST', body: { parent, name } }); } catch (error) { if (error.status !== 409) throw error; }
        }
        await send(entry);
        uploads.done += 1;
      } catch (error) { uploads.failed += 1; if (!error.silent) toast(`${entry.file.name}: ${error.message}`, 'error', 6000); }
    }
    uploads.active = false; uploads.current = null;
    renderUploads();
    if (uploads.done) toast(t('{n}개 파일을 업로드했습니다.', { n: uploads.done }), 'success');
    uploads.done = 0; uploads.failed = 0; uploads.total = 0;
    refresh(); refreshTree(); loadStorage();
    setTimeout(() => { if (!uploads.active) $('#uploads').hidden = true; }, 2500);
  }
  function send(entry, attempt = 0) {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      const data = new FormData();
      data.append('files', entry.file, entry.file.name);
      xhr.open('POST', '/explorer/api/upload?path=' + q(entry.dir));
      xhr.setRequestHeader('X-CSRF-Token', LP.csrf);
      xhr.upload.onprogress = (event) => { if (event.lengthComputable) { uploads.progress = event.loaded / event.total; renderUploads(true); } };
      xhr.onerror = () => reject(new Error(t('서버에 연결할 수 없습니다.')));
      xhr.onload = () => {
        if (xhr.status >= 200 && xhr.status < 300) { resolve(); return; }
        if (xhr.status === 503 && attempt < 5) { setTimeout(() => send(entry, attempt + 1).then(resolve, reject), 800 * (attempt + 1)); return; }
        if (xhr.status === 401) { location.href = '/login'; return; }
        let detail = '';
        try { detail = JSON.parse(xhr.responseText).detail; } catch (_) { /* not JSON */ }
        reject(new Error(typeof detail === 'string' && detail ? detail : t('업로드에 실패했습니다.')));
      };
      uploads.xhr = xhr;
      xhr.send(data);
    });
  }
  function renderUploads(progressOnly) {
    const box = $('#uploads');
    if (!uploads.total) { box.hidden = true; return; }
    box.hidden = false;
    const finished = uploads.done + uploads.failed;
    const percent = Math.round(((finished + (uploads.current ? uploads.progress : 0)) / uploads.total) * 100);
    if (progressOnly && $('.meter span', box)) { $('.meter span', box).style.width = percent + '%'; $('.up-pct', box).textContent = percent + '%'; return; }
    box.innerHTML = `<div class="up-head">${icon('upload')}<strong>${esc(uploads.active ? t('업로드 중 ({a}/{b})', { a: Math.min(finished + 1, uploads.total), b: uploads.total }) : t('업로드 완료'))}</strong><span class="up-pct">${percent}%</span>
      ${uploads.active ? `<button class="ibtn" data-act="upload-cancel" aria-label="${esc(t('취소'))}">${icon('x')}</button>` : ''}</div>
      <div class="up-name">${esc(uploads.current ? uploads.current.file.name : '')}</div><div class="meter"><span style="width:${percent}%"></span></div>`;
  }
  actions['upload-cancel'] = () => { uploads.total -= uploads.queue.length; uploads.queue = []; if (uploads.xhr) uploads.xhr.abort(); };

  // drag files (and folders) in from the desktop
  let dragDepth = 0;
  const hasFiles = (event) => Array.from(event.dataTransfer?.types || []).includes('Files');
  window.addEventListener('dragenter', (event) => { if (!hasFiles(event) || S.mode !== 'files' || boot.readOnly) return; dragDepth += 1; $('#dropzone').hidden = false; });
  window.addEventListener('dragleave', (event) => { if (!hasFiles(event)) return; dragDepth = Math.max(0, dragDepth - 1); if (!dragDepth) $('#dropzone').hidden = true; });
  window.addEventListener('dragover', (event) => { if (hasFiles(event)) event.preventDefault(); });
  window.addEventListener('drop', async (event) => {
    if (!hasFiles(event)) return;
    event.preventDefault();
    dragDepth = 0; $('#dropzone').hidden = true;
    if (S.mode !== 'files' || boot.readOnly) return;
    const target = S.path;
    const roots = Array.from(event.dataTransfer.items || []).map((i) => (i.webkitGetAsEntry ? i.webkitGetAsEntry() : null)).filter(Boolean);
    if (!roots.length) { enqueue(Array.from(event.dataTransfer.files).map((file) => ({ file, dir: target }))); return; }
    const out = [];
    const readAll = (reader) => new Promise((resolve) => { const all = []; const next = () => reader.readEntries((batchList) => { if (!batchList.length) resolve(all); else { all.push(...batchList); next(); } }, () => resolve(all)); next(); });
    const walk = async (entry, dir, mkdirs) => {
      if (out.length > 5000) return;
      if (entry.isFile) { const file = await new Promise((resolve) => entry.file(resolve, () => resolve(null))); if (file) out.push({ file, dir, mkdirs }); }
      else if (entry.isDirectory) { const chain = [...mkdirs, [dir, entry.name]]; for (const child of await readAll(entry.createReader())) await walk(child, join(dir, entry.name), chain); }
    };
    for (const entry of roots) await walk(entry, target, []);
    enqueue(out);
  });

  // drag items onto a folder (list, tree, breadcrumb) to move them
  let dragging = null;
  itemsEl.addEventListener('dragstart', (event) => {
    const index = indexOf(event.target);
    if (index < 0 || boot.readOnly || !['files', 'search'].includes(S.mode)) { event.preventDefault(); return; }
    if (!S.selected.has(S.items[index].path)) select(index);
    dragging = selectedItems().map((i) => i.path);
    event.dataTransfer.effectAllowed = 'move';
    event.dataTransfer.setData('text/plain', dragging.join('\n'));
  });
  document.addEventListener('dragend', () => { dragging = null; for (const n of $$('.drop-target')) n.classList.remove('drop-target'); });
  function dropTarget(event) {
    if (!dragging) return null;
    const row = event.target.closest('#items [data-i]');
    if (row) { const item = S.items[row.dataset.i]; return item && item.is_dir && !dragging.includes(item.path) ? { node: row, path: item.path } : null; }
    const other = event.target.closest('.tree-row[data-path], .crumb[data-path], .side-item[data-path]');
    return other && !dragging.includes(other.dataset.path) ? { node: other, path: other.dataset.path } : null;
  }
  document.addEventListener('dragover', (event) => {
    const target = dropTarget(event);
    for (const n of $$('.drop-target')) if (!target || n !== target.node) n.classList.remove('drop-target');
    if (target) { event.preventDefault(); event.dataTransfer.dropEffect = 'move'; target.node.classList.add('drop-target'); }
  });
  document.addEventListener('drop', (event) => {
    const target = dropTarget(event);
    if (!target) return;
    event.preventDefault();
    const paths = dragging; dragging = null;
    moveOrCopy('move', paths, target.path);
  });

  // ── preview pane ──────────────────────────────────────────────────────────
  let previewFor = null;
  function renderPreview() {
    const pane = $('#preview');
    const list = selectedItems();
    const show = S.previewOpen && !LP.isMobile() && ['files', 'search', 'recent'].includes(S.mode);
    pane.hidden = !show;
    if (!show) { previewFor = null; pane.innerHTML = ''; return; }
    const item = list.length === 1 ? list[0] : null;
    const key = item ? item.path + item.mtime : 'n' + list.length;
    if (key === previewFor) return;
    previewFor = key;
    if (!item) { pane.innerHTML = `<div class="empty small">${icon(list.length ? 'copy' : 'panel')}<p>${esc(list.length ? t('{n}개 선택', { n: list.length }) : t('항목을 선택하면 미리보기가 표시됩니다.'))}</p></div>`; return; }
    const k = kind(item);
    let art = `<div class="pv-icon ft-${k}">${icon(k)}</div>`;
    if (hasThumb(item)) art = `<img class="pv-img" alt="" src="${thumbUrl(item, 512)}">`;
    else if (item.type === 'image' && item.size_raw < 8 * 1024 * 1024) art = `<img class="pv-img" alt="" src="${serveUrl(item.path)}">`;
    else if (item.type === 'video') art = `<video class="pv-img" controls preload="metadata" src="${serveUrl(item.path)}"></video>`;
    else if (item.type === 'audio') art += `<audio controls preload="none" src="${serveUrl(item.path)}"></audio>`;
    pane.innerHTML = `<div class="pv-art">${art}</div><h3 class="pv-name">${esc(item.name)}</h3>
      <dl class="props"><dt>${esc(t('종류'))}</dt><dd>${esc(typeLabel(item))}</dd>${item.is_dir ? '' : `<dt>${esc(t('크기'))}</dt><dd>${esc(fmtSize(item.size_raw))}</dd>`}
      <dt>${esc(t('수정한 날짜'))}</dt><dd>${esc(fmtDate(item.mtime))}</dd><dt>${esc(t('위치'))}</dt><dd>${esc(relPath(dirName(item.path)))}</dd></dl>
      <div class="pv-actions"><button class="btn primary" data-pv="open">${icon(item.is_dir ? 'folder' : 'external')}<span>${esc(t('열기'))}</span></button><button class="btn" data-pv="download">${icon('download')}<span>${esc(t('다운로드'))}</span></button></div>
      <pre class="pv-text" hidden></pre>`;
    pane.onclick = (event) => { const b = event.target.closest('[data-pv]'); if (!b) return; if (b.dataset.pv === 'open') open(item); else download([item]); };
    if (!item.is_dir && (item.type === 'text' || item.type === 'other') && item.size_raw > 0) {
      api('/explorer/api/file_info?path=' + q(item.path)).then((info) => {
        if (previewFor !== key || typeof info.content !== 'string') return;
        const pre = $('.pv-text', pane);
        pre.textContent = info.content.slice(0, 6000);
        pre.hidden = false;
      }).catch(() => {});
    }
  }

  // ── sidebar: places, favorites, folder tree, storage ──────────────────────
  function renderSidebar() {
    const places = [['files', 'home', t('전체 파일')], ['recent', 'clock', t('최근 연 파일')]];
    if (boot.sharing) places.push(['shares', 'share', t('공유 링크')]);
    if (boot.trash) places.push(['trash', 'trash', t('휴지통')]);
    $('#sidePlaces').innerHTML = places.map(([mode, name, label]) => `<button class="side-item" data-mode="${mode}" ${mode === 'files' ? `data-path="${esc(boot.root)}"` : ''}>${icon(name)}<span>${esc(label)}</span></button>`).join('');
    const favs = favorites();
    $('#favLabel').hidden = !favs.length;
    $('#sideFavs').innerHTML = favs.map((f) => `<button class="side-item" data-fav data-path="${esc(f.path)}" title="${esc(f.path)}">${icon('star')}<span>${esc(f.name)}</span></button>`).join('');
    $('#userName').textContent = boot.username;
    $('#avatar').textContent = (boot.username || '?').slice(0, 1).toUpperCase();
  }
  $('#sidebar').addEventListener('click', (event) => {
    const place = event.target.closest('.side-item[data-mode]');
    if (place) { go(place.dataset.mode, boot.root); return; }
    const fav = event.target.closest('[data-fav]');
    if (fav) { navigate(fav.dataset.path); return; }
    const brand = event.target.closest('[data-nav]');
    if (brand) { event.preventDefault(); navigate(boot.root); }
  });
  $('#sideFavs').addEventListener('contextmenu', (event) => {
    const fav = event.target.closest('[data-fav]');
    if (!fav) return;
    event.preventDefault();
    menu({ x: event.clientX, y: event.clientY }, [{ label: t('즐겨찾기에서 제거'), icon: 'star', onClick: () => toggleFavorite({ path: fav.dataset.path }) }]);
  });

  const treeEl = $('#tree');
  const tree = { open: new Set([boot.root]), children: new Map() };
  async function loadChildren(path) {
    const data = await api(`/explorer/api/list?directories_only=true&page_size=2000&path=${q(path)}${S.hidden ? '&show_hidden=true' : ''}`);
    tree.children.set(path, data.items.map((i) => ({ path: i.path, name: i.name })));
  }
  function treeHtml(path, depth) {
    const kids = tree.children.get(path) || [];
    return kids.map((kid) => {
      const isOpen = tree.open.has(kid.path);
      return `<div class="tree-row ${kid.path === S.path && S.mode === 'files' ? 'on' : ''}" data-path="${esc(kid.path)}" style="--d:${depth}"><button class="twist ${isOpen ? 'open' : ''}" data-twist aria-label="${esc(t('펼치기'))}">${icon('chevron-right')}</button>${icon('folder')}<span>${esc(kid.name)}</span></div>${isOpen ? treeHtml(kid.path, depth + 1) : ''}`;
    }).join('');
  }
  const renderTree = () => { treeEl.innerHTML = treeHtml(boot.root, 0) || `<div class="tree-empty">${esc(t('하위 폴더가 없습니다.'))}</div>`; };
  async function expandTreeTo(path) {
    try {
      if (!tree.children.has(boot.root)) await loadChildren(boot.root);
      if (path.startsWith(boot.root + '/')) {
        let current = boot.root;
        for (const part of path.slice(boot.root.length + 1).split('/')) {
          current = join(current, part);
          tree.open.add(current);
          if (!tree.children.has(current)) await loadChildren(current);
        }
      }
    } catch (_) { /* a folder on the way may be unreadable: show what we have */ }
    renderTree();
    const on = $('.tree-row.on', treeEl);
    if (on) on.scrollIntoView({ block: 'nearest' });
  }
  async function refreshTree() {
    const paths = [boot.root, ...tree.open].filter((p, i, a) => a.indexOf(p) === i && (p === boot.root || tree.children.has(p)));
    await Promise.all(paths.map((p) => loadChildren(p).catch(() => tree.children.delete(p))));
    renderTree();
  }
  treeEl.addEventListener('click', async (event) => {
    const row = event.target.closest('.tree-row');
    if (!row) return;
    const path = row.dataset.path;
    if (event.target.closest('[data-twist]')) {
      if (tree.open.has(path)) tree.open.delete(path);
      else { tree.open.add(path); if (!tree.children.has(path)) { try { await loadChildren(path); } catch (error) { fail(error); } } }
      renderTree();
    } else navigate(path);
  });

  async function loadStorage() {
    try {
      const s = await api('/explorer/api/stats');
      const percent = s.total ? Math.round((s.used / s.total) * 100) : 0;
      $('#storage').hidden = false;
      $('#storageText').textContent = t('{free} 남음 / {total}', { free: fmtSize(s.free), total: fmtSize(s.total) });
      $('#storagePct').textContent = percent + '%';
      $('#storageBar').style.width = percent + '%';
      $('#storageBar').classList.toggle('warn', percent >= 90);
    } catch (_) { /* optional */ }
  }

  // ── trash ─────────────────────────────────────────────────────────────────
  async function loadTrash(token) {
    const data = await api('/explorer/api/trash/list', { signal: S.abort.signal });
    if (token !== S.token) return;
    S.loading = false; S.items = data.items; S.total = data.total;
    itemsEl.className = 'items list plain';
    itemsEl.innerHTML = data.items.length ? `<div class="plain-head"><span>${esc(t('삭제한 항목은 설정한 보관 기간이 지나면 자동으로 지워집니다.'))}</span>${boot.readOnly ? '' : `<button class="btn danger small" data-trash="empty">${icon('trash')}<span>${esc(t('휴지통 비우기'))}</span></button>`}</div>` + data.items.map((item, i) => `
      <div class="row plain ft-${item.is_dir ? 'folder' : 'file'}" data-i="${i}"><div class="c-name"><span class="ficon">${icon(item.is_dir ? 'folder' : 'file')}</span><span class="row-text"><span class="row-name">${esc(item.name)}</span><span class="row-sub">${esc(relPath(dirName(item.original_path)))}</span></span></div>
      <div class="c-date">${esc(fmtAgo(item.deleted_at))}</div><div class="c-size">${item.is_dir ? '' : esc(fmtSize(item.size_raw))}</div>
      <div class="c-acts">${boot.readOnly ? '' : `<button class="btn small" data-trash="restore">${icon('restore')}<span>${esc(t('복원'))}</span></button><button class="ibtn danger" data-trash="delete" aria-label="${esc(t('영구 삭제'))}" title="${esc(t('영구 삭제'))}">${icon('trash')}</button>`}</div></div>`).join('')
      : emptyState('trash', t('휴지통이 비어 있습니다.'));
    renderChrome();
  }
  itemsEl.addEventListener('click', async (event) => {
    const button = event.target.closest('[data-trash]');
    if (!button || S.mode !== 'trash') return;
    const item = S.items[indexOf(button)];
    try {
      if (button.dataset.trash === 'empty') {
        if (!(await confirm({ title: t('휴지통 비우기'), message: t('휴지통의 모든 항목을 영구적으로 삭제할까요? 되돌릴 수 없습니다.'), okLabel: t('비우기'), danger: true }))) return;
        await api('/explorer/api/trash/empty', { method: 'DELETE', body: {} });
      } else if (button.dataset.trash === 'restore') { await api('/explorer/api/trash/restore', { method: 'POST', body: { id: item.id } }); toast(t("'{name}'을(를) 복원했습니다.", { name: item.name }), 'success'); refreshTree(); }
      else {
        if (!(await confirm({ title: t('영구 삭제'), message: t("'{name}'을(를) 영구적으로 삭제할까요? 되돌릴 수 없습니다.", { name: item.name }), okLabel: t('삭제'), danger: true }))) return;
        await api('/explorer/api/trash/' + item.id, { method: 'DELETE', body: {} });
      }
      refresh(); loadStorage();
    } catch (error) { fail(error); }
  });

  // ── share links ───────────────────────────────────────────────────────────
  async function loadShares(token) {
    const data = await api('/api/shares', { signal: S.abort.signal });
    if (token !== S.token) return;
    S.loading = false; S.items = data.shares; S.total = data.shares.length;
    itemsEl.className = 'items list plain';
    itemsEl.innerHTML = data.shares.length ? `<div class="plain-head"><span>${esc(t('{count}개 · 시간이 지나면 저절로 사라집니다. 링크 주소는 만들 때만 표시됩니다.', { count: data.shares.length }))}</span><button class="btn danger small" data-share="all">${icon('trash')}<span>${esc(t('모두 끊기'))}</span></button></div>` + data.shares.map((s, i) => `
      <div class="row plain share-row ft-${s.kind === 'dir' ? 'archive' : 'file'}" data-i="${i}"><div class="c-name"><span class="ficon">${icon(s.kind === 'dir' ? 'archive' : 'file')}</span><span class="row-text"><span class="row-name">${esc(s.name)}${s.has_code ? `<i class="tag">${icon('key')}${esc(t('코드'))}</i>` : ''}</span><span class="row-sub">${esc(relPath(s.path))}</span></span></div>
      <div class="c-date">${esc(shareLeft(s))}</div><div class="c-size">${esc(fmtSize(s.size))}</div>
      <div class="c-acts"><button class="btn small" data-share="open">${icon('folder')}<span>${esc(t('위치 열기'))}</span></button><button class="btn danger small" data-share="revoke">${icon('x')}<span>${esc(t('끊기'))}</span></button></div></div>`).join('')
      : emptyState('share', t('공유 중인 링크가 없습니다.'), `<p class="empty-hint">${esc(t('파일이나 폴더를 우클릭해서 공유 링크를 만들 수 있습니다.'))}</p>`);
    renderChrome();
  }
  itemsEl.addEventListener('click', async (event) => {
    const button = event.target.closest('[data-share]');
    if (!button || S.mode !== 'shares') return;
    const share = S.items[indexOf(button)];
    try {
      if (button.dataset.share === 'open') { navigate(share.kind === 'dir' ? share.path : dirName(share.path)); return; }
      if (button.dataset.share === 'all') {
        if (!(await confirm({ title: t('모든 공유 링크 끊기'), message: t('모든 공유 링크를 끊을까요? 이미 보낸 링크로도 더 이상 받을 수 없습니다.'), okLabel: t('모두 끊기'), danger: true }))) return;
        await api('/api/shares', { method: 'DELETE', body: {} });
      } else await api('/api/shares/' + share.id, { method: 'DELETE', body: {} });
      toast(t('링크를 끊었습니다. 이제 받을 수 없습니다.'), 'success');
      refresh();
    } catch (error) { fail(error); }
  });

  // ── keyboard ──────────────────────────────────────────────────────────────
  function shortcuts() {
    const rows = [['/', t('검색')], ['Enter', t('열기')], ['Space', t('미리 보기')], ['Backspace', t('상위 폴더')], ['F2', t('이름 바꾸기')], ['Delete', t('삭제')], ['Ctrl + A', t('모두 선택')], ['Ctrl + C / X / V', t('복사 / 잘라내기 / 붙여넣기')], ['↑ ↓ ← →', t('항목 이동')], ['Shift + ↑ ↓', t('범위 선택')], ['Esc', t('선택 해제 / 닫기')], ['Ctrl + S', t('편집기에서 저장')]];
    LP.dialog({ title: t('키보드 단축키'), body: `<dl class="keys">${rows.map(([k, v]) => `<dt><kbd>${esc(k)}</kbd></dt><dd>${esc(v)}</dd>`).join('')}</dl>` });
  }
  document.addEventListener('keydown', (event) => {
    if ($('#layer').childElementCount || event.target.closest('input, textarea, select, [contenteditable]')) return;
    const list = selectedItems();
    const mod = event.ctrlKey || event.metaKey;
    const listing = ['files', 'search', 'recent'].includes(S.mode);
    const key = event.key;
    if (key === '/' && !mod) { event.preventDefault(); searchInput.focus(); return; }
    if (!listing) return;
    if (mod && key.toLowerCase() === 'a') { event.preventDefault(); selectAll(); }
    else if (mod && key.toLowerCase() === 'c' && list.length && !boot.readOnly && !String(getSelection())) { setClipboard('copy', list); }
    else if (mod && key.toLowerCase() === 'x' && list.length && !boot.readOnly) { setClipboard('cut', list); }
    else if (mod && key.toLowerCase() === 'v' && S.clipboard && !boot.readOnly) { paste(); }
    else if (key === 'Escape') clearSelection();
    else if (key === 'Enter' && list.length === 1) open(list[0]);
    else if (key === ' ' && list.length === 1 && !list[0].is_dir) { event.preventDefault(); open(list[0]); }
    else if (key === 'Backspace' && S.parent && S.mode === 'files') { event.preventDefault(); navigate(S.parent); }
    else if (key === 'F2' && list.length === 1 && !boot.readOnly) { event.preventDefault(); rename(list[0]); }
    else if (key === 'Delete' && list.length && !boot.readOnly && S.mode !== 'recent') remove(list);
    else if (['ArrowDown', 'ArrowUp', 'ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(key) && S.items.length) {
      event.preventDefault();
      let per = 1;
      if (S.view === 'grid') { const first = itemsEl.firstElementChild; per = first ? Math.max(1, Math.floor(itemsEl.clientWidth / first.offsetWidth)) : 1; }
      const current = S.anchor < 0 ? -1 : S.anchor;
      const step = { ArrowDown: per, ArrowUp: -per, ArrowRight: 1, ArrowLeft: -1 }[key];
      let next = key === 'Home' ? 0 : key === 'End' ? S.items.length - 1 : current < 0 ? 0 : current + (S.view === 'list' && (key === 'ArrowLeft' || key === 'ArrowRight') ? 0 : step);
      next = Math.max(0, Math.min(S.items.length - 1, next));
      if (event.shiftKey && S.anchor >= 0) { const anchor = S.anchor; select(next, { range: true }); S.anchor = anchor; S.cursor = next; }
      else select(next);
      const node = itemsEl.querySelector(`[data-i="${next}"]`);
      if (node) node.scrollIntoView({ block: 'nearest' });
    }
  });

  // ── start ─────────────────────────────────────────────────────────────────
  LP.explorer = { refresh, navigate, state: S, serveUrl, downloadUrl, kind, typeLabel, relPath, dirName, shareDialog, download, properties, loadStorage };
  if (prefs.get('sidebarCollapsed', false) && !LP.isMobile()) document.body.classList.add('side-collapsed');
  renderSidebar();
  loadStorage();
  route();
  // once per browser session: suggest two-factor sign-in if nothing protects the password yet
  setTimeout(() => LP.settings && LP.settings.nudge && LP.settings.nudge(), 1500);
})();
