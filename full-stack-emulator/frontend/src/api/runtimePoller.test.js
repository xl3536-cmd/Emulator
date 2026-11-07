import test from 'node:test'
import assert from 'node:assert/strict'
import { createRuntimePoller } from './runtimePoller.js'

const turn = () => new Promise((resolve) => setImmediate(resolve))
function setup(request, options = {}) {
  const data = [], errors = []
  const poller = createRuntimePoller({ request, onData: (value) => data.push(value), onError: (error) => errors.push(error.message), ...options })
  return { poller, data, errors }
}

test('refresh during an in-flight snapshot discards the old response and serializes the new request', async () => {
  const pending = []
  const { poller, data } = setup(() => new Promise((resolve) => pending.push(resolve)))
  const first = poller.refresh()
  const second = poller.refresh()
  assert.equal(pending.length, 1)
  assert.equal(first, second)
  pending[0]({ version: 'before edit' })
  await turn()
  assert.deepEqual(data, [])
  assert.equal(pending.length, 2)
  pending[1]({ version: 'after edit' })
  await second
  assert.deepEqual(data, [{ version: 'after edit' }])
  poller.dispose()
})

test('a failed poll reports failure and a later poll can recover', async () => {
  let count = 0
  const { poller, data, errors } = setup(async () => {
    if (!count++) throw new Error('connection lost')
    return { value: 0 }
  })
  await poller.refresh()
  assert.deepEqual(errors, ['connection lost'])
  await poller.refresh()
  assert.deepEqual(data, [{ value: 0 }])
  poller.dispose()
})

test('disposing cancels a request and suppresses late data and errors', async () => {
  let finish, signal
  const { poller, data, errors } = setup((current) => { signal = current; return new Promise((resolve) => { finish = resolve }) })
  const result = poller.refresh()
  poller.dispose()
  assert.equal(signal.aborted, true)
  finish('late response')
  await result
  assert.deepEqual(data, [])
  assert.deepEqual(errors, [])
})

test('a stuck fetch is aborted and marked as timed out', async () => {
  const { poller, errors } = setup((signal) => new Promise((resolve, reject) => signal.addEventListener('abort', () => reject(Object.assign(new Error(), { name: 'AbortError' })))), { timeoutMs: 5 })
  await poller.refresh()
  assert.deepEqual(errors, ['Runtime request timed out'])
  poller.dispose()
})
