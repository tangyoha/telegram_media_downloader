---
name: tmd-ui
description: Implement or review Telegram Media Downloader's React management interface. Use for TMD login, QR and proxy forms, task queues, task details, settings, web translations, interaction styles, screenshots and visual regression checks. Applies to the frontend sources and their generated offline bundle.
---

# TMD management UI

## Find the relevant surface

Read [the product design guide](../../../frontend/DESIGN.md) and [frontend instructions](../../../frontend/AGENTS.md). Resolve the following paths from the repository root. Use the guide, checked-in components and approved screenshots even on a machine without any personal skills installed.

- For sign-in, follow `frontend/src/Auth.jsx`, `useQrLogin.js` and `Proxy.jsx`. Distinguish the management lock, Telegram authorization and the connected session. Reuse fields and busy or error states.
- For a queue change, trace the action from `Tasks.jsx` through `Parts.jsx`, `Details.jsx` and `useTaskQueue.js`. Exercise download, forward and listener rows. Check both a selected row and an unselected one while progress changes.
- For preferences, start with `Settings.jsx`, `settingsModel.js` and `Controls.jsx`. Use `Combo`, `Secret`, `Toggle` or `Modal` as appropriate. Exercise dirty, saved and failed states. Protect stored credentials and keep defaults out of the YAML diff.
- For text, use `I18n.jsx` and all four dictionaries in `frontend/src/locales/`. Keep browser language separate from downloader language and task identifiers.

## Preserve the interface

Start from the corresponding [reference image](../../../frontend/visual/baselines). Inspect `frontend/src/App.jsx` for stylesheet order and `tokens.css` for shared values. Keep local layout decisions close to their view. Respect the independent scroll areas, the 880/879 px detail transition and focus restoration. Use the existing press, sheet and reduced-motion rules.

For example, to add a new per-task action, follow the existing quick action and details controls. Honor the available actions returned by the server, preserve keyboard focus during updates, and verify the mobile sheet. A local action must leave unrelated tasks alone.

## Check the change

Follow the [build and verification steps](../../../frontend/DESIGN.md#verify-a-change). Rebuild the offline assets and review the diff. Run the HTTP and screenshot suites independently. For a preservation task keep all approved images unchanged. Investigate failures using the expected, actual and diff images. Only update the affected references for a deliberate design change after reviewing them. Report tested views, inputs, locales, changed references and any checks that could not run.
