/**
 * Types of the i18n layer. The English dictionary is the source of truth: its shape defines
 * every key, and the German dictionary must have exactly the same shape (missing or extra
 * keys are compile errors).
 */

/** UI languages. English is the default. */
export type Lang = 'en' | 'de'

export const LANGS: readonly Lang[] = ['en', 'de']
export const DEFAULT_LANG: Lang = 'en'

/**
 * A text with plural forms, chosen by `count` through Intl.PluralRules of the active language.
 * `one` and `other` are required (English and German need nothing else); `zero` is an
 * explicit override for count === 0 ("No images"), used in every language.
 */
export interface Plural {
  zero?: string
  one: string
  two?: string
  few?: string
  many?: string
  other: string
}

/** One translatable text: a plain string with `{var}` placeholders, or plural forms. */
export type Leaf = string | Plural

/** A namespace: texts, optionally grouped one level deeper or more. */
export interface Tree {
  [key: string]: Leaf | Tree
}

/** Dotted paths to all leaves of a dictionary: "common.save", "chat.composer.placeholder". */
export type Paths<T, P extends string = ''> = {
  [K in keyof T & string]: T[K] extends string
    ? `${P}${K}`
    : T[K] extends { other: string }
      ? `${P}${K}`
      : Paths<T[K], `${P}${K}.`>
}[keyof T & string]

/** Turns literal types into `string`, so a dictionary may be declared from another one's shape. */
export type Shape<T> = {
  [K in keyof T]: T[K] extends string ? string : T[K] extends { other: string } ? Plural : Shape<T[K]>
}

/** Values for `{name}` placeholders. Numbers are formatted for the active language. */
export type Vars = Record<string, string | number | null | undefined>
