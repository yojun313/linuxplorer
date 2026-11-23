// Full-screen viewer: images (with slideshow), video, audio, PDF and a text editor with save.
(function () {
  'use strict';
  const LP = window.LP;
  const { $, el, esc, t, icon, api, fail, toast, confirm, fmtSize, fmtDate, boot } = LP;
  const q = encodeURIComponent;
  const serve = (item) => `/explorer/serve_file?path=${q(item.path)}&m=${Math.floor(item.mtime || 0)}`;

  let V = null; // { item, list, index, node, editor, timer }

  function viewKind(item) {
    if (item.type === 'image') return 'image';
    if (item.type === 'video') return 'video';
    if (item.type === 'audio') return 'audio';
    if (item.ext === '.pdf') return 'pdf';
    if (item.type === 'text' || item.type === 'other') return 'text';
    return 'none';
  }

  function open(item, siblings) {
    if (V) destroy();
    const list = siblings && siblings.length ? siblings : [item];
    const node = el(`<div class="viewer" role="dialog" aria-modal="true">
      <header class="vw-head">
        <button class="ibtn" data-vw="close" aria-label="${esc(t('닫기'))}">${icon('arrow-left')}</button>
        <div class="vw-title"><strong></strong><small></small></div>
        <div class="vw-tools"></div>
      </header>
      <div class="vw-stage"></div>
      <button class="vw-nav prev" data-vw="prev" aria-label="${esc(t('이전'))}">${icon('chevron-left')}</button>
      <button class="vw-nav next" data-vw="next" aria-label="${esc(t('다음'))}">${icon('chevron-right')}</button>
    </div>`);
    $('#layer').appendChild(node);
    V = { item, list, index: Math.max(0, list.findIndex((i) => i.path === item.path)), node, editor: null, timer: null };
    node.addEventListener('click', onClick);
    document.addEventListener('keydown', onKey, true);
    history.pushState({ viewer: true }, '');
    show();
  }

  function destroy() {
    if (!V) return;
    clearInterval(V.timer);
    document.removeEventListener('keydown', onKey, true);
    for (const media of V.node.querySelectorAll('video, audio')) { media.pause(); media.removeAttribute('src'); media.load(); }
    V.node.remove();
    V = null;
  }
  async function close(fromHistory) {
    if (!V) return;
    if (V.editor && V.editor.dirty && !(await confirm({ title: t('저장하지 않은 변경'), message: t('저장하지 않은 내용이 있습니다. 닫을까요?'), okLabel: t('저장 안 함'), danger: true }))) {
      if (fromHistory) history.pushState({ viewer: true }, '');
      return;
    }
    const changed = V.editor && V.editor.saved;
    destroy();
    if (!fromHistory && history.state && history.state.viewer) history.back();
    if (changed && LP.explorer) LP.explorer.refresh();
  }
  // The browser's Back button closes the viewer instead of leaving the folder.
  window.addEventListener('popstate', (event) => {
    if (!V) return;
    event.stopImmediatePropagation();
    close(true);
  });

  function tools() {
    const item = V.item;
    const kind = viewKind(item);
    const many = V.list.filter((i) => i.type === 'image').length > 1 && kind === 'image';
    const list = [
      kind === 'text' && V.editor && V.editor.writable && !V.editor.editing && { act: 'edit', name: 'edit', label: t('편집') },
      kind === 'text' && V.editor && V.editor.editing && { act: 'save', name: 'save', label: t('저장'), primary: true },
      kind === 'text' && { act: 'wrap', name: 'text', label: t('줄 바꿈') },
      kind === 'image' && { act: 'zoom', name: 'zoom-in', label: t('실제 크기 / 화면 맞춤') },
      many && { act: 'slideshow', name: V.timer ? 'pause' : 'play', label: t('슬라이드 쇼') },
      { act: 'download', name: 'download', label: t('다운로드') },
      boot.sharing && LP.explorer && { act: 'share', name: 'share', label: t('공유 링크 만들기') },
      LP.explorer && { act: 'props', name: 'info', label: t('속성') },
    ].filter(Boolean);
    $('.vw-tools', V.node).innerHTML = list.map((b) => `<button class="${b.primary ? 'btn primary' : 'ibtn'}" data-vw="${b.act}" title="${esc(b.label)}" aria-label="${esc(b.label)}">${icon(b.name)}${b.primary ? `<span>${esc(b.label)}</span>` : ''}</button>`).join('');
  }

  function show() {
    const item = V.item;
    const stage = $('.vw-stage', V.node);
    const kind = viewKind(item);
    V.editor = null;
    $('.vw-title strong', V.node).textContent = item.name;
    $('.vw-title small', V.node).textContent = [fmtSize(item.size_raw), fmtDate(item.mtime), V.list.length > 1 ? `${V.index + 1} / ${V.list.length}` : ''].filter(Boolean).join(' · ');
    V.node.classList.toggle('single', V.list.length < 2);
    V.node.dataset.kind = kind;
    stage.className = 'vw-stage';
    if (kind === 'image') {
      stage.innerHTML = `<img class="vw-img" alt="${esc(item.name)}" src="${serve(item)}">`;
      const next = V.list[V.index + 1];
      if (next && next.type === 'image' && next.size_raw < 12 * 1024 * 1024) new Image().src = serve(next);
    } else if (kind === 'video') stage.innerHTML = `<video class="vw-media" controls autoplay playsinline src="${serve(item)}"></video>`;
    else if (kind === 'audio') stage.innerHTML = `<div class="vw-audio">${icon('music')}<p>${esc(item.name)}</p><audio controls autoplay src="${serve(item)}"></audio></div>`;
    else if (kind === 'pdf') stage.innerHTML = `<iframe class="vw-frame" title="${esc(item.name)}" src="${serve(item)}"></iframe>`;
    else if (kind === 'text') { stage.innerHTML = '<div class="vw-wait"><span class="spinner"></span></div>'; loadText(item); }
    else stage.innerHTML = fallback(item, t('이 형식은 미리 볼 수 없습니다.'));
    tools();
  }
  const fallback = (item, message) => `<div class="vw-none">${icon('file')}<p>${esc(message)}</p><button class="btn primary" data-vw="download">${icon('download')}<span>${esc(t('다운로드'))} (${esc(fmtSize(item.size_raw))})</span></button></div>`;

  // ── text: view first, edit on request ─────────────────────────────────────
  async function loadText(item) {
    const stage = $('.vw-stage', V.node);
    const current = V;
    let data, truncated = false;
    try { data = await api('/explorer/api/text?path=' + q(item.path)); }
    catch (error) {
      if (current !== V || V.item !== item) return;
      if (error.status !== 413 && error.status !== 415) { stage.innerHTML = fallback(item, error.message); return; }
      if (error.status === 415 && item.type !== 'text') { stage.innerHTML = fallback(item, t('이 형식은 미리 볼 수 없습니다.')); return; }
      try {
        const info = await api('/explorer/api/file_info?path=' + q(item.path));
        if (typeof info.content !== 'string') throw error;
        data = { content: info.content, writable: false, mtime_ns: null };
        truncated = !!info.content_truncated;
      } catch (_) { stage.innerHTML = fallback(item, error.message); return; }
    }
    if (current !== V || V.item !== item) return;
    stage.className = 'vw-stage text';
    stage.innerHTML = `${truncated ? `<div class="vw-note">${icon('info')}${esc(t('큰 파일이라 앞부분만 표시합니다. 전체 내용은 다운로드해서 보세요.'))}</div>` : ''}
      <div class="editor"><pre class="gutter" aria-hidden="true"></pre><textarea class="code-area" spellcheck="false" autocapitalize="off" autocomplete="off" wrap="off" readonly></textarea></div>`;
    const area = $('.code-area', stage), gutter = $('.gutter', stage);
    area.value = data.content;
    const editor = V.editor = { area, gutter, writable: !!data.writable && !truncated, editing: false, dirty: false, saved: false, mtime: data.mtime_ns, lines: 0 };
    const numbers = () => {
      const count = area.value.split('\n').length;
      if (count === editor.lines) return;
      editor.lines = count;
      let out = '';
      for (let i = 1; i <= count; i += 1) out += i + '\n';
      gutter.textContent = out;
    };
    numbers();
    area.addEventListener('scroll', () => { gutter.scrollTop = area.scrollTop; });
    area.addEventListener('input', () => { if (!editor.dirty) { editor.dirty = true; markTitle(); } numbers(); });
    area.addEventListener('keydown', (event) => {
      if (event.key !== 'Tab' || !editor.editing) return;
      event.preventDefault();
      area.setRangeText('  ', area.selectionStart, area.selectionEnd, 'end');
      area.dispatchEvent(new Event('input'));
    });
    if (LP.prefs.get('wrap', false)) setWrap(true);
    tools();
  }
  const markTitle = () => { $('.vw-title strong', V.node).textContent = (V.editor && V.editor.dirty ? '● ' : '') + V.item.name; };
  function setWrap(on) {
    const editor = V.editor;
    editor.area.wrap = on ? 'soft' : 'off';
    editor.area.classList.toggle('wrapped', on);
    editor.gutter.hidden = on; // line numbers no longer line up with wrapped lines
  }
  async function save(force) {
    const editor = V.editor;
    if (!editor || !editor.editing) return;
    try {
      const result = await api('/explorer/api/text', { method: 'PUT', body: { path: V.item.path, content: editor.area.value, mtime_ns: force ? null : editor.mtime } });
      editor.mtime = result.mtime_ns; editor.dirty = false; editor.saved = true;
      V.item.size_raw = result.size;
      markTitle();
      toast(t('저장했습니다.'), 'success', 1800);
    } catch (error) {
      if (error.status === 409 && !force) {
        if (await confirm({ title: t('파일이 변경되었습니다'), message: t('여는 동안 다른 곳에서 이 파일이 바뀌었습니다. 지금 내용으로 덮어쓸까요?'), okLabel: t('덮어쓰기'), danger: true })) save(true);
      } else fail(error);
    }
  }

  // ── controls ──────────────────────────────────────────────────────────────
  async function step(delta) {
    if (!V || V.list.length < 2) return;
    if (V.editor && V.editor.dirty && !(await confirm({ title: t('저장하지 않은 변경'), message: t('저장하지 않은 내용이 있습니다. 닫을까요?'), okLabel: t('저장 안 함'), danger: true }))) return;
    V.index = (V.index + delta + V.list.length) % V.list.length;
    V.item = V.list[V.index];
    show();
  }
  function slideshow() {
    if (V.timer) { clearInterval(V.timer); V.timer = null; tools(); return; }
    V.timer = setInterval(() => {
      const images = V.list.map((item, index) => ({ item, index })).filter((e) => e.item.type === 'image');
      const at = images.findIndex((e) => e.index === V.index);
      const next = images[(at + 1) % images.length];
      V.index = next.index; V.item = next.item;
      show();
    }, 3500);
    tools();
  }
  function onClick(event) {
    const target = event.target.closest('[data-vw]');
    if (!target) {
      if (event.target.classList.contains('vw-img')) event.target.classList.toggle('actual');
      else if (event.target.classList.contains('vw-stage') && V.node.dataset.kind === 'image') close();
      return;
    }
    const act = target.dataset.vw;
    if (act === 'close') close();
    else if (act === 'prev') step(-1);
    else if (act === 'next') step(1);
    else if (act === 'download') LP.explorer ? LP.explorer.download([V.item]) : (location.href = `/explorer/download_file?path=${q(V.item.path)}`);
    else if (act === 'zoom') { const img = $('.vw-img', V.node); if (img) img.classList.toggle('actual'); }
    else if (act === 'slideshow') slideshow();
    else if (act === 'share') LP.explorer.shareDialog(V.item);
    else if (act === 'props') LP.explorer.properties(V.item);
    else if (act === 'wrap' && V.editor) { const on = !V.editor.area.classList.contains('wrapped'); LP.prefs.set('wrap', on); setWrap(on); }
    else if (act === 'edit' && V.editor) { V.editor.editing = true; V.editor.area.readOnly = false; V.editor.area.focus(); tools(); }
    else if (act === 'save') save();
  }
  function onKey(event) {
    if (!V || $('#layer').lastElementChild !== V.node) return; // a dialog is open on top
    const typing = event.target.closest('textarea, input');
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's') { event.preventDefault(); event.stopPropagation(); save(); return; }
    if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); close(); return; }
    if (typing && !typing.readOnly) return;
    if (event.key === 'ArrowLeft' && !typing) { event.stopPropagation(); step(-1); }
    else if (event.key === 'ArrowRight' && !typing) { event.stopPropagation(); step(1); }
    else event.stopPropagation();
  }
  window.addEventListener('beforeunload', (event) => { if (V && V.editor && V.editor.dirty) { event.preventDefault(); event.returnValue = ''; } });

  LP.viewer = { open, close };
})();
