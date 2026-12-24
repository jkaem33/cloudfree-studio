// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { AreaTabs } from './AreaTabs'

const host = document.createElement('div')
let root: ReturnType<typeof createRoot>
beforeEach(() => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
  // each tab 100 px further to the right than the one before
  vi.spyOn(HTMLElement.prototype, 'offsetLeft', 'get').mockImplementation(function (this: HTMLElement) {
    return [...host.querySelectorAll('button')].indexOf(this as HTMLButtonElement) * 100
  })
  root = createRoot(host)
})
afterEach(async () => {
  await act(async () => root.unmount())
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

it('moves the mark to the chosen area, which only aria-pressed announces', async () => {
  const onChoose = vi.fn()
  const tabs = ['one', 'two', 'three'] as const
  const show = (value: (typeof tabs)[number]) => act(async () =>
    root.render(<AreaTabs tabs={tabs} value={value} name={(tab) => tab} disabled={false} onChoose={onChoose} />))
  const at = () => host.querySelector<HTMLElement>('.area-tabs')!.style.getPropertyValue('--mark-x')
  await show('one')
  expect(at()).toBe('0px')
  await act(async () => host.querySelectorAll('button')[2].click())
  expect(onChoose).toHaveBeenCalledWith('three')
  await show('three')
  expect(at()).toBe('200px')
  expect([...host.querySelectorAll('[aria-pressed=true]')].map((el) => el.textContent)).toEqual(['three'])
  expect(host.querySelector('.area-tabs__mark')?.getAttribute('aria-hidden')).toBe('true')
})
