/** The text of a Word, LibreOffice or RTF file as the server hands it over (office_text.py): "# Heading", "- item",
 * "| a | b |", everything else a paragraph. No Markdown: its other signs are letters of the document. */
export type TextBlock =
  | { kind: 'heading'; level: number; text: string }
  | { kind: 'list'; items: { depth: number; text: string }[] }
  | { kind: 'table'; rows: string[][] }
  | { kind: 'text'; text: string }

export function textBlocks(text: string): TextBlock[] {
  const out: TextBlock[] = []
  let gap = true // an empty line ends a paragraph and a table, not a list
  for (const line of text.split(/\r\n?|\n/)) {
    const last = out.at(-1)
    if (!line.trim()) {
      gap = true
      continue
    }
    const heading = /^(#{1,6}) (.+)$/.exec(line), item = /^( *)- (.+)$/.exec(line)
    if (/^\|.*\|$/.test(line)) {
      const row = line.slice(1, -1).split(' | ').map((cell) => cell.trim())
      if (last?.kind === 'table' && !gap) last.rows.push(row)
      else out.push({ kind: 'table', rows: [row] })
    } else if (gap && heading) out.push({ kind: 'heading', level: heading[1].length, text: heading[2] })
    else if (gap && item) {
      const entry = { depth: Math.min(Math.floor(item[1].length / 2), 8), text: item[2] }
      if (last?.kind === 'list') last.items.push(entry)
      else out.push({ kind: 'list', items: [entry] })
    } else if (!gap && last?.kind === 'text') last.text += '\n' + line
    else if (!gap && last?.kind === 'list') last.items.at(-1)!.text += '\n' + line
    else if (!gap && last?.kind === 'heading') last.text += '\n' + line
    else out.push({ kind: 'text', text: line })
    gap = false
  }
  return out
}
