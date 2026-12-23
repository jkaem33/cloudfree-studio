// Runs before the first paint, so that a dark window does not flash white while the app loads.
// A file of its own because the page allows no inline scripts. Same rule as applyTheme() in src/lib/theme.ts.
(function () {
  var saved = null
  try {
    saved = localStorage.getItem('studio.theme')
  } catch (e) {
    /* no storage: the light default */
  }
  if (saved !== 'dark' && !(saved === 'system' && matchMedia('(prefers-color-scheme: dark)').matches)) return
  document.documentElement.dataset.theme = 'dark'
  document.documentElement.style.backgroundColor = '#191a1c'
  document.querySelector('meta[name="color-scheme"]').content = 'dark'
  document.querySelector('meta[name="theme-color"]').content = '#191a1c'
})()
