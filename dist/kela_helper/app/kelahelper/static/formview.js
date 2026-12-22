// Answering a form on the picture of its pages: tap a box, type in the panel, and it is saved at once.
(function () {
  var pages = document.getElementById("pages");
  var panel = document.getElementById("panel"), crop = document.getElementById("crop");
  var answer = document.getElementById("answer"), tick = document.getElementById("tick");
  var status = document.getElementById("status"), where = document.getElementById("where");
  if (!pages) return;
  // boxes in reading order; a "copy" box repeats another box's answer, so it is not asked for again
  var all = Array.prototype.slice.call(pages.querySelectorAll(".box"));
  var ask = all.filter(function (b) { return !b.dataset.copy; });
  var now = null;

  // --- saving: only what changed, one request at a time -----------------------------------
  var pending = {}, busy = null, timer = null;
  function say(text, unlock) {
    status.textContent = text;
    status.className = "status " + (unlock || /^Not/.test(text) ? "warn" : "muted");
    if (unlock) {
      var b = document.createElement("button");
      b.type = "button";
      b.className = "btn";
      b.textContent = "Unlock";
      b.onclick = flush;
      status.append(" ", b);
    }
  }
  function body(changes) {
    var data = new FormData();
    data.append("csrf", pages.dataset.csrf);
    Object.keys(changes).forEach(function (k) { data.append(k, changes[k]); });
    return data;
  }
  function flush() {
    clearTimeout(timer);
    if (busy) return busy.then(function (ok) { return ok ? flush() : false; });
    if (!Object.keys(pending).length) return Promise.resolve(true);
    var sending = pending;
    pending = {};
    say("Saving…");
    busy = fetch(pages.dataset.save, { method: "POST", body: body(sending), keepalive: true, redirect: "manual" }).then(function (r) {
      if (r.ok) return "saved";
      return r.type === "opaqueredirect" || r.status === 403 ? "locked" : "failed";
    }, function () { return "offline"; }).then(function (result) {
      busy = null;
      if (result === "saved") {
        if (!Object.keys(pending).length) say("Saved");
        return true;
      }
      pending = Object.assign(sending, pending);  // newer answers win; nothing is dropped
      if (result === "locked") {
        // the answer is still here: ask for the PIN on this page, then save it
        return window.kelaUnlock().then(function (open) {
          if (open) return flush();
          say("Not saved yet: Kela helper has locked.", true);
          return false;
        }, function () {
          say("Not saved yet. Trying again…");
          timer = setTimeout(flush, 4000);
          return false;
        });
      } else {
        say("Not saved yet. Trying again…");
        timer = setTimeout(flush, 4000);
      }
      return false;
    });
    return busy;
  }
  function changed(box, value) {
    pending[(box.dataset.kind === "check" ? "c" : "v") + box.dataset.i] = value;
    clearTimeout(timer);
    timer = setTimeout(flush, 700);
  }
  window.addEventListener("pagehide", function () {
    if (Object.keys(pending).length) fetch(pages.dataset.save, { method: "POST", body: body(pending), keepalive: true, redirect: "manual" });
  });

  // --- answers ----------------------------------------------------------------------------
  function show(box, text) {
    box.textContent = text;
    box.classList.remove("unsure");
    var twin = crop.querySelector('[data-i="' + box.dataset.i + '"]');
    if (twin) { twin.textContent = text; twin.classList.remove("unsure"); }
  }
  function put(box, text) {
    show(box, text);
    changed(box, box.dataset.kind === "check" ? (text ? "on" : "") : text);
  }
  function setText(box, text) {
    all.forEach(function (b) {
      if (b === box || b.dataset.field === box.dataset.field || b.dataset.copy === box.dataset.field) put(b, text);
    });
  }
  function toggle(box) {
    var on = !box.textContent;
    all.forEach(function (b) {
      if (b.dataset.kind !== "check" || b.dataset.group !== box.dataset.group) return;
      if (b.dataset.field === box.dataset.field) put(b, on ? "✕" : "");
      else if (b.textContent) put(b, "");  // one question, one tick: that is all the form can hold
    });
    label();
  }
  function label() {
    var on = !!now.textContent;
    tick.textContent = on ? "✕ Ticked – tap to clear" : "Tick this box";
    tick.classList.toggle("btn-primary", !on);
    tick.setAttribute("aria-pressed", on);
  }

  // --- the panel: that part of the page enlarged, and the answer ---------------------------
  function limit(v, most) { return Math.max(0, Math.min(v, most)); }
  function zoom(box) {
    var page = box.closest(".page"), copy = page.cloneNode(true), img = copy.querySelector("img");
    img.loading = "eager";
    var W = +page.dataset.w, H = +page.dataset.h, s = box.style;
    var x = parseFloat(s.left) / 100 * W, y = parseFloat(s.top) / 100 * H, w = parseFloat(s.width) / 100 * W;
    crop.replaceChildren(copy);
    var vw = crop.clientWidth, vh = crop.clientHeight;
    var scale = box.dataset.kind === "check" ? 1.35 : Math.max(1.15, Math.min(1.7, vw / (w + 60)));
    scale = Math.max(scale, vw / W);
    copy.style.width = W * scale + "px";
    copy.style.left = -limit((x - 30) * scale, W * scale - vw) + "px";
    copy.style.top = -limit(y * scale - vh * 0.55, H * scale - vh) + "px";
    copy.querySelectorAll(".box").forEach(function (b) {
      b.tabIndex = -1;
      b.classList.toggle("now", b.dataset.i === box.dataset.i);
    });
  }
  function open(box) {
    if (box.dataset.copy) box = all.find(function (b) { return b.dataset.field === box.dataset.copy; }) || box;
    if (now) now.classList.remove("now");
    now = box;
    box.classList.add("now");
    panel.hidden = false;
    var check = box.dataset.kind === "check", multi = box.classList.contains("multi");
    answer.hidden = check;
    tick.hidden = !check;
    if (check) {
      answer.blur();
      label();
    } else {
      answer.rows = multi ? 3 : 1;
      if (+box.dataset.max) answer.maxLength = +box.dataset.max; else answer.maxLength = 2000;
      answer.value = box.textContent;
      answer.setAttribute("aria-label", box.getAttribute("aria-label"));
      answer.setAttribute("enterkeyhint", multi ? "enter" : "next");
      answer.focus({ preventScroll: true });  // only ever after a tap, never when the page loads
    }
    zoom(box);
    var n = ask.indexOf(box);
    where.textContent = n + 1 + " of " + ask.length;
    document.getElementById("prev").disabled = n <= 0;
    document.getElementById("next").disabled = n >= ask.length - 1;
    box.scrollIntoView({ block: "center" });
  }
  function close() {
    if (now) now.classList.remove("now");
    now = null;
    answer.blur();
    panel.hidden = true;
  }
  function move(by) {
    var next = ask[ask.indexOf(now) + by];
    flush();
    if (next) open(next); else close();
  }

  // The boxes are small on a phone, so a tap picks the nearest one.
  function nearest(root, e) {
    if (e.detail === 0) return e.target.closest(".box");  // from the keyboard or a screen reader
    var best = null, dist = 28;
    root.querySelectorAll(".box").forEach(function (b) {
      var r = b.getBoundingClientRect();
      var dx = Math.max(r.left - e.clientX, 0, e.clientX - r.right), dy = Math.max(r.top - e.clientY, 0, e.clientY - r.bottom);
      var d = Math.hypot(dx, dy);
      if (d < dist) { dist = d; best = b; }
    });
    return best;
  }
  pages.addEventListener("click", function (e) {
    var page = e.target.closest(".page"), box = page && nearest(page, e);
    if (box) { flush(); open(box); } else close();
  });
  crop.addEventListener("click", function (e) {
    var twin = nearest(crop, e);
    var box = twin && all.find(function (b) { return b.dataset.i === twin.dataset.i; });
    if (!box) return;
    if (box !== now) open(box);
    if (box.dataset.kind === "check") toggle(box);
  });
  answer.addEventListener("input", function () { if (now) setText(now, answer.value); });
  answer.addEventListener("keydown", function (e) {
    if (e.key === "Enter" && !e.isComposing && !now.classList.contains("multi")) { e.preventDefault(); move(1); }
  });
  document.addEventListener("keydown", function (e) { if (e.key === "Escape" && now) close(); });
  tick.addEventListener("click", function () { toggle(now); });
  document.getElementById("prev").addEventListener("click", function () { move(-1); });
  document.getElementById("next").addEventListener("click", function () { move(1); });
  document.getElementById("done").addEventListener("click", function () { flush(); close(); });
  window.addEventListener("resize", function () { if (now) zoom(now); });

  document.getElementById("pdf").addEventListener("submit", function (e) {
    e.preventDefault();
    var form = e.target;
    flush().then(function (ok) { if (ok) form.submit(); });
  });
})();
