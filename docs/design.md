# Kela application helper: design (short)

Status: approved by James in chat on 2026-12-19 (approach and design). Scope extended in the same message to health-related benefits and services such as Kela taxi.

## Intent and why
Kela's own route (OmaKela, Finnish/Swedish only) works but is slow to navigate: which benefit, which form, which attachments, and for many benefits a PDF that must be filled in Adobe Reader and uploaded. James wants a helper that does the preparation so the final submission is a short, guided step.

## Goals
- Work out what to apply for and which route applies (OmaKela online form, PDF form uploaded via Tee hakemus, or a phone booking).
- Keep James's details in one local profile and reuse them.
- Pre-fill Kela's current official PDF forms from that profile; he reviews and signs.
- Produce a plain, step-by-step "now do this in OmaKela" checklist with the attachments named.
- Track what was submitted, deadlines and status.

## Non-goals and anti-goals
- Never submit on James's behalf, never log in to OmaKela, never handle bank-ID credentials. Final submission is always his.
- No uploading personal data to any third-party service. Profile data stays on his machine.
- Not a replacement for Kela's calculators or advice: link to them, don't imitate their results.
- Failure even if it "works": a wrongly filled form sent in confidently, or stale form fields after Kela changes a form.

## Constraints (from research)
- OmaKela: almost all benefits; the rest use PDF forms uploaded on Tee hakemus. Incomplete drafts expire after 30 days.
- Forms need Adobe Reader semantics (AcroForm fields); filling must be done on a saved copy, not in the browser.
- Kela taxi is a booking, not an application: the taxi is booked via the regional Kela number, the driver applies the reimbursement, and the customer pays a copayment of at most EUR 25 per one-way trip. Taxi after the fact cannot be reimbursed.
- Taxi for health reasons needs a certificate from the healthcare provider (SV 67), except single trips ordered by the healthcare provider itself. Private healthcare travel also needs SV 67, and only if the treatment itself is Kela-reimbursable.
- Own car under 200 km one way to public healthcare needs no SV 67 (0.33 EUR/km); over 200 km needs SV 67. After-the-fact travel claims go through OmaKela or form SV 4.
- Medical cost claims: SV 127 (costs in Finland), SV 128 (abroad), SV 178 (medicines in Finland); claim within 6 months of payment.
- Health data is sensitive: local storage, no logging of form contents.
- Opens from a link like James's other apps (Koti, Optima): reachable over Tailscale on a direct add-on port (off by default in the add-on config, enabled by James), installable to the iPhone home screen, and also in the HA sidebar through ingress. Because a direct link bypasses HA's login, the app has its own PIN gate (asked on open, lockout after repeated wrong PINs). Later it can become a tab in Koti.
- Must run without Claude: the finished app is plain Python in a Home Assistant add-on (aarch64 and amd64, ingress only, data in `/data`). Claude is only needed to build it or to add benefits later.
- Add-on data is included in Home Assistant backups, and the profile holds a bank account number. Backups that leave the server should be encrypted.
- Rules and wording live in code (`travel.py`, `checklist.py`); the YAML playbook records the Kela source pages and a `last_checked` date and drives the 90-day warning. When Kela changes a rule, change the code and bump `last_checked` together, or the warning will mislead. (Corrected 2026-12-19 after review; the first design said rules were editable YAML.)

## Approaches considered
1. **Local web app packaged as a Home Assistant add-on (chosen, updated 2026-12-19 at James's request so it runs without Claude):** small private app in a container on his Home Assistant server; UI through HA ingress (HA handles login and remote access, no ports exposed); profile and tracker in the add-on's `/data`; fills official PDFs; outputs checklist. Matches the privacy goal and the "I can't log in for you" constraint. Needs no AI at runtime.
2. Browser automation of OmaKela: rejected, because it needs his strong authentication and risks acting on his account.
3. Hosted app: rejected, because it would store sensitive health and family data off his machine.

## The how (builder's calls, to confirm in the plan)
- Python backend with a small local web UI; PDF filling via an AcroForm library on a freshly downloaded blank form each time.
- Benefit "playbooks" as small data files (sources, last-checked date, forms); the decision rules for each benefit are code. Adding a benefit means a playbook plus a rules module.
- First slice, end to end: travel reimbursement and Kela taxi (playbook: do I need SV 67, how to book, SV 4 or OmaKela claim), because it covers both a PDF route and a booking route.
- Then medical cost claims (SV 127, SV 178), then others as James picks them.

## Left to the builder
Exact libraries, field-mapping format, UI layout, local storage format, how playbooks are validated against Kela's pages.

## Open points for James
- Which benefit comes after the first slice.
- Host is the HP mini PC running full Home Assistant OS (amd64). Whether the sidebar entry should be admin-only (assumed yes).
