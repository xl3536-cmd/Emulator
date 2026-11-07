import assert from 'node:assert/strict'
import test from 'node:test'
import { coerceDraftValue, mergeValveDrafts } from './configEditing.js'

test('bulk ID renames and swaps replace the original rows and preserve other profiles', () => {
  const originals = [{ id: 'CV1', name: 'A' }, { id: 'CV2', name: 'B' }]
  const ov = { id: 'OV1', name: 'Keep' }
  const changed = [{ id: 'CV2', name: 'Renamed A' }, { id: 'CV1', name: 'Renamed B' }]
  assert.deepEqual(mergeValveDrafts([originals[0], ov, originals[1]], originals, changed), [changed[0], ov, changed[1]])
})

test('decimal and hexadecimal fields save as numbers and blank nullable addresses remain unset', () => {
  assert.deepEqual(
    coerceDraftValue({ address: '0x20', channel: '3', unset: '' }, { address: 32, channel: 1, unset: null }),
    { address: 32, channel: 3, unset: null },
  )
})

test('invalid or empty numeric entries fail instead of silently reverting', () => {
  for (const value of ['0x20garbage', 'Infinity', '', 'not a number']) {
    assert.throws(() => coerceDraftValue({ address: value }, { address: 32 }), /address: enter a valid number/)
  }
})
