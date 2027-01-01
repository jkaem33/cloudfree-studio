import type { MessageKey } from '../i18n'

/**
 * The sections of the settings: their names, what stands in them and what people call it. The command search,
 * the search on the settings page and the address (/einstellungen#backup) use this one list.
 * A new section or row needs its line here; find.test.tsx compares the list with the page.
 */
export interface Place {
  id: string
  title: MessageKey
  words?: MessageKey
  /** What stands in the section, by the names on the page, and other words for a row. */
  rows?: readonly { label: MessageKey; words?: MessageKey }[]
}

export const PLACES = [
  { id: 'language', title: 'common.language.title', words: 'look.settings.words.language', rows: [{ label: 'common.language.label' }] },
  { id: 'appearance', title: 'look.appearance.title', words: 'look.settings.words.appearance', rows: [
    { label: 'look.appearance.label', words: 'look.settings.words.row.theme' },
    { label: 'look.appearance.solid', words: 'look.settings.words.row.solid' },
    { label: 'appMore.colors.label', words: 'look.settings.words.row.colors' },
  ] },
  { id: 'notifications', title: 'shell.settings.notify.title', words: 'look.settings.words.notify', rows: [
    { label: 'shell.settings.notify.done' },
    { label: 'chatView.notify.label' },
    { label: 'shell.settings.notify.tabTitle' },
  ] },
  { id: 'keyboard', title: 'appMore.keys.section', words: 'look.settings.words.keyboard', rows: [{ label: 'appMore.keys.open' }, { label: 'appMore.keys.plain' }] },
  { id: 'answers', title: 'look.settings.answers', words: 'look.settings.words.answers', rows: [
    { label: 'chatView.settings.manner', words: 'look.settings.words.row.manner' },
    { label: 'shell.settings.chat.baseInstruction', words: 'look.settings.words.row.base' },
    { label: 'shell.settings.chat.personas', words: 'look.settings.words.row.personas' },
    { label: 'shell.settings.chat.imagesInChat' },
  ] },
  { id: 'helpers', title: 'look.settings.helpers', words: 'look.settings.words.helpers', rows: [
    { label: 'chatView.settings.followUps' },
    { label: 'chatView.settings.recap' },
    { label: 'chatView.settings.check' },
    { label: 'flow.condense.settings', words: 'look.settings.words.row.condense' },
    { label: 'sources.settings.suggest', words: 'look.settings.words.row.notes' },
    { label: 'appMore.dictate.send', words: 'look.settings.words.row.dictate' },
  ] },
  { id: 'knowledge', title: 'chat.knowledge.title', words: 'look.settings.words.knowledge', rows: [
    { label: 'chat.knowledge.folders' },
    { label: 'chat.knowledge.indexLabel' },
    { label: 'chat.knowledge.describeLabel' },
    { label: 'chat.knowledge.probeLabel' },
  ] },
  { id: 'models', title: 'models.settings.title', words: 'look.settings.words.models', rows: [{ label: 'models.settings.row' }] },
  { id: 'images', title: 'shell.settings.image.title', words: 'look.settings.words.image', rows: [{ label: 'shell.settings.image.defaultFormat' }] },
  { id: 'computer', title: 'platform.section.title', words: 'look.settings.words.computer' },
  { id: 'security', title: 'models.workspace.securityTitle', words: 'look.settings.words.security' },
  { id: 'backup', title: 'backup.title', words: 'look.settings.words.backup', rows: [
    { label: 'backup.create.label' },
    { label: 'backup.auto.label' },
    { label: 'backup.verify.label' },
    { label: 'backup.restore.label' },
    { label: 'backup.kept.title' },
  ] },
  { id: 'import', title: 'share.import.label', words: 'look.settings.words.import', rows: [{ label: 'share.import.title' }] },
  { id: 'trash', title: 'shell.settings.trash.title', words: 'look.settings.words.trash', rows: [{ label: 'shell.settings.trash.deleteForGood' }] },
  { id: 'help', title: 'appMore.section', words: 'look.settings.words.help', rows: [
    { label: 'appMore.tour.open', words: 'look.settings.words.row.tour' },
    { label: 'appMore.check.open', words: 'look.settings.words.row.check' },
    { label: 'appMore.usage.open', words: 'look.settings.words.row.usage' },
    { label: 'appMore.usage.on' },
    { label: 'appMore.pack.open', words: 'look.settings.words.row.pack' },
  ] },
  { id: 'updates', title: 'shell.settings.about.title', words: 'look.settings.words.updates' },
  { id: 'memory', title: 'shell.settings.qwen.title', words: 'look.settings.words.memory', rows: [{ label: 'shell.settings.qwen.unloadAfter' }] },
  { id: 'later', title: 'shell.settings.later.title', words: 'look.settings.words.later', rows: [{ label: 'shell.settings.later.nightFrom' }, { label: 'shell.settings.later.cooldown' }] },
  { id: 'connections', title: 'connect.mcp.title', words: 'look.settings.words.mcp' },
  { id: 'api', title: 'shell.settings.localApi.title', words: 'look.settings.words.api', rows: [{ label: 'shell.settings.localApi.label' }] },
  { id: 'engine', title: 'shell.settings.engine.title', words: 'look.settings.words.engine' },
] as const satisfies readonly Place[]

export type PlaceId = (typeof PLACES)[number]['id']
