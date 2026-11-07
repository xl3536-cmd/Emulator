// Draft inputs remain strings until an explicit Update. Reject invalid numbers
// instead of silently replacing the operator's entry with the previous value.
export function coerceDraftValue(draft, template, path = 'Configuration') {
  if (draft === undefined) return template
  if (Array.isArray(template)) {
    return draft.map((item, index) => coerceDraftValue(item, template[index] ?? template[0], `${path}[${index + 1}]`))
  }
  if (template && typeof template === 'object') {
    return Object.fromEntries(Object.keys(template).map((key) => [
      key, coerceDraftValue(draft?.[key], template[key], `${path}.${key}`),
    ]))
  }
  if (typeof template === 'number' || template === null) {
    const text = String(draft ?? '').trim()
    if (!text && template === null) return null
    const value = text ? Number(text) : NaN
    if (!Number.isFinite(value)) throw new Error(`${path}: enter a valid number (decimal or 0x hexadecimal).`)
    return value
  }
  if (typeof template === 'boolean') return Boolean(draft)
  return draft ?? template
}

export function mergeValveDrafts(allValves, originalValves, nextValves) {
  // Match by the original ID, so renaming a valve (including swapping IDs)
  // cannot silently discard a bulk edit or overwrite another row.
  const replacements = new Map(originalValves.map((valve, index) => [valve.id, nextValves[index]]))
  return allValves.map((valve) => replacements.get(valve.id) ?? valve)
}
