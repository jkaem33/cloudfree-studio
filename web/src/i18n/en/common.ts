/**
 * Shared words: buttons, errors, units, time, accessibility labels and the language switch.
 * English is the source: every key here must also exist in ../de/common.ts.
 */
export const common = {
  action: {
    add: 'Add',
    cancel: 'Cancel',
    close: 'Close',
    copy: 'Copy',
    delete: 'Delete',
    no: 'No',
    open: 'Open',
    rename: 'Rename',
    retry: 'Try again',
    save: 'Save',
    search: 'Search',
    undo: 'Undo',
  },
  state: {
    copied: 'Copied',
    loading: 'Loading …',
    saved: 'Saved',
  },
  error: {
    offline: 'Cannot reach the Cloudfree Studio server. Is ./start.sh running on this computer?',
    localOnly: 'Cloudfree Studio can only be reached on this computer, at localhost.',
    notFound: 'Not found.',
    internal: 'Cloudfree Studio ran into an internal error. Try again; details are under Operations › Recent errors.',
    busy: 'That is not possible right now because Cloudfree Studio is busy with something else. Wait a moment and try again.',
    generic: 'That did not work ({status}). Try again.',
    connectionLost: 'Connection lost.',
    emptyResponse: 'Empty response from the server.',
  },
  unit: {
    seconds: '{n} s',
    minutes: '{n} min',
    hoursMinutes: '{h} h {m} min',
    minutesSeconds: '{m} min {s} s',
    gigabytes: '{n} GB',
    percent: '{n} %',
    steps: { one: '{count} step', other: '{count} steps' },
  },
  count: {
    images: { zero: 'No images', one: '{count} image', other: '{count} images' },
    chats: { zero: 'No chats', one: '{count} chat', other: '{count} chats' },
    hours: { one: '{count} hour', other: '{count} hours' },
  },
  time: {
    today: 'Today',
    yesterday: 'Yesterday',
    thisWeek: 'This week',
    older: 'Older',
    todayAt: 'Today, {time}',
    justNow: 'Just now',
    never: 'Never',
    unknownDate: '–',
  },
  key: {
    /** Name of the Ctrl key on keyboards outside the Mac. */
    ctrl: 'Ctrl',
    undoHint: ' ({keys} brings it back)',
  },
  a11y: {
    openSidebar: 'Open sidebar',
  },
  language: {
    /** Section title and control label: always in both languages, so anyone finds it. */
    title: 'Language / Sprache',
    label: 'Language of the interface',
    hint: 'Menus, buttons and messages. Your chats and prompts stay as you wrote them.',
    en: 'English',
    de: 'Deutsch',
    changed: 'Language set to English',
  },
}
