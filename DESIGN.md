---
name: Cloudfree Studio
description: Private local-AI workspace on one Mac. Chat, image generation, queue and gallery, played as the familiar category standard.
colors:
  paper: "#ffffff"
  paper-sidebar: "#f7f7f7"
  paper-muted: "#f0f0f0"
  paper-hover: "#eaeaea"
  paper-selected: "#e1e1e1"
  paper-inset: "#f5f5f5"
  sheet: "#ffffff"
  hairline: "#e3e3e3"
  hairline-strong: "#cecece"
  control-outline: "#7c7c7c"
  graphite: "#1c1c1e"
  graphite-hover: "#2e2e31"
  graphite-press: "#000000"
  ink: "#1c1c1e"
  ink-secondary: "#393939"
  ink-tertiary: "#5a5a5a"
  ink-quiet: "#979797"
  cactus-green: "#0c6b4a"
  cactus-green-ink: "#0a5f42"
  cactus-green-soft: "#e2f1e9"
  cactus-green-soft-strong: "#cde6d9"
  focus-green: "#0c6b4a"
  bloom-orange: "#d4500c"
  bloom-orange-ink: "#a34208"
  bloom-orange-soft: "#fdebdd"
  ready-emerald: "#05885f"
  ready-emerald-ink: "#036c4e"
  ready-emerald-soft: "#e8f1ea"
  waiting-amber: "#a07000"
  waiting-amber-ink: "#7a5400"
  waiting-amber-soft: "#f7f0d9"
  waiting-amber-line: "#e0cd95"
  error-red: "#cb1f48"
  error-red-ink: "#ab1639"
  error-red-soft: "#f9e9ec"
  error-red-line: "#ecc0ca"
  viewer-paper: "#f0f0f0"
typography:
  display:
    fontFamily: "-apple-system, BlinkMacSystemFont, 'SF Pro Text', 'SF Pro', system-ui, 'Segoe UI', Roboto, 'Helvetica Neue', sans-serif"
    fontSize: "28px"
    fontWeight: 700
    lineHeight: 1.2
    letterSpacing: "-0.02em"
  headline:
    fontFamily: "-apple-system, BlinkMacSystemFont, 'SF Pro Text', 'SF Pro', system-ui, 'Segoe UI', Roboto, 'Helvetica Neue', sans-serif"
    fontSize: "22px"
    fontWeight: 600
    lineHeight: 1.3
    letterSpacing: "-0.015em"
  title:
    fontFamily: "-apple-system, BlinkMacSystemFont, 'SF Pro Text', 'SF Pro', system-ui, 'Segoe UI', Roboto, 'Helvetica Neue', sans-serif"
    fontSize: "17px"
    fontWeight: 600
    lineHeight: 1.35
    letterSpacing: "-0.01em"
  title-sm:
    fontFamily: "-apple-system, BlinkMacSystemFont, 'SF Pro Text', 'SF Pro', system-ui, 'Segoe UI', Roboto, 'Helvetica Neue', sans-serif"
    fontSize: "15px"
    fontWeight: 600
    lineHeight: 1.4
    letterSpacing: "-0.005em"
  body-chat:
    fontFamily: "-apple-system, BlinkMacSystemFont, 'SF Pro Text', 'SF Pro', system-ui, 'Segoe UI', Roboto, 'Helvetica Neue', sans-serif"
    fontSize: "15px"
    fontWeight: 400
    lineHeight: 1.55
  body:
    fontFamily: "-apple-system, BlinkMacSystemFont, 'SF Pro Text', 'SF Pro', system-ui, 'Segoe UI', Roboto, 'Helvetica Neue', sans-serif"
    fontSize: "14px"
    fontWeight: 400
    lineHeight: 1.5
    fontFeature: "'cv11', 'ss01'"
  label:
    fontFamily: "-apple-system, BlinkMacSystemFont, 'SF Pro Text', 'SF Pro', system-ui, 'Segoe UI', Roboto, 'Helvetica Neue', sans-serif"
    fontSize: "13px"
    fontWeight: 600
    lineHeight: 1.3
  caption:
    fontFamily: "-apple-system, BlinkMacSystemFont, 'SF Pro Text', 'SF Pro', system-ui, 'Segoe UI', Roboto, 'Helvetica Neue', sans-serif"
    fontSize: "12px"
    fontWeight: 400
    lineHeight: 1.45
    fontFeature: "'tnum'"
  micro:
    fontFamily: "-apple-system, BlinkMacSystemFont, 'SF Pro Text', 'SF Pro', system-ui, 'Segoe UI', Roboto, 'Helvetica Neue', sans-serif"
    fontSize: "11px"
    fontWeight: 600
    lineHeight: 1.2
  mono:
    fontFamily: "ui-monospace, 'SF Mono', SFMono-Regular, Menlo, Consolas, monospace"
    fontSize: "0.86em"
    fontWeight: 400
rounded:
  xs: "6px"
  sm: "8px"
  md: "10px"
  lg: "12px"
  xl: "16px"
  pill: "999px"
spacing:
  xs: "4px"
  sm: "8px"
  md: "12px"
  lg: "16px"
  xl: "24px"
  2xl: "32px"
components:
  button-primary:
    backgroundColor: "{colors.graphite}"
    textColor: "{colors.sheet}"
    typography: "{typography.body}"
    rounded: "{rounded.md}"
    padding: "0 14px"
    height: "36px"
  button-primary-hover:
    backgroundColor: "{colors.graphite-hover}"
  button-primary-active:
    backgroundColor: "{colors.graphite-press}"
  button-secondary:
    backgroundColor: "{colors.sheet}"
    textColor: "{colors.ink-secondary}"
    rounded: "{rounded.md}"
    padding: "0 14px"
    height: "36px"
  button-secondary-hover:
    backgroundColor: "{colors.paper-muted}"
    textColor: "{colors.ink}"
  button-ghost:
    textColor: "{colors.ink-secondary}"
    rounded: "{rounded.md}"
    padding: "0 14px"
    height: "36px"
  button-ghost-hover:
    backgroundColor: "{colors.paper-muted}"
  button-danger:
    backgroundColor: "{colors.error-red}"
    textColor: "{colors.sheet}"
    rounded: "{rounded.md}"
    height: "36px"
  icon-button:
    textColor: "{colors.ink-tertiary}"
    rounded: "{rounded.sm}"
    size: "36px"
  send-button:
    backgroundColor: "{colors.graphite}"
    textColor: "{colors.sheet}"
    rounded: "{rounded.md}"
    size: "36px"
  chip:
    textColor: "{colors.ink-secondary}"
    typography: "{typography.label}"
    rounded: "{rounded.pill}"
    padding: "0 11px"
    height: "30px"
  chip-active:
    backgroundColor: "{colors.cactus-green-soft}"
    textColor: "{colors.cactus-green-ink}"
  input:
    backgroundColor: "{colors.sheet}"
    textColor: "{colors.ink}"
    typography: "{typography.body}"
    padding: "0 12px"
    height: "42px"
  segmented-track:
    backgroundColor: "{colors.paper-muted}"
    padding: "3px"
  segmented-option-active:
    backgroundColor: "{colors.sheet}"
    textColor: "{colors.ink}"
  nav-item:
    textColor: "{colors.ink-secondary}"
    rounded: "{rounded.sm}"
    padding: "0 10px"
    height: "34px"
  nav-item-active:
    backgroundColor: "{colors.paper-selected}"
    textColor: "{colors.ink}"
  model-pill:
    backgroundColor: "{colors.sheet}"
    textColor: "{colors.ink-secondary}"
    typography: "{typography.label}"
    rounded: "{rounded.sm}"
    height: "32px"
  composer:
    backgroundColor: "{colors.sheet}"
    rounded: "{rounded.xl}"
    padding: "12px 12px 10px 16px"
  mode-switch:
    backgroundColor: "{colors.paper-muted}"
    rounded: "{rounded.md}"
    padding: "3px"
  mode-switch-thumb:
    backgroundColor: "{colors.sheet}"
    textColor: "{colors.ink}"
    height: "32px"
  side-job:
    backgroundColor: "{colors.sheet}"
    rounded: "{rounded.lg}"
    padding: "10px 10px 9px 12px"
  feed-tile:
    backgroundColor: "{colors.paper-muted}"
    rounded: "{rounded.lg}"
  feed-tile-waiting:
    backgroundColor: "{colors.paper-sidebar}"
    rounded: "{rounded.lg}"
  user-bubble:
    backgroundColor: "{colors.paper-muted}"
    textColor: "{colors.ink}"
    typography: "{typography.body-chat}"
    padding: "10px 16px"
  tag-final:
    backgroundColor: "{colors.cactus-green-soft}"
    textColor: "{colors.cactus-green-ink}"
    typography: "{typography.micro}"
    rounded: "{rounded.xs}"
    height: "20px"
  toast:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.sheet}"
    rounded: "{rounded.md}"
    padding: "10px 16px"
---

# Design System: Cloudfree Studio

## Overview

**Creative North Star: "The Straight Workbench"**

Cloudfree Studio is the familiar chat-plus-image workspace, played straight. The craft bar is ChatGPT desktop, Claude.ai and Linear. Since 16.12.2026 its colour world is bright and quiet: a pure white ground, a neutral light grey sidebar, graphite ink and graphite primary buttons, neutral hairlines, and two accents from the logo, Cactus Green and Bloom Orange, used sparingly. Nothing about the surface is novel on purpose. The specificity lives in exact details: which model holds the memory and honest time estimates.

Density is calm-operational. Two columns hold the work: the sidebar and the active mode, Chat or Image, switched like Chat/Code in the Claude desktop app. Every surface is flat and separated by 1px neutral hairlines. Only things that float (composer, popovers, dialogs, toasts, the open drawer) carry soft shadow, and they float as white sheets, set off by hairline and soft shadow. Colour is almost entirely neutral. Graphite marks the main action; Cactus Green marks focus, selection and active states, Bloom Orange running work. Emerald, amber and red speak only for status. The light theme described here is the reference; the dark one follows the same roles (see "Light and dark"), and people choose light, dark or like the system.

The one signature is the model status pill. A tiny memory meter inside it shows which model holds the Mac's unified memory, and the label slides between states ("Qwen3.6 ready", "Image model active · chat waits"). The one-model-at-a-time rule becomes visible instead of mysterious.

**Key Characteristics:**
- White ground (#ffffff), a neutral light grey sidebar (#f7f7f7), graphite ink (#1c1c1e), neutral hairlines (#e3e3e3). The owner chose bright white over the paper tone #f4f3ef on 16.12.2026, and on 22.12.2026 greys without any warm tint: no cream anywhere, neither as a ground in the light theme nor as text in the dark one.
- Primary / secondary / accent: graphite for the main buttons, white for every ground, Cactus Green (#0c6b4a) and Bloom Orange (#d4500c) together for about 10 % of the surface at most; emerald, amber and red reserved for status.
- System font stack (SF Pro on Apple devices), tabular numerals for every number.
- Corners from 6px to 16px; pills only for chips, badges and counters.
- Flat at rest; soft graphite shadows only on floating layers.
- Light by default; dark and "like the system" are settings. Both themes use the same rules and their own tokens.

## Colors

A bright white world with graphite as the voice of action, two accents from the logo, Cactus Green and Bloom Orange, and a status trio that never decorates. Every pair below is measured (WCAG 2.x); text clears 4.5:1, large text, control outlines and the focus ring clear 3:1.

### Primary: Graphite
- **Graphite** (graphite, #1c1c1e): primary buttons ("Generate", "Send", the primary button of every dialog), the send button, the brand mark. White text on it reaches 17:1. Hover lightens to graphite-hover (#2e2e31), press goes to graphite-press (#000000) plus the usual nudge.
- **Ink** (ink, #1c1c1e): primary text, 17:1 on white; also the toast fill.
- **Secondary Ink** (ink-secondary, #393939): control labels, nav items, field labels; 11.5:1 on white.
- **Tertiary Ink** (ink-tertiary, #5a5a5a): meta text, counts, icons at rest, placeholders. Neutral grey: 6.9:1 on white, 6.4:1 on the sidebar, 5.7:1 on hover, 5.3:1 on the selected tint.
- **Quiet Ink** (ink-quiet, #979797): disabled text, idle status dot, empty memory block. Decoration only, never text that must be read.

### Secondary: White
- **Ground** (paper, #ffffff): the main panes, the ground of everything. Bright white.
- **Sidebar** (paper-sidebar, #f7f7f7): the sidebar, one quiet grey step off the white so it reads as its own column; also the inset strips of dialogs (palette foot, note cards).
- **Muted Paper** (paper-muted, #f0f0f0): user message bubble, segmented and mode-switch tracks, disabled primary buttons, image placeholders.
- **Hover Paper** (paper-hover, #eaeaea): hover fill of rows, ghost and icon buttons.
- **Selected Paper** (paper-selected, #e1e1e1): the flat tint of the current chat row, gallery view and open engine row. Selection of a place is a tint, never a raised card; the current chat row also sets its title in 600 weight, because the tint is only a step from the hover tone.
- **Inset Paper** (paper-inset, #f5f5f5): the thought-process text, running job tile, attached documents, panels inside dialogs.
- **Sheet** (sheet, #ffffff): composer, popovers, menus, dialogs, inputs, secondary buttons, the mode-switch thumb. White sheets on white separate by hairline and shadow, as before the palette change.
- **Hairline** (hairline, #e3e3e3): every 1px divider and default control border. **Strong Hairline** (hairline-strong, #cecece): hover and focus-within border, scrollbar thumb, dashed empty outlines. **Control Outline** (control-outline, #7c7c7c): the outline of an off switch and fields under increased contrast, 3.9:1 on the sidebar, 4.2:1 on white, 3.2:1 on the selected tint.
- **Viewer Stage** (viewer-paper, #f0f0f0): the full-screen image viewer backdrop and stage only.

### Accents: Cactus Green and Bloom Orange
Both come from the logo and replaced signal blue (owner's decision, 2026-12-22). `brand.test.tsx` measures every pair in both themes.
- **Cactus Green** (cactus-green, #0c6b4a; dark #3fcb95), the first accent: what the person chose or can operate. Focus ring, the on switch, selection outlines, checked boxes, active icons and chips.
- **Cactus Green Ink** (cactus-green-ink, #0a5f42; dark #7fe0b9): green text such as links, link buttons and active chip text.
- **Cactus Green Wash** (cactus-green-soft #e2f1e9, cactus-green-soft-strong #cde6d9): the soft fill behind active chips, pressed toggles, page and source pills and text selection. Labels that only name a category stay neutral muted paper; action icons such as "New chat" stay graphite.
- **Bloom Orange** (bloom-orange, #d4500c; dark #ff8a55), the second accent: what Studio is working on, or where to look. Streaming caret, progress bars, busy dots, count badges, search hits and the painted mask. Text and badge fills use bloom-orange-ink (#a34208), quiet fills bloom-orange-soft (#fdebdd). Never for errors, warnings, links or buttons: warnings are ochre and errors crimson so that neither looks like this accent.

### Status
- **Ready Emerald** (ready-emerald #05885f, ink #036c4e, soft #e8f1ea; dark #54deae): "ready" dots and the ready memory block.
- **Waiting Amber** (an ochre: waiting-amber #a07000, ink #7a5400, soft #f7f0d9, line #e0cd95; dark #f0c04c): chat waiting for memory, waiting status notes, waiting pill border.
- **Error Red** (a crimson: error-red #cb1f48, ink #ab1639, soft #f9e9ec, line #ecc0ca; dark #ff8aa0): error notes, failed rows, danger buttons and menu items, invalid inputs.
- **Colors that are easier to tell apart** (Settings › Appearance, `studio.colors`, `data-colors="safe"` on the root): a second set of the same tokens for people who see red and green or blue and yellow alike. Ready is blue, waiting ochre or yellow, an error dark red or orange, running work purple, and the six chart colours are chosen by measuring: `safeColors.test.ts` computes contrast and distance for all three kinds of colour blindness. Colour is never the only sign there: a waiting dot is a triangle, an error a diamond, running work a square (`styles/colors.css`), and charts add patterns to fills and dashes to lines (`ChartMarks.tsx`), also in the legend. A new status or chart colour needs a value in both sets.
- Each status ink clears 4.5:1 on every ground and on its own soft tone, in both themes. The plain values only fill dots, bars and the danger button and reach 3:1 on every ground, so a lone "ready" dot reads. Ochre and crimson keep warnings and errors apart from Bloom Orange.

### Light and dark
Light is the default, also when macOS is dark. Settings › Appearance offers Light, Dark and Like the system; the choice stays in this browser (`studio.theme`). `public/theme.js` sets the theme before the first paint, with the same rule as `web/src/lib/theme.ts`, so a dark window never flashes white. Colours live only in `tokens.css`: a component never asks which theme is on.

The dark theme is a palette of its own, not an inversion:
- **Text** is pure white (`--ink` #ffffff); the quieter steps are #ededf0 and #cfd0d6.
- **Grounds** get lighter the closer they are: sidebar #131416, ground #191a1c, cards and dialogs #222327, hover #313237, selected #3b3d43.
- **What is dark in the light theme turns light:** primary button and toast. Everything on them has its own token (`--on-primary*`, `--on-ink-fill*`, `--err-on-ink`), never a fixed white.
- **Raised parts:** the thumb of a segmented control (`--bg-thumb`, #4a4d56) is lighter than its track in both themes, the knob of a switch that is off is `--knob`. `--bg` for a thumb would be a dark hole.
- **Shadows** are black, and `--shadow-thumb` adds a light hairline, because a shadow alone vanishes on a dark ground.
- Printing always uses the light colours.

### Increased contrast
With macOS "Increase contrast" the light theme gets stronger neutral hairlines (#a4a4a4), the control outline as strong hairline, darker inks (ink-3 #484848, 9.1:1 on white), a deeper selected tint, Cactus Green Ink for the focus ring and for active icons (`--accent` turns #084b35), a green ring on active chips and a real 2px focus ring around the composer (its dark resting border and the focus colour are equally light, so a border colour change alone would not show). The dark theme has its own block after its palette: lighter lines and inks, never darker ones. Nothing else changes.

### Named Rules
**The Primary/Secondary/Accent Rule.** Graphite acts ("do this"), paper holds, Cactus Green points ("you are here", "this is selected", "this has focus"). Cactus Green never fills a large surface, never colours a primary button and never decorates; together with its washes it stays around a tenth of any screen. Bloom Orange marks live work and nothing else; for any other emphasis use weight or ink level.

**The Status Trio Rule.** Emerald, amber and red appear only when they report state (ready, waiting, error). Always pair the bright dot or fill with its `-ink` text and `-soft` background; never use the bright value for text.

## Typography

**Display Font:** System stack: -apple-system, SF Pro Text, SF Pro, system-ui (with Segoe UI, Roboto, Helvetica Neue)
**Body Font:** Same system stack
**Label/Mono Font:** ui-monospace, SF Mono, Menlo (code blocks and inline code only)

**Character:** The native face of the devices Cloudfree Studio runs on, so the app reads like a well-made Mac tool rather than a website. Hierarchy comes from size steps, weight (400/500/600, 700 only for the brand name) and slight negative tracking on titles.

### Hierarchy
- **Display** (700, 28px, -0.02em): reserved; no screen uses it since the login screen was removed (16.12.2026, Cloudfree Studio is Mac-only).
- **Headline** (600, 22px, -0.015em, balanced wrap): the empty-conversation greeting.
- **Title** (600, 17px, -0.01em): dialog titles, viewer image title; the brand name "Cloudfree Studio" uses 700 at 15px with -0.006em, so it fits the 260px sidebar on one line beside the ⌘ and gear buttons.
- **Title Small** (600, 15px, -0.005em): pane header titles.
- **Body Chat** (400, 15px, 1.55): chat messages, the composer input, user bubbles.
- **Body** (400, 14px, 1.5): base interface text, inputs, buttons (buttons at 500, primary at 600).
- **Label** (600, 13px): field labels, section titles; 500 for chips, menu items, pill text.
- **Caption** (400, 12px): meta lines, job timings, nav counts, badges.
- **Micro** (11px): tags, keyboard hints, segmented hints, tab-bar labels, mode-switch counts. Nothing is uppercase: sidebar group labels ("In progress", "Gallery", the chat date groups) are sentence case at caption size, 500, tertiary ink.

### Named Rules
**The Tabular Numbers Rule.** Every count, duration, step, size, seed and percentage sets `font-variant-numeric: tabular-nums`, so estimates and counters never jitter while they update.

**The Eight Sizes Rule.** Type sizes come only from the scale 11 / 12 / 13 / 14 / 15 / 17 / 22 / 28px. No new sizes for a new surface. The one documented exception: form fields are 16px on touch screens (`--fs-touch-input`), because iOS zooms into anything smaller. Tracking tightens with size: -0.022em at 28px, -0.018em at 22px, -0.012em at 17px, -0.006em at 15px, 0 below.

## Layout

A two-column app grid fills `100dvh`: sidebar 260px, main `minmax(0, 1fr)`. The main column shows one mode at a time (Chat or Image); the URL holds the mode (`/chat`, `/chat/:id`, `/bild`, `/bild/:imageId`). Pane headers are 56px tall with a bottom hairline and 28px side padding. In Chat the conversation column caps at 720px and centers; the composer sits pinned below it. In Image mode a feed (max 1044px: the 980px composer width plus 64px) grouped by day scrolls above a pinned image composer (max 980px). The header has one geometry in both modes (28px insets from the pane edges), so the title and the model pill stay put when Chat and Image switch. On first run (no chats, no images) greeting, composer and suggestion pills form one centred group in both modes; the first message or job moves the composer to the bottom (320ms).

Spacing follows a 4px base: 8px and 12px between controls, 16px and 24px between groups, 28px to 32px around pane content. Lists use 2px gaps between rows. Feed tiles sit in justified rows (12px gap, 8px on the phone): every tile keeps its image's own aspect ratio, so Hoch, Story and Quadrat are never cropped, and each row shares one height. The running job is a tile of the footprint its image will have; waiting jobs are compact rows beside it; failed jobs are tiles in the grid. In Chat the conversation column caps at 720px (about 80 characters per line).

Responsive behavior:
- **At or below 1100px:** the sidebar narrows to 240px, paddings tighten to 20–24px. iPad keeps the sidebar.
- **Phone (≤743px wide, or a phone held sideways: ≤500px tall with a coarse pointer):** one column. iPad mini, Air and Pro keep the sidebar in portrait. The bottom tab bar (Chat | Image, 56px, safe-area padded, hidden while the software keyboard is open) is the mode switch; the sidebar becomes an off-canvas drawer per mode (min(300px, 86vw)) that follows the finger and closes with a swipe; the scrim fades both ways. Jobs become rows: the running job a compact card with its bar on the bottom edge first, then each waiting job as one 56px line.
- **Coarse pointer (iPad landscape included) or phone:** touch targets grow to 40–44px and form fields to 16px so iOS never zooms. This holds in the workspace too. A toast always appears in the dialog on top, never behind it, and a place without its model names it and has the button **Open Models**. Hover styles only exist for `(hover: hover) and (pointer: fine)`; keyboard hints hide on `(hover: none)`.
- Safe-area insets pad the drawer and tab bar.

### Named Rules
**The One Mode Rule.** The main area shows exactly one mode, Chat or Image, and the sidebar content follows it. Two columns at most on desktop, one on the phone. The one exception is the document panel in Chat (the owner's decision, 2026-12-25): it stands beside the conversation because a document and the questions about it belong together. It opens only when the person opens a document, holds that one document and no other tool, closes with Escape, its button or another chat, and never leaves the conversation less than 480px; below 900px of chat area it is a dialog over everything instead. No other feature gets a third panel. Moving a prompt from chat to image goes through "Use in Image mode", not a side panel.

## Elevation & Depth

Flat by default. Depth comes from tonal steps (white sheets with hairline and shadow, the light grey sidebar, muted tones for hover and tracks) and 1px neutral hairlines. Shadows are soft, graphite-tinted and small, and only appear on layers that float above the work or on a control lifted from a track.

### Shadow Vocabulary
- **Hairline lift** (`box-shadow: 0 1px 2px rgba(28, 28, 30, 0.05)`): raised controls at rest: the secondary button. In the sidebar only the mode-switch thumb is raised (thumb shadow); "New chat", rows and views are flat.
- **Selected lift** (`box-shadow: 0 1px 3px rgba(28, 28, 30, 0.1)`): the active segment in a segmented control.
- **Composer** (`box-shadow: 0 4px 16px rgba(28, 28, 30, 0.06), 0 1px 2px rgba(28, 28, 30, 0.04)`): the composer.
- **Popover** (`box-shadow: 0 12px 32px rgba(28, 28, 30, 0.14), 0 2px 6px rgba(28, 28, 30, 0.06)`): menus, the model pill popover, dialogs, toasts, the open drawer.
- **Primary button** (`box-shadow: 0 1px 2px rgba(28, 28, 30, 0.28), inset 0 1px 0 rgba(255, 255, 255, 0.1)`): graphite primary and send buttons only.

### Named Rules
**The Float-Only Rule.** A large shadow means the layer floats. Resting cards and panes get a hairline, never a popover shadow. Hard offset shadows are not part of this world.

## Shapes

Gently rounded, never sharp and never blobby. Nested shapes are concentric: a thumb or menu item inside a padded track takes the outer radius minus the inset (7px inside a 10px track with 3px padding). Controls use 8–10px corners (sm, md), cards and popovers 12px (lg), the composer and dialogs 16px (xl). Full pills are kept for chips, badges, counters and the progress bar. User message bubbles use 18px corners with a 4px tail at the bottom right. Avatars and status dots are circles. Image tiles clip to 10–12px with an inset 1px graphite hairline so light images keep an edge.

## Components

### Buttons
Quiet, compact, native-feeling.
- **Shape:** gently rounded (10px), 36px tall; small 32px, extra-small 28px (8px corners), large 44px.
- **Primary:** graphite fill, white 600 text, primary-button shadow. Hover graphite-hover, press graphite-press plus a 0.5px downward nudge. Never in an accent color.
- **Secondary:** white fill, hairline border, hairline lift; hover to muted paper with full ink.
- **Ghost:** text only in secondary ink; hover fills muted paper.
- **Danger / Ghost danger:** red fill with white text, or red ink that hovers onto red-soft.
- **Icon button:** 36px (30px small) square, tertiary ink, hover fills muted paper.
- **Send:** 36px graphite square at the composer's right edge; press scales to 0.96. While streaming it becomes the stop button: a white sheet with a control-outline ring and a graphite square (hover muted paper), so Send stays the only graphite field and the switch is plain to see.
- **Disabled:** opacity 0.45; the send button and a disabled primary turn muted paper with quiet ink instead.

### Chips
- **Style:** 30px pill, hairline border, 13px/500 secondary ink, used in the composer bar (e.g. "Prompt helper").
- **State:** active fills green-soft with a Cactus Green border and green ink; the border marks "an" beyond the tint (4.5:1 on white, 4.2:1 on the sidebar), so an icon-only chip reads too.

### Form controls
`web/src/styles/controls.css` draws every plain select, checkbox, radio, number field, range and disclosure once, so a new surface needs no rules of its own.
- **Select:** 36px (44px on touch), control outline, 10px corners, a custom chevron (`--select-chevron`, one per theme because a background image cannot read a colour).
- **Checkbox and radio:** 16px with a control outline; chosen, a Cactus Green fill with a mark in `--on-accent`. The whole label is the target.
- **Disclosure:** one chevron that turns, the summary as a full-width row.
- **File field** (`FileField.tsx`): the only way to choose a file. A normal button with Studio's own words, the chosen names beside it and "Remove". A dashed frame means that the field also takes a dropped file; a file of the wrong type gets a message in the field.
- **Windows contrast themes** (`forced-colors`) drop fills and shadows. What is chosen there gets a system-colour outline (`Highlight`), otherwise a pressed chip or the current tab would look like its neighbours.

### Segmented control
- **Style:** muted paper track (3px padding, 9px corners), options at 7px corners with a micro hint line below ("~45 s", "~4 min").
- **State:** the selected option lifts to `--bg-thumb` (white; #4a4d56 in the dark theme) with the selected-lift shadow.

### Cards / Containers
- **Sidebar job ("In progress"):** white, 12px corners, hairline ring plus hairline lift, 10px/12px padding: sheet name with cancel, the real step line, a pill progress bar in orange, and a caption foot with tabular remaining time.
- **Feed tile:** the image's own aspect ratio, 12px corners, muted-paper placeholder, an inset 6% graphite hairline over the image; hover scales the image to 1.025 over 420ms and shows a two-line prompt caption. The scroll areas fade into the header (12px) and the composer (28px) instead of ending at a hard edge. A frosted graphite tag (62% graphite, 8px blur, white text) carries the kind of image; tags appear on hover or focus (always on touch screens).
- **Running job tile:** the first thing under "Today" and the only image-shaped placeholder (the job's own aspect ratio, 236px tall beside a queue). Sidebar paper with a hairline ring: the sheet number top left, a 30px × cancel top right, a two-line prompt, one line "Step 5 of 8 · 0:20 left" and a 3px orange bar flush with the bottom edge. The bar is the only motion. The sheet number never gives way.
- **Queue rows:** waiting jobs sit beside the running tile as 56px dashed rows in queue order (place 1 first): tag, one-line prompt, "B-0014 · Place 1 · ~44 s" (or "Engine paused" in amber ink), ×. More than four collapse to three plus one row "17 more waiting · ~34 min". When the running job finishes, its image glides into the grid and the next row settles into the running slot (240ms).
- **Failed tiles:** red soft and line pair, "B-9999 failed", three lines of the message, "Again" and "Message" (full text in a dialog with "Copy"). They stay for 24 hours or until dismissed.
- **Error note:** red-soft fill, red-line border, red ink, 10px corners. Waiting notes use the amber trio the same way.

### Inputs / Fields
- **Style:** `--bg-raised`, 1px control outline (3:1), 9px corners, 42px inputs, 36px selects with a custom chevron, textareas from 116px.
- **Focus:** border turns `--focus` and the 2px `--focus` ring sits 2px outside (keyboard focus), like every other control. The seed field shows the ring around the whole pill.
- **Streaming:** the image composer gets a green-soft ring while "Improve prompt" writes into it.
- **Invalid:** border turns error red.

### Navigation
- **Sidebar:** sidebar-paper, 260px, 12px padding. Under the brand mark (24px, small cut) and "Cloudfree Studio" (just "Cloudfree" when the brand row's content box is under 210px, e.g. a 1024px window; the full name stays for screen readers) sits the mode switch: a muted-paper track (10px corners, inset hairline) with a white 7px-corner thumb, the one raised thing in the sidebar, that slides (200ms ease-out; instant for ⌘1/⌘2) between "Chat" and "Image"; options are 32px, 13px/500, tertiary ink, full ink when on, and the active icon turns green. Outside Image mode, the Image option carries a tabular count of active jobs: green-soft while they only wait, solid orange while one runs. Then "New chat" or "New image", a flat 36px row with a green icon. Chat mode lists chats as single 34px lines grouped by "Today", "Yesterday", "This week", "Older"; the title runs to the edge and fades under the ⋯, which opens a menu in the browser's top layer (it flips upward near the bottom); a right click on the row opens the same menu at the pointer. Image mode lists "In progress" (one quiet row per running job: prompt, "5/8 · 0:20" or from 2 min left the clock time "6/40 · until 2:32 PM", a 2px bar; one row "2 waiting · until 2:51 PM" (amber "paused" when stopped by hand) with a 30px pause/play icon button beside it, aria-pressed; each row scrolls the feed to its tile) and the gallery views All images / Favorites / Trash with counts (hidden at zero).
- **Sidebar footer:** speaks only when something is wrong with the server (offline, connecting), above "Workspace". Below it one line, "Status" with a dot and a chevron ("All ready, local only" while nothing needs attention), stands for three rows: engine, operations and security (`StatusRows.tsx`). It opens and closes them; the choice stays in this browser (`studio.statusOpen`). Closed, a row still shows by itself as soon as it has something to say: the engine is not ready, the queue is paused, the disk is nearly full, a file is broken, or Offline or Enterprise is active. The engine row: status dot, "Draw Things Engine" with its state in words under the name when it is not ready, and an info glyph (tooltip "Image engine: state and times"). The engine has this one place; there is no second notice. The security row names the active mode the same way. The engine row opens the read-only "Image engine" popover, flat with no inner cards: a "Version" line with the version on the right (the row already names the engine: "Draw Things Engine" appears once, not three times; the composer spec line ends after the steps); "Ready" with an emerald dot, or the full problem text in amber; the affected model files in mono under "Affected model file(s)"; the time at 1216 × 896, marked "· n runs" or a muted "Guide value"; and the one-line timing note. Nothing to choose, nothing to lock. The row and the composer's "Details" open it; on the phone it opens inside the drawer. Focus moves into the popover and Escape returns it to the opener. Images made before 2026-12-16 with MLX (mflux) still show their stored engine name in the viewer. Below the engine row sits the "Operations" row (power and free disk, e.g. "On power · 412 GB free"; amber when the queue is paused on battery, during an engine check ("Paused · engine check", with an "Image engine" row in the dialog), the disk is nearly full or a chat file is broken). It opens the 640px "Operations" dialog: flat hairline rows (state with status dots, measurements, last errors, versions grid, export with two checkboxes), a footer with "Reload" and "Copy diagnostics". A picture with a model from the library started on battery first asks whether to render on battery; when the battery pause is already on (below 20 %) the text says so and the middle button reads "Queue", because nothing would start now. Every waiting row carries a moon toggle ("Render later", green-soft when on); hold reasons replace "Place n" in its meta line, in amber ink except for "Later". A broken chat file shows one amber note under "New chat". An answer that broke off keeps its text and ends in an amber "Interrupted" strip with "Regenerate".
- **Nav items:** 34px rows, 8px corners, 500 weight. Hover fills muted paper. Active is the selected-paper tint with full ink and a green icon. Counts right-align in tabular caption.
- **Phone tab bar:** two equal tabs (Chat, Image), 11px labels, green ink when active, an orange count badge with a 2px ring.

### Model status pill (signature)
A 32px hairline-bordered pill in the header of both modes (36px on the phone). A flat 24×8px bar stands for the 32 GB of unified memory; its block is the model that holds it: the chat model fills 62.5%, the image model 50%, and the block eases between them over 640ms. Block color reports state: emerald ready, orange busy (an image job, or the chat model answering; breathing at 1.6s), amber only when something actually waits (a chat behind an image job), empty when nothing is loaded ("Qwen3.6 · resting" in Chat, "Memory free" in Image mode). One grammar in both modes: the bar is the only indicator, no extra dot; engine readiness lives in the sidebar footer only. The label cross-fades (old text leaves upward, new rises in, 320ms) while the pill eases to its new width; mounting or a mode switch plays nothing. The border turns amber while waiting and red on error. With the chat model ready the label reads "<name of the model> ready" followed by a quiet 12px ink-3 "· unloads in 12 min". The popover (16.12.2026: honest numbers) measures every 4 s while open (`/api/speicher`, Activity Monitor's footprint): one 8px bar for the Mac's RAM (total from the system, "32 GB") split into segments, emerald Qwen3.6 (Cloudfree Studio's own process), orange image model (draw-things-cli while it renders), green-soft-strong helper (Qwen3.5 4B, only when that model exists), hairline-strong "Other apps and macOS", the rest free on muted paper; segments ease their width over 640ms (none under reduced motion). Legend rows carry the measured size right-aligned in tabular ink-2 ("21.3 GB"), the holder row in full ink and 600; a hairline then "Free · 4.6 GB" with "Memory pressure normal" (amber when raised or critical) and "Swap …" when swap is in use. Nothing measurable shows "–", never an invented number. The chat model's row carries a secondary xs "Unload now" button under its state line whenever the chat model sits in memory; while the chat model loads or answers it stays focusable but aria-disabled, with the reason line "The chat model is loading." / "The chat model is answering." Under the state sits one muted 12px line with tabular figures: the auto-unload countdown ("Unloads automatically in ~N min.", minute steps, "in under a minute" at the end; it only ticks while the popover is open and is never announced), "Stays loaded until you unload it or start an image." when the idle rule is off, or after an unload why it happened ("Unloaded after N min without use. …" / "Unloaded. …"; nothing extra after an image job, the one-model note covers that). A 409 shows inline as an amber waiting note with a clock icon, not as an error; a successful unload moves focus to the popover and confirms with the toast "Chat model unloaded. The memory is free again."

### Composer
A floating 16px-corner white card with the composer shadow, 15px input that grows to 40vh, and a bar with chips and the send button. The bar of the chat starts with a "+" chip whose menu holds "Attach document", "Prompt library" and "Prompt helper". "/" as the first character lists commands inside the card, above the text (`SlashMenu.tsx`): attach, thinking, answer style, persona, prompt library, new chat and every saved prompt. More letters filter, the arrow keys choose, Enter or Tab runs, Escape goes on as text; the chosen row uses selected paper, never green. A path such as "/usr/bin" opens nothing. "@" at the start of a word opens the same list with the groups "Files" and "Chats" (`AtMenu.tsx`): name, then the folder or the date in muted ink; a file that is only in iCloud stays visible but muted, with the reason. It says that nothing was found only while the search is one word, so a sentence with an @ is not disturbed. What is chosen sits as a card above the text, research and a skill as one line with a ×. On a phone the example chips of a new chat give way to them. Notes such as "The chat model is answering in another chat. You can send once that answer is done." sit as a one-line caption above the card (`.composer-info`, hourglass), never inside the bar. The whole chat pane accepts dropped files and rings the composer while dragging. Focus-within turns the border focus green; no glow. The image composer uses the same card: prompt, then a bar with "Improve prompt", a pill size select, the "×4" text chip, the photo, "@" figure and palette ("Style building blocks") icon chips, a "Seed" disclosure and the primary "Generate" with its ⌘↵ hint ("4 images" while ×4 is on). There is no negative prompt field (it has no effect at CFG 1). The prompt helper started from the chat shows its result in a sidebar-paper card above the chat composer with "Use in Image mode".

### Chat basics (16.12.2026)
- **Composer chips with menus:** "Think", "Answer style" and "Persona". The thinking chip says its level in words, not only by color ("Think", "Think: short", "Think: full"; never cut), and offers Off, Short and Full. Each opens a small menu upward from the chip: radio items with a tick, a muted hint on the right that moves under the label, still right-aligned, when both do not fit in one line ("The chat model’s recommendation"; for personas what they set, "turns thinking on · Precise"; for "Default" after a persona "restores thinking and style"), and "Edit personas …" under a hairline.
- **Header:** between title and model pill sit the context meter ("12k / 64k", caption, tabular, with a 24×4px track; amber from 75 %, red when full; hidden before the first answer) and the ⋯ "Chat actions" menu (pin, search, questions, a chat beside it, View; condense, go on in a new chat, make a skill; Export and share with Markdown, Word, Excel, PowerPoint and HTML, which open in the document panel, copy and print; personas, notes and skills). The menu opens down from its trigger.
- **Own messages:** pencil, sticky note ("Remember") and copy float in the gap under the bubble on hover or focus (no layout shift), "edited" at the right edge when edited. Editing turns the bubble into a white card with the green focus ring, a caption ("Replaces the 3 messages after it.") and "Cancel" / "Send"; Enter sends, Escape cancels.
- **Every finished answer:** the foot has "Open as document" (file icon), which shows the answer as a Word, Excel or PowerPoint file in the document panel.
- **Around the answers** (`chat-surface.css`): the foot of every answer ends with the bookmark (filled when set, aria-pressed) and a ⋯ menu with "What am I missing?", which opens upward near the message field. What Studio adds beside a chat never looks like an answer: the note of that check and "Where you left off" are quiet sidebar-paper cards with an icon, a title in words and ×; the check says "Not part of the chat". Next questions are white hairline buttons one below the other with a small arrow, never green, because a click only fills the field. When one of them arrives, who is at the end of the chat stays there; who reads further up keeps the place.
- **Working in a chat** (`chat-flow.css`): what waits stands directly above the message field, in this order: next messages (sidebar paper, one line per message, "Send now", pencil, ×), condensing, side question. The side question is a white sheet with its own field, because it is a second place to write; it never covers the message field and closes with Esc. While an answer runs, Stop stays an outlined sheet, and the graphite send button beside it shows the list symbol as soon as something is written. Text the model no longer reads itself is at 72 % and full on hover; the card below it has the fold symbol, the number of messages in words, "Show the short version" and "Undo". Questions with buttons are a white card with a strong hairline; the chosen answer is green with a tick, the others gray. The bar for marked text is a popover above the text, below it on touch screens.
- **Menus:** the hint of an item stands below its label, never beside it. More than about ten items: what belongs together moves into a group with a chevron ("View", "Export and share"), which opens in the same menu with the way back on top (→ opens, ← and Esc go back).
- **Search and questions in the chat:** two floating cards at the top right of the chat, one at a time; they keep clear of what stands beside the chat. The hit in focus has the strong orange with inverted text, the others the mark color; the count is words ("2 of 7"). The questions are a numbered list, the current one on selected paper.
- **Second chat:** on the right with a hairline and the grip of the document panel, never together with a document. Its own header names it and holds "Switch sides", "Write here" and ×; a line at its lower edge says that writing happens on the left. Below 900px of chat area it lies over the chat, on the phone it is not offered.
- **Unseen and archived:** an unseen answer is an 8px dot in the accent color before the title, with "New answer" for the screen reader. "Archived (3)" is a quiet disclosure row that ends the list; its chats look like all others.
- **Last answer:** the foot gets a "Regenerate" icon button next to copy. A cut answer ends in the amber strip of "Interrupted" with "Answer cut short" and a secondary xs "Continue".
- **"Remember as a note?":** a sidebar-paper card under the answer with a one-line editable input, ghost "Don’t remember" and primary "Remember". The toast "Note saved. …" offers "Notes". The same card carries a note the model suggests ("The chat model suggests a note"); in a chat of a project it has two radio buttons, "In the project “…”" (preset) and "In every chat". It sits inside the answer, because the room kept free below the newest question would push it out of sight.
- **Long chat:** an amber note above the composer with "Summarize and continue in a new chat"; while the chat model summarizes, a helper-style card streams the summary with "Cancel". The new chat starts with a hairline card "Summary of “…”"; the old chat ends with "Continued in “…”" and "Open".
- **"Personas, notes and skills" dialog:** 640px like Operations, a small segmented control (Personas · Notes · Skills · Base instruction), flat hairline rows with name, badges (Thinking, Answer style) and a two-line preview; edit inline in the row; delete asks inline ("Delete?", focus on "No"; afterwards focus returns to the row's button, or the next row). Notes are single lines with edit and delete (same inline "Delete?"), an add field at the end. The base instruction is a tall textarea with "Insert default" and "Save". The answer-style field is a 44px select with the custom chevron. All four panels stay mounted while the dialog is open, so switching tabs keeps drafts; Esc in a form cancels only that form. Closing with unsaved changes shows a red-soft strip under the header: "You have changes that are not saved yet. Discard them?" with "Keep editing" and "Drop".
- **Deleted chats:** a quiet row with an archive icon ends the chat list. Its dialog (640px) is as high as its list: title as a green link that shows the chat to read, "Deleted: Today, 10:20 · 4 messages", "Restore" and a trash button; on a phone the actions move below the text. "Delete all for good" stands in the foot. Every deletion for good asks in the danger dialog and says that older backups still contain the chat.
- **Temporary chat:** a dashed bubble in the header of an empty chat, green-soft while on. The chats form the group "Temporary" at the top of the list; above the composer one info line says "not saved, gone when Studio quits" with "Keep this chat".
- **Skill in use:** a caption with a scroll icon above the answer names the skill. A skill chosen with "/" stands as a removable chip above the input.
- **Skills tab** (`skill-share.css`): own skills, then "New skill" and "Save all as a file", then the drop field for files, then "10 templates" as a disclosure (open while there is no own skill). A caption under each skill says how often it was used; "Never used" and "Not used for 30 days" are gray badges, no warning color, because nothing is wrong. Skills from a file stand in the same row form with a checkbox, their source as a badge and "Read the instruction" as a disclosure; what is missing or too long is a red sentence with "Edit" beside it. Two of the same name ask with radio buttons, "Keep both" first. Counts go past the limit in red instead of stopping the typing, so nothing is lost while shortening.
- **"Make a skill from this chat" dialog:** 640px, as high as its content. The text runs in a sunken block with "Stop" below, then the skill form takes its place, with the focus in the name. Closing asks in the danger dialog, because the draft is saved nowhere.
- **"Take over chats" dialog** (`chat-import.css`): 640px, as high as its content. Three steps in one place: how to get the file with the drop field; a bar with "Reading …" and the percent; the list with a checkbox row per chat (title, then "date · messages · attachments"), "Choose all" and "Choose none" for what the filter shows, and a badge where a chat is here already. What cannot be taken over is a closed disclosure with the reasons. The main button says the number ("Take over 64 chats"). A chat that came this way starts with one quiet line in caption ink that names the app and the day.
- **Charts and diagrams** (`.diagram`): a bordered block like a code block, with the bar "Chart" and the buttons "Table" and "Code". Series take `--chart-1` to `--chart-6` in this order, never by rank; the order is checked for the three kinds of color blindness in light and dark. Text stays in ink, never in a series color. Columns have a 4px rounded end and 2px of surface between them, lines are 2px. Two or more series have a legend. The table holds every value, so nothing depends on color or on the pointer. While the answer still runs the block says "Being drawn …".
- **"Edit the answer" dialog:** the text in a tall field with "View | Text". A marked passage stands quoted above the request with the chips "Shorter", "Simpler", "More formal" and "Correct mistakes". The proposal appears as a difference (added and removed lines with signs, not only colors; below 560px of width the new line stands under the old one) with "Use this change" and "Discard"; nothing changes before that. Closing with changes shows the discard strip.
- **Print:** only title and conversation; sidebar, composer, pill, message feet and buttons are hidden.

### Search, pinning, documents, code (16.12.2026)
- **Sidebar search:** a 34px white field with a search icon under "New chat". Two characters or more replace the date groups with results: a caption count ("2 Chats"), then per chat the title (500) with a meta line ("Today, 10:20 · 3 matches") and up to two two-line snippets in caption ink; a document hit starts with a file icon and "S. 5". Hits are marked with `--mark-bg` (soft orange) behind ink. ↓ moves from the field into the results, ↑/↓ between them, Esc empties the field. Opening a hit scrolls the message to the centre, rings it in green-soft for 4 s and marks the words with the CSS Custom Highlight API.
- **Pinning:** "Pin" / "Unpin" in the row ⋯ menu and the header ⋯ menu; pinned chats form the first group "Pinned" and leave their date group.
- **Documents:** "Attach document" in the "+" menu opens the file dialog. Attached files sit above the input as sidebar-paper cards (10px corners, file icon, name, caption "8 pages · ≈ 106 tokens", × at the right): a spinner and "Reading text …" while uploading, amber caption when only part goes to the chat model ("Only p. 1–19 of 40 · ≈ 18k tokens"), red soft/line pair with the reason on error. A scan that can be read has a small secondary button below the reason, "Read the text now" or "Download text recognition (31 MB) and read the text"; while it works, the card is gray with the spinner and "Waiting for another download …", "Downloading text recognition · 43%" or "Reading page 2 of 3 …", and the same button says "Stop", so the focus stays on it. A visually hidden `role="status"` in the card says only the phases (waiting, download, reading, attached), not each percent or page. Dragging files onto the composer turns its border green with the halo. On an own message the documents are white cards above the bubble (32px icon tile); a click on a card, attached or sent, opens the document panel.
- **Document panel** (`.dp`, `document-panel.css`): on the right beside the chat with a hairline on its left edge, half of the chat area at first, 360px at least. The edge has a grip: drag, arrow keys (24px a step), Home and End change the width, a double click resets it, and the browser remembers it. Below 900px of chat area and on the phone it is a modal dialog over everything. Page, zoom and focus stay when it changes between the two. It slides in over 380ms and out over 200ms while the chat makes room at once, so no text rewraps during the motion; under reduced motion it does not slide. The focus goes in on opening and back to the opener on closing.
  - **Head and bar:** name (two lines at most, the whole name in `title`), caption with kind and pages, download, close. Below it a segmented control ("Document" / "Text for the model", or Word / Excel / PowerPoint / HTML for a file made by Studio), page number and zoom where they apply. A zoom or page button at its end goes to 40 % opacity and keeps the focus (`aria-disabled`, never `disabled`). Inset strips say what is missing: only the text is kept, the file is too large to show, pictures, charts or conditional formatting left out, the file cut. When the model got only a part, the text view has an amber strip.
  - **The document** keeps its own look: its fonts, sizes and colors are content, not interface, so the type scale and the tokens do not apply inside it. Paper stays white in the dark theme too. PDF and Word pages lie with a soft shadow on the viewer ground, Excel has its row and column heads, pale grid lines except on filled cells, and the sheet tabs below. A presentation is the exception: Studio shows its text and not its look, so its slides are bordered cards in the interface's own type and colors, each with "Slide n" above it and the speaker notes below behind a line, and the foot says so. A page an answer cites flashes a green frame.
  - **The text view** shows pages separated by hairlines with a "Page n" label (the cited page as a green-soft pill) and a foot note that this is what the model gets.
- **Page references:** "(S. 3)" in an answer about a PDF becomes a green-soft pill with a small file icon; it opens the document panel at that page. Its accessible name says which document ("Show page 3 in Mietvertrag.pdf"). With several PDFs that have the page, the panel shows a row of chips under the bar ("Page 3 exists in several documents:") to switch documents. In print the pill drops its fill and gets its brackets back.
- **Code blocks:** colours come from `--code-token-*` (content, not interface; all ≥ 4.5:1 on the code background). Blocks over 30 lines fold to 16 with a fade and a full-width "Show all 38 lines" row (chevron turns on open). HTML/SVG blocks get a "Preview" toggle in the bar (constant label and eye icon, `aria-pressed` and the pressed style carry the state); the preview is a white, vertically resizable frame (320px) with the caption "Sealed off: no JavaScript, no network, no access to Cloudfree Studio." HTML blocks also have "Run" (play icon, same pressed style): the frame then has a 2px edge in `--accent-2-ink` as long as scripts run, and under it a bar with one sentence about the seal, which gives way to what the page reports, with "Start again" and "Close". Formulas use KaTeX's own fonts; display formulas scroll sideways instead of overflowing.

### Image mode (16.12.2026)
- **Search:** the Image header carries the same 34px search field as the chat sidebar (`.side-search`), 168–240px wide, between title and model pill. The title becomes "Search in all images" with the hit count; no hits shows the small empty state with what is searched.
- **Gallery views:** All images, Favorites (star), Trash with server counts. "All images" stacks a final from before 3.0 on its draft: the tile gets a 14px selected-paper card edge with a strong hairline peeking out 5px below, plus a frosted layers flag top right. A favourite shows a filled white star in the same frosted flag style. Kind tags ("Edited", "Retouched", "2×", "From photo") and variant tags ("2/4") are frosted tags and always visible; variants of one group sit in their own order 1 to 4. The "All images" count in header and sidebar is the stacked count (tiles), so it matches the grid and the viewer's "7 of 8". The search field carries an sr-only live region that reads the result once the server answered ("5 images found", "Nothing found for “…”").
- **Running tile with an input picture:** the source picture fills the tile at 40% opacity (slightly desaturated) under the usual content, plus one caption line in ink-3 ("Changing B-0032", "Upscaling B-0012 2×"). A progress veil (sidebar paper at 48%, soft 32px left edge) covers the part still to come and slides right with `progress` (900ms ease-out; 2 s while the progress is an estimate), so what is done reads slightly stronger. When the result arrives it cross-fades over the same dimmed picture (1000ms ease-in-out; 150ms fade with reduced motion). This is the honest stand-in for a live preview, which the engine does not offer.
- **Style building blocks:** the palette icon chip opens an upward menu of checkbox items (35mm film, Product photo, Portrait, Architecture, Golden hour, Black and white, Watercolor, Pencil, Isometric). A pick appends its English fragment to the prompt, a tick marks the ones already in it, picking again removes it. The menu stays open after a pick (focus stays on the item), so several blocks go in one go; Esc, Tab or a click outside closes it (`MenuButton` with `multi`). The chip turns green while any is in the prompt; its label names them.
- **Prompt history:** ↑ in the empty prompt (or with the caret at the start) recalls earlier prompts; a one-line caption above the card ("Earlier prompt 2 of 14", history icon, with "↓ newer · Esc back to your text" in ink-3 on the right) shows the walk and is the field's description while it lasts. The visible caption is aria-hidden; an always-mounted sr-only `role=status` (`#history-status`) only changes its text, so the first ↑ is announced too.
- **Image composer at 13" widths:** the bar stays one row as long as it can. Below a 1040px card the "Seed" chip becomes an icon (dot when a seed is set), below 960px the size label drops its pixel numbers, below 900px "Generate" loses its minimum width; below 860px "Improve prompt" becomes an icon too. Measured, not guessed: when the controls still overflow (phone, iPad split view, 200 % zoom), ImageMode sets `data-tight` on the bar and folds step by step (the collapsible chips become icons, "Generate" drops ⌘↵); only if that is not enough does the bar wrap into a second row, "Generate" staying right. No control ever sits outside the composer.
- **Drop on the composer:** any dropped file is caught; a non-image shows the photo card's error ("That is not an image. Drag a PNG, JPEG, WebP or HEIC onto the input field."). A window-level guard in the shell catches files dropped anywhere else in both modes; in Image mode a toast says where photos go (onto the input field below).
- **Photo card:** above the prompt inside the composer, sidebar-paper with a hairline and 10px corners: a 56px thumbnail, the file name, a small segmented control "Starting image · Reference", × to remove, and for the starting image a range "Strength 0.8 · Close to the photo ↔ Free". Uploading shows a spinner and "Reading the photo, saving it without location data …"; errors use the red soft/line pair.
- **Range slider:** 4px muted-paper track with hairline, 18px white thumb with a 1.5px ink-3 border (3:1 against white and the track) and small shadow; focus and drag turn the thumb border green with a 3px green-soft-strong ring. End labels in caption ink-3.
- **Viewer actions:** a two-column grid: "Use prompt" across both columns, then "Download" and "Upscale", "Change …" and "Variants ×4"; then the ghost-danger "Move to Trash" without a confirm dialog (the toast offers "Undo"). The info head carries kind and variant tags and a star toggle (green ink and filled when on); an edit shows "Changed from B-0032" and its "Instruction". Specs add "10 of 24 steps", "Strength", "Characters" and "Rating".
- **Change …:** replaces the viewer actions with a form: title with a green wand, "What should change?" textarea, the checkbox "Only in one area (paint over it in the image)" with a brush-size range, "Back" and "Clear", the caption "Mark with the mouse or trackpad …", a caption about what works, "Cancel" and the primary "Change ~70 s" / "Change area". The painting layer shows strokes as green at 45% opacity with a crosshair cursor; swiping and the arrow buttons pause while painting. While the panel is open the viewer keys F, V, ⌫ and the arrows do nothing to the picture; Esc closes only the panel and focus returns to "Change …".
- **Trash view:** a caption line where the day label would be ("Images here stay in Studio’s trash folder …"), then the justified grid; every tile has a white floating foot with sheet, removal time and a secondary xs "Restore". After a restore, focus moves to the next tile's button (or the previous one); after the last, to the empty-state heading (tabindex -1, no ring).
- **Characters dialog:** the 640px dialog family of "Personas, notes and skills": intro with `@Name`, flat hairline rows with a 40px photo (or a person icon on muted paper), "@Name", "no photo" badge, two-line description, pencil and trash (inline "Delete?"). The form has a 96px dashed photo button beside name and the English description.

### Controls (16.12.2026)
- **Command palette (⌘K):** a 620px `confirm`-family dialog 12vh from the top (Spotlight position), so the list grows downward without moving the field. A 56px field row (search icon, 15px input, spinner while the server answers, small ×), then grouped results (12px/500 ink-3 group labels: Sheet number, Actions, Recent chats / Chats, Images, Earlier prompts). Rows are 40px with 8px corners: a 28px muted-paper icon tile (or a 28px thumbnail), label 14px/500, one ink-3 caption line (snippet, the part of the prompt around the match with a leading "…", or the reason it cannot run), and keys or a tabular note ("~45 s") on the right. The active row is the selected-paper tint and its icon tile turns white with a green glyph; disabled rows keep their reason visible in ink-3. A sidebar-paper foot names ↑↓ select, ↵ run, esc close and "All keyboard shortcuts". Arrow keys move the active row (aria-activedescendant, the field keeps focus); hover only moves it on real pointer movement. Late server results never steal the row the owner moved to.
- **Shortcut overview (?):** the same dialog family, 900px and two columns from 960px (Everywhere, Chat, Image left; Viewer, Change right), hairline rows of 32px with the text left and `.kbd` keys right; words such as "click" or "double-click" sit beside the keys in 12px ink-3. A sidebar-paper foot says single keys do not act while typing, and has "Start the tour" and "Change shortcuts". Changing turns the dialog into one column: each row has its keys and the buttons "Change" and "No keys" ("Reset" once it differs); a dashed accent pill waits for the new keys, and a conflict or a refusal opens as an inset note in the row itself, with the way out as a button.
- **Sidebar ⌘ button:** a 30px quiet icon button at the right of the brand name opens the palette (label "Commands and search (⌘K)"). "New chat" shows ⌘⇧O.
- **Viewer zoom:** the picture scales inside its own frame (origin top left, clamped so no empty edge shows); toggles ease over 240ms, pinch and drag follow directly, reduced motion jumps. Cursors: zoom-in on the fitted picture, grab / grabbing while zoomed (fine pointers only). While zoomed a white 28px pill sits centred at the bottom of the stage: "100 %" (tabular, ink), "Drag to move" in ink-3 and a green "Fit". The bar carries a zoom icon button (ZoomIn / ZoomOut). An sr-only status says "Zoom 100 %" or "Fitted" after keyboard or button zooms only.
- **Gallery selection:** a selected tile gets a 2px green outline (offset 2px) and its picture shrinks to 96% inside the tile, Photos-style; keyboard focus on a selected tile is a 3px focus-green ring 5px out, so it never looks like the selection; every tile shows a 22px check circle bottom left while a selection exists (frosted graphite with a white ring, green with a white tick when selected), and the hover caption hides. The bar floats 12px above the composer: white, hairline, popover shadow, 12px corners, 48px: "3 selected", "Select all" link, a hairline divider, ghost "Favorite", "Not a favorite", ghost-danger "Move to Trash", divider, ×. Tiles carry aria-pressed while selecting; an sr-only status counts the selection. Keyboard: ⇧ Space on a tile selects or deselects it (also as the first pick), then ↵ or Space toggle further tiles; after ⌫ focus moves to the tile that followed the removed one. The shortcut overview lists both.
- **Tile context menu:** the standard menu (top layer, opens at the pointer, flips to stay on screen) with an ink-3 caption naming what it acts on ("B-0038" or "3 images selected"), then the items with icons, hints in ink-3 ("~71 s", "⌘-click", `esc`) and the danger item below a hairline. Escape and Tab close it and return focus to the tile; only the owner's own scrolling closes it, not a feed that shifts by itself. Favourite labels are one pair everywhere: "Mark as favorite" / "Remove from favorites" in both menus, "Favorite" / "Not a favorite" in the bar.

### Status and control (16.12.2026)
- **Clock time, honest heat:** a running tile ends in "Step 22 of 40 · done around 2:32 PM" once 2 min or more are left; shorter runs keep the countdown ("0:42 left"). Above it, only when the steps have clearly slowed (last 5 ≥ 1.25 × the first 3), one 11px ink-3 line "Chip warm · 6.8 s/step" with a tooltip; no icon, no colour, it is information, not a warning.
- **Queue head:** above the waiting rows in the feed a 28px line: "Queue", then "all done around 2:51 PM" in 12px ink-3 tabular (amber "Paused · the running job finishes" while paused; on narrow widths it breaks into a second line instead of being cut), and a secondary xs "Pause" / "Resume" button (green-soft when paused; the label changes, so no aria-pressed). Waiting rows read "B-0005 · Place 2 · done around 2:35 PM".
- **Reordering:** each normal waiting row starts with a 22×36px grip (GripVertical, ink-3, grab cursor, touch-action none, tooltip "Drag, or move with ↑ ↓"). While a grip has keyboard focus, a 12px ink-3 line under the queue says how to move it (the same text is the grip's description). Dragging lifts the row (solid border, white, popover shadow) and the others slide aside over 200ms (instant under reduced motion); release drops it in place, no bounce. On the grip ↑/↓ move by one, Home/End to the ends; focus stays on the grip and an sr-only status says "B-0005 is now at place 2". A 30px "Next" icon button (ArrowUpToLine) sits before the moon toggle on every row but the first; a "Render later" row has no grip (it waits behind all others by rule) but may jump with "Next", which takes it back into the normal queue.
- **Prompt helper during a render:** the chip reads "Improve afterwards" with a clock icon (collapses to the icon in a narrow composer like the other chips). Above the composer the reason is visible, not in a tooltip: "The image model is working on B-0004 until about 2:32 PM. “Improve afterwards” queues the chat model right behind it.". Once queued, the line turns amber: "Queued behind B-0004. The chat model improves it afterwards, from about 2:32 PM." with "Cancel" in the chip.
- **Done:** the tab title carries "62 % · B-0004 (+2) · Favorites · Image · Cloudfree Studio" ("Loading · …" while the model loads, "Done: B-0004 · Cloudfree Studio" after a result in a hidden tab). In Image mode a toast "B-0004 done" with "View" appears only when the tile is out of sight (viewer open, scrolled away, another view). A Mac notification (opt-in, titled "Cloudfree Studio") only when Cloudfree Studio is not in front.
- **Settings page (`/einstellungen`):** a main-area page, not a modal: the pane header "Settings", then one 720px column with sections (15px/600 heading, 32px apart). From 960px of room a list of the sections stands beside it (190px, 13px, `SettingsNav.tsx`): the current one in selected paper and ink, a click scrolls there and moves the focus to its heading. It follows the search and the mode, because it reads the visible sections. Narrower, the list is gone. Rows are hairline-separated: label 14px/500, hint 13px ink-3 (62ch), control right-aligned; selects are the 36px custom-chevron select at a fixed 240px, toggles a 40×24 switch (green track when on, 20px knob sliding 200ms; `--knob` off, `--on-accent` on). Every change saves at once; a small emerald check fades in beside the control and an sr-only status says "Saved". Errors show inline under the row. The trash deadline asks first in the danger confirm dialog and names how many images go right away. "Base instruction" and "Personas, notes and skills" open the existing dialog. A search without a hit says so and offers "Clear search". "Appearance" is a section of its own after the language. In the restricted modes "About & updates" stays and names the version, without the update button. The image engine section is a quiet definition list ("Fixed, so times and results stay comparable."). The sidebar keeps the last mode's navigation; a 30px gear button right of the ⌘ button opens the page (selected-paper when it is open, the only aria-current), also ⌘, and the palette. While the page is open the mode switch thumb stays at the last mode but fades to 45 % with no shadow and no green icon, and no chat row is highlighted; clicking either segment leaves the page.
- **No orphan row:** the justified gallery rows never end with a single image under a row of three or more; the tile before it moves down. Row spacing comes from the tiles' bottom margin so the zero-height break adds no gap.

### Knowledge (16.12.2026): helper model, images in the chat, dictation
- **Prompt helper beside a render:** when the small helper model (Qwen3.5 4B) may write ("small may run in parallel", `status.helper.prompt.model === "helfer"`), the chip keeps "Improve prompt" with the wand even while an image renders; "Improve afterwards" with the clock and the amber queue line only appear when Qwen3.6 has to write (no helper, no room). While the helper writes, the accent `.composer-info` line names it: "Qwen3.5 4B is writing the prompt · next to the image job, both a little slower …" (no "next to …" when nothing renders); loading reads "Loading Qwen3.5 4B · 1 s".
- **Dictation chip:** a 34px icon chip with the Mic glyph, in the chat composer right after the "+" ("Dictate message") and in the image composer after the palette ("Dictate an idea"). Recording turns it into a pill in the red trio (err-soft fill, err-line border, err-ink text): an 8px red dot that scales with the input level (data, so it stays under reduced motion), the tabular time "0:07 / 10:00" in 13px/600 and a 10px stop square. In the chat a chip with a paper plane stands beside it while recording: the toggle for "Send right after dictating". It is an action button, not a toggle (no aria-pressed): the name stays "Stop dictation and insert" while recording, and an sr-only description (aria-describedby, not a live region) says "Recording for 0:07 of at most 10:00. Esc discards." A click inserts, Escape discards (anywhere on the page). While Whisper writes, the chip shows a 14px spinner, and with several parts also "2 / 4". The text lands at the caret (or replaces the selection) with spaces where needed, and focus returns to the field. "Nothing understood. …" is a neutral toast; microphone problems are error toasts with the recovery ("Allow it in the browser’s site settings for localhost."). An sr-only status says "Recording …", "Whisper is transcribing …", "Dictation inserted." The chip is hidden when Whisper is not installed. In a composer narrower than 780px the ⌘↵ hint leaves the "Generate" button so the eleven image-bar controls stay one row. If the bar still does not fit, it breaks into a second row; nothing is ever cut off.
- **Talking:** an icon chip with sound waves right after the microphone. Beside a microphone it leaves the bar up to 420px and while a dictation runs; "+" and `/` always have the entry. The panel takes the place of the composer, same width, 16px padding: a 52px round sign, the state in large type ("Listening", "Understanding", "Thinking", "Speaking") with one line that says what to do, and what was understood. The sign is green while it listens, with a ring as wide as the input level (data, not decoration), and orange while it speaks. "End conversation" is the large primary button, "Interrupt" and "Voice" stand beside it. The panel has the focus, so the space bar interrupts and never presses a button. The state is a live region.
- **Tour:** a 340px card with a popover shadow beside a 2px focus-coloured ring around the real control. Neither takes a click from the page. The card says "Step 2 of 6", what to do and "Next"; a finished step says "Done!" for a second. The first card gets the focus, later ones only speak up. The offer is the same card at the top right, once, without taking the focus. With reduced motion card and ring jump.
- **Images in the chat composer:** "Attach document or image" in the "+" menu also takes images when Qwen3.6 can see (`llm.vision`); so do a drop anywhere on the chat and ⌘V in the field. Attached images sit above the input as 64px square thumbnails (10px corners, the 6 % graphite image edge, object-fit cover) with a 24px white round × at the top right (shadow-sm); while uploading a 62 % white veil with a spinner covers the local preview; an error becomes the red soft/line card with name and reason. They leave the composer the moment the message is sent (they come back if sending fails). Placeholder: "What would you like to know about the image?" / "… the images …".
- **Pinning after send:** the sent turn is pinned 16px below the top of the chat, counted from its first piece (images, documents or the sources row above the bubble), so attachments never end up hidden under the header (smoke test 16.12.).
- **Images on an own message:** right-aligned above the bubble (like documents, close to it), 128px tall in their own aspect ratio (max 240px or 70 % wide), 12px corners, the image edge, muted-paper placeholder; hover zooms the picture to 1.025 over 420ms, press 0.985. A click opens an 880px dialog of the confirm family: the file name as 17px/600 title, a × that takes focus, the picture on the viewer-light stage (12px corners, contained, at most 100dvh − 220px), and a 12px ink-3 note "This is how the chat model saw the image: scaled down to 1024 px, without location data or other metadata."
- **Vision load:** the answer's loading line reads "Qwen3.6 is loading with image understanding · 4 s (up to ~1 min the first time)"; the memory popover's chat model row adds "· with image understanding" while that mode is loaded, and a "Dictation · Whisper" row (helper tone) appears only while Whisper sits in memory.

### Knowledge, part 2 (16.12.2026): idle work, own folders, critique
- **Composer chip "Knowledge":** BookOpenText, the usual 30px chip, `is-on` with aria-pressed; only shown once a folder is shared and the embedding model exists. Remembered in this browser. In a project with its own folders the line above the text names them ("Searches the folders of “…”: …") instead of "Knowledge collection".
- **Research:** where the answer will begin, a hairline card with a spinner, the step in words and one row per search (check mark, search question, number of passages), then "Still open". Afterwards it folds to one line like that of the sources ("Researched: 5 searches, 6 passages in 3 files · 48 s") that opens to searches, notes and what stayed open. Stopped: "Research stopped: …" with "Write the report from this" below it.
- **Tight chat bar:** the chat composer bar stays one row as long as it can. When its chips would overflow (mic and Knowledge present, a recording pill), ChatView sets `data-tight` on the bar and the chips marked `chip--fold` (Answer style, Persona, Prompt helper) become 32px icon chips: label and chevron hidden, the accessible name stays ("Answer style: Normal", "Persona: Default", "Prompt helper"), an active persona keeps its `is-on` fill. Measured, not guessed: a ResizeObserver and a MutationObserver re-check the unfolded width, so the labels come back as soon as there is room. Paperclip, mic, Knowledge and Send never fold; the thinking chip then loses its chevron and says only the level ("Short", "Full"), or "Think" when it is off. If the bar still overflows after folding, it wraps into a second row (`data-wrap`), with Send staying at the end of the last row. That happens at high browser zoom and in narrow windows: at 320 px with most settings, at 390 px with mic and Knowledge (in German already with the mic alone), and at 768 px with both, depending on the thinking level. The thinking chip keeps its icon there, because a bare "Short" would not say what is short.
- **Searching your folders:** after sending with Knowledge on, the answer line shows a 15px spinner and "Searching your folders …" until the first stream event; then the usual waiting, loading or typing states follow.
- **Passages above the question:** a 30px hairline pill "3 sources from your folders" with a chevron sits right-aligned above the own bubble (like attached documents). Open, a white list card (12px corners, hairline) shows rows: a 20px green-soft number pill "W1", the file with place ("lease.md, from line 3" / "p. 3") in 13px/500 ink and two clamped lines of the passage in 12px ink-3. No hits: one 12px ink-3 line with the book icon ("Nothing in your folders matched.").
- **Source chips in answers:** "[W1]" becomes a small green-soft pill "W1" (600, tabular), the sibling of the page chip; unknown numbers stay text. A click opens the passage dialog (680px, confirm family): number pill and file as title, the folder-relative path with "Copy path", the passage on an inset paper panel (pre-wrap, selectable), and a 12px note.
- **Settings "Knowledge":** two switch rows ("Describe images", "Index folders") with a third 12px tabular status line under the hint (ink-3; accent ink while working: "Describing B-0033 · …", "Reading Contracts/lease.pdf · …"). "Shared folders" is a stacked row: header with "Look through again" and "Add folder …", then one hairline card with folder rows (32px muted icon tile, name 14px/500, "~/Documents/Contracts" 12px ink-3, counts; only "n unreadable" turns amber ink), a 30px trash icon button that asks in the danger confirm dialog ("Your files stay as they are."). A disclosure lists unreadable files with the reason. "Try a question" is an input with a secondary "Search" and the same source rows as in the chat.
- **Folder picker:** a 560px dialog of the confirm family (modal: it is a picker with protected focus). Shortcut chips (Documents, Desktop, Downloads, iCloud Drive, named as in the Finder for the interface language; the current one `is-on` with aria-pressed), an up button with the Finder-style path "~/Documents", a 320px hairline list of 36px folder rows (folder icon, name, chevron; a click opens it and focus moves into the list), a 12px note that says why a folder cannot be shared, and "Share “Contracts”" as the primary action. Standard folders carry their Finder names in the interface language.
- **Viewer:** under the prompt a "Description" block (label row with "Have it rewritten" as a muted link, only while "Describe images" is on; it asks inline "Discard description? No / Yes, discard" with focus on "No", because there is no way back), the description text in 14px ink-2, tags as 12px hairline pills. Without a description, one ink-3 line says when it comes. The action row adds "Discuss" and "Get a review" as secondary buttons, only when the chat model can see. Buttons in the two-column action row use 8px side padding and a 6px icon gap; no label may overflow its button at 1440 or 1024 (smoke test 16.12.: "Discuss in chat", "Download" and "Upscale" overflowed).

### Big ideas (16.12.2026): job cards, storyboard, figure seed

- **Job card in the chat** (`.auftrag`): under the chat model's answer, one bordered card per ordered image (radius 12, hairline, `--shadow-xs`), max 340 px wide; several cards wrap in a grid from 220 px. The frame keeps the image's aspect ratio (max 320 px high): muted-paper with an hourglass while waiting, a 6 px orange bar while rendering (scaleX, 420 ms ease-out, none with reduced motion), red-soft with an icon on failure, the thumbnail when done (click = viewer, zoom-in cursor). Caption: sheet number (600, tabular), state line in caption size ("Step 2 of 8 · 0:42 left", "Image done"), the English prompt clamped to two lines (`lang="en"`), then xs buttons: "View", "Cancel", "Again". While the chat model writes the hidden call the status line says "Ordering an image …". The visible state line is not a live region (it ticks every second); one visually hidden polite span per card says only "B-0015 waiting / rendering / done / failed". A finished card whose picture is still loading shows a skeleton (pulse, none with reduced motion) and "Image done · loading …". **Proposal** (`.auftrag.is-proposal`, documents or Knowledge in the context): dashed `--line-strong` border without shadow, a wand in the frame, state "Suggestion", a 12 px ink-3 line "The answer draws on documents or knowledge. So Cloudfree Studio only renders once you order.", then "Order image" and "Drop"; dropped reads "Not ordered". More than four calls: a 12 px ink-3 line under the cards, "The chat model wanted 2 more images. Cloudfree Studio orders at most 4 per answer."
- **Storyboard page** (`/storyboard`, `/storyboard/:id`, `.sb-*`): a main-area page like the settings (pane head with title and a "…" menu: "Plan again …", "Delete storyboard …", both confirmed). New: lead paragraph, story textarea (15 px, 200 px high, count "219 / 6,000"), a row Shots · Format · Style (44 px fields, custom chevrons; two columns below 1100 px), the same-seed checkbox with a hint, primary "Plan the shot list". Planning: an inset status box (spinner, "The chat model is planning 6 shots", "Shot 3 of 6 …", "Stop") plus one 4 px tick per shot that turns orange as the chat model writes; the story folds into a `<details>`. Ready: an inset render bar (title with counts, hint with the time estimate, primary "Render all 6" / "Render 2 missing"), a segmented "Shot list | Contact sheet" with the format, seed and style on the right. The body widens to 1120 px once there are shots.
- **Planning status:** the box itself is not a live region (its seconds counter ticks); a visually hidden `role="status"` span next to it says only the phase ("Qwen3.6 is loading", "Shot 3 of 6").
- **Render bar hint:** "All 6 shots: about 4 min." / "2 missing shots: about 1 min."; "The chat model is unloaded for it." only while the chat model is loaded. "Render all" saves the shot list first.
- **Shot list:** one row per shot: 180 px thumbnail (140 px below 1100 px) with the big shot number while empty, then "Shot n", title field (600), description field (13 px) and English prompt textarea, each of the last two under a small visible 12px/500 ink-3 label ("What you see", "Prompt (in English)"), so a filled field still says what it is; arrow up/down and delete as small icon buttons. Edits save 700 ms after typing, moves and deletes at once; "Saving … / Saved" sits next to "Add shot". A new row is sent once it has a prompt; a prompt left empty (on blur) gets the red border, `aria-invalid` and a 12px err-ink line right under it ("Shot 2 needs a prompt (in English).", its `aria-describedby`); the status beside "Add shot" names the first one ("Shot 2 still needs a prompt."). Deleting a shot saves at once and the toast offers "Undo". Moves keep focus on the moved row's arrow and are announced.
- **Contact sheet:** grid of tiles (min 240 px; 300 px for wide formats, 180 px for tall ones), each the shot in its aspect ratio with a round number badge (image-tag fill; not on an unrendered tile, where the big centred number already says it), title (13 px, 600) with a "Re-roll" button, the German description clamped to two lines, and the sheet number and time, or the live state ("Waiting", "Step 1 of 8 · 0:09 left", "Failed").
- **Sidebar:** under the gallery views a "Storyboards" group: "New storyboard" and up to 12 storyboards with a 22 × 16 cover thumbnail, the title (ellipsis) and "4/6" (a spinner while planning). A gallery view click leaves a storyboard (and the settings) for the gallery. While a storyboard or night-shift page is open, no gallery view is pressed (neither `is-on` nor `aria-pressed`).
- **Figure seed:** in the figure form a row "Same seed for every image" with a 140 px seed field and a dice button; the list shows a "Seed 1362100404" badge.

### Big ideas, part 2 (16.12.2026): projects, night shift

- **Project switch** (`.projekt-switch`): a full-width 36 px field under the Chat | Image switch in both modes (hairline, `r-md`, folder icon, name with ellipsis, chevron). With a project it turns green-soft with a green icon (a selected state). It opens a menu from its left edge, at least as wide as the field: "All projects" and the projects as radio items, each with a second 12 px line "3 Chats · 14 images", then "New project …" and "Edit “Name” …".
- **Project tag** (`.projekt-tag`): a 26 px muted-paper pill (secondary ink, tertiary-ink folder icon; a label, not a state) and the name in the pane head, before the context meter (chat) or the search (gallery); the tooltip names the image style.
- **Project dialog** (`.pj-dialog`, 560 px, confirm family): title with a close button, a 14 px lead, Name, "What the chat model should know" (textarea with a "137 / 4,000" count), "Image style" (English, with a hint where it goes). Actions right; when editing, "Delete project …" and the counts sit left, and deleting asks inline in the red discard strip ("… stay and then belong to no project"; for an empty project "No chats or images belong to it yet."). Closing with changes (Esc, backdrop, X, Cancel) shows the same strip: "Discard changes?" with "Keep editing" and "Drop".
- **Project picker** (`.pj-pick`, 440 px): a bordered list of 38 px radio rows ("No project", then the projects with counts), the chosen row in `bg-selected`; primary "Move" stays disabled until the choice changes (a mixed selection starts with nothing chosen, so "No project" works too). Without any project the picker says so and offers "New project …", which opens the project dialog; the new project comes back preselected. Opened from the chat row menu ("Move to project …") and the selection bar ("Add to project …").
- **Empty project:** the gallery shows "No images in “Name” yet" instead of the first-run invitation, says that existing images come in under "All projects" (select, then "Add to project …") and offers "Show all projects"; the chat list says new chats join the project.
- **Night shift page** (`/nachtschicht`, `/nachtschicht/:id`, `.ns-*`, same page frame as the storyboard): planning has a lead, numbered prompt rows (label, a 36 px count select "6 images", a remove button, an English textarea), "Add prompt", a row Format · Best images in the morning · Start (segmented "From 10 PM | Now", 44 px fields), an inset facts box (count and estimate, the power and cool-down rule, the project), and the primary "Plan a night shift" with a moon icon. Running: an inset status box (moon while waiting, spinner while working; "Images: 3 of 12" with the hold reason or "about 6 min left"; "Start now" while it waits for the night, "Stop the night shift …" confirmed) with the 6 px determinate bar across all steps. Tiles reuse the contact sheet: live progress bar while an image renders, an hourglass while it waits. The status box is not a live region; a visually hidden `role="status"` span carries the phase title. Done: a summary `<h2>` "Done today at 05:42" with counts, an amber note when nothing was picked and why, a "Best images" grid (3 columns from 220 px) and "All images by points" with a 12 px note that the scores are the chat model's estimate. A score is a neutral 20 px pill "9/10" (ink for 8 and up; read as "9 of 10 points"); a picked image carries a dark image tag "Picked" (no green ring). The page ends with "Remove from the list …".
- **Sidebar:** a "Night shift" group under Storyboards: "Plan a night shift" and the last five with cover, title and a short state (moon while waiting, "3/12" with a spinner, a sparkle with "3" for picked images, a slashed circle for cancelled; the words only for the screen reader), inside a project only its night shifts (the running one always); a finished one not yet opened shows a green-soft "new". When a night shift finishes, a toast "Night shift finished · 3 picked" with "Overview" appears, and a Mac notification when Cloudfree Studio is in the background (no prompt text).

### Models and onboarding (17.12.2026)
- **Models page (`/models`):** the settings page's calm column (720px, 15px/600 section heads, hairline rows), with a ghost "‹ Settings" back button before the 56px header title. First one 13px line of hardware facts with 15px ink-3 icons, then the network note as a disclosure ("Model search and downloads", the hosts inside), the active chat model (emerald dot, or the amber trio note when none), an amber disk note under 25 GB free. Model rows: name 14px/600 with the variant in ink-3 400, 11px/600 badges with 6px corners (Active in Cactus Green wash and ink; Recommended neutral muted paper; the fit badge in the status trio: Fits emerald, Tight/Partly/Processor only amber, Too large/Not for this computer red), a 13px ink-3 description (62ch), a 12px tabular meta line (size in ink-2/500 · roles · backend · underlined Cactus Green Ink license link with an external-link glyph), fit reasons in amber or red ink, then the state as dot + 13px/500 words in the trio ink (busy: Cactus Green dot) followed by the ink-3 progress line, and under it the 6px pill bar (Cactus Green; amber while paused) capped at 420px. A 6px bar under the meta line shows how much of the memory of this computer the model needs, with the numbers in words; it takes the tone of the fit badge. Until a chat model is installed the list starts with the recommended models only. The search field and one "Filter" button stand above it; the button names how many filters are on. Actions sit right (left under 744px) as small 32px buttons: the main action secondary with a strong hairline, Cancel ghost, Move to Trash ghost-danger, always after the others; a blocked download is aria-disabled at 45% and says why under the row. Nothing truncates: names, badges, meta and buttons wrap.
- **Onboarding:** a 680px white dialog sheet (16px corners, popover shadow, scrim) with a scrolling body and a fixed sidebar-paper foot. The brand mark (32px) beside a 22px/600 title, a 15px ink-2 lead, the language segmented control, one hardware line (without a suitable graphics card an ink-3 note that answers come slowly), two or three preset cards as native radios (hairline cards, 10px corners; checked: Cactus Green border plus inset ring on the green wash, focus ring outside), under them an ink-3 note where no set has an image model, the included models as a hairline list (name, description with license link, fit badge, size), the total, and an inset checkbox row for a license that needs acceptance. Foot: "Later" ghost at the left, "Choose models individually" secondary, "Download <size>" graphite (aria-disabled muted paper while a license is unchecked, with the reason as amber caption above). During downloads the same sheet shows one overall bar with "x of y · about 12 min left" and percent, per-model rows with a spinner and percent, "Done" with an emerald check, "Waiting"; once the chat can start, an emerald-soft note above the bar says so and the foot gets a graphite "Start chatting"; the ready state is the same note and a single graphite "Start".
- **Model pill:** with no chat model installed the pill reads "No chat model installed" in the amber waiting tone; its popover ends with an amber note and the link button "Manage models …" (shown quietly when a model is installed), both with "Downloading Qwen3.5 4B · 45 %" while a download runs.

### Package 5 (18.12.2026): chat meter, updates, local API
- **Chat meter (`ChatMeter.tsx`, replaces the context meter):** in the chat header (not on the phone, as before) a `role="meter"` group: a 13px warning-icon slot that keeps its box at every level, a 28×4px pill bar (hairline `--line-control` for 3:1, fill ink-3 / amber / red) and the 12px tabular text "12k of 64k" with a fixed 12.5ch box (a leading "~" marks an estimate), so a new answer never moves the header. `aria-valuemin` 0, `aria-valuemax` the limit, `aria-valuenow` capped to the limit, `aria-valuetext` the whole sentence ("Context: 50,402 of 65,536 tokens (77%) Nearly full."). From `warn_at` the meter turns amber with the triangle icon and "Nearly full." in its value text, at the limit red with "Full." (never colour alone). A 28px chevron button (`aria-expanded`, `aria-controls`) opens a 320px popover (`role="dialog"`, focus moves in, Esc and a click outside close and return focus): a 6px bar, a `dl` with context, speed and tokens of the last answer, its time (with thinking), first token, all answers, and the amber or red note near the limit. A click on the meter itself also opens it.
- **About & updates (`UpdateSection.tsx`):** the last settings section. Version and install kind as `set-facts`, the "Updates" row with a secondary "Check for updates" button (spinner and `aria-busy` while checking). Results below: an `ErrorNote` for a refused or failed check (never "up to date"), a quiet ink-2 line for up to date, and for a newer version a white hairline card (12px corners) with the version in 15px/600, the date, "What is new" as `h3` and the notes as plain pre-wrapped text in a muted, scrollable, focusable region (max 240px, labelled), a graphite "Download and install …" and an underlined Cactus Green Ink release link with the external-link glyph. Without self-update the reason follows in ink-3. Installing: a second card with spinner title, a 6px Bloom Orange step bar (`role="progressbar"`, value text = step) and the log tail as a monospace `role="log"` box (max 180px, focusable). Both the install and the restart ask first in a confirm dialog.
- **Local API (`LocalApiSection.tsx`):** intro line, the on/off `Switch` row, then (only when on) `set-facts` with the address in monospace plus a ghost "Copy address", the model, and the token (hidden as "Hidden (cfs_…abcd)" until "Show"; "Copy token", "New token …" with a danger confirm). The curl example sits in a muted monospace box (focusable region, horizontal scroll, `lang="en"`), with "Copy example" right of its `h3`. Limits and request counts as ink-3 hints. Under 560px the facts stack. **Use with other programs** (`LocalApiPrograms.tsx`) is one hairline disclosure per use (terminal, Claude Code, other agents) with a command to copy.
- **Connections (`McpSection.tsx`):** the switch asks first in a confirm dialog that says what a connected program may do. Then one hairline card per program: name with its state as dot and word, the command in monospace, names of the set values, last lines and tools as disclosures, a red note with the reason if it did not start. Each tool has its switch and a select "Ask every time" / "Without asking"; a new or changed one carries a badge. Colors come from the status trio, never alone.
- **A call in an answer (`ConnectionCalls.tsx`):** while it waits, a card with a Bloom Orange outline below the text: who wants to run what, every argument in full in monospace, "Allow once" as the primary button, "Deny" beside it, and what happens without a click. It scrolls itself above the composer and is announced. When it is over it becomes one quiet disclosure line above the text, with an icon and a word for done, not allowed, failed or stopped. The plug chip in the composer names the chosen programs.

### Viewer and dialogs
The image viewer is a full-screen `dialog` on the light viewer stage (viewer paper) with ink text, white round navigation arrows and a 360px info panel (prompt, negative prompt, specs with Model, Engine and steps, copy buttons). It takes focus itself (no ring on open), shows the grid's preview instantly under the full PNG, preloads both neighbours, follows the finger when swiping (commit past 60px or a flick) and closes with a swipe down on the phone. On the phone the details are a sheet with a grab handle in its own grid row, so the picture always stays visible above it. Confirm dialogs are 420px, 16px corners, popover shadow, actions right-aligned. Toasts are graphite pills of 10px corners centered at the bottom, above a composer docked there (under the header on the phone); they pause while hovered, focused or while the tab is hidden, and leave over 160ms.

### Glass
`glass.css` holds the one floating material: the header of chat and gallery, the composer with its notes, menus and popovers, the selection bar and the bar of the workspace. Content runs under them (`underlap.ts` gives the height of the composer), so there is something to see through. Everything a person reads or fills in at length stays solid: pages, cards, dialogs, the command palette. A dialog over the scrim would turn gray, and white has to stay white.
- **Material:** 78% of the ground in the light theme, 80% in the dark one, 24px blur, 180% saturation, one bright line on top. Never glass on glass: a bar with menus carries its glass on a layer behind its content (`::before`), otherwise its menus could not blur the page.
- **Legibility is computed for the worst case**, plain black or white behind it: text at least 4.5:1, outlines of controls 3:1. For that, inks on light glass are one step stronger.
- **Below the composer nothing shines through:** the content fades out there, and the hint stands on the plain page.
- **Without glass:** "Reduce transparency" in the settings, the same setting of the system where the browser tells it, more contrast, forced colors, and the Linux app by default (its WebKit often draws no blur).

### Motion
Ease-out `cubic-bezier(0.16, 1, 0.3, 1)` for entrances, ease-in-out `cubic-bezier(0.65, 0, 0.35, 1)` for loops. Durations: 120ms for press and state colors (every control answers pointer-down with scale 0.98, large rows and tiles 0.985), 200ms for borders, fades and the segmented thumbs, 320ms for the pill label (cross-fade plus width), 420ms for the tile zoom, 300ms in / 240ms out for the drawer. Popovers and menus open from their trigger over 160ms and leave over 120ms. Progress eases to each real step over 600ms. The areas of the workspace are one bar (`AreaTabs.tsx`): the green mark slides to the chosen one in 320ms and brings a light with it, a soft cone from above in the dark, a glow below the tab on white. Once the areas take more than one row, or with more contrast, there is no light. Mode switches are instant; only the switch thumb slides, and not at all when ⌘1/⌘2 moved it. The viewer grows out of the clicked tile (320ms) and lands back in it. Under `prefers-reduced-motion` nothing moves, but meaning-carrying fades stay (150ms opacity: pill label, popovers, toasts, viewer, arriving images); the indeterminate bar becomes a full soft bar.

## Accessibility
Rules that hold everywhere since the audit of 16.12.2026. Checked with axe-core (no violations) and by measurement at 1440, 1024, 375 px and 200 % zoom, in Chromium and WebKit.

- **Nothing is cut without a way to the full text.** Menu labels are never truncated: an anchored menu (`MenuButton`) is as wide as label and hint need (`max-content`, 216 px up to `min(360px, 100vw − 16px)`); the hint moves into a second line, right-aligned, and a long label wraps. The menu shifts sideways to stay 8 px inside the window and caps its height to the room on its side (then it scrolls). Elsewhere text wraps or clamps to two lines (palette, chat search) and the full text sits in `title` and in the accessible name. A failed tile shows its whole message.
- **Bars fold, then wrap.** The chat and image composer bars stay one row while they fit; when measured too wide they fold (`data-tight`: chip labels, times, ⌘↵), and only then wrap (`data-wrap`) with Send / Generate at the end. No control ever sits outside its container. `.app` uses `overflow: clip`, so focus on a control can never scroll the whole UI sideways.
- **Text zoom and spacing.** Rows, nav items, the project switch, the mode switch and the pill use `min-height` plus block padding instead of fixed heights; the standard heights (32–36 px, 44 px on touch) are unchanged.
- **Focus is always somewhere useful.** Closing a menu, dialog, viewer or palette returns focus to its trigger (the viewer: the tile of the image shown last); after a delete or trash focus moves to the neighbour, never to `<body>`. Tab in an open menu goes back to the trigger and closes the menu, so the browser continues from there; Esc closes only the menu, also inside a modal dialog. Menus support ↑/↓ on the trigger to open, Home/End, and a first-letter jump. The first Tab stop is the "Skip to input field" skip link.
- **Focus is visible.** `--focus` ring (2px, 2px offset) on every control; a selected gallery tile gets 3px at 5px offset so focus never looks like the selection; the composer turns its border `--focus` while it holds focus (under increased contrast it also gets the ring); the slider thumb gets a white gap and a 2px `--focus` ring; fields and the sidebar search get the ring as well, not only a border colour.
- **Names, descriptions, announcements.** Menu items are named by their label and described by their hint; confirm dialogs are described by their text; state never lives in colour alone (the engine footer says "not ready" / "not reachable"). Toasts are two live regions: notes polite, errors `role="alert"`; they stand in the topmost open dialog, or they would lie behind it, unreachable; they stay at least as long as the text needs to read (about 60 ms per character) and "Undo" toasts are also reachable with ⌘Z / Ctrl+Z for 30 s. Copy buttons keep their name and announce "… copied" through one sr-only status. Each chat turn has an sr-only `h2` ("You", "Qwen3.6"); headings inside answers start at `h3`. English prompts carry `lang="en"`. The tab title names the view.
- **Contrast.** Text and the icons that carry meaning use `--ink-3` or darker (4.8:1 even on the selected tint); `--ink-4` is for decoration only. Green text is always `--accent-ink` (≥ 4.8:1 on every surface it sits on), never `--accent`; white text sits on graphite or on `--accent-strong`, never on `--accent`. Control outlines and the focus ring reach 3:1 (switch track off via `--line-control`, slider thumb, empty stars, `--focus` on white, sidebar and selected tint). `brand.test.tsx` measures the pairs of both themes; axe-core checks every surface in both. `prefers-contrast: more` strengthens hairlines, muted inks, field borders and active chips (see Increased contrast).
- **Two languages, same rules.** Every visible text, including `aria-label`, `title`, `alt`, placeholders and screen-reader announcements, exists in English (default) and German (`web/src/i18n/`). `<html lang>` follows the active language; English prompt fields carry `lang="en"` either way. English and German strings differ in length (German words are longer, English sentences sometimes are), so every view is checked in both languages at 1440, 1024 and 375 px: nothing may be cut off or overflow in either. Person-written text (chats, prompts, names, notes) is never translated. Dates, times and numbers use the active locale (en-US: "2:32 PM", "4.6 GB"; de-DE: "14:32", "4,6 GB").
- **Targets and motion.** Interactive targets are at least 24 px (30–36 px in practice, 40–44 px on touch and at phone width). A small drawn control such as a switch or the sidebar handle gets a larger hit area from a pseudo-element. Under `prefers-reduced-motion` nothing moves (see Motion).

## Do's and Don'ts

### Do:
- **Do** separate surfaces with 1px hairline (#e3e3e3) before reaching for a shadow.
- **Do** keep graphite to primary actions and Cactus Green to focus, links and selected states, Bloom Orange to running work (The Primary/Secondary/Accent Rule); green text always in Cactus Green Ink.
- **Do** report status only with the emerald / amber / red trio, each with its ink and soft pair.
- **Do** set tabular numerals on every number that can change.
- **Do** show long work honestly: real engine steps ("Step 5 of 8") with a determinate bar, the indeterminate bar while the model loads ("Loading model …"), remaining time beside it; mark estimates with "~".
- **Do** define every new color as a token in `tokens.css`.
- **Do** use the system font stack and the eight-step type scale.

### Don't:
- **Don't** skin Cloudfree Studio with a novelty theme, gradients or a second accent hue; the owner chose the category standard, played straight.
- **Don't** put popover-scale shadows on resting cards or panes (The Float-Only Rule).
- **Don't** use status colors as decoration or brand color.
- **Don't** redraw or recolour the brand mark. It is the "Cactus" from the logo kit of 2026-12-21 (in the owner's data folder, `~/Projekte/studio/medien/logo-2026-12-21/kit`, with its own usage rules in `LOGO.md`; not part of the repo): a green cactus with a coral dot that is bloom and sun at once. `BrandMark` in `ui.tsx` draws it (small cut under 48px) with `--brand` and `--brand-bloom`; these two colours belong to the mark alone, never to controls, links or status. On a tile the cactus is pure white on the green gradient. Favicons and web icons come from the kit's `web/` folder, app icons from `app-icon/`, `menueleiste/` and `desktop/`; `brand.test.tsx` checks that every copy is the same drawing.
- **Don't** add uppercase tracked labels above headings or sections, and never an eyebrow above the chat date groups.
- **Don't** hardcode hex or rgba values in components; go through `tokens.css`.
- Check focus, hover, selection and error states in both themes.
- **Don't** put Chat and Image side by side or add a third column, except the document panel (The One Mode Rule).

## Development changes

Desktop sidebar sizing uses pointer drag or arrow keys. The Models sidebar action opens a local catalog with favorites, comparison and a separate explicit Hub search. Prompt snippets and favorites are browser-local.

The workspace uses a modal with an input pane and a workflow pane. On narrow screens the two stack. The layer editor keeps export separate from edits and leaves the original intact.

Agent actions show the exact proposal above explicit approval and discard buttons. A microphone session displays the current phase and exposes Stop and Escape. Comparison results are paired at equal sizes. Video playback is user-controlled. Optional local checkpoints require deliberate selection and consent before rendering.

### Workspace editor and automation controls

The layer editor keeps its preview beside a scrollable tool panel on wide screens. On narrow screens the tools follow the preview. Keyboard arrows move one pixel, Shift moves ten. Zoom affects only the preview. Export either the visible composition or an editable project with hidden layers included. A schedule shows the input and steps for review before confirmation. Audio tools show installed capabilities, with a choice of speech models where available.

Native image models show the quantization, fixed sampling settings and a separate, initially unchecked gallery option. FLUX.2 exposes its edit strength only after an input image is selected.

The Hub results show the total size and license in the summary. Expand a variant to review the pinned revision and per-file digests. Expert image controls keep automatic sampling available at the left of each range. The comparison overlays both images at the same scale, with a keyboard-controlled divider and a scrollable original-size view.

### Model navigation and editing

Workspace and Models share a centered icon column, gap and row padding. Category buttons move keyboard focus to the matching section. Video is a top-level category. Variant separators appear only for non-empty variants. The layer editor maps brush and eraser positions into the selected layer, including rotation, mirror and zoom. Each stroke is a single undo operation. Numeric edge cropping preserves layer pixels and registration. Model comparison offers an adjustable wipe and a full-size view.

### Workspace navigation and media

The seven workspace sections use the same tab row, and the window keeps one height for all of them, so the tabs never move under the pointer. "Run steps" sticks to the lower edge while its column is longer than the window. Alt+1 through Alt+7 select sections; the command palette and the shortcut list name them. Removing or replacing a saved layout, workflow, fact or note shows a toast with "Undo" inside the window, and the focus moves to the nearest control that is left. Named layouts retain the selected workspace view and controls locally. The overview starts with "What would you like to do?": one card for each area with a neutral line drawing (`AreaArt.tsx`, graphite and greys, no accent), its name and one sentence; at most three cards in a row, on a phone the cards are rows. Below follows the text field with its steps. A handle between the two columns sets their widths: drag, arrow keys, Home and End, double click for equal halves; from 860px down the columns stack and it is gone. Every tool shows only in its own area. The text field is named after the area ("Describe the image or clip" in Image and video), but it is one shared text. On narrow screens the input and tool panes stack. In the graph, each node lists its input numbers and its output or skipped state. Only earlier nodes appear as connection choices. The automation preview shows the selected steps or graph with conditions, connections and retry counts before approval. External actions require a visible proposal and approval.

Layer masks and tone controls stay editable. Histograms accompany the preview. The timeline pairs source names with waveforms, placement bars and labeled numeric controls in seconds. Balance ranges from left to right with zero centered. Opening another cut asks before replacing current clips. Saving a project explicitly mentions original media. Separate output controls provide a playable export and a download link.

### Agent for a folder

It stands first in Texts and code (`FolderAgent.tsx`, `AgentRunView.tsx`), one column. **Form:** folder, goal, four ideas while the field is empty, three rights as cards side by side with their consequence in one sentence ("Ask me first" is chosen), the plan option, rounds, Start with the reason beside it while it is off. **Run:** the goal as heading, the folder and the rights as badges for as long as the run is shown, then one box with the state in words (accent edge while the agent works, spinner, what it does right now, Stop). The live line changes every second and is not read out; the state is a `role=status`. A plan stands in a box with accent edge, as an editable field with "Start with this plan" and "Discard". Below: tasks (circle, dot in a circle, check, and the word), report, changes, the field for the next wish, then plan, skipped files and every step as closed rows.

A change is a card with icon, path, kind, `+2 −2` and the state as a badge: amber with an amber edge while it waits, green when written, red when out of date. Only the first waiting one is open; after a decision the next one opens and takes the focus. After sending comments the view goes back up to the state. Numbers of lines and signs stand beside the text of a difference, so a long line wraps under its own beginning.

**Deciding inside a difference** (`ProposalReview.tsx`): above each changed place a row with a checkbox "Take change 1 of 2"; a place without its tick is grey, not hidden. A click on a line, or Enter on the row with the focus (arrow keys move it), opens the comment field below it; Ctrl/⌘+Enter saves, Escape closes only the field. The comment button shows at the end of the line on hover and focus, on touch always. "Send 2 comments" appears between accept and reject.

**Earlier states** (`StatesPanel.tsx`, the same list in the code area): "Before: …", time and files; "Look at the differences" opens them in place, and only there is "Go back to this state".

### Learn

One column (`LearnArea.tsx`): the material field with "Choose documents …", a name and three buttons. The result opens below as a bordered card and takes the focus. A quiz shows one question with four 44px answers; after the choice the right one gets a check and "Right", a wrong one a cross and "Wrong", so color is not alone, and the reason follows. A flash card is a button that shows its back. A caption under each result says that the chat model made it and can be wrong.

### Guided media and vocals

Guided transformations are in Image and video. Controls appear only when relevant to the installed model and file. Video offers a first-frame test, motion compensation, progress, cancellation and a choice of output format. An output opens in the layer editor or timeline. Changing model or input clears approval. The vocal section lives inside the composer, shares the actual melody and tempo, counts sounding notes and offers a separate WAV and timeline action. Model rows link to their matching workspace sections. Guidance and license labels are available in English and German.

### Workspace editing and review

Place the input beside or above the active tool and store the orientation and width with a named layout. Keep the two sidebar labels centered with their icons. F1 opens the searchable workspace guide and focuses search. Show the current section first through its expanded content. Retain ordinary labeled controls for users who cannot drag files or nodes.

Use real buttons for graph nodes. Arrow keys move a focused node by six pixels. Shift increases that distance to thirty. Selecting two nodes toggles the earlier node as an input of the later one. Lines communicate connections visually. The same connections must be editable by checkbox. Preserve keyboard focus when repositioning nodes. Show intermediate team responses and the exact proposed output before approval.

Group controls that use a common canvas. Changing the selected combination clears approval. Keep the license link for the depth estimator visible. Show progress and estimated remaining time independently of a finished preview. Mark memory limits before a large model run and distinguish frame processing from temporal generation. Timeline editing and render results use separate previews and explicit transfer controls.

### Movable workspace tools

Music, visual editing, timeline and workflow tools can stay docked, float inside the workspace or use a separate local window. The same mounted controls move with their state. The handle supports arrow keys in 12-pixel increments. Shift with an arrow resizes the panel. Clamp saved bounds to the viewport. External windows inherit the language and theme. Closing a tool returns it to its original slot. Keep an accessible dock button in the main window while a tool is detached.

A manual score shows pitch, ticks and calculated milliseconds for each note or rest. The duration inputs use the same ordinal labels as their MIDI controls. A target crosshair has separate keyboard-accessible X and Y sliders. Changing the target clears the permission checkbox. Motion and appearance are estimates, so the interface explains when tracking stops.

## macOS security selector

Show the active mode in the sidebar and use labelled text buttons with
pressed state in Settings. Explicitly describe restarts and the separate
workspace. Disable policy-pinned choices. Report the timestamp of the last
socket sample and detected violations without claiming universal isolation.
Approved enterprise downloads may appear for specific entries.

## Legacy managed offline edition

Keep the offline policy visible in the sidebar, model library and settings.
Explain local provisioning in both languages. Hide online onboarding, Hub,
download and update controls, the local API panel and browser handoff.
Use the encrypted volume as the initial save location and explain a rejected
destination. The server independently applies these restrictions to online APIs.
