import test from 'node:test'
import assert from 'node:assert/strict'
import { readScheduleFile, YAML_MAX_BYTES, CSV_MAX_BYTES } from './readScheduleFile.js'

test('selected filename and UTF-8 procedure text stay together without changing contents', async () => {
  const text = 'name: "Example unit \u21cc Heat Pump"\nsteps: []\n'
  const file = new File([text], 'procedure__077dcd0e.YAML')
  assert.deepEqual(await readScheduleFile(file, '.yaml,.yml'), { name: file.name, text })
})

test('CSV retains quoted cells and original line endings', async () => {
  const text = 'Timestamp,Mode\r\n2026-10-26 08:05:32,"A, B"\r\n'
  assert.deepEqual(await readScheduleFile(new File([text], 'recording.csv'), '.csv'), { name: 'recording.csv', text })
})

test('selecting an edited file with the same name loads its new contents', async () => {
  const first = await readScheduleFile(new File(['first'], 'same.yaml'), '.yaml,.yml')
  const second = await readScheduleFile(new File(['second'], 'same.yaml'), '.yaml,.yml')
  assert.equal(first.name, second.name)
  assert.equal(second.text, 'second')
})

test('empty and wrong-format selections fail with the selected filename', async () => {
  await assert.rejects(readScheduleFile(new File(['   \n'], 'empty.yaml'), '.yaml,.yml'), /empty\.yaml.*empty/)
  await assert.rejects(readScheduleFile(new File(['data'], 'wrong.txt'), '.csv'), /wrong\.txt.*\.csv/)
})

test('oversized selections are refused before reading data with limits for each file type', async () => {
  for (const [name, accept, maximum] of [['large.yaml', '.yaml,.yml', YAML_MAX_BYTES], ['large.csv', '.csv', CSV_MAX_BYTES]]) {
    let read = false
    const file = { name, size: maximum + 1, text: async () => { read = true; return 'data' } }
    await assert.rejects(readScheduleFile(file, accept), /maximum file size/)
    assert.equal(read, false)
  }
})

test('file read failures propagate instead of reporting a successful upload', async () => {
  const file = { name: 'unavailable.csv', size: 10, text: async () => { throw new Error('Read failed') } }
  await assert.rejects(readScheduleFile(file, '.csv'), /Read failed/)
})
