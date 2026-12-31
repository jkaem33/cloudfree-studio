import { useEffect, useRef } from 'react'

/** A file the Mac app was given: "Open With" in the Finder, or dropped on its Dock icon. */
interface Given {
  name: string
  /** Its bytes as Base64: a page can read no file by its path. */
  data: string
}

declare global {
  interface Window {
    /** Called by the Mac app (`openFiles` in WebWindowController.swift) once it is there. */
    studioOpenFiles?: (files: Given[]) => void
  }
}

const TYPES: Record<string, string> = { png: 'image/png', jpg: 'image/jpeg', jpeg: 'image/jpeg', webp: 'image/webp', pdf: 'application/pdf' }

export function useOpenedFiles(open: (files: File[]) => void) {
  const latest = useRef(open)
  useEffect(() => { latest.current = open })
  useEffect(() => {
    window.studioOpenFiles = (given) =>
      latest.current(given.map(({ name, data }) =>
        new File([Uint8Array.from(atob(data), (c) => c.charCodeAt(0))], name, { type: TYPES[name.split('.').pop()!.toLowerCase()] ?? '' })))
    return () => { delete window.studioOpenFiles }
  }, [])
}
