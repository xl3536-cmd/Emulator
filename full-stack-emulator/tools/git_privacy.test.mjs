import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { spawnSync, execFileSync } from 'node:child_process'
import { findings, privateFile } from './git_privacy.mjs'

const scan = (value, name = 'example.txt') => findings(name, Buffer.from(value)).map(item => item.rule)

test('detects project and installation names in content and filenames', () => {
  const project = ['nys', 'erda'].join('')
  assert.ok(scan(project).includes('project identifier'))
  assert.ok(scan('', project + '.txt').includes('filename: project identifier'))
  assert.ok(scan(['Climate', 'Master', 'SP0'].join('_')).includes('installation pump label'))
  assert.deepEqual(scan('Arctic ClimateMaster Grundfos Nordic'), [])
})

test('detects IPv4 and IPv6 while allowing loopback and documentation ranges', () => {
  assert.ok(scan([10, 23, 45, 67].join('.')).includes('non-example IPv4 address'))
  assert.ok(scan(['fd12', '3456', '', '1'].join(':')).includes('non-example IPv6 address'))
  assert.deepEqual(scan('127.0.0.1 192.0.2.1 198.51.100.2 203.0.113.3 ::1 :: 2001:db8::2 0.0.0.0 255.255.255.255'), [])
})

test('detects credentials and personal details without needing real secrets', () => {
  assert.ok(scan('password' + ' = ' + JSON.stringify('synthetic-value')).includes('assigned credential'))
  assert.ok(scan(['ghp', 'a'.repeat(24)].join('_')).includes('access credential'))
  assert.ok(scan(['-----BEGIN', 'PRIVATE KEY-----'].join(' ')).includes('private key'))
  assert.ok(scan('user' + '@' + 'example.com').includes('email address'))
  assert.ok(scan(['https:', '', 'user:synthetic-value' + '@' + 'example.invalid'].join('/')).includes('URL credentials'))
  assert.ok(scan(['C:', 'Users', 'person', 'file'].join('\\')).includes('personal filesystem path'))
  assert.ok(scan(Array(6).fill('ab').join(':')).includes('MAC address'))
})

test('flags overlooked private files, binary files and invalid encoding', () => {
  for (const name of ['.env', '.env.production', 'local.csv', 'config.sqlite', 'id_rsa', 'backend/emulator_config.json', 'node_modules/pkg/index.js', 'backend/src/scheduler/modes/local.json', 'backend/tools/local.py']) assert.ok(privateFile(name), name)
  assert.equal(privateFile('backend/.env.example'), false)
  assert.equal(privateFile('backend/grundfos_engine/config.json'), false)
  assert.ok(findings('unknown.dat', Buffer.from([0, 1, 2])).some(item => item.rule.includes('binary')))
  assert.ok(findings('unknown.txt', Buffer.from([255])).some(item => item.rule.includes('UTF-8')))
})

test('reports unrecognized hosts and preserves only reviewed public URLs', () => {
  assert.ok(scan('https:' + '//internal-machine/config').includes('hostname/URL requires review'))
  assert.deepEqual(scan('https://registry.npmjs.org/react http://localhost:8000 https://example.test'), [])
})

test('audits repository siblings, staged bytes, deleted history and exact export contents', () => {
  const temporary = fs.mkdtempSync(path.join(os.tmpdir(), 'emulator-privacy-test-'))
  try {
    const repo = path.join(temporary, 'repository')
    const toolDir = path.join(repo, 'full-stack-emulator', 'tools')
    fs.mkdirSync(toolDir, { recursive: true })
    const script = path.join(toolDir, 'git_privacy.mjs')
    fs.copyFileSync(fileURLToPath(new URL('./git_privacy.mjs', import.meta.url)), script)
    const runGit = (...args) => execFileSync('git', args, { cwd: repo, stdio: 'pipe' })
    const audit = (...args) => spawnSync(process.execPath, [script, ...args], { cwd: repo, encoding: 'utf8' })
    runGit('init')
    runGit('config', 'user.name', 'Privacy Test')
    runGit('config', 'user.email', 'test' + '@' + 'example.invalid')
    fs.writeFileSync(path.join(repo, '.gitignore'), '.env\n')
    fs.writeFileSync(path.join(repo, '.env'), 'private local data')
    fs.writeFileSync(path.join(repo, 'safe.txt'), 'Generic source\n')
    const bad = path.join(repo, 'sibling.txt')
    fs.writeFileSync(bad, [10, 23, 45, 67].join('.'))
    assert.equal(audit('--working-tree').status, 1, 'sibling outside the project must be scanned')
    runGit('add', '.')
    fs.writeFileSync(bad, 'Locally cleaned, still staged with old content')
    assert.equal(audit('--working-tree').status, 0)
    assert.equal(audit('--staged').status, 1, 'index must be read rather than working bytes')
    runGit('commit', '-m', 'Synthetic fixture')
    fs.unlinkSync(bad)
    runGit('add', '-u')
    runGit('commit', '-m', 'Remove fixture')
    assert.equal(audit('--staged').status, 0)
    const history = audit('--history')
    assert.equal(history.status, 1)
    assert.match(history.stdout, /non-example IPv4 address/)
    assert.ok(!history.stdout.includes([10, 23, 45, 67].join('.')), 'secret values must not be echoed')
    const destination = path.join(temporary, 'export')
    const exported = audit('--export', destination)
    assert.equal(exported.status, 0, exported.stderr + exported.stdout)
    assert.equal(fs.existsSync(path.join(destination, '.git')), false)
    assert.equal(fs.existsSync(path.join(destination, '.env')), false)
    assert.equal(fs.readFileSync(path.join(destination, 'safe.txt'), 'utf8'), 'Generic source\n')
    assert.equal(audit('--directory', destination).status, 0)
    assert.notEqual(audit('--export', destination).status, 0, 'existing exports must never be overwritten')
  } finally {
    const resolved = path.resolve(temporary)
    if (path.dirname(resolved) !== path.resolve(os.tmpdir()) || !path.basename(resolved).startsWith('emulator-privacy-test-')) throw new Error('Unsafe temporary cleanup path')
    fs.rmSync(resolved, { recursive: true, force: true })
  }
})
