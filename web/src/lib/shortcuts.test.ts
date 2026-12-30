// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { setLang } from '../i18n'
import {
  SHORTCUTS, SHORTCUTS_KEY, ariaKeys, combosOf, isCombo, isPlain, keyNames, keyProblem, onShortcuts, parseOwn, pressed, refused, resetShortcuts,
  setPlainKeys, setShortcut, shortcut, shortcutText, usedBy, type Shortcut,
} from './shortcuts'

const key = (init: KeyboardEventInit & { target?: EventTarget }) => ({
  key: '', code: '', metaKey: false, ctrlKey: false, altKey: false, shiftKey: false, target: document.body, ...init,
})

beforeEach(() => {
  localStorage.clear()
  setLang('en', { persist: false })
})

describe('the list', () => {
  it('has valid keys and unique ids, and no two of its shortcuts collide', () => {
    expect(new Set(SHORTCUTS.map((s) => s.id)).size).toBe(SHORTCUTS.length)
    for (const s of SHORTCUTS as readonly Shortcut[]) {
      expect(isCombo(s.keys), s.id).toBe(true)
      for (const other of s.also ?? []) expect(isCombo(other), s.id).toBe(true)
    }
    for (const s of SHORTCUTS) expect(usedBy(s.id, s.keys), s.id).toBeNull()
  })
})

describe('reading keys', () => {
  it.each([
    [{ key: 'k', code: 'KeyK', metaKey: true }, 'mod+k'],
    [{ key: 'k', code: 'KeyK', ctrlKey: true }, 'mod+k'],
    [{ key: 'O', code: 'KeyO', ctrlKey: true, shiftKey: true }, 'mod+shift+o'],
    [{ key: '?', code: 'Minus', shiftKey: true }, '?'], // German keyboard
    [{ key: '?', code: 'Slash', shiftKey: true }, '?'],
    [{ key: '+', code: 'BracketRight' }, 'Plus'],
    [{ key: ' ', code: 'Space', shiftKey: true }, 'shift+Space'],
    [{ key: 'F1', code: 'F1' }, 'F1'],
    [{ key: 'ArrowUp', code: 'ArrowUp', altKey: true }, 'alt+ArrowUp'],
    [{ key: '¡', code: 'Digit1', altKey: true }, 'alt+1'], // Option on a Mac
    [{ key: '/', code: 'Digit7', shiftKey: true }, '/'],
  ])('%o is %s', (init, combo) => {
    expect(combosOf(key(init))[0]).toBe(combo)
  })
  it('knows a digit on keyboards that type it with Shift, and a letter that Option turns into another sign', () => {
    expect(combosOf(key({ key: '&', code: 'Digit1', ctrlKey: true }))).toContain('mod+1')
    combosOf(key({ key: 'z', code: 'KeyY' })) // QWERTZ: this place types a z
    expect(combosOf(key({ key: 'Ω', code: 'KeyY', altKey: true }))).toEqual(['alt+z'])
  })
  it('says nothing for a modifier alone, or for ⌃⌘ of the system', () => {
    for (const k of ['Shift', 'Meta', 'Control', 'Alt', 'AltGraph', 'Dead']) expect(combosOf(key({ key: k }))).toEqual([])
    expect(combosOf(key({ key: 'f', metaKey: true, ctrlKey: true }))).toEqual([])
  })
})

describe('own keys', () => {
  it('replaces the original keys, tells who listens and stores only what differs', () => {
    const heard = vi.fn()
    const stop = onShortcuts(heard)
    const old = key({ key: 'k', ctrlKey: true })
    expect(pressed(old, 'app.palette')).toBe(true)
    setShortcut('app.palette', 'mod+j')
    expect(heard).toHaveBeenCalledOnce()
    expect(pressed(old, 'app.palette')).toBe(false)
    expect(pressed(key({ key: 'j', ctrlKey: true }), 'app.palette')).toBe(true)
    expect(JSON.parse(localStorage.getItem(SHORTCUTS_KEY)!)).toEqual({ keys: { 'app.palette': 'mod+j' } })
    setShortcut('app.palette', 'mod+k')
    expect(localStorage.getItem(SHORTCUTS_KEY)).toBeNull()
    stop()
  })
  it('can take the keys away and bring all of them back', () => {
    setShortcut('viewer.zoomIn', '')
    expect(pressed(key({ key: '+' }), 'viewer.zoomIn')).toBe(false)
    expect(pressed(key({ key: '=' }), 'viewer.zoomIn')).toBe(false) // the second key goes with the first
    expect(shortcutText('viewer.zoomIn')).toBe('')
    expect(ariaKeys('viewer.zoomIn')).toBeUndefined()
    resetShortcuts()
    expect(pressed(key({ key: '=' }), 'viewer.zoomIn')).toBe(true)
  })
  it('survives a damaged store and unknown entries of another version', () => {
    expect(parseOwn('{"keys":')).toEqual({ keys: {}, plain: true })
    expect(parseOwn('null')).toEqual({ keys: {}, plain: true })
    expect(parseOwn('{"keys":{"later.one":"mod+u","app.keys":"MOD+K","app.chat":7},"plain":false}')).toEqual({ keys: { 'later.one': 'mod+u' }, plain: false })
  })
})

describe('single characters (WCAG 2.1.4)', () => {
  it('can be switched off as a whole, keys with a modifier and F keys stay', () => {
    setPlainKeys(false)
    expect(SHORTCUTS.filter((s) => !shortcut(s.id)).map((s) => s.id)).toEqual(SHORTCUTS.filter((s) => isPlain(s.keys)).map((s) => s.id))
    expect(shortcut('app.keys')).toBe('')
    expect(shortcut('app.palette')).toBe('mod+k')
    expect(shortcut('workspace.guide')).toBe('F1')
  })
  it('never act while somebody types, also after such a key was chosen', () => {
    const field = document.createElement('textarea')
    setShortcut('app.newChat', 'n')
    expect(pressed(key({ key: 'n', target: field }), 'app.newChat')).toBe(false)
    expect(pressed(key({ key: 'n' }), 'app.newChat')).toBe(true)
    expect(pressed(key({ key: 'k', ctrlKey: true, target: field }), 'app.palette')).toBe(true)
    expect(pressed({ ...key({ key: 'n' }), isComposing: true }, 'app.newChat')).toBe(false)
  })
})

describe('conflicts', () => {
  it('names the shortcut that has the keys, only where both can meet', () => {
    expect(usedBy('app.chat', 'mod+k')).toBe('app.palette')
    expect(usedBy('app.chat', '=')).toBe('viewer.zoomIn')
    expect(usedBy('image.selectAll', 'f')).toBeNull() // the viewer lies above the gallery
    expect(usedBy('workspace.guide', 'mod+k')).toBeNull() // the app's keys rest behind the workspace
    setShortcut('app.palette', 'mod+j')
    expect(usedBy('app.chat', 'mod+k')).toBeNull()
  })
  it.each([
    ['mod+w', 'lost'], ['mod+shift+n', 'lost'], ['alt+F4', 'lost'], ['mod+c', 'editing'], ['mod+shift+z', 'editing'], ['ArrowLeft', 'editing'],
    ['Backspace', 'editing'], ['Enter', 'fixed'], ['mod+Enter', 'fixed'], ['Space', 'fixed'], ['mod+r', 'browser'], ['F5', 'browser'], ['mod+alt+q', 'altgr'],
    ['mod+j', 'browser'], ['mod+shift+y', null], ['alt+j', null], ['g', null], ['mod+;', null],
  ])('%s: %s', (keys, problem) => {
    expect(keyProblem('app.newChat', keys)).toBe(problem)
    expect(refused(problem as never)).toBe(!!problem && !['browser', 'altgr'].includes(problem))
  })
  it('always allows the original keys', () => {
    expect(keyProblem('image.selectAll', 'mod+a')).toBeNull()
    expect(keyProblem('app.newChat', 'mod+a')).toBe('editing')
  })
})

it('writes the keys in the language of the interface', () => {
  expect(keyNames('mod+shift+o')).toEqual(['Ctrl', '⇧', 'O'])
  expect(shortcutText('app.palette')).toBe('Ctrl+K')
  expect(ariaKeys('app.newChat')).toBe('Control+Shift+O')
  setLang('de', { persist: false })
  expect(shortcutText('app.palette')).toBe('Strg+K')
  setLang('en', { persist: false })
})
