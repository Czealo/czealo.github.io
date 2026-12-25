(() => {
  'use strict';

  const STORAGE_KEY = 'czealo.lang';
  const cache = new Map();
  let currentLanguage = 'zh';
  let currentDictionary = null;
  let requestNumber = 0;

  function getValue(dictionary, path) {
    return path.split('.').reduce((value, key) => {
      if (value === null || value === undefined) return undefined;
      return value[key];
    }, dictionary);
  }

  async function load(language) {
    if (cache.has(language)) return cache.get(language);

    const response = await fetch(`_src/i18n/${language}.json`);
    if (!response.ok) {
      throw new Error(`Could not load ${language}.json (${response.status})`);
    }

    const dictionary = await response.json();
    cache.set(language, dictionary);
    return dictionary;
  }

  function applyText(dictionary) {
    document.querySelectorAll('[data-i18n]').forEach((element) => {
      const text = getValue(dictionary, element.dataset.i18n);
      if (typeof text === 'string') element.textContent = text;
    });

    document.querySelectorAll('[data-i18n-attr]').forEach((element) => {
      element.dataset.i18nAttr.split(';').forEach((pair) => {
        const parts = pair.split(':');
        const attribute = parts[0].trim();
        const key = parts[1].trim();
        if (!attribute || !key) return;

        const text = getValue(dictionary, key);
        if (typeof text === 'string') element.setAttribute(attribute, text);
      });
    });
  }

  function setMeta(attribute, name, value) {
    if (typeof value !== 'string') return;
    const element = document.head.querySelector(`meta[${attribute}="${name}"]`);
    if (element) element.setAttribute('content', value);
  }

  function applyMeta(dictionary) {
    const page = document.body.dataset.page || 'home';
    const meta = getValue(dictionary, `meta.${page}`);
    if (!meta) return;

    if (typeof meta.title === 'string') document.title = meta.title;
    setMeta('name', 'description', meta.description);
    setMeta('property', 'og:title', meta.title);
    setMeta('property', 'og:description', meta.description);
  }

  function updateLanguageButtons(language) {
    document.querySelectorAll('[data-lang-button]').forEach((button) => {
      button.setAttribute(
        'aria-pressed',
        String(button.dataset.langButton === language)
      );
    });
  }

  async function setLanguage(language, options = {}) {
    const nextLanguage = language === 'en' ? 'en' : 'zh';
    const request = ++requestNumber;
    let dictionary;

    try {
      dictionary = await load(nextLanguage);
    } catch (error) {
      if (request === requestNumber) throw error;
      return false;
    }

    if (request !== requestNumber) return false;

    currentLanguage = nextLanguage;
    currentDictionary = dictionary;

    const root = document.documentElement;
    root.dataset.lang = nextLanguage;
    root.lang = nextLanguage === 'zh' ? 'zh-CN' : 'en';

    applyText(dictionary);
    applyMeta(dictionary);
    updateLanguageButtons(nextLanguage);

    if (options.persist) {
      try {
        localStorage.setItem(STORAGE_KEY, nextLanguage);
      } catch (error) {
        /* Storage can be unavailable; the language still changes for this page. */
      }
    }

    document.dispatchEvent(
      new CustomEvent('langchange', { detail: { language: nextLanguage } })
    );
    return true;
  }

  function t(key) {
    if (!currentDictionary) return '';
    const value = getValue(currentDictionary, key);
    return typeof value === 'string' ? value : '';
  }

  window.CzealoI18n = {
    setLanguage,
    t,
    get language() {
      return currentLanguage;
    }
  };
})();
