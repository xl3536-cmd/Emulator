#!/usr/bin/env node
/** Audit Git candidates, the index, or reachable history without printing secrets. */
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { execFileSync } from 'node:child_process'
import { isIP } from 'node:net'

const project = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
let repository
const git = (...args) => {
  repository ??= execFileSync('git', ['rev-parse', '--show-toplevel'], { cwd: project }).toString().trim()
  return execFileSync('git', args, { cwd: repository, maxBuffer: 256 * 1024 * 1024 })
}

const rules = [
  ['project identifier', /nys[e]rda|p5[-_ ]?2|\bsb[i]r\b|\bp2[c]p-\d+/i],
  ['installation pump label', /Climate[ _]Master[ _]SP\d|Nordic[ _]SP\d|TES[WC][ _]SP\d/i],
  ['installation device instance', /\b0?2270\d{2}\b/],
  ['personal filesystem path', /(?:\b[A-Za-z]:[\\/]|\/(?:home|Users)\/[\w.-]+)/i],
  ['email address', /[\w.+%-]+@[\w.-]+\.[A-Za-z]{2,}/],
  ['private key', /-----BEGIN (?:[A-Z]+ )*PRIVATE KEY-----/],
  ['access credential', /\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|(?:AKIA|ASIA)[A-Z0-9]{16}|sk-[A-Za-z0-9_-]{20,}|xox[baprs]-[A-Za-z0-9-]{10,}|AIza[A-Za-z0-9_-]{30,})\b/],
  ['assigned credential', /["']?(?:password|passwd|api[_-]?key|access[_-]?token|client[_-]?secret|secret[_-]?key)["']?\s*[:=]\s*["'][^"'\r\n]{4,}["']/i],
  ['URL credentials', /[a-z][a-z\d+.-]*:\/\/[^\s/"'<>]+:[^\s/"'<>]+@/i],
  ['MAC address', /\b(?:[a-f\d]{2}[:-]){5}[a-f\d]{2}\b/i],
  ['bearer credential', /\bBearer\s+[A-Za-z\d_.~-]{16,}/i],
]

export function privateFile(name) {
  const parts = name.replaceAll('\\', '/').split('/')
  const base = parts.at(-1)
  return parts.some(p => /^(?:\.git|\.aws|\.ssh|\.venv|venv|node_modules|__pycache__|\.pytest_cache|\.npm-cache|\.validation-deps|dist|build|vendor)$/.test(p)) ||
    (/^\.env(?:\.|$)/.test(base) && !base.endsWith('.example')) ||
    /\.(?:pem|key|p12|pfx|jks|keystore|sqlite3?|db|log|bak|zip|7z|tar|gz|xlsx?|csv|pcap|pcapng|pyc|pyo)$/i.test(base) ||
    /^(?:emulator_config(?:[._-].*)?\.json|emulator_runtime\.json|credentials|id_rsa|id_ed25519|\.npmrc|\.pypirc|\.netrc)$/.test(base) ||
    /(?:^|\/)backend\/(?:tools\/|src\/scheduler\/modes\/.*\.json$|tests\/test_scheduling_startup\.py$)/.test(name) ||
    /(?:^|\/)infra\/(?:emulator\.env|\.node-path\.env)$/.test(name)
}

export function findings(name, data) {
  const result = []
  const add = (line, rule) => result.push({ file: name, line, rule })
  if (privateFile(name)) add(0, 'private/generated file included in Git')
  for (const [rule, pattern] of rules.slice(0, 5)) if (pattern.test(name)) add(0, `filename: ${rule}`)
  if (data.includes(0)) { add(0, 'binary file requires manual review'); return result }
  let text
  try { text = new TextDecoder('utf-8', { fatal: true }).decode(data) }
  catch { add(0, 'non-UTF-8 file requires manual review'); return result }
  text.split(/\r?\n/).forEach((line, index) => {
    for (const [rule, pattern] of rules) if (pattern.test(line)) add(index + 1, rule)
    for (const match of line.matchAll(/(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])/g)) {
      const address = match[0]
      if (isIP(address) === 4 && !['0.0.0.0', '255.255.255.255'].includes(address) && !/^(?:127\.|192\.0\.2\.|198\.51\.100\.|203\.0\.113\.)/.test(address)) add(index + 1, 'non-example IPv4 address')
    }
    for (const match of line.matchAll(/(?<![\w:])(?:[a-f\d]{0,4}:){2,}[a-f\d:.%]*(?![\w:])/gi)) {
      const address = match[0]
      if (isIP(address) === 6 && !['::', '::1'].includes(address) && !/^2001:db8:/i.test(address)) add(index + 1, 'non-example IPv6 address')
    }
    for (const match of line.matchAll(/https?:\/\/([^\s/"'<>`]+)/gi)) {
      try {
        const host = new URL('http:' + '//' + match[1]).hostname
        const allowed = new Set(['localhost', 'test', 'stub', 'mocker', 'schemas.openxmlformats.org', 'github.com', 'registry.npmjs.org', 'opencollective.com', 'tidelift.com'])
        if (!isIP(host.replace(/^\[|\]$/g, '')) && !allowed.has(host) && !/\.(?:example|invalid|test)$/.test(host)) add(index + 1, 'hostname/URL requires review')
      } catch { add(index + 1, 'URL requires review') }
    }
  })
  return result
}

function scanWorking(root) {
  const names = [...new Set(git('ls-files', '--cached', '--others', '--exclude-standard', '-z').toString().split('\0').filter(Boolean))]
  const results = []
  let count = 0
  for (const name of names) {
    const file = path.join(root, name)
    if (!fs.existsSync(file)) continue // Deletions must still be staged before a push.
    const stat = fs.lstatSync(file)
    if (!stat.isFile()) { results.push({ file: name, line: 0, rule: 'symlink/submodule requires review' }); continue }
    count++
    results.push(...findings(name, fs.readFileSync(file)))
  }
  return { results, count }
}

function scanDirectory(root) {
  const results = []
  let count = 0
  function visit(directory) {
    for (const entry of fs.readdirSync(directory, { withFileTypes: true })) {
      const file = path.join(directory, entry.name)
      const name = path.relative(root, file).split(path.sep).join('/')
      if (entry.name === '.git') { results.push({ file: name, line: 0, rule: 'Git metadata requires a separate history audit' }); continue }
      if (entry.isSymbolicLink()) { results.push({ file: name, line: 0, rule: 'symlink requires review' }); continue }
      if (entry.isDirectory()) { visit(file); continue }
      if (!entry.isFile()) { results.push({ file: name, line: 0, rule: 'special file requires review' }); continue }
      count++
      results.push(...findings(name, fs.readFileSync(file)))
    }
  }
  visit(root)
  return { results, count }
}

function scanIndex() {
  const results = []
  const entries = git('ls-files', '--stage', '-z').toString().split('\0').filter(Boolean)
  for (const entry of entries) {
    const [header, name] = entry.split('\t')
    const [mode, hash, stage] = header.split(' ')
    if (!/^100(?:644|755)$/.test(mode) || stage !== '0') {
      results.push({ file: name, line: 0, rule: 'symlink/submodule/unmerged entry requires review' })
      continue
    }
    results.push(...findings(name, git('cat-file', 'blob', hash)))
  }
  return { results, count: entries.length }
}

function scanHistory() {
  const results = []
  const entries = git('rev-list', '--objects', '--all').toString().trim().split('\n').filter(Boolean)
  const hashes = entries.map(line => line.split(' ')[0])
  const types = execFileSync('git', ['cat-file', '--batch-check=%(objecttype)'], { cwd: repository, input: hashes.join('\n') + '\n', maxBuffer: 256 * 1024 * 1024 }).toString().trim().split('\n')
  let count = 0
  entries.forEach((entry, index) => {
    const space = entry.indexOf(' ')
    const hash = space < 0 ? entry : entry.slice(0, space)
    const name = space < 0 ? `[${types[index]} ${hash.slice(0, 10)}]` : entry.slice(space + 1)
    if (!['blob', 'commit', 'tag'].includes(types[index])) return
    count++
    results.push(...findings(name, git('cat-file', types[index], hash)))
  })
  return { results, count }
}

function main() {
  const args = process.argv.slice(2)
  const exporting = args[0] === '--export' && args.length === 2
  const directory = args[0] === '--directory' && args.length === 2
  if (!exporting && !directory && (args.length !== 1 || !['--working-tree', '--staged', '--history'].includes(args[0]))) {
    console.error('Usage: node tools/git_privacy.mjs --working-tree | --staged | --history | --export DIRECTORY | --directory DIRECTORY')
    return 2
  }
  const root = directory ? path.resolve(process.cwd(), args[1]) : git('rev-parse', '--show-toplevel').toString().trim()
  // Run Git commands from its root so sibling files are audited too.
  const { results, count } = directory ? scanDirectory(root) : exporting || args[0] === '--working-tree' ? scanWorking(root) : args[0] === '--staged' ? scanIndex() : scanHistory()
  console.log(`${args[0]}: checked ${count} ${args[0] === '--history' ? 'Git objects' : 'files'}; ${results.length} findings.`)
  const totals = new Map()
  for (const result of results) totals.set(result.rule, (totals.get(result.rule) || 0) + 1)
  for (const [rule, total] of totals) console.log(`  ${rule}: ${total}`)
  // Values and complete source lines are deliberately never printed.
  if (args[0] !== '--history') for (const result of results) console.log(`  ${result.file}:${result.line}: ${result.rule}`)
  else if (results.length) console.log('History contains flagged data. A clean working tree does not make this history safe to publish.')
  if (results.length) return 1
  if (exporting) {
    const destination = path.resolve(process.cwd(), args[1])
    // Snapshot and rescan the exact bytes to export, then create a new folder.
    const entries = []
    for (const name of [...new Set(git('ls-files', '--cached', '--others', '--exclude-standard', '-z').toString().split('\0').filter(Boolean))]) {
      const source = path.join(root, name)
      if (!fs.existsSync(source)) continue
      const stat = fs.lstatSync(source)
      if (!stat.isFile()) throw new Error('Export contains a symlink/submodule')
      const data = fs.readFileSync(source)
      if (findings(name, data).length) throw new Error('Source changed during export; rerun the audit')
      entries.push({ name, data, mode: stat.mode })
    }
    fs.mkdirSync(destination) // Refuse to overwrite any existing folder.
    for (const { name, data, mode } of entries) {
      const target = path.resolve(destination, name)
      if (!target.startsWith(destination + path.sep)) throw new Error('Unsafe export path')
      fs.mkdirSync(path.dirname(target), { recursive: true })
      fs.writeFileSync(target, data, { flag: 'wx', mode })
      if (!fs.readFileSync(target).equals(data)) throw new Error('Export verification failed')
    }
    console.log(`Exported ${entries.length} audited files without Git history.`)
  }
  return 0
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  try { process.exitCode = main() }
  catch (error) { console.error(`Audit could not complete: ${error.message}`); process.exitCode = 2 }
}
