(() => {
  let saved = null;
  try {
    saved = localStorage.getItem("openteammate-theme");
  } catch {
    // Storage can be blocked. The system setting applies then.
  }
  if (saved === "light" || saved === "dark") document.documentElement.dataset.theme = saved;
})();
