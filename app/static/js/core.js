// Shared by every page: translation, API calls, dialogs, menus, toasts, theme, passkeys and the
// "confirm it's you" step. No framework, no build step, no external request.
(function () {
  'use strict';

  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));
  const readJson = (id) => { try { return JSON.parse(document.getElementById(id)?.textContent || 'null'); } catch (_) { return null; } };

  const I18N = readJson('i18n') || {};
  const SPRITE = readJson('sprite') || '/static/icons.svg';
  const boot = readJson('boot') || {};
  const csrf = $('meta[name="csrf-token"]')?.content || '';
  const lang = document.documentElement.lang || 'ko';

  function t(text, values) {
    let out = Object.prototype.hasOwnProperty.call(I18N, text) ? I18N[text] : text;
    if (values) for (const key of Object.keys(values)) out = out.split('{' + key + '}').join(values[key]);
    return out;
  }
  const esc = (value) => String(value ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const icon = (name, cls = '') => `<svg class="ic ${cls}" aria-hidden="true"><use href="${SPRITE}#${name}"/></svg>`;
  const el = (html) => { const tpl = document.createElement('template'); tpl.innerHTML = html.trim(); return tpl.content.firstElementChild; };
  const isMobile = () => matchMedia('(max-width: 820px)').matches;

  // ── formatting ────────────────────────────────────────────────────────────
  function fmtSize(bytes) {
    if (bytes == null || isNaN(bytes)) return '';
    const units = ['B', 'KB', 'MB', 'GB', 'TB', 'PB'];
    let value = Number(bytes), index = 0;
    while (value >= 1024 && index < units.length - 1) { value /= 1024; index += 1; }
    return (index === 0 ? String(value) : value.toFixed(value >= 100 ? 0 : 1)) + ' ' + units[index];
  }
  const pad = (n) => String(n).padStart(2, '0');
  function fmtDate(seconds, withTime = true) {
    if (!seconds) return '';
    const d = new Date(seconds * 1000);
    const day = `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
    return withTime ? `${day} ${pad(d.getHours())}:${pad(d.getMinutes())}` : day;
  }
  function fmtAgo(seconds) {
    if (!seconds) return '';
    const diff = Date.now() / 1000 - seconds;
    if (diff < 60) return t('방금 전');
    if (diff < 3600) return t('{n}분 전', { n: Math.floor(diff / 60) });
    if (diff < 86400) return t('{n}시간 전', { n: Math.floor(diff / 3600) });
    if (diff < 86400 * 30) return t('{n}일 전', { n: Math.floor(diff / 86400) });
    return fmtDate(seconds, false);
  }
  function fmtLeft(seconds) {
    const diff = seconds - Date.now() / 1000;
    if (diff <= 0) return t('만료됨');
    if (diff < 3600) return t('{n}분 남음', { n: Math.max(1, Math.floor(diff / 60)) });
    if (diff < 86400 * 2) return t('{n}시간 남음', { n: Math.floor(diff / 3600) });
    return t('{n}일 남음', { n: Math.floor(diff / 86400) });
  }

  // ── toasts ────────────────────────────────────────────────────────────────
  function toast(message, kind = 'info', ms = 3600) {
    const host = $('#toasts');
    if (!host || !message) return;
    const node = el(`<div class="toast ${kind}">${icon(kind === 'error' ? 'alert' : kind === 'success' ? 'check' : 'info')}<span>${esc(message)}</span></div>`);
    host.appendChild(node);
    setTimeout(() => { node.classList.add('out'); setTimeout(() => node.remove(), 220); }, ms);
  }

  // ── API ───────────────────────────────────────────────────────────────────
  class Cancelled extends Error { constructor() { super('cancelled'); this.silent = true; } }

  async function api(url, opts = {}) {
    const init = { method: opts.method || 'GET', credentials: 'same-origin', headers: { 'X-CSRF-Token': csrf }, signal: opts.signal };
    if (opts.body !== undefined) { init.headers['Content-Type'] = 'application/json'; init.body = JSON.stringify(opts.body); }
    let response;
    try { response = await fetch(url, init); }
    catch (error) { if (error.name === 'AbortError') throw error; throw new Error(t('서버에 연결할 수 없습니다.')); }
    let data = null;
    try { data = await response.json(); } catch (_) { /* not JSON */ }
    if (response.ok) return data;
    const detail = data && typeof data.detail === 'string' ? data.detail : '';
    if (response.status === 401 && !opts.public) { location.href = '/login'; throw new Cancelled(); }
    if (response.status === 409 && detail === 'setup_required') { location.href = '/setup'; throw new Cancelled(); }
    if (response.status === 403 && detail === 'reauth_required' && !opts._retried) {
      await reauth();
      return api(url, { ...opts, _retried: true });
    }
    const error = new Error(detail || t('요청이 실패했습니다.'));
    error.status = response.status;
    throw error;
  }
  const fail = (error) => { if (error && !error.silent && error.name !== 'AbortError') toast(error.message, 'error', 5000); };

  // ── layers: dialogs and menus ─────────────────────────────────────────────
  const stack = [];
  function dialog({ title = '', subtitle = '', body = '', wide = false, className = '', onClose, dismissable = true } = {}) {
    const overlay = el(`<div class="overlay ${className}"><div class="dialog ${wide ? 'wide' : ''}" role="dialog" aria-modal="true">
      <header class="dlg-head"><div><h2>${esc(title)}</h2>${subtitle ? `<p>${esc(subtitle)}</p>` : ''}</div>
      <button class="ibtn" data-close aria-label="${esc(t('닫기'))}">${icon('x')}</button></header>
      <div class="dlg-body"></div><footer class="dlg-foot" hidden></footer></div></div>`);
    const bodyEl = $('.dlg-body', overlay);
    if (typeof body === 'string') bodyEl.innerHTML = body; else if (body) bodyEl.appendChild(body);
    const previous = document.activeElement;
    let closed = false;
    const handle = {
      el: overlay, body: bodyEl, foot: $('.dlg-foot', overlay),
      close(result) {
        if (closed) return;
        closed = true;
        stack.splice(stack.indexOf(handle), 1);
        overlay.classList.add('out');
        setTimeout(() => overlay.remove(), 160);
        if (previous && previous.focus) try { previous.focus({ preventScroll: true }); } catch (_) { /* gone */ }
        if (onClose) onClose(result);
      },
      dismissable,
      setTitle(text) { $('h2', overlay).textContent = text; },
    };
    overlay.addEventListener('mousedown', (event) => { if (event.target === overlay && dismissable) handle.close(); });
    $('[data-close]', overlay).addEventListener('click', () => handle.close());
    if (!dismissable) $('[data-close]', overlay).hidden = true;
    $('#layer').appendChild(overlay);
    stack.push(handle);
    setTimeout(() => {
      const box = $('.dialog', overlay);
      const focus = $('[autofocus]', box) || $('input:not([type=hidden]):not([readonly]), textarea, select', box) || $('.dlg-foot .btn.primary', box) || $('.dlg-foot .btn', box) || $('button', box);
      if (focus) focus.focus();
    }, 30);
    return handle;
  }
  document.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape') return;
    if (closeMenu()) { event.stopPropagation(); return; }
    const top = stack[stack.length - 1];
    if (top && top.dismissable) { event.stopPropagation(); top.close(); }
  }, true);

  function buttons(handle, list) {
    handle.foot.hidden = false;
    handle.foot.innerHTML = '';
    for (const item of list) {
      const button = el(`<button type="button" class="btn ${item.kind || ''}">${item.icon ? icon(item.icon) : ''}<span>${esc(item.label)}</span></button>`);
      button.addEventListener('click', () => item.onClick(button));
      handle.foot.appendChild(button);
    }
  }

  function confirmDialog({ title, message = '', okLabel, danger = false, cancelLabel }) {
    return new Promise((resolve) => {
      let answer = false;
      const handle = dialog({ title, body: `<p class="dlg-text">${esc(message)}</p>`, onClose: () => resolve(answer) });
      buttons(handle, [
        { label: cancelLabel || t('취소'), onClick: () => handle.close() },
        { label: okLabel || t('확인'), kind: danger ? 'danger' : 'primary', onClick: () => { answer = true; handle.close(); } },
      ]);
      setTimeout(() => handle.foot.lastElementChild.focus(), 40);
    });
  }

  // A small form in a dialog. onSubmit may throw: the message is shown and the form stays open.
  function form({ title, subtitle = '', fields = [], submitLabel, danger = false, onSubmit, note = '', wide = false, extra }) {
    return new Promise((resolve) => {
      let result = null;
      const rows = fields.map((f) => {
        const id = 'f_' + f.name;
        const attrs = `id="${id}" name="${esc(f.name)}" ${f.required === false ? '' : 'required'} ${f.maxlength ? `maxlength="${f.maxlength}"` : ''} ${f.placeholder ? `placeholder="${esc(f.placeholder)}"` : ''} ${f.autocomplete ? `autocomplete="${f.autocomplete}"` : 'autocomplete="off"'} ${f.min != null ? `min="${f.min}"` : ''} ${f.max != null ? `max="${f.max}"` : ''}`;
        let control;
        if (f.type === 'select') control = `<select class="input" ${attrs}>${f.options.map((o) => `<option value="${esc(o.value)}" ${String(o.value) === String(f.value) ? 'selected' : ''}>${esc(o.label)}</option>`).join('')}</select>`;
        else if (f.type === 'textarea') control = `<textarea class="input" rows="${f.rows || 4}" ${attrs}>${esc(f.value || '')}</textarea>`;
        else if (f.type === 'checkbox') return `<label class="check"><input type="checkbox" id="${id}" name="${esc(f.name)}" ${f.value ? 'checked' : ''}><span>${esc(f.label)}</span></label>${f.hint ? `<p class="field-hint">${esc(f.hint)}</p>` : ''}`;
        else control = `<input class="input ${f.type === 'code' ? 'code' : ''}" type="${f.type === 'code' ? 'text' : f.type || 'text'}" ${f.type === 'code' ? 'inputmode="numeric"' : ''} value="${esc(f.value ?? '')}" spellcheck="false" ${attrs}>`;
        return `<label for="${id}">${esc(f.label)}</label>${control}${f.hint ? `<p class="field-hint">${esc(f.hint)}</p>` : ''}`;
      }).join('');
      const handle = dialog({ title, subtitle, wide, onClose: () => resolve(result),
        body: `<form class="form" novalidate>${rows}${note ? `<p class="field-hint">${esc(note)}</p>` : ''}<p class="form-error" role="alert" hidden></p><button type="submit" hidden></button></form>` });
      const formEl = $('form', handle.body);
      const errorEl = $('.form-error', formEl);
      const submit = async () => {
        const values = {};
        for (const f of fields) {
          const input = formEl.elements[f.name];
          values[f.name] = f.type === 'checkbox' ? input.checked : f.type === 'number' ? Number(input.value) : input.value;
          if (f.required !== false && f.type !== 'checkbox' && !String(input.value).trim()) { input.focus(); return; }
        }
        const okButton = handle.foot.lastElementChild;
        okButton.disabled = true;
        errorEl.hidden = true;
        try {
          result = (await onSubmit(values, handle)) ?? true;
          handle.close();
        } catch (error) {
          if (error && error.silent) { okButton.disabled = false; return; }
          errorEl.textContent = error.message;
          errorEl.hidden = false;
          okButton.disabled = false;
        }
      };
      formEl.addEventListener('submit', (event) => { event.preventDefault(); submit(); });
      buttons(handle, [
        ...(extra ? [extra(handle)] : []),
        { label: t('취소'), onClick: () => handle.close() },
        { label: submitLabel || t('확인'), kind: danger ? 'danger' : 'primary', onClick: submit },
      ]);
      const first = fields.find((f) => f.select);
      if (first) setTimeout(() => { const input = formEl.elements[first.name]; input.focus(); const dot = input.value.lastIndexOf('.'); input.setSelectionRange(0, first.select === 'stem' && dot > 0 ? dot : input.value.length); }, 50);
    });
  }

  let openMenu = null;
  function closeMenu() { if (!openMenu) return false; openMenu.remove(); openMenu = null; return true; }
  // items: {label, icon, onClick, danger, checked, disabled, hint} or {sep: true} or {title: '…'}
  function menu(anchor, items) {
    closeMenu();
    const sheet = isMobile();
    const node = el(`<div class="menu-layer ${sheet ? 'sheet' : ''}"><div class="menu" role="menu"></div></div>`);
    const box = $('.menu', node);
    for (const item of items.filter(Boolean)) {
      if (item.sep) { box.appendChild(el('<div class="menu-sep"></div>')); continue; }
      if (item.title) { box.appendChild(el(`<div class="menu-title">${esc(item.title)}</div>`)); continue; }
      const row = el(`<button type="button" class="menu-item ${item.danger ? 'danger' : ''}" role="menuitem" ${item.disabled ? 'disabled' : ''}>${icon(item.checked ? 'check' : item.icon || 'x', item.checked === false || (!item.icon && !item.checked) ? 'blank' : '')}<span>${esc(item.label)}</span>${item.hint ? `<kbd>${esc(item.hint)}</kbd>` : ''}</button>`);
      row.addEventListener('click', () => { closeMenu(); item.onClick(); });
      box.appendChild(row);
    }
    node.addEventListener('mousedown', (event) => { if (event.target === node) closeMenu(); });
    node.addEventListener('contextmenu', (event) => { event.preventDefault(); closeMenu(); });
    $('#layer').appendChild(node);
    openMenu = node;
    if (!sheet) {
      const rect = anchor.getBoundingClientRect ? anchor.getBoundingClientRect() : { left: anchor.x, right: anchor.x, top: anchor.y, bottom: anchor.y };
      const w = box.offsetWidth, h = box.offsetHeight;
      let left = anchor.getBoundingClientRect ? rect.left : rect.left;
      let top = rect.bottom + (anchor.getBoundingClientRect ? 6 : 0);
      if (left + w > innerWidth - 8) left = Math.max(8, (anchor.getBoundingClientRect ? rect.right : rect.left) - w);
      if (top + h > innerHeight - 8) top = Math.max(8, rect.top - h - (anchor.getBoundingClientRect ? 6 : 0));
      box.style.left = left + 'px';
      box.style.top = top + 'px';
    }
    const first = $('.menu-item:not([disabled])', box);
    if (first && !sheet) first.focus();
    box.addEventListener('keydown', (event) => {
      if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return;
      event.preventDefault();
      const rows = $$('.menu-item:not([disabled])', box);
      const index = rows.indexOf(document.activeElement);
      rows[(index + (event.key === 'ArrowDown' ? 1 : -1) + rows.length) % rows.length].focus();
    });
  }

  async function copyText(text, message) {
    try { await navigator.clipboard.writeText(text); }
    catch (_) {
      const area = el('<textarea style="position:fixed;opacity:0"></textarea>');
      area.value = text; document.body.appendChild(area); area.select();
      try { document.execCommand('copy'); } finally { area.remove(); }
    }
    toast(message || t('복사했습니다.'), 'success');
  }

  // ── preferences: localStorage for instant boot, the server so every device matches ─────────────
  const prefState = Object.assign({}, boot.prefs || {});
  let prefTimer = null, prefPending = {};
  const LOCAL_KEYS = { theme: 'lp_theme', mode: 'lp_mode', density: 'lp_density' };
  const prefs = {
    get(key, fallback) {
      if (key in prefState) return prefState[key];
      if (LOCAL_KEYS[key]) { try { const v = localStorage.getItem(LOCAL_KEYS[key]); if (v) return v; } catch (_) { /* private mode */ } }
      return fallback;
    },
    set(key, value) {
      prefState[key] = value;
      if (LOCAL_KEYS[key]) { try { localStorage.setItem(LOCAL_KEYS[key], value); } catch (_) { /* private mode */ } }
      if (!boot.username) return;
      prefPending[key] = value;
      clearTimeout(prefTimer);
      prefTimer = setTimeout(() => { const values = prefPending; prefPending = {}; api('/api/prefs', { method: 'PUT', body: { values } }).catch(() => {}); }, 500);
    },
  };

  // ── theme ─────────────────────────────────────────────────────────────────
  const THEMES = [['aurora', '오로라'], ['ocean', '오션'], ['forest', '포레스트'], ['sunset', '선셋'], ['rose', '로즈'], ['mono', '모노']];
  function applyTheme() {
    const root = document.documentElement;
    const theme = prefs.get('theme', 'aurora');
    const mode = prefs.get('mode', 'auto');
    const resolved = mode === 'light' || mode === 'dark' ? mode : (matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark');
    root.dataset.theme = THEMES.some(([id]) => id === theme) ? theme : 'aurora';
    root.dataset.mode = resolved;
    root.dataset.density = prefs.get('density', 'cozy') === 'compact' ? 'compact' : 'cozy';
    root.style.colorScheme = resolved;
    const meta = $('meta[name="theme-color"]');
    if (meta) meta.content = resolved === 'dark' ? '#0a0e1a' : '#f3f6fb';
    for (const use of $$('[data-act="theme-mode"] use')) use.setAttribute('href', `${SPRITE}#${resolved === 'dark' ? 'sun' : 'moon'}`);
    try { for (const key of Object.keys(LOCAL_KEYS)) if (prefState[key]) localStorage.setItem(LOCAL_KEYS[key], prefState[key]); } catch (_) { /* private mode */ }
  }
  matchMedia('(prefers-color-scheme: light)').addEventListener('change', applyTheme);

  // ── actions: <button data-act="name"> ─────────────────────────────────────
  const actions = {
    'theme-mode'() { prefs.set('mode', document.documentElement.dataset.mode === 'dark' ? 'light' : 'dark'); applyTheme(); },
    async lang() { await setLang(lang === 'ko' ? 'en' : 'ko'); },
  };
  async function setLang(code) {
    try { await api('/api/lang', { method: 'POST', body: { lang: code }, public: true }); location.reload(); } catch (error) { fail(error); }
  }
  document.addEventListener('click', (event) => {
    const target = event.target.closest('[data-act]');
    if (!target || target.disabled) return;
    const handler = actions[target.dataset.act];
    if (handler) { event.preventDefault(); handler(target, event); }
  });

  // ── passkeys (WebAuthn) ───────────────────────────────────────────────────
  const b64ToBytes = (text) => { const padded = (text + '='.repeat((4 - (text.length % 4)) % 4)).replace(/-/g, '+').replace(/_/g, '/'); return Uint8Array.from(atob(padded), (c) => c.charCodeAt(0)); };
  const bytesToB64 = (buffer) => { let raw = ''; new Uint8Array(buffer).forEach((b) => { raw += String.fromCharCode(b); }); return btoa(raw).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, ''); };
  const passkeyError = (error) => {
    if (error?.name === 'NotAllowedError') return new Error(t('패스키 확인이 취소되었거나 시간이 지났습니다.'));
    if (error?.name === 'InvalidStateError') return new Error(t('이 기기에는 이미 등록된 패스키가 있습니다.'));
    if (error?.name === 'SecurityError') return new Error(t('이 주소에서는 패스키를 사용할 수 없습니다.'));
    return error instanceof Error ? error : new Error(String(error));
  };
  const passkey = {
    supported: () => !!(window.PublicKeyCredential && navigator.credentials && window.isSecureContext),
    need() { if (!passkey.supported()) throw new Error(t('이 브라우저는 패스키를 지원하지 않거나, HTTPS 주소가 아닙니다.')); },
    async register(name) {
      passkey.need();
      const { options, ticket } = await api('/api/auth/passkeys/options', { method: 'POST', body: {} });
      options.challenge = b64ToBytes(options.challenge);
      options.user.id = b64ToBytes(options.user.id);
      (options.excludeCredentials || []).forEach((item) => { item.id = b64ToBytes(item.id); });
      let credential;
      try { credential = await navigator.credentials.create({ publicKey: options }); } catch (error) { throw passkeyError(error); }
      const r = credential.response;
      return api('/api/auth/passkeys', { method: 'POST', body: { ticket, name: name || '', credential: {
        id: credential.id, rawId: bytesToB64(credential.rawId), type: credential.type,
        response: { clientDataJSON: bytesToB64(r.clientDataJSON), attestationObject: bytesToB64(r.attestationObject), transports: r.getTransports ? r.getTransports() : undefined },
        clientExtensionResults: credential.getClientExtensionResults ? credential.getClientExtensionResults() : {},
      } } });
    },
    async assert(optionsUrl, verifyUrl) {
      passkey.need();
      const { options, ticket } = await api(optionsUrl, { method: 'POST', body: {}, public: true });
      options.challenge = b64ToBytes(options.challenge);
      (options.allowCredentials || []).forEach((item) => { item.id = b64ToBytes(item.id); });
      let credential;
      try { credential = await navigator.credentials.get({ publicKey: options }); } catch (error) { throw passkeyError(error); }
      const r = credential.response;
      return api(verifyUrl, { method: 'POST', public: true, body: { ticket, credential: {
        id: credential.id, rawId: bytesToB64(credential.rawId), type: credential.type,
        response: { clientDataJSON: bytesToB64(r.clientDataJSON), authenticatorData: bytesToB64(r.authenticatorData), signature: bytesToB64(r.signature), userHandle: r.userHandle ? bytesToB64(r.userHandle) : undefined },
        clientExtensionResults: credential.getClientExtensionResults ? credential.getClientExtensionResults() : {},
      } } });
    },
    login: () => passkey.assert('/api/auth/passkey/login/options', '/api/auth/passkey/login'),
    reauth: () => passkey.assert('/api/auth/reauth/passkey/options', '/api/auth/reauth/passkey'),
  };

  // ── "confirm it's you" before a security-relevant change ───────────────────
  let reauthPending = null;
  function reauth() {
    if (reauthPending) return reauthPending;
    reauthPending = new Promise((resolve, reject) => {
      let done = false;
      form({
        title: t('본인 확인'),
        subtitle: t('보안과 관련된 변경입니다. 계속하려면 비밀번호를 다시 입력하세요. 확인 후 10분 동안 유지됩니다.'),
        fields: [{ name: 'password', label: t('비밀번호'), type: 'password', maxlength: 256, autocomplete: 'current-password' }],
        submitLabel: t('확인'),
        async onSubmit(values) { await api('/api/auth/reauth', { method: 'POST', body: { password: values.password }, _retried: true }); done = true; },
        extra: passkey.supported() ? (handle) => ({ label: t('패스키로 확인'), icon: 'fingerprint', onClick: async (button) => {
          button.disabled = true;
          try { await passkey.reauth(); done = true; handle.close(); } catch (error) { fail(error); button.disabled = false; }
        } }) : null,
      }).then(() => { reauthPending = null; if (done) resolve(); else reject(new Cancelled()); });
    });
    return reauthPending;
  }

  window.LP = { $, $$, el, esc, t, icon, api, fail, toast, dialog, buttons, confirm: confirmDialog, form, menu, closeMenu, copyText,
    fmtSize, fmtDate, fmtAgo, fmtLeft, prefs, applyTheme, THEMES, actions, setLang, passkey, reauth, boot, lang, csrf, isMobile, Cancelled, SPRITE };
  applyTheme();
})();
