/* Kela - keeps the Kela home-screen app on the Kela page, and makes sure the page shows.
 *
 * Home Assistant loads this small script on its own pages.
 *
 * 1. Routing. Only inside the Kela home-screen app (a standalone web app that app.html has
 *    marked), never in a browser tab or the Home Assistant phone app. When that app starts, or
 *    comes back from signing in, Home Assistant would show its main dashboard; this moves it to
 *    the Kela page instead. After that you can use the sidebar as normal.
 *
 * 2. Showing the page. On the Kela page Home Assistant shows Kela helper in a frame that starts
 *    invisible and fades in once it has loaded. On iPhone the fade can finish without the
 *    screen being redrawn, so the page stays black until you leave the app and come back. On
 *    the Kela page only, this turns the fade off and has the frame redrawn once it has loaded,
 *    and again when the app comes back to the front. */
(() => {
  const PAGE = "/kela";
  const onKelaPage = () => window.location.pathname === PAGE || window.location.pathname.startsWith(PAGE + "/");

  // --- 2. Showing the page --------------------------------------------------------------
  const findFrames = (root, out) => {
    for (const el of root.querySelectorAll("*")) {
      if (el.localName === "ha-panel-app" && el.shadowRoot) {
        const frame = el.shadowRoot.querySelector("iframe");
        if (frame) out.push(frame);
      } else if (el.shadowRoot) {
        findFrames(el.shadowRoot, out);
      }
    }
    return out;
  };

  const redraw = (frame) => {
    // Moving the frame onto its own layer and back makes the browser paint it again.
    frame.style.transform = "translateZ(0)";
    window.requestAnimationFrame(() => window.requestAnimationFrame(() => { frame.style.transform = ""; }));
  };

  let timer = null;
  const watch = () => {
    if (timer !== null || !onKelaPage()) return;
    let tries = 0;
    timer = setInterval(() => {
      tries += 1;
      let done = false;
      if (onKelaPage()) {
        for (const frame of findFrames(document, [])) {
          frame.style.transition = "none";  // no fade: it appears at once, under the loading screen until loaded
          if (frame.classList.contains("loaded")) {
            redraw(frame);
            done = true;
          }
        }
      }
      if (done || tries > 120 || !onKelaPage()) {  // 120 x 250 ms: gives up after 30 seconds
        clearInterval(timer);
        timer = null;
      }
    }, 250);
  };

  try {
    watch();
    window.addEventListener("location-changed", () => setTimeout(watch, 0));
    window.addEventListener("popstate", watch);
    window.addEventListener("pageshow", watch);
    document.addEventListener("visibilitychange", () => { if (!document.hidden) watch(); });
  } catch (_) { /* never get in Home Assistant's way */ }

  // --- 1. Routing -----------------------------------------------------------------------
  let standalone = false, marked = false;
  try {
    standalone = window.navigator.standalone === true || window.matchMedia("(display-mode: standalone)").matches;
    marked = window.localStorage.getItem("kela-app") === "1";
  } catch (_) { return; }
  if (!standalone || !marked) return;

  const go = () => {
    if (onKelaPage()) return;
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
