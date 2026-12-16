---
version: 1
slug: "web-src-app-tsx"
primary_target: "web/src/App.tsx"
related_targets: []
---

## Scope
Whole app shell of Studio (web/): two modes, Chat and Bild, switched like Chat/Code in the Claude desktop app; gallery inside Bild mode; viewer; login screen. Mode: Operate. Used on MacBook (desktop browser) and iPhone/iPad in the home network.

## Audience and job
Owner only. Chat with the local model, turn ideas into image prompts, queue drafts, promote drafts to finals, browse results. Constraints: one heavy model in memory at a time; finals take ~4 min; the headless Bild-Engine reports real sampling steps, so progress is real (estimate only as a fallback before the second step).

## Direction contract
THESIS: Studio is the familiar chat-plus-image workspace played straight at best-in-class craft (bar: ChatGPT desktop, Claude.ai, Linear). It refuses novelty skins; its specificity lives in precise details: which model holds the memory, honest time estimates, draft-to-final in one step.
OWN-WORLD (palette since 2026-12-16, product name "Cloudfree Studio"): paper ground #f4f3ef, darker paper sidebar #ecebe5, graphite ink and graphite primary buttons #1c1c1e, warm hairlines, one Signalblau accent #2f6bff (blue text in #1f4fd1) for focus, selection, active states and progress; emerald for ready, amber for waiting, red for errors. System font stack (SF Pro on Apple devices), tabular numerals. 12–16 px radii, soft shadow only on floating layers. Always light, whatever the system appearance (owner's decision 2026-12-15); the image viewer is light too.
STORY: The visitor opens Chat or Bild from the switch, chats or uses the prompt helper and carries its prompt into Bild mode, starts a draft, watches real step progress in the sidebar and as the first feed tile, promotes a finished draft to "Final", finds every result in the feed.
FIRST VIEWPORT: Two columns, never three. 260 px paper sidebar: brand mark and "Cloudfree Studio", segmented mode switch "Chat | Bild" (icons, sliding white thumb, ⌘1/⌘2, URL /chat, /chat/:id, /bild, /bild/:imageId), then per mode: Chat = "Neuer Chat" + saved chats with dates; Bild = "Neues Bild", "In Arbeit" (real progress bar, Abbrechen), "Warteschlange" (cancel each), "Galerie" views Alle / Entwürfe / Finals with counts. Footer: local status line ("Bild-Engine bereit" or the engine's German problem text). Main, Chat: header with model status pill, conversation column ~760 px, composer pinned bottom with Denken and Prompt-Helfer; the helper's prompt waits in a card above the composer with "Im Bild-Modus verwenden". Main, Bild: header with view title, count and model pill; calm image-first feed grouped by day, newest first, the running job as first tile ("Schritt 5 von 8", remaining time, Abbrechen), waiting jobs as dashed tiles; composer pinned bottom (~980 px): prompt, "Mit Qwen verbessern", Qualität segmented Entwurf ~45 s / Final ~4 min, Größe, "Seed · Negativ" disclosure, primary "Generieren" ⌘↵. Empty modes show one short German invitation with starter ideas. Phone ≤820 px: bottom tab bar Chat | Bild, sidebar as drawer per mode. Primary action: Generieren (Bild) and Senden (Chat).
FORM: canon (standing exit chosen by the user, played straight); seed:d3c8132c222b1990. Signature interaction: the model status pill animates the memory handoff ("Qwen3.6 bereit" → "Bildmodell aktiv · Chat wartet") so the one-model-at-a-time rule is visible, not mysterious.
FINISH: unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance

## Reference
Approved sketch (code-led): .impeccable/mocks/decision/canon.html. Layout change to separate modes requested by the owner on 2026-12-15 (no 3-column layout any more).
