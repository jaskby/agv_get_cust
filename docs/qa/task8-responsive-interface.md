# Task 8 responsive interface QA

Date: 2026-08-21

Browser: Codex in-app browser against the local Uvicorn app at
`127.0.0.1:8001`. Port 8000 was already occupied by an unrelated local Python
process and was left untouched.

## Viewports

| Viewport | Page | Checks | Screenshot |
| --- | --- | --- | --- |
| 390×844 | Sales dashboard and customers | No horizontal overflow; fixed four-item navigation; 116px bottom content padding; result rows render as cards; keyboard focus is a visible 3px safety-yellow outline; final card control clears the navigation. | `task8-mobile-390x844.png` |
| 768×1024 | Customers | No horizontal overflow; sidebar hidden; four-item bottom navigation visible; result rows render as cards. | Live inspection; only desktop/mobile captures were required. |
| 1440×900 | Sales dashboard | No horizontal overflow; 196px sidebar visible; mobile navigation hidden; query and follow-up route use the desktop two-column layout. | `task8-desktop-1440x900.png` |

## Interaction and accessibility checks

- Local HTMX 2.0.10 updates the dashboard results region without nesting a
  complete document or navigating away.
- The mobile account menu updates `aria-expanded`, closes on Escape, and
  restores its hidden state.
- The blocked QA company renders the safety-lock warning and no `tel:` link.
- Focus-visible styling computed to a solid 3px `rgb(242, 167, 45)` outline
  with a 3px offset.
- The reduced-motion media query disables nonessential transition duration.
- No browser console errors were recorded during the QA flow.

The in-app browser's first full-page 390px capture exposed a DPR crop issue;
the required mobile artifact was recaptured as an exact 390×844 viewport
screenshot. Browser automation remained available throughout, so no external
screenshot fallback was needed.
