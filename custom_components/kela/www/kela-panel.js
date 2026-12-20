/* Kela - the Kela helper add-on's own pages, full size inside Home Assistant.
 *
 * Opened the way Home Assistant opens an add-on's page: ask the Supervisor for the add-on's
 * ingress address and an ingress session, set the session cookie, keep it fresh every minute,
 * and show the page in a frame under Home Assistant's own top bar. It asks the Supervisor for
 * nothing else. Ingress needs an admin, so others get a short note instead. */
const SLUG_RE = /^[a-z0-9_]{1,64}$/;
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

class KelaPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._started = false;
  }

  set hass(hass) {
    this._hass = hass;
    if (this._menu) this._menu.hass = hass;
    if (!this._started && this.isConnected) this._start();
  }

  set narrow(narrow) {
    this._narrow = narrow;
    if (this._menu) this._menu.narrow = narrow;
  }

  set panel(panel) {
    this._panel = panel;
  }

  connectedCallback() {
    this._draw();
    if (this._hass && !this._started) this._start();
  }

  disconnectedCallback() {
    clearInterval(this._timer);
    this._timer = null;
    this._started = false;
  }

  _draw() {
    this.shadowRoot.innerHTML = `
      <style>
        :host { display: flex; flex-direction: column; height: 100%; background: var(--primary-background-color);
                font-family: var(--ha-font-family-body, Roboto, "Noto", sans-serif); }
        .bar { display: flex; align-items: center; gap: 4px; height: var(--header-height, 56px); padding: 0 4px;
               background: var(--app-header-background-color, var(--primary-color)); color: var(--app-header-text-color, #fff);
               box-sizing: border-box; flex: none; }
        .title { font-size: 20px; margin-left: 12px; }
        .body { flex: 1; position: relative; }
        iframe { position: absolute; inset: 0; width: 100%; height: 100%; border: 0; display: block;
                 background: var(--primary-background-color); }
        .note { max-width: 420px; margin: 48px auto; padding: 0 24px; text-align: center; color: var(--primary-text-color); }
        .note b { display: block; font-size: 18px; margin-bottom: 8px; }
        .note span { color: var(--secondary-text-color); }
      </style>
      <div class="bar"><ha-menu-button></ha-menu-button><span class="title">Kela</span></div>
      <div class="body"></div>`;
    this._menu = this.shadowRoot.querySelector("ha-menu-button");
    this._body = this.shadowRoot.querySelector(".body");
    if (this._hass) this._menu.hass = this._hass;
    this._menu.narrow = this._narrow;
  }

  _note(title, text) {
    this._body.innerHTML = `<div class="note"><b>${esc(title)}</b><span>${esc(text)}</span></div>`;
  }

  async _start() {
    if (!this._body) this._draw();
    this._started = true;
    const hass = this._hass;
    if (!hass.user || !hass.user.is_admin) {
      this._note("Only for admins", "Only Home Assistant admins can open Kela helper.");
      return;
    }
    const slug = this._panel && this._panel.config && this._panel.config.addon;
    if (!SLUG_RE.test(slug || "")) {
      this._note("Kela helper is not set up", "Choose the add-on again in Settings → Devices & services → Kela helper.");
      return;
    }
    const sup = (endpoint, method = "get", data) =>
      hass.callWS({ type: "supervisor/api", endpoint, method, ...(data ? { data } : {}) });
    let info;
    try {
      info = await sup(`/addons/${slug}/info`);
    } catch (e) {
      this._note("Kela helper is not installed", `No add-on called ${slug} was found.`);
      return;
    }
    if (!info || info.state !== "started") {
      this._note("Kela helper is not running", "The Kela helper add-on is not running. Start it in Settings → Add-ons.");
      return;
    }
    if (!info.ingress || typeof info.ingress_url !== "string" || !info.ingress_url.startsWith("/api/hassio_ingress/")) {
      this._note("Kela helper cannot be shown", "The add-on has no ingress page.");
      return;
    }
    const setCookie = (session) => {
      document.cookie = `ingress_session=${session};path=/api/hassio_ingress/;SameSite=Strict${location.protocol === "https:" ? ";Secure" : ""}`;
    };
    try {
      let session = (await sup("/ingress/session", "post")).session;
      setCookie(session);
      clearInterval(this._timer);
      this._timer = setInterval(async () => {
        try { await sup("/ingress/validate_session", "post", { session }); }
        catch (e) {
          try { session = (await sup("/ingress/session", "post")).session; setCookie(session); }
          catch (_) { /* the frame shows Home Assistant's own error */ }
        }
      }, 60000);
    } catch (e) {
      this._note("Kela helper cannot be shown", "Home Assistant did not give an ingress session.");
      return;
    }
    const frame = document.createElement("iframe");
    frame.title = "Kela helper";
    frame.src = info.ingress_url;
    this._body.replaceChildren(frame);
  }
}

if (!customElements.get("kela-panel")) customElements.define("kela-panel", KelaPanel);
