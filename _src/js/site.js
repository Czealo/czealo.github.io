(() => {
  'use strict';

  const STORAGE_THEME = 'czealo.theme';
  const STORAGE_LANG = 'czealo.lang';
  const MOBILE_BREAKPOINT = 760;

  const root = document.documentElement;
  const themeToggle = document.getElementById('theme-toggle');
  const menuToggle = document.getElementById('menu-toggle');
  const nav = document.getElementById('site-nav');
  const langButtons = document.querySelectorAll('[data-lang-button]');
  const loadError = document.getElementById('load-error');
  const year = document.getElementById('year');

  let menuOpen = false;

  function t(key) {
    return window.CzealoI18n ? window.CzealoI18n.t(key) : '';
  }

  function savePreference(key, value) {
    try {
      localStorage.setItem(key, value);
    } catch (error) {
      /* Storage can be unavailable in private browsing. */
    }
  }

  /* Theme ------------------------------------------------------------------ */

  function updateThemeButton() {
    if (!themeToggle) return;

    const label = t(
      root.dataset.theme === 'dark'
        ? 'common.theme.toLight'
        : 'common.theme.toDark'
    );
    if (!label) return;

    themeToggle.setAttribute('aria-label', label);
    themeToggle.setAttribute('title', label);
  }

  function applyTheme(theme, persist) {
    const nextTheme = theme === 'dark' ? 'dark' : 'light';
    root.dataset.theme = nextTheme;

    const themeColor = document.head.querySelector('meta[name="theme-color"]');
    if (themeColor) {
      themeColor.setAttribute('content', nextTheme === 'dark' ? '#08130f' : '#ffffff');
    }

    updateThemeButton();
    if (persist) savePreference(STORAGE_THEME, nextTheme);
  }

  /* Mobile menu ------------------------------------------------------------ */

  function updateMenuButton() {
    if (!menuToggle) return;

    const label = t(menuOpen ? 'common.menu.close' : 'common.menu.open');
    if (!label) return;

    menuToggle.setAttribute('aria-label', label);
    menuToggle.setAttribute('title', label);
  }

  function setMenu(open) {
    menuOpen = Boolean(open);
    if (nav) nav.classList.toggle('is-open', menuOpen);
    if (menuToggle) menuToggle.setAttribute('aria-expanded', String(menuOpen));
    updateMenuButton();
  }

  /* Language --------------------------------------------------------------- */

  async function applyLanguage(language, persist) {
    if (!window.CzealoI18n) return;

    try {
      const applied = await window.CzealoI18n.setLanguage(language, { persist });
      if (applied && loadError) loadError.hidden = true;
    } catch (error) {
      console.error(error);
      if (loadError) loadError.hidden = false;
    }
  }

  /* Wiring ----------------------------------------------------------------- */

  if (themeToggle) {
    themeToggle.addEventListener('click', () => {
      const nextTheme = root.dataset.theme === 'dark' ? 'light' : 'dark';
      applyTheme(nextTheme, true);
    });
  }

  langButtons.forEach((button) => {
    button.addEventListener('click', () => {
      const language = button.dataset.langButton;
      if (language === 'zh' || language === 'en') {
        applyLanguage(language, true);
      }
    });
  });

  if (menuToggle && nav) {
    menuToggle.addEventListener('click', () => setMenu(!menuOpen));

    nav.addEventListener('click', (event) => {
      const target = event.target instanceof Element ? event.target.closest('a') : null;
      if (menuOpen && target) setMenu(false);
    });

    document.addEventListener('click', (event) => {
      if (!menuOpen || !(event.target instanceof Node)) return;
      if (nav.contains(event.target) || menuToggle.contains(event.target)) return;
      setMenu(false);
    });

    document.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape' || !menuOpen) return;
      setMenu(false);
      menuToggle.focus();
    });

    window.addEventListener('resize', () => {
      if (menuOpen && window.innerWidth > MOBILE_BREAKPOINT) setMenu(false);
    });
  }

  document.addEventListener('langchange', () => {
    updateThemeButton();
    updateMenuButton();
  });

  window.addEventListener('storage', (event) => {
    if (event.key === STORAGE_THEME && (event.newValue === 'light' || event.newValue === 'dark')) {
      applyTheme(event.newValue, false);
    }

    if (event.key === STORAGE_LANG && (event.newValue === 'zh' || event.newValue === 'en')) {
      applyLanguage(event.newValue, false);
    }
  });

  /* Start ------------------------------------------------------------------ */

  if (year) year.textContent = String(new Date().getFullYear());

  applyTheme(root.dataset.theme === 'dark' ? 'dark' : 'light', false);
  applyLanguage(root.dataset.lang === 'en' ? 'en' : 'zh', false);
})();
