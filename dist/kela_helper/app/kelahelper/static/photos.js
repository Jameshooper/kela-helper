// Adding photos: each one is sent as soon as it is taken, so nothing is lost if the phone or the app closes.
(function () {
  var form = document.getElementById("add"), status = document.getElementById("adding-status"), again = document.getElementById("again");
  if (!form) return;
  var MAX_SIDE = 3200;  // plenty for reading A4, and quick to send
  var queue = [], total = 0, busy = false, refused = "";
  try {  // why a photo of the last batch was left out, kept over the reload that shows the others
    refused = sessionStorage.getItem("kela-refused") || "";
    sessionStorage.removeItem("kela-refused");
  } catch (e) { /* no storage: only the message is lost */ }
  if (refused) { status.className = "warn"; status.textContent = refused; refused = ""; }

  // A smaller copy. Drawing it anew also leaves out the place and time a phone writes into its photos.
  function shrink(file) {
    if (!window.createImageBitmap) return Promise.resolve(file);
    return createImageBitmap(file, { imageOrientation: "from-image" }).then(function (bmp) {
      var f = Math.min(1, MAX_SIDE / Math.max(bmp.width, bmp.height)), c = document.createElement("canvas");
      c.width = Math.round(bmp.width * f);
      c.height = Math.round(bmp.height * f);
      c.getContext("2d").drawImage(bmp, 0, 0, c.width, c.height);
      if (bmp.close) bmp.close();
      return new Promise(function (resolve) { c.toBlob(function (b) { resolve(b || file); }, "image/jpeg", 0.92); });
    }).catch(function () { return file; });
  }
  function send(photo) {
    var data = new FormData();
    data.append("csrf", form.querySelector('input[name="csrf"]').value);
    data.append("profile", form.querySelector('input[name="profile"]').value);
    data.append("file", photo, "photo.jpg");
    return fetch(form.action, { method: "POST", body: data, headers: { Accept: "application/json" }, redirect: "manual" }).then(function (r) {
      if (r.type === "opaqueredirect" || r.status === 403) {  // locked: ask for the PIN here, then send it again
        return window.kelaUnlock().then(function (open) {
          if (!open) throw new Error("Kela helper has locked, so the photo is not added yet.");
          return send(photo);
        });
      }
      if (r.status === 413) { refused = "A photo was left out: it is too large."; return; }
      return r.json().then(function (j) { if (!j.ok) refused = "A photo was left out: " + j.error; });
    });
  }
  function stop(message) {
    busy = false;
    status.className = "warn";
    status.textContent = message;
    again.hidden = !queue.length;
  }
  function next() {
    if (!queue.length) {
      try { if (refused) sessionStorage.setItem("kela-refused", refused); } catch (e) { /* as above */ }
      location.replace(form.action.replace(/\/add$/, "?added=" + Date.now() + "#add"));
      return;
    }
    status.className = "note";
    status.textContent = "Cleaning up " + (total > 1 ? "photo " + (total - queue.length + 1) + " of " + total : "the photo") + "…";
    shrink(queue[0]).then(send).then(function () { queue.shift(); next(); }, function (x) {
      stop(x instanceof TypeError || x instanceof SyntaxError ? "The photo could not be sent. It is still here: try again." : x.message);
    });
  }
  form.addEventListener("change", function (e) {
    var files = Array.prototype.slice.call(e.target.files || []);
    if (!files.length) return;
    queue = queue.concat(files);
    total = queue.length;
    e.target.value = "";
    if (busy) return;
    busy = true;
    again.hidden = true;
    next();
  });
  again.addEventListener("click", function () { total = queue.length; busy = true; again.hidden = true; next(); });
  window.addEventListener("beforeunload", function (e) { if (queue.length) e.preventDefault(); });
})();
