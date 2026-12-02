export type Segment = { type: 'text'; value: string } | { type: 'ref'; n: number }

/** Split an answer into text and [n] citation markers so markers can be rendered as clickable buttons. */
export function splitAnswer(answer: string): Segment[] {
  const out: Segment[] = []
  let last = 0
  for (const m of answer.matchAll(/\[(\d+)\]/g)) {
    const i = m.index ?? 0
    if (i > last) out.push({ type: 'text', value: answer.slice(last, i) })
    out.push({ type: 'ref', n: Number(m[1]) })
    last = i + m[0].length
  }
  if (last < answer.length) out.push({ type: 'text', value: answer.slice(last) })
  return out
}

export function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${(n / 1024 / 1024).toFixed(1)} MB`
}
