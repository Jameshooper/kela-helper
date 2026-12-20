// End-to-end walk through Kela helper in a real browser (iPhone-size WebKit or Chromium).
// Synthetic person only. Usage: node tools/e2e.js <base-url> <docs-dir> <out-dir> [chromium|mobile|webkit]
// Run it against a fresh data folder, e.g. KELA_DATA_DIR=/tmp/e2edata gunicorn --bind 127.0.0.1:18300 "kelahelper.app:create_app_from_env()".
// <docs-dir> holds made-up test documents (not in the repository): old_sv4_digital.pdf, a Kela SV 4 blank filled in
// with a made-up person (temporary-range ID 9xx, IBAN FI21 1234 5600 0007 85, testi@example.invalid, a trip on
// 3.11.2026, signed "Tampere 20.11.2026"), and photo-1.jpg to photo-3.jpg, its three pages rendered at 150 dpi.
const { chromium, webkit, devices } = require("playwright");
const fs = require("fs");
const path = require("path");

const [BASE, DOCS, OUT, ENGINE = "chromium"] = process.argv.slice(2);
const PIN = "2468135790";
const NEW_PIN = "1357924680";
const results = [];
const ok = (name, pass, detail = "") => { results.push({ name, pass: !!pass, detail }); console.log(`${pass ? "PASS" : "FAIL"}  ${name}${detail ? "  — " + detail : ""}`); };

(async () => {
  const browserType = ENGINE === "webkit" ? webkit : chromium;  // "mobile" = Chromium with the iPhone 13 profile
  const browser = await browserType.launch();
  const ctx = await browser.newContext({ ...(ENGINE !== "chromium" ? devices["iPhone 13"] : { viewport: { width: 390, height: 844 } }), acceptDownloads: true });
  const page = await ctx.newPage();
  const errors = [];
  page.on("pageerror", e => errors.push(String(e)));
  page.on("response", r => { if (r.status() >= 500) errors.push(`${r.status()} ${r.url()}`); });
  const go = async p => page.goto(BASE + p);
  const text = async () => (await page.textContent("body")).replace(/\s+/g, " ");

  // 1. First run: choose a PIN, see the recovery code once
  await go("/");
  ok("first run lands on Choose a PIN", page.url().endsWith("/setup-pin"), page.url());
  await page.fill("#pin", PIN); await page.fill("#pin2", "999");
  await page.click("button[type=submit]");
  ok("mismatched PINs are refused", (await text()).includes("do not match"));
  await page.fill("#pin", PIN); await page.fill("#pin2", PIN);
  await page.click("button[type=submit]");
  const code = (await page.textContent(".recovery-code") || "").trim();
  ok("recovery code shown after setup", /^[A-Z0-9]{4}(-[A-Z0-9]{4}){5}$/.test(code));
  await page.click("text=Continue");
  ok("Continue opens Home", (await text()).includes("Prepare Kela applications"));

  // 2. New profile
  await page.click("nav >> text=Profile");
  await page.fill("input[name=label]", "Testi (child)");
  await page.click("form.inline button");
  ok("Add creates and selects the new profile", (await page.inputValue("#pid")) !== "me" && (await page.textContent("#pid option:checked")).includes("Testi"));
  const newPid = await page.inputValue("#pid");
  await page.fill("#first_name", "Testi"); await page.fill("#last_name", "Testinen");
  await page.click(".sticky-actions button");
  await page.waitForLoadState();
  ok("profile Save keeps the values", (await page.inputValue("#first_name")) === "Testi" && (await page.inputValue("#last_name")) === "Testinen");
  ok("profile Save says Saved", (await text()).includes("Saved."));
  await Promise.all([page.waitForNavigation(), page.selectOption("#pid", "me")]);
  ok("switching person shows the other profile (empty)", (await page.inputValue("#first_name")) === "");
  await Promise.all([page.waitForNavigation(), page.selectOption("#pid", newPid)]);
  ok("switching back shows the saved values", (await page.inputValue("#first_name")) === "Testi");

  // 3. Upload an older application (digital PDF) for the new profile
  await page.click("text=Read an older application").catch(() => {});
  await go("/scan");
  ok("scan page says who it saves to", (await text()).includes("Saving to: Testi"));
  ok("Keep the original file is off by default", !(await page.isChecked("input[name=keep]")));
  await page.setInputFiles("#file", path.join(DOCS, "old_sv4_digital.pdf"));
  await page.click("#read-btn");
  await page.waitForURL(/scan\/job\//);
  for (let i = 0; i < 60 && (await text()).includes("Reading your file"); i++) await page.waitForTimeout(1000), await page.reload();
  const review = await text();
  ok("digital PDF is recognised as SV 4", (await page.inputValue("#form_code")) === "SV 4", await page.inputValue("#form_code"));
  ok("form date read from Paikka ja aika", (await page.inputValue("#form_date")) === "2026-11-20", await page.inputValue("#form_date"));
  const cands = await page.$$eval("input[name^=use_]", els => els.map(e => e.name));
  ok("profile candidates offered (ID, IBAN, e-mail, phone)", ["use_personal_id", "use_iban", "use_email", "use_phone"].every(c => cands.includes(c)), cands.join(","));
  ok("review page says nothing is saved yet", review.includes("Nothing is saved yet"));
  for (const c of cands) await page.check(`input[name=${c}]`);
  // change one read value before saving
  const routeId = await page.$eval("label:has-text('osoitteet mistä mihin')", l => l.getAttribute("for")).catch(() => null);
  if (routeId) await page.fill("#" + routeId, "Testikatu 1 - Keskussairaala (fixed)");
  await page.click(".sticky-actions button");
  await page.waitForURL(/applications\/\d+\?saved=profile$/);
  const appUrl = page.url().replace(/\?.*$/, "");
  ok("Save goes to the stored application and says the profile was updated", (await text()).includes("Saved, and the profile was updated"));
  ok("original upload was not kept", !(await text()).includes("Original:"));
  ok("edited value was saved", !routeId || (await page.inputValue("#" + routeId)).includes("(fixed)"));
  ok("stored application keeps the person", (await page.inputValue("#profile")) === newPid);

  // 4. Edit and save the stored application
  await page.fill("#form_date", "2026-11-21");
  await page.click(".sticky-actions button"); await page.waitForURL(/\?saved=1$/);
  ok("Save on a stored application keeps the change", (await page.inputValue("#form_date")) === "2026-11-21" && (await text()).includes("Saved."));

  // 5. Profile now has the ticked values
  await go("/profile");
  ok("profile got the personal ID", /^\d{6}-9\d{2}[0-9A-Y]$/.test(await page.inputValue("#personal_id")));
  ok("profile got the IBAN", (await page.inputValue("#iban")).replace(/\s/g, "") === "FI2112345600000785");
  ok("profile got e-mail and phone", (await page.inputValue("#email")) === "testi@example.invalid" && (await page.inputValue("#phone")).length > 6);
  ok("name was not overwritten", (await page.inputValue("#first_name")) === "Testi");
  ok("profile lists the saved application", (await text()).includes("SV 4"));

  // 6. New form from saved data: catalogue search, preview, fill with previous answers
  await go("/forms?q=sv+4&lang=fi");
  await page.click("a.row >> nth=0");
  const prev = await text();
  ok("preview: name, ID, phone, e-mail, IBAN will fill", (prev.match(/will fill/g) || []).length >= 5, String((prev.match(/will fill/g) || []).length));
  ok("preview offers the earlier SV 4", prev.includes("Also using your SV 4"));
  ok("preview asks who the form is for, defaulting to the current person", (await page.inputValue("#fill-for")) === newPid);
  await Promise.all([page.waitForNavigation(), page.selectOption("#fill-for", "me")]);
  ok("choosing another person shows their (empty) details", (await page.inputValue("#p_personal_id")) === "" && (await text()).includes("Details for Me"));
  await Promise.all([page.waitForNavigation(), page.selectOption("#fill-for", newPid)]);
  ok("details of the chosen person are editable", /^\d{6}-9\d{2}[0-9A-Y]$/.test(await page.inputValue("#p_personal_id")));
  await page.fill("#p_iban", "FI00 bad");
  await page.click("#fill button"); await page.waitForLoadState();
  ok("a wrong IBAN typed on the form is refused, nothing saved", (await text()).includes("Please check: Bank account") && (await page.inputValue("#p_iban")) === "FI00 bad");
  await page.fill("#p_iban", "FI2112345600000785");
  if (await page.$("#p_address")) await page.fill("#p_address", "Testikatu 1, 33100 Tampere");
  await page.click("#fill button");
  await page.waitForURL(/applications\/\d+\?filled=/);
  ok("Fill in and save keeps the form as the person's application", (await text()).includes("saved to Testi (child)'s applications"));
  const href = await page.getAttribute("a:has-text('Open the filled form')", "href");
  ok("the filled form opens in its own viewer (a way back to the app)", (await page.getAttribute("a:has-text('Open the filled form')", "target")) === "_blank");
  const filled = path.join(OUT, "filled_sv4.pdf");
  fs.writeFileSync(filled, await (await page.request.get(new URL(href, page.url()).href)).body());
  ok("the filled form is a PDF", fs.readFileSync(filled).slice(0, 4).toString() === "%PDF");

  // 7. Travel route: SV 4 prefilled, deadline tracking
  await go("/travel");
  ok("travel asks who the trip is for", (await page.inputValue("#profile")) === newPid);
  await page.selectOption("#mode", "own_car"); await page.fill("#one_way_km", "42");
  await page.click("button[type=submit]");
  const res = await text();
  ok("travel advice shown", res.includes("What to do") && res.includes("0.33"));
  const sv4link = await page.$("a:has-text('Download the SV 4 pre-filled for')");
  ok("travel page offers the pre-filled SV 4", !!sv4link);
  if (sv4link) {
    ok("travel SV 4 opens in its own viewer", (await sv4link.getAttribute("target")) === "_blank");
    const h = await sv4link.getAttribute("href");
    fs.writeFileSync(path.join(OUT, "travel_sv4.pdf"), await (await page.request.get(new URL(h, page.url()).href)).body());
  }
  await page.fill("#paid_on", "2026-11-03");
  await page.click("form[action=track] button");
  ok("deadline saved and shown on Home", (await text()).includes("claim by 2027-05-03"), (await text()).match(/claim by [0-9-]+/)?.[0]);
  page.once("dialog", d => d.accept());
  await page.click("form[action^='track/'] button"); await page.waitForLoadState();
  ok("deadline reminder can be removed", !(await text()).includes("2027-05-03"));

  // 8. Photo upload with the form chosen, then Discard
  await go("/scan");
  await page.fill("#form", "SV 4");
  await page.setInputFiles("#file", ["photo-1.jpg", "photo-2.jpg", "photo-3.jpg"].map(f => path.join(DOCS, f)));
  await page.click("#read-btn");
  await page.waitForURL(/scan\/job\//);
  for (let i = 0; i < 180 && (await text()).includes("Reading your file"); i++) await page.waitForTimeout(1000), await page.reload();
  const photoReview = await text();
  ok("photos are read and lined up", (await page.$("#form_code")) && !photoReview.includes("could not be lined up"), photoReview.match(/Page \d could not be lined up/)?.[0] || "");
  const idField = await page.$eval("label:has-text('Henkilötunnus')", l => document.getElementById(l.getAttribute("for")).value).catch(() => "");
  ok("OCR read the personal ID from the photo", /^\d{6}-9\d{2}[0-9A-Y]$/.test(idField.replace(/\s/g, "")), idField ? "read (redacted)" : "empty");
  await page.click("text=Discard");
  ok("Discard returns to the upload page", page.url().endsWith("/scan"));

  // 9. Connect Claude and recovery code buttons
  await go("/mcp-token");
  await page.fill("#token-pin", "0000000000"); await page.click("form[action=mcp-token] button");
  ok("Make a token refuses a wrong PIN", (await text()).includes("Wrong PIN") && !/kh_[A-Za-z0-9_-]{20,}/.test(await text()));
  await page.fill("#token-pin", PIN); await page.click("form[action=mcp-token] button");
  const token = ((await text()).match(/kh_[A-Za-z0-9_-]{20,}/) || [""])[0];
  ok("Make a token shows a token once", !!token);
  const mcp = body => page.request.post(BASE + "/mcp", { data: body, headers: { Authorization: "Bearer " + token } });
  let rr = await mcp({ jsonrpc: "2.0", id: 1, method: "tools/call", params: { name: "list_profiles", arguments: {} } });
  ok("Claude sees profiles without names by default", rr.status() === 200 && (await rr.text()).includes("Profile 1") && !(await rr.text()).includes("Testi"));
  rr = await mcp({ jsonrpc: "2.0", id: 2, method: "tools/call", params: { name: "prepare_form", arguments: { form_code: "SV4", profile_id: newPid } } });
  const prep = JSON.parse((await rr.json()).result.content[0].text);
  ok("Claude can prepare a form without seeing values", prep.filled.length >= 4 && !JSON.stringify(prep).includes("FI21"), prep.filled.length + " filled");
  rr = await mcp({ jsonrpc: "2.0", id: 3, method: "tools/call", params: "x" });
  ok("malformed MCP call is an error, not a 500", rr.status() === 200 && (await rr.text()).includes("error"));
  page.once("dialog", d => d.accept());
  await page.click("text=Disconnect Claude"); await page.waitForLoadState();
  rr = await mcp({ jsonrpc: "2.0", id: 4, method: "ping" });
  ok("Disconnect Claude stops the token", rr.status() === 401);
  await page.fill("#rc-pin", PIN); await page.click("form[action=recovery-code] button");
  const newCode = (await page.textContent(".recovery-code") || "").trim();
  ok("Make a new recovery code shows a new code", newCode && newCode !== code);

  // 10. Delete application, delete profile
  await page.goto(appUrl);
  page.once("dialog", d => d.accept());
  await page.click("text=Delete this application"); await page.waitForLoadState();
  ok("application deleted", !(await text()).includes("Unknown form") && (await page.request.get(appUrl)).status() === 404);
  page.once("dialog", d => d.accept());
  await page.click("text=Delete this profile"); await page.waitForLoadState();
  ok("profile deleted, back to Me", (await page.inputValue("#pid")) === "me");

  // 11. Change PIN, then lock, wrong PIN, forgot PIN with the newest code (lower case, spaces), unlock
  const MID_PIN = "8642097531";
  await go("/change-pin");
  await page.fill("#current", PIN); await page.fill("#pin", MID_PIN); await page.fill("#pin2", MID_PIN);
  await page.click("button[type=submit]");
  ok("Change PIN works", (await text()).includes("Your PIN is changed"));
  await go("/");
  await page.click("form[action$='lock'] button"); await page.waitForLoadState();
  ok("Lock now locks the app", page.url().endsWith("/unlock"));
  await page.fill("#pin", PIN); await page.click("button[type=submit]");
  ok("old PIN no longer works after the change", (await text()).includes("Wrong PIN"));
  await page.fill("#pin", MID_PIN); await page.click("button[type=submit]"); await page.waitForLoadState();
  ok("changed PIN unlocks", (await text()).includes("Prepare Kela applications"));
  await page.click("form[action$='lock'] button"); await page.waitForLoadState();
  await go("/");
  ok("locked app asks for the PIN", page.url().endsWith("/unlock"));
  await page.fill("#pin", "0000000000"); await page.click("button[type=submit]");
  ok("wrong PIN refused", (await text()).includes("Wrong PIN"));
  await page.click("text=Forgot PIN?");
  await page.fill("#code", newCode.toLowerCase().replace(/-/g, " "));
  await page.fill("#pin", NEW_PIN); await page.fill("#pin2", NEW_PIN);
  await page.click("button[type=submit]"); await page.waitForLoadState();
  ok("Forgot PIN with the new code (lower case, spaces) opens the app", (await text()).includes("Prepare Kela applications"));
  await ctx.clearCookies(); await go("/unlock");
  await page.fill("#pin", NEW_PIN); await page.click("button[type=submit]"); await page.waitForLoadState();
  ok("new PIN unlocks", (await text()).includes("Prepare Kela applications"));

  ok("no server errors or page errors during the walk", errors.length === 0, errors.join(" | "));
  fs.writeFileSync(path.join(OUT, `results-${ENGINE}.json`), JSON.stringify(results, null, 1));
  await browser.close();
  console.log(`\n${results.filter(r => r.pass).length}/${results.length} passed`);
})().catch(e => { console.error(e); process.exit(1); });
