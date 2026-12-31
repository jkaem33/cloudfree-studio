import { useCallback, useEffect, useRef, useState } from 'react'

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

export interface OpenedFiles {
  files: File[]
  /** These are attached now. */
  taken: (files: File[]) => void
}

/** They wait here until the chat takes them, also when more arrive before it can. */
export function useOpenedFiles(arrived: (count: number) => void): OpenedFiles {
  const [files, setFiles] = useState<File[]>([])
  const latest = useRef(arrived)
  useEffect(() => { latest.current = arrived })
  useEffect(() => {
    window.studioOpenFiles = (given) => {
      const more = given.map(({ name, data }) =>
        new File([Uint8Array.from(atob(data), (c) => c.charCodeAt(0))], name, { type: TYPES[name.split('.').pop()!.toLowerCase()] ?? '' }))
      setFiles((old) => [...old, ...more])
      latest.current(more.length)
    }
    return () => { delete window.studioOpenFiles }
  }, [])
  const taken = useCallback((done: File[]) => setFiles((old) => old.filter((file) => !done.includes(file))), [])
  return { files, taken }
}
