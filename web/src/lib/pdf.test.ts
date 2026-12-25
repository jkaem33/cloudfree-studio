// @vitest-environment jsdom
import { expect, it } from 'vitest'
import { hasHugePicture } from './pdf'

const pdf = (dict: string) => new TextEncoder().encode(`%PDF-1.4\n4 0 obj << /Width 90000 /Height 90000 >> endobj\n5 0 obj\n<< /Type /XObject ${dict} >>\nstream\n/Width 90000 endstream endobj`).buffer as ArrayBuffer

it('finds a picture that pdf.js leaves out', () => {
  expect(hasHugePicture(pdf('/Subtype /Image /Width 14000 /Height 14000'))).toBe(true)
  expect(hasHugePicture(pdf('/Height 30000/Width 30000/Subtype/Image'))).toBe(true)
  // an A3 page scanned at 600 dpi is drawn, and what is no picture does not count
  expect(hasHugePicture(pdf('/Subtype /Image /Width 7016 /Height 9921'))).toBe(false)
  expect(hasHugePicture(pdf('/Subtype /Form'))).toBe(false)
})
