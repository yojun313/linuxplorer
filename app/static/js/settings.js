// Settings: everything the server used to need a config file for, plus sign-in security
// (password, two-factor, passkeys, signed-in devices), the audit log and a short security review.
(function () {
  'use strict';
  const LP = window.LP;
  const { $, $$, el, esc, t, icon, api, fail, toast, confirm, form, prefs, boot, fmtSize, fmtDate, fmtAgo, passkey } = LP;

  const FIELDS = {
    root_dir: ['루트 폴더', '탐색기가 보여주는 최상위 폴더입니다. 이 폴더 밖은 어떤 방법으로도 열 수 없습니다.'],
    read_only: ['읽기 전용 모드', '업로드, 삭제, 이름 바꾸기 등 파일을 바꾸는 모든 작업을 막습니다.'],
    trash_enabled: ['휴지통 사용', '끄면 삭제한 항목이 바로 영구 삭제됩니다.'],
    trash_retention_days: ['휴지통 보관 기간 (일)', '이 기간이 지난 항목은 자동으로 지웁니다. 0이면 자동으로 지우지 않습니다.'],
    thumbnails_enabled: ['이미지 썸네일', '격자 보기에서 작은 미리보기 이미지를 만들어 보여줍니다. 사진이 많은 폴더가 훨씬 빨리 열립니다.'],
    blocked_names: ['추가로 숨길 이름', '이 이름의 파일과 폴더는 보이지도 열리지도 않습니다. 쉼표나 줄바꿈으로 구분합니다. .ssh, .env, .git 같은 민감한 이름은 항상 차단됩니다.'],
    host: ['접속 허용 범위', '외부에서 쓰려면 "이 컴퓨터에서만"으로 두고 HTTPS 리버스 프록시를 앞에 두는 것을 권장합니다.'],
    port: ['포트', ''],
    allowed_hosts: ['허용할 도메인', '이 주소로 들어온 요청만 받습니다 (DNS 리바인딩 공격 차단). 예: files.example.com. 비워 두면 검사하지 않습니다. localhost는 항상 허용됩니다.'],
    https_only: ['HTTPS 전용', '로그인 쿠키를 HTTPS에서만 보내고 HSTS를 켭니다. HTTPS로 접속할 때만 켤 수 있고, 켠 뒤에는 HTTP로 로그인할 수 없습니다.'],
    session_max_hours: ['최대 로그인 유지 시간 (시간)', '이 시간이 지나면 다시 로그인해야 합니다.'],
    session_idle_minutes: ['미사용 시 자동 로그아웃 (분)', ''],
    login_max_attempts: ['로그인 실패 허용 횟수', '이 횟수만큼 연속으로 틀리면 그 주소에서의 로그인을 잠급니다.'],
    login_lockout_minutes: ['잠금 시간 (분)', ''],
    upload_max_mb: ['업로드 최대 크기 (MB)', '파일 하나 기준입니다. 리버스 프록시를 쓴다면 그쪽 제한(nginx의 client_max_body_size)도 함께 늘려야 합니다.'],
    text_preview_kb: ['텍스트 미리보기 크기 (KB)', '편집할 수 없는 큰 텍스트 파일은 앞에서부터 이만큼만 보여줍니다.'],
    text_edit_max_mb: ['편집 가능한 최대 크기 (MB)', ''],
    job_timeout_seconds: ['큰 작업 제한 시간 (초)', '압축, 압축 풀기, 복사, 이동, 폴더 크기 계산에 적용됩니다. 넘으면 작업을 중단합니다.'],
    job_concurrency: ['동시에 실행할 큰 작업 수', ''],
    extract_max_mb: ['압축 풀기 최대 용량 (MB)', '풀었을 때의 전체 크기 기준입니다 (압축 폭탄 방지).'],
    extract_max_entries: ['압축 풀기 최대 항목 수', ''],
    sharing_enabled: ['공유 링크 사용', '끄면 새 링크를 만들 수 없고 기존 링크도 모두 열리지 않습니다.'],
    share_default_minutes: ['기본으로 고를 시간 (분)', '링크를 만들 때 처음 선택되어 있는 받을 수 있는 시간입니다.'],
    share_max_minutes: ['받을 수 있는 최대 시간 (분)', '최대 10080분(7일)입니다.'],
    share_require_code: ['모든 링크에 접근 코드 필수', '켜면 링크와 따로 전달하는 접근 코드가 항상 만들어집니다.'],
    share_zip_max_mb: ['공유할 폴더 최대 크기 (MB)', '폴더는 공유할 때 zip으로 묶어 서버에 보관합니다. 압축 전 크기 기준입니다.'],
    auto_update: ['자동 업데이트', '정해 둔 주기마다 새 버전을 확인해 자동으로 업데이트하고 다시 시작합니다. 폴더에 커밋하지 않은 변경이 있으면 건드리지 않습니다.'],
    auto_update_hours: ['확인 주기 (시간)', '새 버전이 있는지 확인하는 간격입니다. 1시간에서 168시간(7일)까지.'],
    language: ['서버 기본 언어', '언어를 직접 고르지 않은 브라우저에 적용됩니다.'],
  };
  const CHOICES = {
    host: { '127.0.0.1': '이 컴퓨터에서만 (127.0.0.1) · 권장', '0.0.0.0': '네트워크의 모든 기기 (0.0.0.0)', '::1': '이 컴퓨터에서만, IPv6 (::1)', '::': '네트워크의 모든 기기, IPv6 (::)' },
    language: { auto: '브라우저 언어 따르기', ko: '한국어', en: 'English' },
  };
  const SECTIONS = [
    ['files', 'folder', '파일'], ['display', 'palette', '화면'], ['security', 'shield', '로그인 · 보안'], ['network', 'globe', '네트워크'],
    ['limits', 'gauge', '제한'], ['sharing', 'share', '공유'], ['activity', 'activity', '활동 기록'], ['about', 'info', '정보'],
  ];
  const RELOAD_KEYS = ['root_dir', 'read_only', 'trash_enabled', 'thumbnails_enabled', 'sharing_enabled', 'upload_max_mb', 'text_edit_max_mb', 'share_default_minutes', 'share_max_minutes', 'share_require_code', 'blocked_names'];

  let D = null; // { handle, pane, values, schema, section, status }

  async function open(section = 'files') {
    if (D) { show(section); return; }
    const handle = LP.dialog({ title: t('설정'), wide: true, className: 'settings', onClose: () => { D = null; },
      body: `<div class="set-layout"><nav class="set-nav">${SECTIONS.map(([id, name, label]) => `<button data-section="${id}">${icon(name)}<span>${esc(t(label))}</span></button>`).join('')}</nav><div class="set-pane"><div class="vw-wait"><span class="spinner"></span></div></div></div>` });
    D = { handle, pane: $('.set-pane', handle.body), values: {}, schema: {}, section };
    $('.set-nav', handle.body).addEventListener('click', (event) => { const b = event.target.closest('[data-section]'); if (b) show(b.dataset.section); });
    D.pane.addEventListener('click', onPaneClick);
    D.pane.addEventListener('submit', onSave);
    try {
      const data = await api('/api/settings');
      if (!D) return;
      D.values = data.values; D.schema = data.schema;
      show(section);
    } catch (error) { fail(error); handle.close(); }
  }

  function show(section) {
    D.section = section;
    for (const b of $$('.set-nav [data-section]', D.handle.body)) b.classList.toggle('on', b.dataset.section === section);
    D.pane.scrollTop = 0;
    ({ files: paneFiles, display: paneDisplay, security: paneSecurity, network: paneNetwork, limits: paneLimits, sharing: paneSharing, activity: paneActivity, about: paneAbout })[section]();
  }

  // ── generic fields from the server's schema ───────────────────────────────
  function field(key) {
    const spec = D.schema[key], value = D.values[key];
    const [label, hint] = FIELDS[key] || [key, ''];
    const tags = (spec.restart ? `<em class="tag">${esc(t('재시작 필요'))}</em>` : '') + (spec.elevated ? `<em class="tag lock" title="${esc(t('바꾸려면 비밀번호를 다시 확인합니다.'))}">${icon('lock')}</em>` : '');
    const hintHtml = hint ? `<p class="field-hint">${esc(t(hint))}</p>` : '';
    if (spec.kind === 'bool') return `<div class="set-row switch-row"><div><label for="s_${key}">${esc(t(label))}${tags}</label>${hintHtml}</div><label class="switch"><input type="checkbox" id="s_${key}" name="${key}" ${value ? 'checked' : ''}><span></span></label></div>`;
    let control;
    if (spec.kind === 'choice') control = `<select class="input" id="s_${key}" name="${key}">${spec.choices.map((c) => `<option value="${esc(c)}" ${c === value ? 'selected' : ''}>${esc(t((CHOICES[key] || {})[c] || c))}</option>`).join('')}</select>`;
    else if (spec.kind === 'int') control = `<input class="input narrow" type="number" id="s_${key}" name="${key}" value="${esc(value)}" min="${spec.min}" max="${spec.max}" required>`;
    else if (spec.kind === 'list') control = `<textarea class="input" id="s_${key}" name="${key}" rows="3" spellcheck="false">${esc((value || []).join('\n'))}</textarea>`;
    else control = `<input class="input" type="text" id="s_${key}" name="${key}" value="${esc(value)}" spellcheck="false" autocomplete="off">`;
    return `<div class="set-row"><label for="s_${key}">${esc(t(label))}${tags}</label>${control}${hintHtml}</div>`;
  }
  const section = (title, keys, extra = '') => `<form class="set-form" data-keys="${keys.join(',')}"><h3>${esc(t(title))}</h3>${extra}${keys.map(field).join('')}<div class="set-save"><button class="btn primary" type="submit">${esc(t('저장'))}</button></div></form>`;

  async function onSave(event) {
    const formEl = event.target.closest('.set-form');
    if (!formEl) return;
    event.preventDefault();
    const changed = {};
    for (const key of formEl.dataset.keys.split(',')) {
      const spec = D.schema[key], input = formEl.elements[key];
      let value = spec.kind === 'bool' ? input.checked : spec.kind === 'int' ? Number(input.value) : spec.kind === 'list' ? input.value.split(/[\s,]+/).filter(Boolean) : input.value.trim();
      if (JSON.stringify(value) !== JSON.stringify(D.values[key])) changed[key] = value;
    }
    if (!Object.keys(changed).length) { toast(t('바뀐 내용이 없습니다.')); return; }
    if (changed.read_only === true && !(await confirm({ title: t('읽기 전용 모드'), message: t('켜면 업로드와 삭제를 포함한 모든 변경이 막힙니다. 계속할까요?'), okLabel: t('켜기') }))) return;
    if (changed.host && ['0.0.0.0', '::'].includes(changed.host) && !(await confirm({ title: t('네트워크에 공개'), danger: true, okLabel: t('공개'), message: t('같은 네트워크의 모든 기기가 이 서버에 접속할 수 있게 됩니다. HTTPS 없이 공개하면 비밀번호와 파일이 암호화되지 않은 채 전송됩니다. 계속할까요?') }))) return;
    const button = $('[type=submit]', formEl);
    button.disabled = true;
    try {
      const result = await api('/api/settings', { method: 'PUT', body: { values: changed } });
      D.values = result.values;
      if (result.restart) { show(D.section); restartNotice(); toast(t('저장했습니다. 재시작해야 적용됩니다.'), 'success'); return; }
      if (result.changed.some((key) => RELOAD_KEYS.includes(key)) || result.changed.includes('https_only')) {
        try { sessionStorage.setItem('lp_flash', t('설정을 저장했습니다.')); sessionStorage.setItem('lp_settings', D.section); } catch (_) { /* private mode */ }
        location.href = result.changed.includes('root_dir') ? '/explorer/view' : location.href;
        return;
      }
      toast(t('설정을 저장했습니다.'), 'success');
    } catch (error) { fail(error); }
    finally { button.disabled = false; }
  }

  // ── files / limits / sharing ──────────────────────────────────────────────
  const paneFiles = () => { D.pane.innerHTML = section('폴더와 파일', ['root_dir', 'read_only', 'blocked_names']) + section('휴지통과 미리보기', ['trash_enabled', 'trash_retention_days', 'thumbnails_enabled']); };
  const paneLimits = () => { D.pane.innerHTML = section('업로드와 편집', ['upload_max_mb', 'text_edit_max_mb', 'text_preview_kb']) + section('큰 작업', ['job_timeout_seconds', 'job_concurrency', 'extract_max_mb', 'extract_max_entries']); };
  const paneSharing = () => {
    D.pane.innerHTML = section('공유 링크', ['sharing_enabled', 'share_require_code', 'share_default_minutes', 'share_max_minutes', 'share_zip_max_mb'],
      `<p class="set-lead">${esc(t('공유 링크는 로그인 없이 파일 하나나 폴더 하나(zip)를 내려받을 수 있는 주소입니다. 항상 만료 시간이 있고, 공유한 것 말고는 아무것도 볼 수 없습니다.'))}</p>`)
      + `<div class="set-card"><div><strong>${esc(t('만든 링크 관리'))}</strong><p class="field-hint">${esc(t('남은 시간과 받은 횟수를 보고, 필요 없는 링크를 끊습니다.'))}</p></div><button class="btn" data-do="shares">${icon('share')}<span>${esc(t('공유 링크 보기'))}</span></button></div>`;
  };

  // ── display (this browser + synced preferences) ───────────────────────────
  function paneDisplay() {
    const theme = prefs.get('theme', 'aurora'), mode = prefs.get('mode', 'auto'), density = prefs.get('density', 'cozy');
    const pick = (name, current, options) => `<div class="pills" data-pref="${name}">${options.map(([value, label]) => `<button type="button" data-value="${value}" class="${String(current) === String(value) ? 'on' : ''}">${esc(t(label))}</button>`).join('')}</div>`;
    D.pane.innerHTML = `<div class="set-form"><h3>${esc(t('테마'))}</h3>
      <div class="swatches" data-pref="theme">${LP.THEMES.map(([id, label]) => `<button type="button" data-value="${id}" class="swatch t-${id} ${theme === id ? 'on' : ''}"><span></span>${esc(t(label))}</button>`).join('')}</div>
      <div class="set-row"><label>${esc(t('화면 모드'))}</label>${pick('mode', mode, [['auto', '시스템 설정 따르기'], ['light', '라이트'], ['dark', '다크']])}</div>
      <div class="set-row"><label>${esc(t('목록 밀도'))}</label>${pick('density', density, [['cozy', '넓게'], ['compact', '좁게']])}</div>
      <div class="set-row"><label>${esc(t('언어 (이 브라우저)'))}</label><div class="pills" data-lang>${[['ko', '한국어'], ['en', 'English']].map(([v, l]) => `<button type="button" data-value="${v}" class="${LP.lang === v ? 'on' : ''}">${l}</button>`).join('')}</div></div></div>
      <div class="set-form"><h3>${esc(t('탐색'))}</h3>
      ${toggle('singleClick', '한 번 클릭으로 열기', '끄면 클릭은 선택, 더블 클릭은 열기입니다. 터치 화면에서는 항상 한 번 탭으로 엽니다.')}
      ${toggle('hidden', '숨김 파일 표시', '이름이 점(.)으로 시작하는 파일과 폴더를 보여줍니다.')}
      ${toggle('preview', '미리보기 창', '선택한 항목의 정보를 오른쪽에 보여줍니다 (넓은 화면).')}
      <p class="field-hint">${esc(t('화면 설정은 서버에 저장되어 다른 기기에서도 같은 모습으로 보입니다.'))}</p></div>` + section('서버 기본값', ['language']);
  }
  const toggle = (key, label, hint) => `<div class="set-row switch-row"><div><label for="p_${key}">${esc(t(label))}</label><p class="field-hint">${esc(t(hint))}</p></div><label class="switch"><input type="checkbox" id="p_${key}" data-toggle="${key}" ${prefs.get(key, false) ? 'checked' : ''}><span></span></label></div>`;

  // ── network ───────────────────────────────────────────────────────────────
  async function paneNetwork() {
    D.pane.innerHTML = section('접속', ['host', 'port', 'allowed_hosts', 'https_only'], '<div id="netInfo"></div>')
      + `<div class="set-card"><div><strong>${esc(t('서버 재시작'))}</strong><p class="field-hint">${esc(t('접속 허용 범위와 포트는 재시작한 뒤에 적용됩니다. 진행 중인 업로드는 중단됩니다.'))}</p></div><button class="btn" data-do="restart">${icon('power')}<span>${esc(t('지금 재시작'))}</span></button></div>
      <div class="set-form"><h3>${esc(t('외부에서 접속하기'))}</h3><p class="set-lead">${esc(t('인터넷에서 쓰려면 Linuxplorer를 직접 열지 말고 HTTPS 리버스 프록시 뒤에 두세요. Tailscale Funnel이나 Cloudflare Tunnel이 가장 간단하고, nginx와 Caddy도 됩니다.'))}</p>
      <ol class="steps"><li>${esc(t('접속 허용 범위는 "이 컴퓨터에서만"으로 둡니다.'))}</li><li>${esc(t('프록시가 이 포트로 요청을 넘기도록 설정합니다.'))}</li><li>${esc(t('HTTPS 주소로 접속한 뒤, 허용할 도메인에 그 주소를 넣고 HTTPS 전용을 켭니다.'))}</li></ol>
      <pre class="snippet">location / {\n    proxy_pass http://127.0.0.1:${esc(D.values.port)};\n    proxy_set_header Host $host;\n    proxy_set_header X-Forwarded-For $remote_addr;\n    proxy_set_header X-Forwarded-Proto $scheme;\n    client_max_body_size ${esc(D.values.upload_max_mb)}m;\n    proxy_request_buffering off;\n}</pre></div>`;
    try {
      const status = await status_();
      const node = $('#netInfo', D.pane);
      if (!node) return;
      const pending = String(status.running.port) !== String(D.values.port) || status.running.host !== D.values.host;
      node.innerHTML = `<p class="set-lead">${esc(t('지금 {host}:{port}에서 실행 중 · 접속 주소 {via} ({scheme})', { host: status.running.host || '?', port: status.running.port || '?', via: status.request_host, scheme: status.https ? 'HTTPS' : 'HTTP' }))}</p>${pending ? `<div class="notice warn">${icon('alert')}<span>${esc(t('저장된 설정이 실행 중인 값과 다릅니다. 재시작하면 적용됩니다.'))}</span></div>` : ''}`;
    } catch (_) { /* optional */ }
  }
  const restartNotice = () => { const n = $('#netInfo', D.pane); if (n) n.insertAdjacentHTML('beforeend', `<div class="notice warn">${icon('alert')}<span>${esc(t('저장된 설정이 실행 중인 값과 다릅니다. 재시작하면 적용됩니다.'))}</span></div>`); };
  async function restart() {
    if (!(await confirm({ title: t('서버 재시작'), message: t('서버를 재시작할까요? 몇 초 동안 접속이 끊깁니다.'), okLabel: t('재시작') }))) return;
    try {
      const status = await status_();
      const result = await api('/api/restart', { method: 'POST', body: {} });
      const overlay = el(`<div class="overlay"><div class="dialog"><div class="dlg-body center"><span class="spinner big"></span><p class="dlg-text">${esc(t('서버를 재시작하는 중입니다…'))}</p></div></div></div>`);
      $('#layer').appendChild(overlay);
      const direct = location.port && String(status.running.port) === location.port && String(result.port) !== location.port;
      const target = direct ? `${location.protocol}//${location.hostname}:${result.port}/explorer/view` : location.href;
      const base = direct ? `${location.protocol}//${location.hostname}:${result.port}` : '';
      for (let i = 0; i < 40; i += 1) {
        await new Promise((r) => setTimeout(r, 750));
        try { const r = await fetch(base + '/healthz', { cache: 'no-store', mode: direct ? 'no-cors' : 'same-origin' }); if (direct || r.ok) break; } catch (_) { /* not up yet */ }
      }
      location.href = target;
    } catch (error) { fail(error); }
  }
  const status_ = async () => { D.status = await api('/api/status' + (location.protocol === 'https:' ? '?https=true' : '')); return D.status; };

  // ── sign-in & security ────────────────────────────────────────────────────
  const CHECKS = {
    second_factor: ['2단계 인증 또는 패스키로 로그인을 보호하고 있습니다.', '비밀번호만으로 로그인합니다. 2단계 인증이나 패스키를 추가하세요.'],
    https: ['HTTPS로 접속 중입니다.', ''],
    local_http: ['이 컴퓨터에서만 접속할 수 있게 되어 있습니다. 외부에서 쓰려면 HTTPS 리버스 프록시를 앞에 두세요.', 'HTTPS 없이 네트워크에 공개되어 있습니다. 비밀번호와 파일이 암호화되지 않은 채 전송됩니다. HTTPS 리버스 프록시 뒤에 두세요.'],
    https_only: ['HTTPS 전용 설정이 켜져 있습니다.', 'HTTPS로 접속 중이지만 HTTPS 전용 설정이 꺼져 있습니다. 네트워크에서 켜세요.'],
    allowed_hosts: ['허용할 도메인이 지정되어 있습니다.', '허용할 도메인이 비어 있습니다. 네트워크에서 접속 도메인을 지정하세요.'],
    legacy_env: ['설정 파일에 평문 비밀번호가 없습니다.', '.env 파일에 예전 비밀번호(ADMIN_PASSWORD)가 평문으로 남아 있습니다. 더 이상 쓰이지 않으니 그 줄을 지우세요.'],
    recovery: ['복구 코드가 충분히 남아 있습니다.', '복구 코드가 거의 남지 않았습니다. 새로 발급하세요.'],
  };
  function device(ua) {
    const os = /Windows/.test(ua) ? 'Windows' : /Android/.test(ua) ? 'Android' : /iPhone|iPad|iPod/.test(ua) ? 'iOS' : /Mac OS X/.test(ua) ? 'macOS' : /Linux/.test(ua) ? 'Linux' : '';
    const browser = /Edg\//.test(ua) ? 'Edge' : /Firefox\//.test(ua) ? 'Firefox' : /Chrome\//.test(ua) ? 'Chrome' : /Safari\//.test(ua) ? 'Safari' : '';
    return [browser, os].filter(Boolean).join(' · ') || t('알 수 없는 기기');
  }
  const METHODS = { password: '비밀번호', 'password+totp': '비밀번호 + 인증 코드', 'password+recovery': '비밀번호 + 복구 코드', passkey: '패스키', setup: '처음 설정', settings: '설정 변경' };

  async function paneSecurity() {
    D.pane.innerHTML = '<div class="vw-wait"><span class="spinner"></span></div>';
    let me, keys, devices, status;
    try { [me, keys, devices, status] = await Promise.all([api('/api/auth/me'), api('/api/auth/passkeys'), api('/api/auth/sessions'), status_()]); }
    catch (error) { fail(error); return; }
    if (!D || D.section !== 'security') return;
    const bad = status.checks.filter((c) => !c.ok);
    const totp = me.totp;
    D.pane.innerHTML = `
      <div class="set-form"><h3>${esc(t('보안 점검'))}</h3>
        <div class="score ${bad.length ? 'warn' : 'ok'}">${icon(bad.length ? 'alert' : 'shield')}<div><strong>${esc(bad.length ? t('확인할 항목이 {n}개 있습니다', { n: bad.length }) : t('모든 항목이 안전하게 설정되어 있습니다'))}</strong></div></div>
        <ul class="checks">${status.checks.filter((c) => CHECKS[c.id]).map((c) => `<li class="${c.ok ? 'ok' : 'bad'}">${icon(c.ok ? 'check' : 'alert')}<span>${esc(t(CHECKS[c.id][c.ok ? 0 : 1]))}</span></li>`).join('')}</ul></div>

      <div class="set-form"><h3>${esc(t('계정'))}</h3>
        <div class="set-card"><div><strong>${esc(t('아이디'))}: ${esc(me.username)}</strong><p class="field-hint">${esc(t('비밀번호는 서버에 해시(PBKDF2)로만 저장됩니다.'))}</p></div><button class="btn" data-do="password">${icon('key')}<span>${esc(t('비밀번호 변경'))}</span></button></div>
        <div class="set-card"><div><strong>${esc(t('2단계 인증'))} <em class="tag ${totp.enabled ? 'good' : ''}">${esc(totp.enabled ? t('켜짐') : t('꺼짐'))}</em></strong>
          <p class="field-hint">${esc(totp.enabled ? t('로그인할 때 인증 앱의 6자리 코드를 함께 입력합니다. 남은 복구 코드: {n}개', { n: totp.recovery_left }) : t('비밀번호가 유출되어도 인증 앱의 코드 없이는 로그인할 수 없게 됩니다.'))}</p></div>
          <div class="btn-row">${totp.enabled ? `<button class="btn" data-do="recovery">${esc(t('복구 코드 새로 발급'))}</button><button class="btn danger" data-do="totp-off">${esc(t('끄기'))}</button>` : `<button class="btn primary" data-do="totp-on">${icon('shield')}<span>${esc(t('켜기'))}</span></button>`}</div></div>
      </div>

      <div class="set-form"><h3>${esc(t('패스키'))}</h3>
        <p class="set-lead">${esc(t('기기의 지문, 얼굴 인식 또는 PIN으로 로그인합니다. 비밀번호도 인증 코드도 필요 없고, 휴대폰의 패스키로 다른 컴퓨터에서 QR 코드를 스캔해 로그인할 수도 있습니다.'))}</p>
        ${keys.passkeys.length ? `<ul class="rows">${keys.passkeys.map((k) => `<li>${icon('fingerprint')}<div><strong>${esc(k.name)}</strong><small>${esc(t('등록 {when}', { when: fmtDate(k.created, false) }))}${k.last_used ? ' · ' + esc(t('마지막 사용 {when}', { when: fmtAgo(k.last_used) })) : ''}${k.synced ? ' · ' + esc(t('동기화됨')) : ''}${k.here ? '' : ' · ' + esc(t('다른 주소에서 등록됨'))}</small></div>
          <button class="ibtn" data-do="pk-rename" data-id="${esc(k.id)}" data-name="${esc(k.name)}" aria-label="${esc(t('이름 바꾸기'))}">${icon('edit')}</button><button class="ibtn danger" data-do="pk-remove" data-id="${esc(k.id)}" data-name="${esc(k.name)}" aria-label="${esc(t('삭제'))}">${icon('trash')}</button></li>`).join('')}</ul>` : ''}
        ${passkey.supported() ? `<button class="btn" data-do="pk-add">${icon('plus')}<span>${esc(t('패스키 추가'))}</span></button>` : `<div class="notice">${icon('info')}<span>${esc(t('패스키는 HTTPS 주소(또는 localhost)에서만 등록할 수 있습니다.'))}</span></div>`}
      </div>

      <div class="set-form"><h3>${esc(t('로그인된 기기'))}</h3>
        <ul class="rows">${devices.sessions.map((s) => `<li>${icon('device')}<div><strong>${esc(device(s.ua))}${s.current ? ` <em class="tag good">${esc(t('이 기기'))}</em>` : ''}</strong><small>${esc(s.last_ip || s.ip)} · ${esc(t(METHODS[s.method] || s.method || ''))} · ${esc(t('마지막 활동 {when}', { when: fmtAgo(s.seen) }))}</small></div>
          <button class="btn small ${s.current ? '' : 'danger'}" data-do="dev-revoke" data-id="${esc(s.id)}">${esc(t('로그아웃'))}</button></li>`).join('')}</ul>
        ${devices.sessions.length > 1 ? `<button class="btn danger" data-do="dev-others">${esc(t('다른 기기 모두 로그아웃'))}</button>` : ''}
      </div>` + section('로그인 유지와 잠금', ['session_max_hours', 'session_idle_minutes', 'login_max_attempts', 'login_lockout_minutes']);
  }

  function showCodes(codes, title, onDone) {
    const text = codes.join('\n');
    const handle = LP.dialog({ title, subtitle: t('인증 앱을 쓸 수 없을 때 코드 하나로 한 번 로그인할 수 있습니다. 지금만 표시되니 안전한 곳에 보관하세요.'), dismissable: false,
      body: `<div class="codes">${codes.map((c) => `<code>${esc(c)}</code>`).join('')}</div>` });
    LP.buttons(handle, [
      { label: t('복사'), icon: 'copy', onClick: () => LP.copyText(text) },
      { label: t('파일로 저장'), icon: 'download', onClick: () => { const a = el('<a download="linuxplorer-recovery-codes.txt"></a>'); a.href = URL.createObjectURL(new Blob([`Linuxplorer recovery codes\n\n${text}\n`], { type: 'text/plain' })); a.click(); URL.revokeObjectURL(a.href); } },
      { label: t('보관했습니다'), kind: 'primary', onClick: () => { handle.close(); if (onDone) onDone(); } },
    ]);
  }
  async function enrollTotp(onDone) {
    let data;
    try { data = await api('/api/auth/totp/setup', { method: 'POST', body: {} }); } catch (error) { fail(error); return; }
    const handle = LP.dialog({ title: t('2단계 인증 켜기'), subtitle: t('인증 앱(Google Authenticator, 1Password, iOS 암호 앱 등)으로 등록한 뒤, 앱에 표시된 6자리 코드를 입력하세요.'),
      body: `<div class="tfa">${data.qr ? `<div class="qr">${data.qr}</div>` : ''}
        <ol class="steps"><li>${esc(t('인증 앱에서 QR 코드를 스캔하거나, 아래 설정 키를 직접 입력하세요.'))}<code class="tfa-key">${esc(data.secret)}</code>
          <span class="btn-row"><button type="button" class="btn small" data-copy>${icon('copy')}<span>${esc(t('키 복사'))}</span></button><a class="btn small" href="${esc(data.uri)}">${icon('external')}<span>${esc(t('이 기기의 인증 앱으로 열기'))}</span></a></span></li>
        <li>${esc(t('앱에 표시된 6자리 코드를 입력하세요.'))}<form class="code-form"><input class="input code" inputmode="numeric" maxlength="7" autocomplete="one-time-code" placeholder="000000" required><button class="btn primary" type="submit">${esc(t('켜기'))}</button></form><p class="form-error" hidden></p></li></ol>
        <p class="field-hint">${esc(t('켜면 이 브라우저는 로그인 상태를 유지하고, 다른 기기는 모두 로그아웃됩니다.'))}</p></div>` });
    $('[data-copy]', handle.body).addEventListener('click', () => LP.copyText(data.secret.replace(/\s/g, ''), t('설정 키를 복사했습니다.')));
    const formEl = $('.code-form', handle.body), input = $('input', formEl), error = $('.form-error', handle.body);
    formEl.addEventListener('submit', async (event) => {
      event.preventDefault();
      $('button', formEl).disabled = true; error.hidden = true;
      try {
        const result = await api('/api/auth/totp/enable', { method: 'POST', body: { code: input.value.replace(/\s/g, '') } });
        handle.close();
        showCodes(result.recovery_codes, t('2단계 인증을 켰습니다 · 복구 코드'), onDone);
        if (D && D.section === 'security') paneSecurity();
      } catch (failure) { if (!failure.silent) { error.textContent = failure.message; error.hidden = false; } $('button', formEl).disabled = false; input.select(); }
    });
    setTimeout(() => input.focus(), 80);
  }

  async function onPaneClick(event) {
    const pill = event.target.closest('.pills [data-value], .swatches [data-value]');
    if (pill) {
      const group = pill.parentElement;
      if (group.dataset.lang !== undefined) { if (pill.dataset.value !== LP.lang) LP.setLang(pill.dataset.value); return; }
      prefs.set(group.dataset.pref, pill.dataset.value);
      for (const b of group.children) b.classList.toggle('on', b === pill);
      LP.applyTheme();
      return;
    }
    const toggleInput = event.target.closest('[data-toggle]');
    if (toggleInput) {
      const key = toggleInput.dataset.toggle;
      prefs.set(key, toggleInput.checked);
      if (LP.explorer) { const state = LP.explorer.state; if (key === 'hidden') { state.hidden = toggleInput.checked; LP.explorer.refresh(); } if (key === 'preview') { state.previewOpen = toggleInput.checked; LP.explorer.refresh(); } }
      return;
    }
    const button = event.target.closest('[data-do]');
    if (!button) return;
    const act = button.dataset.do, id = button.dataset.id, name = button.dataset.name;
    const again = () => { if (D && D.section === 'security') paneSecurity(); };
    try {
      if (act === 'shares') { D.handle.close(); history.pushState({}, '', '/explorer/view?view=shares'); dispatchEvent(new PopStateEvent('popstate')); }
      else if (act === 'restart') await restart();
      else if (act === 'password') {
        const ok = await form({ title: t('비밀번호 변경'), subtitle: t('바꾸면 다른 기기는 모두 로그아웃됩니다.'), submitLabel: t('변경'),
          fields: [{ name: 'current', label: t('현재 비밀번호'), type: 'password', maxlength: 256, autocomplete: 'current-password' }, { name: 'next', label: t('새 비밀번호 (10자 이상)'), type: 'password', maxlength: 256, autocomplete: 'new-password' }, { name: 'again', label: t('새 비밀번호 확인'), type: 'password', maxlength: 256, autocomplete: 'new-password' }],
          async onSubmit(v) { if (v.next !== v.again) throw new Error(t('두 비밀번호가 서로 다릅니다.')); await api('/api/auth/password', { method: 'POST', body: { current: v.current, new: v.next } }); } });
        if (ok) { toast(t('비밀번호를 바꿨습니다.'), 'success'); again(); }
      } else if (act === 'totp-on') await enrollTotp();
      else if (act === 'totp-off') {
        const ok = await form({ title: t('2단계 인증 끄기'), subtitle: t('끄면 비밀번호만으로 로그인할 수 있게 됩니다. 인증 앱의 현재 코드(또는 복구 코드)를 입력하세요.'), submitLabel: t('끄기'), danger: true,
          fields: [{ name: 'code', label: t('인증 코드'), maxlength: 16, placeholder: '000000', autocomplete: 'one-time-code' }],
          onSubmit: (v) => api('/api/auth/totp/disable', { method: 'POST', body: { code: v.code.trim() } }) });
        if (ok) { toast(t('2단계 인증을 껐습니다.'), 'success'); again(); }
      } else if (act === 'recovery') {
        if (!(await confirm({ title: t('복구 코드 새로 발급'), message: t('새 코드를 발급하면 기존 복구 코드는 모두 쓸 수 없게 됩니다.'), okLabel: t('발급') }))) return;
        const result = await api('/api/auth/totp/recovery', { method: 'POST', body: {} });
        showCodes(result.recovery_codes, t('새 복구 코드'));
        again();
      } else if (act === 'pk-add') {
        const suggested = device(navigator.userAgent);
        const ok = await form({ title: t('패스키 추가'), subtitle: t('이름을 정하면 브라우저가 지문 · 얼굴 · PIN 확인을 요청합니다.'), submitLabel: t('계속'),
          fields: [{ name: 'name', label: t('패스키 이름'), value: suggested, maxlength: 40, select: 'all' }], onSubmit: (v) => passkey.register(v.name.trim()) });
        if (ok) { toast(t('패스키를 등록했습니다. 이제 이 기기로 로그인할 수 있습니다.'), 'success'); again(); }
      } else if (act === 'pk-rename') {
        const ok = await form({ title: t('패스키 이름 바꾸기'), fields: [{ name: 'name', label: t('패스키 이름'), value: name, maxlength: 40, select: 'all' }], submitLabel: t('바꾸기'),
          onSubmit: (v) => api('/api/auth/passkeys/' + id, { method: 'PATCH', body: { name: v.name.trim() } }) });
        if (ok) again();
      } else if (act === 'pk-remove') {
        if (!(await confirm({ title: t('패스키 삭제'), message: t("'{name}' 패스키를 삭제할까요? 이 패스키로는 더 이상 로그인할 수 없습니다.", { name }), okLabel: t('삭제'), danger: true }))) return;
        await api('/api/auth/passkeys/' + id, { method: 'DELETE', body: {} });
        again();
      } else if (act === 'dev-revoke') {
        const result = await api('/api/auth/sessions/' + id, { method: 'DELETE', body: {} });
        if (result.current) location.href = '/login'; else { toast(t('해당 기기를 로그아웃했습니다.'), 'success'); again(); }
      } else if (act === 'dev-others') {
        const result = await api('/api/auth/sessions/revoke-others', { method: 'POST', body: {} });
        toast(t('다른 기기 {n}대를 로그아웃했습니다.', { n: result.count }), 'success');
        again();
      } else if (act === 'audit-refresh') paneActivity();
      else if (act === 'update-now') await updateNow(button);
    } catch (error) { fail(error); }
  }

  // ── activity log ──────────────────────────────────────────────────────────
  const EVENTS = {
    'login.ok': '로그인', 'login.failed': '로그인 실패', logout: '로그아웃', 'setup.done': '처음 설정 완료', 'setup.refused': '설정 코드 틀림', 'reauth.failed': '본인 확인 실패',
    'password.changed': '비밀번호 변경', 'totp.enabled': '2단계 인증 켬', 'totp.disabled': '2단계 인증 끔', 'totp.disable_refused': '2단계 인증 끄기 거부', 'totp.recovery_regenerated': '복구 코드 새로 발급',
    'passkey.added': '패스키 추가', 'passkey.removed': '패스키 삭제', 'session.revoked': '기기 로그아웃', 'session.revoked_others': '다른 기기 모두 로그아웃',
    'settings.changed': '설정 변경', 'share.created': '공유 링크 생성', 'share.revoked': '공유 링크 끊음', 'share.revoked_all': '공유 링크 모두 끊음', 'share.downloaded': '공유 링크로 받아 감', 'share.code_locked': '공유 접근 코드 여러 번 틀림 (15분 잠금)', 'server.restart': '서버 재시작', 'server.update': '업데이트 확인',
  };
  async function paneActivity() {
    D.pane.innerHTML = '<div class="vw-wait"><span class="spinner"></span></div>';
    try {
      const data = await api('/api/audit?limit=300');
      if (!D || D.section !== 'activity') return;
      const detail = (e) => Object.entries(e).filter(([k]) => !['at', 'event', 'ip', 'ua'].includes(k)).map(([k, v]) => `${k}: ${typeof v === 'object' ? JSON.stringify(v) : v}`).join(' · ');
      D.pane.innerHTML = `<div class="set-form"><h3>${esc(t('활동 기록'))}</h3><div class="set-card"><p class="set-lead">${esc(t('로그인, 보안 설정 변경, 공유 링크처럼 보안과 관련된 일을 기록합니다. 비밀번호나 코드, 링크 주소는 기록하지 않습니다.'))}</p><button class="btn small" data-do="audit-refresh">${icon('refresh')}<span>${esc(t('새로고침'))}</span></button></div>
        ${data.events.length ? `<ul class="audit">${data.events.map((e) => `<li class="${/failed|refused/.test(e.event) ? 'bad' : ''}"><time title="${esc(fmtDate(e.at))}">${esc(fmtAgo(e.at))}</time><strong>${esc(t(EVENTS[e.event] || e.event))}</strong><span>${esc(detail(e))}</span><small>${esc(e.ip || '')}${e.ua ? ' · ' + esc(device(e.ua)) : ''}</small></li>`).join('')}</ul>` : `<p class="set-lead">${esc(t('아직 기록이 없습니다.'))}</p>`}</div>`;
    } catch (error) { fail(error); }
  }

  // ── about ─────────────────────────────────────────────────────────────────
  async function paneAbout() {
    D.pane.innerHTML = '<div class="vw-wait"><span class="spinner"></span></div>';
    try {
      const s = await status_();
      if (!D || D.section !== 'about') return;
      const up = s.uptime > 86400 ? t('{n}일', { n: Math.floor(s.uptime / 86400) }) : s.uptime > 3600 ? t('{n}시간', { n: Math.floor(s.uptime / 3600) }) : t('{n}분', { n: Math.max(1, Math.floor(s.uptime / 60)) });
      const rows = [[t('버전'), 'Linuxplorer ' + s.version], [t('서버'), `${s.hostname} · ${s.platform}`], ['Python', s.python], [t('실행 시간'), up], [t('루트 폴더'), s.root], [t('디스크'), t('{free} 남음 / {total}', { free: fmtSize(s.disk.free), total: fmtSize(s.disk.total) })], [t('공유 링크'), t('{n}개', { n: s.shares })]];
      D.pane.innerHTML = `<div class="set-form"><div class="about-head"><img src="/static/icons/icon.svg" width="56" height="56" alt=""><div><h3>Linuxplorer</h3><p class="set-lead">${esc(t('내 서버의 파일을, 어디서나'))}</p></div></div>
        <dl class="props">${rows.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join('')}</dl></div>
        <div class="set-form"><h3>${esc(t('업데이트'))}</h3>
          <p class="set-lead">${esc(t('Linuxplorer를 받아 온 저장소를 확인해, 새 버전이 있으면 받아서(필요한 모듈 설치 포함) 서버를 다시 시작합니다. 다시 시작하는 몇 초 동안 접속이 끊깁니다.'))}</p>
          <div class="set-card"><div><strong id="upVersion">${esc(t('지금 버전'))}</strong><p class="field-hint" id="upInfo">${esc(t('확인하는 중…'))}</p></div><button class="btn" data-do="update-now">${icon('refresh')}<span>${esc(t('지금 확인 · 업데이트'))}</span></button></div></div>`
        + section('자동 업데이트', ['auto_update', 'auto_update_hours'])
        + `<div class="set-form"><p class="set-lead">${esc(t('서버에서 아래 명령을 실행해도 최신 버전으로 바뀝니다.'))}</p><pre class="snippet">./linuxplorer update</pre>
        <p class="field-hint"><a href="https://github.com/yojun313/linuxplorer" target="_blank" rel="noopener noreferrer">github.com/yojun313/linuxplorer</a></p></div>`;
      showUpdate(await api('/api/update'));
    } catch (error) { fail(error); }
  }

  // ── updates (in About) ────────────────────────────────────────────────────
  function showUpdate(u) {
    const version = $('#upVersion', D && D.pane), info = $('#upInfo', D && D.pane);
    if (!version || !info) return;
    const c = u.commit || {};
    version.textContent = c.commit ? `${t('지금 버전')}: ${c.commit}${c.branch ? ` · ${c.branch}` : ''}${c.date ? ` · ${fmtDate(Date.parse(c.date) / 1000, false)}` : ''}` : t('git으로 받은 설치가 아닙니다');
    const at = u.checked ? fmtAgo(u.checked) : '';
    info.textContent = u.restarting ? t('새 버전을 받았습니다. 서버를 다시 시작하는 중입니다…')
      : !u.checked ? t('아직 확인한 적이 없습니다.')
        : u.result === 'current' ? t('최신 버전입니다. ({when} 확인)', { when: at })
          : u.result === 'updated' ? t('{from} → {to} 로 업데이트했습니다. ({when})', { from: u.previous, to: u.current, when: at })
            : `${u.message || t('확인하지 못했습니다.')} (${at})`;
    info.classList.toggle('warn-text', u.result === 'failed' || u.result === 'skipped');
    const button = $('[data-do="update-now"]', D.pane);
    if (button) button.disabled = !u.supported || u.restarting;
  }
  async function updateNow(button) {
    button.disabled = true;
    let result;
    try { result = await api('/api/update/check', { method: 'POST', body: {} }); }
    finally { button.disabled = false; }
    if (D && D.section === 'about') showUpdate(result);
    if (!result.restarting) {
      if (result.result === 'current') toast(t('이미 최신 버전입니다.'), 'success');
      else toast(result.message || t('확인하지 못했습니다.'), 'error');
      return;
    }
    const overlay = el(`<div class="overlay"><div class="dialog"><div class="dlg-body center"><span class="spinner big"></span><p class="dlg-text">${esc(t('새 버전을 받았습니다. 서버를 다시 시작하는 중입니다…'))}</p></div></div></div>`);
    $('#layer').appendChild(overlay);
    await new Promise((r) => setTimeout(r, 3500));
    for (let i = 0; i < 60; i += 1) {
      try { const r = await fetch('/healthz', { cache: 'no-store' }); if (r.ok) break; } catch (_) { /* not up yet */ }
      await new Promise((r) => setTimeout(r, 750));
    }
    try { sessionStorage.setItem('lp_flash', t('새 버전으로 업데이트했습니다.')); sessionStorage.setItem('lp_settings', 'about'); } catch (_) { /* private mode */ }
    location.reload();
  }

  // Once per browser session: offer a passkey and two-factor codes, whichever is not set up yet.
  // After one is done the other is offered again, so both can be set up in one go.
  async function nudge() {
    try {
      if (sessionStorage.getItem('lp_flash')) { toast(sessionStorage.getItem('lp_flash'), 'success'); sessionStorage.removeItem('lp_flash'); }
      const back = sessionStorage.getItem('lp_settings');
      if (back) { sessionStorage.removeItem('lp_settings'); open(back); return; }
      if (sessionStorage.getItem('lp_2fa_asked')) return;
      sessionStorage.setItem('lp_2fa_asked', '1');
    } catch (_) { return; }
    askSecurity();
  }
  async function askSecurity() {
    let me;
    try { me = await api('/api/auth/me'); } catch (_) { return; }
    const wantKey = me.passkey_prompt && passkey.supported(), wantTotp = me.totp.prompt;
    if ((!wantKey && !wantTotp) || $('#layer').childElementCount) return;
    const text = wantKey && wantTotp
      ? '패스키는 비밀번호 없이 지문 · 얼굴 · 기기 잠금으로 로그인하게 해 주고, 2단계 인증은 비밀번호가 유출되어도 인증 앱의 코드 없이는 로그인할 수 없게 합니다. 이 탐색기는 서버의 파일을 읽고 바꿀 수 있으므로 둘 다 등록하기를 권장합니다.'
      : wantKey ? '패스키를 등록하면 비밀번호 없이 지문 · 얼굴 · 기기 잠금으로 로그인할 수 있습니다. 가짜 사이트에서는 동작하지 않아 피싱에도 안전합니다.'
        : '지금은 비밀번호만으로 로그인합니다. 이 탐색기는 서버의 파일을 읽고 바꿀 수 있으므로, 2단계 인증을 추가하는 것을 권장합니다.';
    const handle = LP.dialog({ title: t(wantKey && wantTotp ? '패스키나 2단계 인증을 등록할까요?' : wantKey ? '패스키를 등록할까요?' : '2단계 인증을 등록할까요?'), body: `<p class="dlg-text">${esc(t(text))}</p>` });
    const later = () => setTimeout(askSecurity, 500);
    LP.buttons(handle, [
      { label: t('다시 묻지 않기'), onClick: () => { api('/api/auth/totp/dismiss', { method: 'POST', body: {} }).catch(() => {}); handle.close(); } },
      { label: t('나중에'), onClick: () => handle.close() },
      ...(wantTotp ? [{ label: t('2단계 인증 등록'), kind: wantKey ? '' : 'primary', icon: 'shield', onClick: () => { handle.close(); enrollTotp(later); } }] : []),
      ...(wantKey ? [{ label: t('패스키 등록'), kind: 'primary', icon: 'fingerprint', onClick: async () => {
        handle.close();
        try {
          const ok = await form({ title: t('패스키 추가'), subtitle: t('이름을 정하면 브라우저가 지문 · 얼굴 · PIN 확인을 요청합니다.'), submitLabel: t('계속'),
            fields: [{ name: 'name', label: t('패스키 이름'), value: device(navigator.userAgent), maxlength: 40, select: 'all' }], onSubmit: (v) => passkey.register(v.name.trim()) });
          if (ok) { toast(t('패스키를 등록했습니다.'), 'success'); later(); }
        } catch (error) { fail(error); }
      } }] : []),
    ]);
  }

  LP.settings = { open, nudge };
})();
