// Run after docker build. No real tokens, live models, hosted services or MCP tool calls.
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { randomBytes } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import { setTimeout as sleep } from 'node:timers/promises'
import { chromium } from '@playwright/test'

const image = process.argv[2] || 'research-web:local'
const token = randomBytes(32).toString('hex')
function docker(args) {
  return execFileSync('docker', args, {
    encoding: 'utf8',
    env: { ...process.env, APP_ACCESS_TOKEN: token },
  }).trim()
}
const check = `
import asyncio, os, subprocess
from research.firecrawl import firecrawl
assert os.getuid() != 0
for binary in ('node', 'npm', 'npx'):
    subprocess.run([binary, '--version'], check=True)
async def check():
    async with firecrawl('offline-placeholder', timeout=15):
        print('MCP initialized with search and scrape; no tool invoked.')
asyncio.run(check())`
console.log(
  docker(['run', '--rm', '--pull', 'never', '--network', 'none', image, 'python', '-c', check]),
)
const id = docker([
  'run',
  '--rm',
  '--pull',
  'never',
  '-d',
  '-p',
  '127.0.0.1::9123',
  '-e',
  'PORT=9123',
  '-e',
  'APP_ACCESS_TOKEN',
  '-e',
  'WEB_ARCHIVE_DIR=/app/runs/check',
  image,
])
let browser
try {
  const url = 'http://' + docker(['port', id, '9123/tcp'])
  for (let n = 0; n < 60; n++) {
    if (
      await fetch(url + '/health')
        .then((r) => r.ok)
        .catch(() => false)
    )
      break
    await sleep(500)
  }
  assert.equal((await fetch(url + '/health')).status, 200)
  assert.equal((await fetch(url + '/api/config')).status, 401)
  assert.equal((await fetch(url + '/api/local-demo', { method: 'POST' })).status, 404)
  assert.equal((await fetch(url + '/.env')).status, 404)
  browser = await chromium.launch({ executablePath: process.env.CHROME_PATH })
  const page = await browser.newPage()
  const issues = []
  page.on('pageerror', () => issues.push('browser error'))
  page.on('request', (req) => {
    if (!req.url().startsWith(url + '/') || req.url().includes(token)) issues.push('unexpected request')
  })
  const button = (name) => page.getByRole('button', { name, exact: true })
  await page.goto(url)
  await page.getByLabel('Access token').fill(token)
  await button('Continue').click()
  await button('Offline demo').waitFor()
  await button('Start research').click()
  await button('Approve plan').click()
  await page.getByRole('heading', { name: 'Research report' }).waitFor()
  const download = page.waitForEvent('download')
  await button('Markdown').click()
  const file = await download
  const markdown = await readFile(await file.path(), 'utf8')
  assert.match(markdown, /Offline demo/)
  assert.match(markdown, /## Sources/)
  const jobId = file.suggestedFilename().match(/^research-([0-9a-f]{32})\.md$/)[1]
  const archived = docker(['exec', id, 'cat', `/app/runs/check/${jobId}/report.md`])
  assert.equal(archived, markdown.trim())
  assert(!docker(['exec', id, 'cat', `/app/runs/check/${jobId}/events.jsonl`]).includes(token))
  await page.reload()
  await page.getByLabel('Access token').waitFor()
  assert.deepEqual(await page.evaluate(() => [localStorage.length, sessionStorage.length]), [0, 0])
  assert(!docker(['logs', id]).includes(token))
  assert.deepEqual(issues, [])
  console.log('Passed: PORT, health, authentication, production assets, demo, archive and download.')
} finally {
  try {
    await browser?.close()
  } finally {
    docker(['stop', '-t', '8', id])
  }
}
