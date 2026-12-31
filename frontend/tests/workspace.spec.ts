import { test, expect } from '@playwright/test'
import type { Page } from '@playwright/test'
import { readFile } from 'node:fs/promises'

const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
async function start(page: Page) {
  await button(page, 'Start research').click()
  await expect(page.getByRole('status')).toHaveText('Awaiting approval')
}

test.beforeEach(async ({ page }) => {
  await page.goto('/')
  await expect(button(page, 'Offline demo')).toBeVisible()
})

test('review edits, run real engine, inspect activity and download cited Markdown', async ({ page }) => {
  const urls: string[] = []
  page.on('request', (req) => urls.push(req.url()))
  await start(page)
  await button(page, 'Edit').click()
  const plan = page.getByRole('textbox', { name: 'Edit research plan' })
  await plan.fill('Conduct interviews over five weeks')
  await button(page, 'Save changes').click()
  await expect(page.getByRole('alert')).toContainText('shorter plan')
  await plan.fill('Review city canopy maps from **published studies**.')
  await button(page, 'Save changes').click()
  await expect(page.locator('.review strong')).toHaveText('published studies')
  await button(page, 'Approve plan').click()
  await expect(page.getByRole('status')).toHaveText('Researching')
  await expect(page.getByText('Mapping tree cover', { exact: true }).first()).toBeVisible()
  await expect(page.getByRole('status')).toHaveText('Completed')
  await expect(page.locator('.report')).toContainText('Offline demo')
  await expect(page.locator('.report a')).toHaveCount(2)
  await expect(page.locator('.report a').first()).toHaveAttribute('rel', /noopener noreferrer/)
  await expect(page.locator('.tasks')).toContainText('2 of 2 complete')
  await page.getByText('Session summary').click()
  await expect(page.locator('.stats')).toContainText('No token usage reported.')
  await expect(page.locator('.stats')).toContainText('Cache hits / misses')
  await button(page, 'Show all activity').click()
  await expect(page.locator('.timeline')).toContainText('Follow-up · round 1')
  const download = page.waitForEvent('download')
  await button(page, 'Markdown').click()
  const file = await download
  expect(file.suggestedFilename()).toMatch(/^research-[0-9a-f]{32}\.md$/)
  expect(await readFile(await file.path(), 'utf8')).toContain('## Sources')
  expect(urls.every((url) => new URL(url).origin === 'http://127.0.0.1:5173')).toBe(true)
  expect(urls.some((url) => url.includes('token='))).toBe(false)
  expect(await page.evaluate(() => [localStorage.length, sessionStorage.length])).toEqual([0, 0])
  await button(page, 'New research').click()
  await button(page, 'History').click()
  await page.locator('.history-row').first().click()
  await expect(page.locator('.report')).toContainText('Sources')
})

test('mobile layout, untrusted Markdown, reject and cancel without a report', async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 800 })
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await button(page, 'How do green roofs cool buildings?').click()
  await expect(page.getByRole('textbox', { name: 'Research question' })).toHaveValue(/green roofs/)
  await expect
    .poll(() => page.evaluate(() => document.documentElement.scrollWidth))
    .toBeLessThanOrEqual(360)
  await start(page)
  await button(page, 'Edit').click()
  await page
    .getByLabel('Edit research plan')
    .fill('Review <b>roofs</b> from [local](/relative) and [source](https://example.org).')
  await button(page, 'Save changes').click()
  await expect(page.locator('.review a')).toHaveCount(1)
  await expect(page.locator('.review b')).toHaveCount(0)
  await button(page, 'Reject plan').click()
  await expect(page.getByRole('status')).toHaveText('Rejected')
  await button(page, 'New research').click()
  await start(page)
  await button(page, 'Approve plan').click()
  await expect(page.locator('.tasks')).toBeVisible()
  await button(page, 'Cancel session').click()
  await expect(page.getByRole('status')).toHaveText('Cancelled')
  await expect(button(page, 'Markdown')).toHaveCount(0)
})

test('limits are editable and an exhausted budget produces a marked partial result', async ({
  page,
}) => {
  await button(page, 'Research limits').click()
  await page.getByLabel('Model calls').fill('6')
  await start(page)
  await button(page, 'Approve plan').click()
  await expect(page.getByRole('status')).toHaveText('Partial report')
  await expect(page.locator('.report')).toContainText('Incomplete coverage')
  await expect(page.locator('.activity > .counts')).toContainText('6 / 6')
})

test('keyboard and timeout feedback after a very short session', async ({ page }) => {
  await button(page, 'Research limits').click()
  await page.getByLabel('Session time (s)').fill('1')
  await page.getByLabel('Research question').press('Control+Enter')
  await expect(page.getByRole('status')).toHaveText('Failed')
  await expect(page.getByText(/timed out|time limit/).first()).toBeVisible()
  await expect(button(page, 'Markdown')).toHaveCount(0)
})
