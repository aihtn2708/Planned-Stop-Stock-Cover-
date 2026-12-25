/*
  Light or dark. The page follows the device until the button is used, then
  remembers that choice in this browser. Loaded in the head, before the styles,
  so the page never flashes in the wrong theme.
*/
(function () {
  'use strict';
  const root = document.documentElement;
  const device = matchMedia('(prefers-color-scheme: dark)');
  let choice = null;
  try { choice = localStorage.getItem('theme'); } catch { /* storage is blocked, follow the device */ }
  if (choice !== 'dark' && choice !== 'light') choice = null;

  const isDark = () => (choice ? choice === 'dark' : device.matches);
  function apply() {
    if (choice) root.dataset.theme = choice;
    root.classList.toggle('dark-on', isDark());
    const button = document.getElementById('theme');
    if (!button) return;
    const other = isDark() ? 'Light' : 'Dark';
    document.getElementById('themeName').textContent = other;
    button.title = `Switch to ${other.toLowerCase()} mode`;
    button.setAttribute('aria-label', button.title);
  }

  apply();
  device.addEventListener('change', apply);
  document.addEventListener('DOMContentLoaded', () => {
    apply();
    document.getElementById('theme')?.addEventListener('click', () => {
      choice = isDark() ? 'light' : 'dark';
      try { localStorage.setItem('theme', choice); } catch { /* the choice lasts until the page closes */ }
      apply();
    });
  });
})();
