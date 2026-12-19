# UI polish: Home Assistant look

Short design. Approved 2026-12-19.

## Intent

Make the Kela helper look and feel like a finished, modern app that sits naturally
inside Home Assistant, and is comfortable to use one-handed in the Home Assistant
iPhone app, in light and dark mode. No change to what the app does.

## Goals

- Looks at home next to Home Assistant: cards, HA's light-blue accent, similar spacing.
- Easy on a phone: large tap targets, one clear main action per page.
- One title per page (today some pages show "Kela helper" and a second title).

## Non-goals and anti-goals

- No new features, routes or behaviour; tests for behaviour keep passing unchanged.
- No outside fonts, icon fonts, CSS frameworks or scripts: the app stays fast, private
  and works with no internet access beyond kela.fi.
- Must not break the Home Assistant ingress path (all links stay relative).
- Must stay readable in both light and dark mode.

## Approaches

- **Like Home Assistant (picked):** cards, HA blue accent, blends into the sidebar panel
  on phone and computer.
- **Like iOS:** grouped grey lists like the Settings app; native on the phone, out of place
  inside Home Assistant on a computer.

## Design

- **Home:** a large tile per task (Find a form, Read an older application, Profile,
  Connect Claude), each with an icon and a one-line description. "Coming up" deadlines
  as a card at the top when there are any.
- **Pages:** one title per page; content in rounded cards; full-width buttons on the phone,
  one blue primary button per page.
- **Form search:** search box at the top with a Suomi/English switch; results as tappable
  rows with the code as a small badge; the no-match message in a soft card.
- **Form page:** checklist of "will fill" (green tick) and "empty in profile" (grey, with a
  link to Profile), then the big "Fill and download" button.
- **Profile:** profile switcher at the top, then fields grouped into Name and ID, Contact,
  Bank; Save button sticks to the bottom of the screen.
- **Menu:** bottom bar on the phone (Home, Forms, Profile); top bar on wider screens.
- **Rules:** light and dark mode; tap targets at least 44 px; inline SVG icons only.

## Left to the builder

Exact colours, spacing values and icon shapes; styling of the pages not named above
(scan, Connect Claude, PIN pages, travel result) to match the same system; screenshot
checks in both modes on an emulated iPhone.
