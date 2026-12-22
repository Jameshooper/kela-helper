// Small page behaviours, kept out of the HTML so the Content-Security-Policy can forbid inline scripts.
if (window.matchMedia("(min-width:1000px)").matches) {
  document.querySelectorAll("details[data-open-wide]").forEach(function (d) { d.open = true; });
}
document.addEventListener("change", function (e) {
  var t = e.target;
  if (t.hasAttribute("data-autosubmit") && t.form) {
    t.form.submit();
  }
  var filter = t.getAttribute("data-filter-toggle");
  if (filter) {
    document.getElementById(filter).classList.toggle("filter-on", t.checked);
  }
});

// --- the idle lock ------------------------------------------------------------------------
// Typing sends nothing until it is saved, so the app is told that somebody is there. If it has locked anyway, the
// PIN is asked on the same page: the typed text never leaves the page and is never stored in the browser.
var KELA_ROOT = new URL("..", document.currentScript.src).href;
function kelaSession() {
  return fetch(KELA_ROOT + "session", { cache: "no-store" }).then(function (r) {
    if (!r.ok) throw new Error("no answer");
    return r.json();
  }).then(function (s) { kelaToken(s.csrf); return s; });
}
function kelaToken(token) {
  document.querySelectorAll('input[name="csrf"]').forEach(function (i) { i.value = token; });
  document.querySelectorAll("[data-csrf]").forEach(function (i) { i.setAttribute("data-csrf", token); });
}
var kelaAsking = null;
// Resolves to true once the app is open, or false if the person chose not to unlock. Rejects if it cannot be reached.
window.kelaUnlock = function () {
  if (kelaAsking) return kelaAsking;
  var box = document.getElementById("unlock-box");
  kelaAsking = kelaSession().then(function (s) {
    if (s.open || !box) return s.open;
    var form = box.querySelector("form"), pin = document.getElementById("unlock-pin"), error = document.getElementById("unlock-error");
    error.hidden = true;
    pin.value = "";
    box.showModal();
    return new Promise(function (resolve) {
      var open = false;
      form.onsubmit = function (e) {
        e.preventDefault();
        var data = new FormData(form);
        pin.value = "";
        fetch(form.action, { method: "POST", body: data, headers: { Accept: "application/json" } })
          .then(function (r) { return r.json(); })
          .then(function (s) {
            if (s.open) { kelaToken(s.csrf); open = true; box.close(); } else throw new Error(s.error);
          })
          .catch(function (x) {
            error.textContent = x instanceof TypeError || x instanceof SyntaxError ? "Kela helper did not answer. Try again." : x.message;
            error.hidden = false;
            pin.focus();
          });
      };
      document.getElementById("unlock-cancel").onclick = function () { box.close(); };
      box.onclose = function () { resolve(open); };
    });
  });
  var done = function () { kelaAsking = null; };
  kelaAsking.then(done, done);
  return kelaAsking;
};
var kelaTold = Date.now();
document.addEventListener("input", function () {
  if (Date.now() - kelaTold < 60000) return;
  kelaTold = Date.now();
  kelaSession().catch(function () {});  // saving will say so if it matters
});

document.addEventListener("submit", function (e) {
  var f = e.target;
  if (f.hasAttribute("data-max-mb")) {
    var files = f.querySelector("input[type=file]").files, size = 0;
    for (var i = 0; i < files.length; i++) size += files[i].size;
    if (size > f.getAttribute("data-max-mb") * 1024 * 1024) {
      e.preventDefault();
      window.alert("These files are too large: up to " + f.getAttribute("data-max-mb") + " MB in all. Try fewer or smaller photos.");
      return;
    }
  }
  if (f.hasAttribute("data-keep") && !f.kelaOpen && f.requestSubmit) {
    e.preventDefault();
    var button = e.submitter;
    window.kelaUnlock().then(function (open) {
      if (!open) return;
      f.kelaOpen = true;
      f.requestSubmit(button);
      f.kelaOpen = false;
    }, function () { window.alert("Kela helper did not answer, so nothing was sent. What you typed is still here. Try again in a moment."); });
    return;
  }
  var question = f.getAttribute("data-confirm");
  if (question && !window.confirm(question)) {
    e.preventDefault();
    return;
  }
  var busy = f.querySelector("[data-busy]");
  if (busy) {
    busy.disabled = true;
    var spin = busy.querySelector(".spinner");
    if (spin) spin.hidden = false;
    var label = busy.querySelector(".btn-label");
    if (label) label.textContent = busy.getAttribute("data-busy");
  }
});
// Boxes of one question share a field in the PDF, which holds one tick: ticking one clears the others.
document.addEventListener("change", function (e) {
  var group = e.target.getAttribute("data-group");
  if (!group || !e.target.checked) return;
  e.target.form.querySelectorAll("input[data-group]").forEach(function (other) {
    if (other !== e.target && other.getAttribute("data-group") === group && other.getAttribute("data-on") !== e.target.getAttribute("data-on")) other.checked = false;
  });
});
