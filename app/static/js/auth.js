// Sign-in page (password → optional second step, or a passkey) and the first-run setup page.
(function () {
  'use strict';
  const { $, t, api, passkey } = window.LP;
  const show = (node, message) => { node.textContent = message || ''; node.hidden = !message; };
  const busy = (formEl, on) => { for (const b of formEl.querySelectorAll('button[type=submit]')) b.disabled = on; };

  // ── sign-in ──────────────────────────────────────────────────────────────
  const loginForm = $('#loginForm');
  if (loginForm) {
    const totpForm = $('#totpForm');
    let ticket = '';
    let recovery = false;

    loginForm.addEventListener('submit', async (event) => {
      event.preventDefault();
      show($('#loginError'), '');
      busy(loginForm, true);
      try {
        const result = await api('/api/auth/login', { method: 'POST', public: true, body: { username: loginForm.username.value.trim(), password: loginForm.password.value } });
        if (result.step === 'totp') {
          ticket = result.ticket;
          loginForm.hidden = true;
          $('#passkeyBox').hidden = true;
          totpForm.hidden = false;
          $('#authSub').textContent = t('비밀번호를 확인했습니다. 한 단계가 더 남았습니다.');
          totpForm.otp.focus();
        } else location.href = result.redirect || '/';
      } catch (error) {
        if (!error.silent) { show($('#loginError'), error.message); loginForm.password.select(); }
      } finally { busy(loginForm, false); }
    });

    totpForm.addEventListener('submit', async (event) => {
      event.preventDefault();
      show($('#totpError'), '');
      busy(totpForm, true);
      try {
        const result = await api('/api/auth/login/totp', { method: 'POST', public: true, body: { ticket, code: totpForm.otp.value.trim() } });
        location.href = result.redirect || '/';
      } catch (error) {
        if (!error.silent) { show($('#totpError'), error.message); totpForm.otp.select(); }
      } finally { busy(totpForm, false); }
    });
    // six digits typed or pasted: submit without an extra tap
    totpForm.otp.addEventListener('input', () => { if (!recovery && /^\d{6}$/.test(totpForm.otp.value.trim())) totpForm.requestSubmit(); });

    window.LP.actions['use-recovery'] = () => {
      recovery = !recovery;
      $('#otpLabel').textContent = recovery ? t('복구 코드 (예: abcde-fghij)') : t('인증 앱의 6자리 코드');
      $('#recoveryToggle').textContent = recovery ? t('인증 앱 코드 사용') : t('복구 코드 사용');
      totpForm.otp.value = '';
      totpForm.otp.placeholder = recovery ? 'xxxxx-xxxxx' : '000000';
      totpForm.otp.inputMode = recovery ? 'text' : 'numeric';
      totpForm.otp.focus();
    };
    window.LP.actions['login-restart'] = () => location.reload();

    const box = $('#passkeyBox');
    if (box && !passkey.supported()) box.hidden = true;
    window.LP.actions['passkey-login'] = async (button) => {
      show($('#passkeyError'), '');
      button.disabled = true;
      try { const result = await passkey.login(); location.href = result.redirect || '/'; }
      catch (error) { if (!error.silent) show($('#passkeyError'), error.message); button.disabled = false; }
    };
  }

  // ── first-run setup ──────────────────────────────────────────────────────
  const setupForm = $('#setupForm');
  if (setupForm) {
    const score = (password) => {
      let points = 0;
      if (password.length >= 10) points += 1;
      if (password.length >= 14) points += 1;
      if (/[a-z]/.test(password) && /[A-Z]/.test(password) || /[^\x00-\x7f]/.test(password)) points += 1;
      if (/\d/.test(password) && /[^A-Za-z0-9]/.test(password) || password.length >= 20) points += 1;
      return password.length < 10 ? Math.min(points, 1) : points;
    };
    const labels = ['', t('약함'), t('보통'), t('좋음'), t('강함')];
    setupForm.password.addEventListener('input', () => {
      const value = setupForm.password.value;
      const level = value ? Math.max(1, score(value)) : 0;
      $('#strength').dataset.level = String(level);
      $('#strengthText').textContent = value.length && value.length < 10 ? t('10자 이상 입력하세요') : labels[level];
    });
    setupForm.addEventListener('submit', async (event) => {
      event.preventDefault();
      const error = $('#setupError');
      show(error, '');
      if (setupForm.password.value !== setupForm.password2.value) { show(error, t('두 비밀번호가 서로 다릅니다.')); setupForm.password2.select(); return; }
      busy(setupForm, true);
      try {
        const result = await api('/api/auth/setup', { method: 'POST', public: true, body: { code: setupForm.code.value.trim(), username: setupForm.username.value.trim(), password: setupForm.password.value } });
        location.href = result.redirect || '/';
      } catch (failure) { if (!failure.silent) show(error, failure.message); }
      finally { busy(setupForm, false); }
    });
  }
})();
