// The public page behind a share link: one file, or a read-only folder listing.
(function () {
  'use strict';
  const { $, esc, t, icon, api, fmtSize, fmtDate, fmtLeft, boot } = window.LP;
  const share = boot.share || {};
  const base = `/s/${share.token}`;
  const q = encodeURIComponent;
  const fileUrl = (sub, dl) => `${base}/file?sub=${q(sub)}${dl ? '&dl=1' : ''}`;
  const IMAGE = /\.(png|jpe?g|gif|webp|bmp|svg|avif)$/i, VIDEO = /\.(mp4|webm|mov|m4v|ogv)$/i, AUDIO = /\.(mp3|wav|flac|m4a|aac|ogg)$/i, PDF = /\.pdf$/i;
  const kindOf = (name, isDir) => (isDir ? 'folder' : IMAGE.test(name) ? 'image' : VIDEO.test(name) ? 'video' : AUDIO.test(name) ? 'music' : /\.(zip|tar|gz|7z|rar|xz|bz2)$/i.test(name) ? 'archive' : 'file');

  const unlock = $('#unlockForm');
  if (unlock) {
    unlock.addEventListener('submit', async (event) => {
      event.preventDefault();
      const error = $('#unlockError');
      error.hidden = true;
      unlock.querySelector('button').disabled = true;
      try { await api(`${base}/unlock`, { method: 'POST', public: true, body: { password: $('#sharePassword').value } }); location.reload(); }
      catch (failure) { error.textContent = failure.message; error.hidden = false; unlock.querySelector('button').disabled = false; $('#sharePassword').select(); }
    });
    return;
  }
  const body = $('#shareBody');
  if (!body) return;
  $('#shareMeta').textContent = `${t('읽기 전용')} · ${fmtLeft(share.expires)}`;

  async function showFile() {
    let info = {};
    try { info = await api(`${base}/info`, { public: true }); } catch (_) { /* size is optional */ }
    const name = share.name;
    let view = `<div class="big-icon">${icon(kindOf(name, false))}</div>`;
    if (IMAGE.test(name)) view = `<img class="share-media" alt="${esc(name)}" src="${fileUrl('')}">`;
    else if (VIDEO.test(name)) view = `<video class="share-media" controls playsinline src="${fileUrl('')}"></video>`;
    else if (AUDIO.test(name)) view += `<audio controls src="${fileUrl('')}"></audio>`;
    else if (PDF.test(name)) view = `<iframe class="share-frame" title="${esc(name)}" src="${fileUrl('')}"></iframe>`;
    body.innerHTML = `<div class="share-file">${view}<a class="btn primary" href="${fileUrl('', true)}" download>${icon('download')}<span>${esc(t('다운로드'))}${info.size_raw != null ? ` (${esc(fmtSize(info.size_raw))})` : ''}</span></a></div>`;
  }

  async function showFolder() {
    const sub = decodeURIComponent(location.hash.replace(/^#/, ''));
    body.innerHTML = '<div class="vw-wait"><span class="spinner"></span></div>';
    let data;
    try { data = await api(`${base}/list?sub=${q(sub)}`, { public: true }); }
    catch (error) { body.innerHTML = `<div class="empty">${icon('alert')}<p>${esc(error.message)}</p></div>`; return; }
    const crumbs = $('#shareCrumbs');
    const parts = data.sub ? data.sub.split('/') : [];
    crumbs.hidden = false;
    crumbs.innerHTML = `<a class="crumb" href="#">${icon('folder')}<span>${esc(share.name)}</span></a>` + parts.map((part, i) => `${icon('chevron-right', 'sep')}<a class="crumb ${i === parts.length - 1 ? 'current' : ''}" href="#${q(parts.slice(0, i + 1).join('/'))}"><span>${esc(part)}</span></a>`).join('');
    if (!data.items.length) { body.innerHTML = `<div class="empty">${icon('folder')}<p>${esc(t('이 폴더는 비어 있습니다.'))}</p></div>`; return; }
    body.innerHTML = '<div class="items list plain">' + data.items.map((item) => {
      const k = kindOf(item.name, item.is_dir);
      const href = item.is_dir ? `#${q(item.sub)}` : fileUrl(item.sub);
      return `<div class="row plain ft-${k}"><div class="c-name"><span class="ficon">${icon(k)}</span><a class="row-name" href="${esc(href)}" ${item.is_dir ? '' : 'target="_blank" rel="noopener"'}>${esc(item.name)}</a></div>
        <div class="c-date">${esc(fmtDate(item.mtime))}</div><div class="c-size">${item.is_dir ? '' : esc(fmtSize(item.size_raw))}</div>
        <div class="c-acts">${item.is_dir ? '' : `<a class="ibtn" href="${esc(fileUrl(item.sub, true))}" download aria-label="${esc(t('다운로드'))}" title="${esc(t('다운로드'))}">${icon('download')}</a>`}</div></div>`;
    }).join('') + '</div>' + (data.truncated || data.total_pages > 1 ? `<p class="field-hint">${esc(t('항목이 너무 많아 일부만 표시했습니다.'))}</p>` : '');
  }

  if (share.is_dir) { window.addEventListener('hashchange', showFolder); showFolder(); } else showFile();
})();
