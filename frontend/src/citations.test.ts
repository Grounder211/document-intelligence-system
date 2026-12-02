import { describe, expect, it } from 'vitest'
import { formatBytes, splitAnswer } from './citations'

describe('splitAnswer', () => {
  it('splits text and citation markers in order', () => {
    expect(splitAnswer('Total is 100 [1] and due 5 May [2][3].')).toEqual([
      { type: 'text', value: 'Total is 100 ' }, { type: 'ref', n: 1 },
      { type: 'text', value: ' and due 5 May ' }, { type: 'ref', n: 2 }, { type: 'ref', n: 3 },
      { type: 'text', value: '.' },
    ])
  })
  it('returns plain text unchanged and ignores non-numeric brackets', () => {
    expect(splitAnswer('No cites [a] here')).toEqual([{ type: 'text', value: 'No cites [a] here' }])
    expect(splitAnswer('')).toEqual([])
  })
})

describe('formatBytes', () => {
  it('formats sizes', () => {
    expect(formatBytes(512)).toBe('512 B')
    expect(formatBytes(2048)).toBe('2.0 KB')
    expect(formatBytes(5 * 1024 * 1024)).toBe('5.0 MB')
  })
})
