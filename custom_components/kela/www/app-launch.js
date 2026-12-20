/* Kela - keeps the Kela home-screen app on the Kela page.
 *
 * Home Assistant loads this small script on its own pages. It only acts inside the Kela
 * home-screen app (a standalone web app that app.html has marked), never in a browser tab or
 * the Home Assistant phone app. When that app starts, or comes back from signing in, Home
 * Assistant would show its main dashboard; this moves it to the Kela page instead. After
 * that you can use the sidebar as normal. */
(() => {
  const PAGE = "/kela";
  let standalone = false, marked = false;
  try {
    standalone = window.navigator.standalone === true || window.matchMedia("(display-mode: standalone)").matches;
    marked = window.localStorage.getItem("kela-app") === "1";
  } catch (_) { return; }
  if (!standalone || !marked) return;

  const go = () => {
    if (window.location.pathname.startsWith(PAGE)) return;
    // The same way Home Assistant's own links change page, so nothing reloads.
    window.history.replaceState(window.history.state, "", PAGE);
    window.dispatchEvent(new CustomEvent("location-changed", { detail: { replace: true } }));
  };

  if (!new URLSearchParams(window.location.search).has("auth_callback")) {
    go();
    return;
  }
  // Just signed in: let Home Assistant finish the sign-in first, then move.
  let tries = 0;
  const wait = setInterval(() => {
    tries += 1;
    if (!new URLSearchParams(window.location.search).has("auth_callback")) {
      clearInterval(wait);
      go();
    } else if (tries > 40) {
      clearInterval(wait);
    }
  }, 250);
})();
