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
    showAll: 'Show all {count}',
    showLess: 'Show less',
    search: 'Search',
    undo: 'Undo',
  },
  /** The file field (FileField.tsx): instead of the browser's own words, which follow the system language. */
  file: {
    choose: 'Choose file',
    chooseMany: 'Choose files',
    drop: 'or drop it here',
    dropMany: 'or drop them here',
    remove: 'Remove {name}',
    wrong: '“{name}” does not fit here. Choose another type of file.',
  },
  /** An error while drawing the page (Crash.tsx). */
  crash: {
    title: 'This page stopped because of an error',
    text: 'What you saved is still on this computer, and a running answer or image goes on. Reload the page. If that does not help, open the settings: from there you can go to another chat or make a backup.',
    reload: 'Reload',
    settings: 'Open settings',
    details: 'Details for a bug report',
    tool: '{name} stopped because of an error',
    toolText: 'The other tools go on, and what is open there stays. Start this tool again: saved text comes back, anything else that was open in it does not.',
    again: 'Start again',
  },
  state: {
    copied: 'Copied',
    loading: 'Loading …',
    saved: 'Saved',
  },
  error: {
    offline: 'Studio is not running at the moment. Quit the app and open it again. If you started Studio in the terminal, enter this there: {command}',
    localOnly: 'Cloudfree Studio can only be reached on this computer, at localhost.',
    notFound: 'Not found.',
    internal: 'Cloudfree Studio ran into an internal error. Try again; details are under Operations › Recent errors.',
    busy: 'That is not possible right now because Cloudfree Studio is busy with something else. Wait a moment and try again.',
    generic: 'That did not work ({status}). Try again.',
    connectionLost: 'Connection lost.',
    emptyResponse: 'Studio gave nothing back. Try again.',
  },
  unit: {
    seconds: '{n} s',
    minutes: '{n} min',
    hours: '{n} h',
    hoursMinutes: '{h} h {m} min',
    minutesSeconds: '{m} min {s} s',
    percent: '{n} %',
    steps: { one: '{count} step', other: '{count} steps' },
  },
  count: {
    images: { zero: 'No images', one: '{count} image', other: '{count} images' },
    videos: { zero: 'No videos', one: '{count} video', other: '{count} videos' },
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
    hint: 'Menus, buttons and messages. Your chats and texts stay as you wrote them.',
    en: 'English',
    de: 'Deutsch',
    first: 'Studio is in English. It also speaks German.',
    /** in the other language, for whoever does not read this one */
    switchTo: 'Auf Deutsch umstellen',
    changed: 'Language set to English',
  },
}
