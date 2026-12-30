# Telegram Media Downloader web UI

The queue is a working view. A user should be able to see what is moving, identify the source and pause a transfer without losing their place. Keep routine actions in the list. Use the inspector for information that belongs to one task.

[Queue](visual/baselines/queue.png) · [Desktop details](visual/baselines/detail-1440.png) · [Phone details](visual/baselines/detail-390.png) · [Sign-in](visual/baselines/qr.png) · [Preferences](visual/baselines/settings.png)

## Layout and controls

| Surface | What to preserve |
| --- | --- |
| Management lock and Telegram sign-in | Keep unlock, QR, phone, code and two-step password as separate states. Keep language, proxy and settings reachable. Preserve automatic QR renewal, field labels, errors and busy states. |
| Queue | Only the signed-in queue fills the viewport. Keep the header, filters, creation control and footer in view. Let the list and detail body scroll independently. Preserve selection, search and scroll position during updates. |
| Details | At [880 px](visual/baselines/detail-880.png) and above, replace the right overview with details. At [879 px](visual/baselines/detail-879.png) and below, open the bottom sheet. Keep actions reachable, support Escape and close, and return focus to the trigger. |
| Task types | Preserve All, Download, Forward and Listen views. Show file progress for downloads and the source, destination and delivery state for routing jobs. Respect server action availability. Keep download-wide pause separate from row controls. |
| Settings | Open as a dialog over the queue, so the task page keeps its selection and scroll position. Narrow screens get a two-level sheet. Keep the sections, their own scroll area and the save bar in view. Ask in place before unsaved edits are lost. Preserve masked secrets and explicit save. Show defaults without writing untouched values into the configuration. |
| Waiting | Show one indicator per action, in the place where it was started. Pause and resume apply at once and roll back with a reason. Creating, retrying, stopping, removing and forwarding wait for the server. Never show a percentage the server did not report. |

Start with [Controls.jsx](src/Controls.jsx) for fields, buttons, menus, confirmation and dialogs. Use `Combo` for pickers. Reuse [Parts.jsx](src/Parts.jsx) for rows, progress and sheets. Keep the same names and icons for the same action. A new filter, for example, belongs with the queue tools and needs a compact presentation at narrow widths.

Use [I18n.jsx](src/I18n.jsx) and [the four dictionaries](src/locales) for all visible and accessible text. Check Chinese, English, Russian and Ukrainian. Long names and translations must leave the action reachable. Keep browser language independent of the downloader's configuration.

## Visual decisions

- [tokens.css](src/tokens.css) defines the shared palette, system font stack, spacing for the page shell, control sizes, shadows, timing and easing. Reuse the semantic role. Use `--primary` for the main action, `--blue` for interactive text, `--muted` for secondary text and `--danger` for destructive actions. Pair status colors with text or a symbol.
- [ui.css](src/ui.css) imports the tokens and defines the common buttons. Keep the light surfaces, subtle separators and tabular figures. Reserve space for changing rates and counts. Use [App.jsx](src/App.jsx) to check stylesheet order. Keep view rules in their view stylesheets and small-screen overrides in [mobile.css](src/mobile.css).
- [interactions.css](src/interactions.css) defines press feedback, the moving tab indicator and sheet transitions. Let gestures track the pointer directly and settle on release. Show the focus ring only while Tab moves the focus. Preserve forced colors and reduced motion. Keyboard navigation should respond immediately. Keep hover feedback for fine pointers and the larger hit areas for touch.
- [scrollbars.js](src/scrollbars.js) replaces the system scrollbar with a thin bar over the content. It shows while someone scrolls or points at the edge. New scroll areas need no setup.
- [tokens.css](src/tokens.css) holds the shared durations and curves. Reduced motion sets the movement durations to zero there and keeps the fades, so use the tokens instead of writing times by hand. [motion.js](src/motion.js) reads the same tokens for animations run from script.
- [motion.js](src/motion.js) also fades content at the edges of a scroll area (`useEdges`) and lets a removed menu or notice fade out (`vanish`). Settings items highlight at once, without a sliding marker.
- [sheetDrag.js](src/sheetDrag.js) carries the settings sheet on phones. It follows the finger, closes on distance or a flick, and can be caught while it moves.

The original interaction design drew on Emil Kowalski’s [design engineering, gestures and mobile-native guides](https://github.com/emilkowalski/skills/tree/82d613b20ae1ef6e8c1951232d8f8edabf784f95/skills). The current application and the checked-in references define the product's behavior. These checks run without external design skills.

## Verify a change

Run from `frontend/` with Node.js, npm and the [development environment](../.github/CONTRIBUTING.md#react-changes). Point `Q_BROWSER` at Chrome or Chromium for the HTTP tests. The visual suite uses Docker with Linux amd64 containers. The first run fetches the pinned image.

```sh
npm ci --ignore-scripts --no-audit --no-fund
npm run build
npm test
npm run test:visual
```

1. Review the rebuilt `../module/static/app/` diff. Both suites use that bundle. Include generated changes with their source.
2. `npm test` exercises the local HTTP fixture, keyboard navigation, language switching, scroll behavior and accessibility. Check pointer feedback, focus return and motion when those behaviors change.
3. `npm run test:visual` compares [reference images](visual/baselines) using a fixed browser, fonts, clock and synthetic data. The container has no network access. Never capture a live login QR code, token, account or personal configuration.
4. Investigate differences in `test-results/visual/` or the CI artifact `web-visual-diffs`. Fix unexpected changes in source. For a deliberate visual change, run `npm run test:visual:update` locally, inspect each changed image and commit only the intended differences. Rerun the comparison. Keep Playwright packages and the image digest in [run.cjs](visual/run.cjs) in sync when upgrading.
