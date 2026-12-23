# Working on the management UI

Read [DESIGN.md](DESIGN.md) before changing the React app. Use the [repository UI skill](../.agents/skills/tmd-ui/SKILL.md) when available. The guide, components and visual tests work without a personal skill installation.

- Edit `src/`, `index.html` and source artwork here. Run `npm run build` to regenerate `../module/static/app/`. Include matching generated changes.
- Prefer existing controls and shared CSS tokens. Keep the queue usable at both 880 and 879 px. Check all four interface languages for text changes.
- Follow [the verification steps](DESIGN.md#verify-a-change). Keep screenshots synthetic. For refactors, fix unexpected visual changes in source and leave the references untouched.
