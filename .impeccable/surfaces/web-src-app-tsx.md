---
version: 1
slug: "web-src-app-tsx"
primary_target: "web/src/App.tsx"
related_targets: []
---

## Scope
Whole app shell of Studio (web/): two modes, Chat and Image (internal id `bild`), switched like Chat/Code in the Claude desktop app; gallery inside Image mode; viewer; login screen. Mode: Operate. Used on MacBook (desktop browser) and iPhone/iPad in the home network.

## Audience and job
Owner only. Chat with the local model, turn ideas into image prompts, queue drafts, promote drafts to finals, browse results. Constraints: one heavy model in memory at a time; finals take ~4 min; the headless image engine reports real sampling steps, so progress is real (estimate only as a fallback before the second step).

## Direction contract
THESIS: Studio is the familiar chat-plus-image workspace played straight at best-in-class craft (bar: ChatGPT desktop, Claude.ai, Linear). It refuses novelty skins; its specificity lives in precise details: which model holds the memory, honest time estimates, draft-to-final in one step.
OWN-WORLD (palette since 2026-12-16, product name "Cloudfree Studio"): paper ground #f4f3ef, darker paper sidebar #ecebe5, graphite ink and graphite primary buttons #1c1c1e, warm hairlines, one signal-blue accent #2f6bff (blue text in #1f4fd1) for focus, selection, active states and progress; emerald for ready, amber for waiting, red for errors. System font stack (SF Pro on Apple devices), tabular numerals. 12–16 px radii, soft shadow only on floating layers. Always light, whatever the system appearance (owner's decision 2026-12-15); the image viewer is light too.
STORY: The visitor opens Chat or Image from the switch, chats or uses the prompt helper and carries its prompt into Image mode, starts a draft, watches real step progress in the sidebar and as the first feed tile, promotes a finished draft to "Final", finds every result in the feed.
FIRST VIEWPORT: Two columns, never three. 260 px paper sidebar: brand mark and "Cloudfree Studio", segmented mode switch "Chat | Image" (icons, sliding white thumb, ⌘1/⌘2, URL /chat, /chat/:id, /bild, /bild/:imageId), then per mode: Chat = "New chat" + saved chats with dates; Image = "New image", "In progress" (real progress bar, Cancel), "Queue" (cancel each), "Gallery" views All images / Drafts / Finals with counts. Footer: local status line ("Image engine" ready state or the engine's problem text in the UI language). Main, Chat: header with model status pill, conversation column ~760 px, composer pinned bottom with Think and Prompt helper; the helper's prompt waits in a card above the composer with "Use in Image mode". Main, Image: header with view title, count and model pill; calm image-first feed grouped by day, newest first, the running job as first tile ("Step 5 of 8", remaining time, Cancel), waiting jobs as dashed tiles; composer pinned bottom (~980 px): prompt, "Improve with Qwen", Quality segmented Draft ~45 s / Final ~4 min, Size, "Seed" disclosure, primary "Generate" ⌘↵. Empty modes show one short invitation in the UI language with starter ideas. Phone ≤820 px: bottom tab bar Chat | Image, sidebar as drawer per mode. Primary action: Generate (Image) and Send (Chat).
FORM: canon (standing exit chosen by the user, played straight); seed:d3c8132c222b1990. Signature interaction: the model status pill animates the memory handoff ("Qwen ready" → "Image model active · chat waits") so the one-model-at-a-time rule is visible, not mysterious.
FINISH: unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance

## Reference
Approved sketch (code-led): .impeccable/mocks/decision/canon.html. Layout change to separate modes requested by the owner on 2026-12-15 (no 3-column layout any more).
