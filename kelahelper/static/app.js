// Small page behaviours, kept out of the HTML so the Content-Security-Policy can forbid inline scripts.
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
document.addEventListener("submit", function (e) {
  var f = e.target;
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
