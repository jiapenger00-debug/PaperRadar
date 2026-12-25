// All pages load this before painting. Storage can be blocked or full.
const radarStorage = {
  get(key) {
    try { return localStorage.getItem(key); } catch { return null; }
  },
  set(key, value) {
    try { localStorage.setItem(key, value); return true; } catch { return false; }
  },
  keys() {
    try { return Object.keys(localStorage); } catch { return []; }
  },
  remove(key) {
    try { localStorage.removeItem(key); } catch { /* Storage unavailable. */ }
  }
};

(() => {
  const root = document.documentElement;
  const system = matchMedia('(prefers-color-scheme: dark)');
  const themeKey = 'paperRadar.theme';
  const paperKey = 'paperRadar.darkPaper';
  let stored = radarStorage.get(themeKey);
  let darkPaper = radarStorage.get(paperKey) !== 'off';

  function apply() {
    const preference = ['light', 'dark'].includes(stored) ? stored : 'system';
    const dark = preference === 'system' ? system.matches : preference === 'dark';
    root.dataset.theme = dark ? 'dark' : 'light';
    root.classList.toggle('dark-paper', dark && darkPaper);
    const label = document.getElementById('systemAppearance');
    if (label) label.textContent = system.matches ? '当前深色' : '当前浅色';
    document.querySelectorAll('#themeMenu [data-preference]').forEach(button => {
      button.setAttribute('aria-pressed', String(preference === button.dataset.preference));
    });
    const paper = document.getElementById('darkPaper');
    if (paper) paper.checked = darkPaper;
  }

  apply();
  system.addEventListener('change', apply);
  window.addEventListener('storage', event => {
    if (event.key && event.key !== themeKey && event.key !== paperKey) return;
    if (!event.key || event.key === themeKey) stored = radarStorage.get(themeKey);
    if (!event.key || event.key === paperKey) darkPaper = radarStorage.get(paperKey) !== 'off';
    apply();
  });
  document.addEventListener('DOMContentLoaded', () => {
    apply();
    document.getElementById('themeMenu').addEventListener('click', event => {
      const option = event.target.closest('[data-preference]');
      if (!option) return;
      stored = option.dataset.preference;
      apply();
      const saved = radarStorage.set(themeKey, stored);
      document.getElementById('themeHint').hidden = saved;
      if (saved && (!document.getElementById('darkPaper') || root.dataset.theme === 'light')) {
        event.currentTarget.hidePopover();
      }
    });
    document.getElementById('darkPaper')?.addEventListener('change', event => {
      darkPaper = event.target.checked;
      apply();
      document.getElementById('themeHint').hidden = radarStorage.set(paperKey, darkPaper ? 'on' : 'off');
    });
  });
})();
