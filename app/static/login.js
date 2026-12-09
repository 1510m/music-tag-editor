(() => {
  'use strict';

  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => [...document.querySelectorAll(sel)];
  const lang = localStorage.getItem('mte-lang') === 'en' ? 'en' : 'zh';
  document.documentElement.dataset.lang = lang;
  document.documentElement.dataset.theme = localStorage.getItem('mte-theme') || 'light';
  document.documentElement.lang = lang === 'zh' ? 'zh-CN' : 'en';

  const UI = {
    loginTitle:    { zh: '登录 Music Tag Editor', en: 'Sign in to Music Tag Editor' },
    loginSubtitle: { zh: '自托管音乐元数据工作台', en: 'Self-hosted music metadata workspace' },
    username:      { zh: '用户名', en: 'Username' },
    password:      { zh: '密码', en: 'Password' },
    loginBtn:      { zh: '登录', en: 'Sign in' },
    loggingIn:     { zh: '登录中…', en: 'Signing in…' },
    loginHint:     { zh: '首次使用请在 .env 中配置管理员账号密码，登录后请尽快修改。', en: 'Set admin credentials in .env on first run and change your password after signing in.' },
    invalid:       { zh: '用户名或密码错误', en: 'Invalid username or password' },
    network:       { zh: '登录失败，请稍后重试', en: 'Sign-in failed, please try again' },
  };
  const tr = (zh, en) => lang === 'zh' ? zh : en;
  const text = (key) => (UI[key] && UI[key][lang]) || key;

  function applyI18n() {
    $$('[data-i18n]').forEach(el => { el.textContent = text(el.dataset.i18n); });
    document.title = `${text('loginBtn')} · Music Tag Editor`;
  }

  const form = $('#loginForm');
  const err = $('#loginError');
  const btn = $('#loginBtn');

  function showError(msg) {
    err.textContent = msg;
    err.hidden = false;
  }

  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    err.hidden = true;
    const username = $('#loginUser').value.trim();
    const password = $('#loginPass').value;
    if (!username || !password) {
      showError(tr('请输入用户名和密码', 'Enter username and password'));
      return;
    }
    btn.disabled = true;
    btn.textContent = text('loggingIn');
    try {
      const resp = await fetch('/api/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ username, password }),
      });
      if (resp.ok) {
        location.replace('/');
        return;
      }
      let detail = text('invalid');
      try {
        const data = await resp.json();
        if (data && data.detail) detail = data.detail;
      } catch (_) { /* 使用默认提示 */ }
      showError(detail);
    } catch (_) {
      showError(text('network'));
    } finally {
      btn.disabled = false;
      btn.textContent = text('loginBtn');
    }
  });

  // 已登录时直接回到主页面
  fetch('/api/auth/me').then(resp => {
    if (resp.ok) location.replace('/');
  }).catch(() => {});

  applyI18n();
})();
