# CLAUDE.md — Frontend Website Rules

## Always Do First
- **Invoke the `frontend-design` skill** before writing any frontend code, every session, no exceptions
  (if it is not installed, say so and follow the rules below).

## How the rules apply to StudyBudget
This is a Django site, not a single page, so these points replace the "Output Defaults" of a one-file mock-up:
- Templates stay in `templates/` and `budget/templates/`; all styles live in `static/css/app.css`.
- No Tailwind CDN, no inline styles or scripts, no external images or fonts: the Content-Security-Policy
  in `config/settings.py` allows only the site's own files. Do not weaken it for the design.
- Fonts, icons and libraries are stored in `static/` with their licences.
- Brand assets: logo `static/img/logo.svg`; brand blue `#2556d8` (chosen by the author, finance.kz style).
- Every new visible text needs a Russian translation (`locale/ru`), then `python scripts/compile_messages.py`.
- Check light and dark theme, 390 px and 1360 px, English and Russian.

## Reference Images
- If a reference image is provided: match layout, spacing, typography, and color exactly.
  Swap in placeholder content.
- If no reference image: design from scratch with high craft.
- Screenshot your output, compare against reference, fix mismatches, re-screenshot.
  Do at least 2 comparison rounds.

## Brand Assets
- Always check the `brand_assets/` folder before designing.
- If a logo is present, use it. If a color palette is defined, use those exact values —
  do not invent brand colors.

## Anti-Generic Guardrails
- **Colors:** Never use default Tailwind palette (indigo-500, blue-600). Pick a custom brand color
  and derive from it.
- **Shadows:** Never use flat `shadow-md`. Use layered, color-tinted shadows with low opacity.
  Tokens: `--e1` (elevated), `--e2` (floating), `--e-accent`.
- **Typography:** Never use the same font for headings and body. Headings and big amounts: Literata;
  text: Manrope. Tight tracking (-0.03em) on large headings, generous line-height (1.7) on body.
- **Gradients:** Layer multiple radial gradients. Add grain/texture via SVG noise filter for depth.
- **Animations:** Only animate `transform` and `opacity`. Never `transition-all`. Use spring-style easing
  (`--spring`). Respect `prefers-reduced-motion`.
- **Interactive states:** Every clickable element needs hover, focus-visible, and active states.
  No exceptions. New controls join the shared "state layer" in `app.css`.
- **Spacing:** Use the spacing tokens `--s1` … `--s8`, not random steps.
- **Depth:** Surfaces have a layering system (base → elevated → floating), not all on the same z-plane.

## Hard Rules
- Do not use `transition-all`
- Do not use default Tailwind blue/indigo as primary color
- Do not stop after one screenshot pass
