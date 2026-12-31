# i18n: English and German

Cloudfree Studio's interface speaks **English and German**. A new Studio takes the language of the
computer or the browser (German: German, everything else: English); it can be changed under
Settings › "Language / Sprache". This folder is a small layer with no dependencies: no
library, no network, typed keys.

## Files

| File | What it holds |
| --- | --- |
| `types.ts` | `Lang` (`'en' \| 'de'`), `Plural`, key-path types |
| `en/<namespace>.ts` | English texts: **the source of truth** for keys |
| `de/<namespace>.ts` | German texts, typed as `Shape<typeof en>`: missing or extra keys do not compile |
| `en/index.ts`, `de/index.ts` | All namespaces of one language |
| `dictionaries.ts` | `Messages`, `MessageKey` (every valid key) |
| `core.ts` | Active language, `t()`, plurals, Intl formatting, persistence |
| `react.ts` | `useT()`, `useLang()` |
| `i18n.test.ts` | Core tests, plus a parity check of keys and `{placeholders}` across languages |

Namespaces, one file each, so several people can work in parallel:

- `common`: shared words (buttons, errors, units, counts, time, accessibility labels, language switch)
- `chat`: chat mode (composer, messages, chat list, personas, documents, dictation, knowledge)
- `image`: image mode (composer, gallery, viewer, jobs, night shift, storyboards, projects)
- `shell`: app shell (sidebar, palette, settings page, operations, security)
- `models`: model manager page and first-run onboarding
- `platform`: what runs on which computer (Windows/Linux in 2.0): reasons for features that are off,
  stable-diffusion.cpp, engine builds per graphics card (`src/lib/platform.ts`)
- `look`: appearance, search on the settings page, the workspace in palette and shortcuts
- `chatTools`: chat since 3.3 (deleted and temporary chats, earlier chats, skills, diagrams, an answer as a document)
- `flow`: working in a chat: queue, side questions, condensing
- `chatView`: the chat surface: search, bookmarks, archive, side by side
- `sources`: @ sources, research, notes
- `share`: skills as files, PowerPoint, chats from other apps
- `agent`: folder agent and code area
- `connect`: schedules, workflows, connections
- `appMore`: voice, self-check, overview, tour, shortcuts
- `video`: the video area
- `work`, `creative`: the workspace: overview and tools; timeline, music, picture and clip tools
- `chatMore`: start page and menus of the chat
- `backup`: backup and saving of the interface
- `format`: texts built by `src/lib/format.ts` (presets, sizes, job progress)

A new namespace: add `en/<ns>.ts` and `de/<ns>.ts` and list it in both `index.ts` files.

## Using it

```tsx
import { useT } from '../i18n'

function SaveButton() {
  const t = useT()
  return <button type="button">{t('common.action.save')}</button>
}
```

- In components, call `useT()`. It subscribes the component to language changes, so it
  re-renders after a switch (also when it is memoised).
- Outside React (helpers, the API client, `lib/format.ts`), import `t` from `../i18n`: it reads
  the active language when called. A component showing such text should still call `useT()` or
  `useLang()` so it re-renders on a switch.
- Never translate at module load (`const LABEL = t(...)` at top level freezes the language).
  Use a function, or a getter as `SIZES` in `lib/format.ts` does.
- Keys built at runtime (from a server enum): `tDynamic('format.size.' + key, vars, fallback)`
  or check with `hasKey()` first. Prefer literal keys, so the compiler checks them.

## Adding keys

1. Add the English text to `en/<ns>.ts`. Group by screen or component, camelCase names:
   `composer: { placeholder: 'Message …', send: 'Send' }` → `t('chat.composer.placeholder')`.
2. Add the German text at the same place in `de/<ns>.ts`. `npx tsc --noEmit -p tsconfig.app.json`
   fails until both match.
3. Do not name a group `other` (that marks a plural).
4. Remove keys you no longer use from both files (`unusedKeys.test.ts` checks this).

## Interpolation

`{name}` placeholders are replaced from the second argument:

```ts
t('common.error.generic', { status: '409' })   // "That did not work (409). Try again."
```

Numbers are formatted for the language (`1,234.5` / `1.234,5`). Pass a string if you want the
digits as they are (status codes, years, sheet numbers). Unknown placeholders stay visible, so a
missing variable is easy to spot. Both languages must use the same placeholders (a test checks it).
Put whole sentences in the dictionary, never glue translated fragments together: word order
differs between English and German.

## Plurals

A plural text is an object; `count` picks the form through `Intl.PluralRules`:

```ts
images: { zero: 'No images', one: '{count} image', other: '{count} images' }
t('common.count.images', { count: 3 })   // "3 images"
```

`one` and `other` are required; `zero` is an optional override for 0 in every language. For an
ad-hoc case use `plural(count, { one, other })`.

## Numbers, dates, times

Use the helpers instead of `new Intl.*('de-DE')`. They are cached and follow the language:

- `formatNumber(n, opts?)`, `numberFormat(opts)`
- `formatDate(d, opts?)`, `dateFormat(opts)` ("Dec 17, 2026" / "17. Dez. 2026")
- `formatRelativeTime(d, now?)` ("5 minutes ago" / "vor 5 Minuten")
- `formatList(items)` ("a, b, and c" / "a, b und c")
- From `lib/format.ts`: `integer`, `decimal`, `duration`, `approx`, `chatDate`, `fullDate` and more

Locales are `en-US` and `de-DE` (`LOCALES` in `core.ts`).

## Language choice and the server

- Stored per browser in localStorage under `studio.lang`. Without it the page starts in the language of
  this Studio (`settings.language`), which the server writes into `<html lang>` (`firstLang`).
- A new Studio (`settings.language_auto`) took the language of the computer. A German browser makes it
  German too, the page tells the server and says so (`components/FirstLanguage.tsx`).
- Switching (`setLang`) updates `<html lang>`, re-renders, and the settings page also saves
  `{ language }` through `PATCH /api/einstellungen` (the Mac app reads it there).
- Every API request carries the header `X-Cloudfree-Lang: en|de` (`src/api/client.ts`), so
  server messages shown in the UI (`detail` of errors, status texts) come back in the UI language.

## Rules

- **English is the source** of every key. Write the English text first.
- **Screen-reader text is UI text too.** Translate `aria-label`, `title`, `alt`, live-region
  announcements and `sr-only` text like visible text.
- Text a person wrote (chats, prompts, names, notes) is never translated.
- Brand and model names stay as they are (Cloudfree Studio, Draw Things Engine). The chat
  model is swappable: texts say “the chat model” / „das Chatmodell“, or show the name of the active
  one (`chatModelName()` in `lib/models.ts`), never a fixed name such as “Qwen”
  (`neutralModel.test.ts` checks this).
- **One thing has one name**, on every page and in every server message. The older or technical word
  stays only as a search word (`find.words`, `models.words`, `settings.words`).

  | English | German | not |
  |---|---|---|
  | enlarge | vergrößern | upscale, make larger, hochskalieren |
  | start number | Startzahl | seed |
  | image number | Bildnummer | sheet number, Blattnummer |
  | description | Beschreibung | prompt |
  | keyboard shortcuts | Tastenkürzel | Tastaturkürzel |
  | timeline | Schnitt | (German) Timeline |
  | workspace | Arbeitsbereich | (German) Workspace |

- **No words of one system for all.** Say "this computer", "the folder". A text only for the Mac has its
  own key, and a key or command that differs is a placeholder (`isMac`, `modKey()`, `startCommand()`).
- **An error says what happened and what to do next**, without file names, scripts or variables of
  Studio. Details go to the log and the diagnostics.
- `plainWords.test.ts` checks these three here, `server/tests/test_i18n.py` for the server messages.
- English and German differ in length. Nothing may be truncated (see DESIGN.md, "Accessibility"):
  check both languages at narrow widths.
- Do not rename stable identifiers (API routes, localStorage keys, data keys such as `entwurf`):
  only their labels are translated.

## Testing both languages

- Unit tests run in English by default. To test German, call `setLang('de', { persist: false })`
  and reset with `setLang('en', { persist: false })` in `afterEach`.
- `npx vitest run src/i18n` runs the core tests and the key/placeholder parity check.
- In the browser: Settings › "Language / Sprache", or in the console
  `localStorage.setItem('studio.lang', 'de'); location.reload()`.
- A missing text shows the English text (or, if that is missing too, the key) and logs
  `[i18n] missing "…"` once in the console.
