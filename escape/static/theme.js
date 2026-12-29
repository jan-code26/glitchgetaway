// Theme switch shared by every game page. The green terminal look is the default,
// and only a player's own choice is saved.
(() => {
    const STORAGE_KEY = 'glitchgetaway-theme-choice';
    const root = document.documentElement;
    const applyTheme = (theme) => root.classList.toggle('light-theme', theme === 'light');

    // This file loads in <head>, so the right colours are there from the first paint.
    applyTheme(localStorage.getItem(STORAGE_KEY));

    window.addEventListener('DOMContentLoaded', () => {
        document.getElementById('theme-switcher').addEventListener('click', () => {
            const theme = root.classList.contains('light-theme') ? 'dark' : 'light';
            localStorage.setItem(STORAGE_KEY, theme);
            applyTheme(theme);
        });
    });
})();
