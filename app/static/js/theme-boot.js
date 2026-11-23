// Runs before the first paint: applies the saved theme so the page never flashes the wrong colors.
(function () {
  var theme = 'aurora', mode = 'auto', density = 'cozy';
  try {
    theme = localStorage.getItem('lp_theme') || theme;
    mode = localStorage.getItem('lp_mode') || mode;
    density = localStorage.getItem('lp_density') || density;
  } catch (_) {}
  if (['aurora', 'ocean', 'forest', 'sunset', 'rose', 'mono'].indexOf(theme) < 0) theme = 'aurora';
  var resolved = mode === 'light' || mode === 'dark' ? mode : (matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark');
  var root = document.documentElement;
  root.dataset.theme = theme;
  root.dataset.mode = resolved;
  root.dataset.density = density === 'compact' ? 'compact' : 'cozy';
  root.style.colorScheme = resolved;
  var meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.content = resolved === 'dark' ? '#0a0e1a' : '#f3f6fb';
})();
