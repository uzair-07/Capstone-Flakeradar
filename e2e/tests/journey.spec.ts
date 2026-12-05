import { expect, test, type APIRequestContext } from '@playwright/test'

// The main user journey: sign up, create a project and a CI token, upload CI history,
// find the flaky test, quarantine it, and check CI sees the quarantine.

const email = `e2e-${Date.now()}@example.com`
const password = 'end-to-end-password'

function report(results: Record<string, 'passed' | 'failed'>, timestamp: string): string {
  const cases = Object.entries(results)
    .map(([name, status]) => {
      const body = status === 'failed' ? '<failure message="boom"/>' : ''
      return `<testcase classname="tests.test_checkout" name="${name}" time="0.1">${body}</testcase>`
    })
    .join('')
  return `<testsuite name="e2e" timestamp="${timestamp}">${cases}</testsuite>`
}

async function uploadHistory(request: APIRequestContext, slug: string, token: string) {
  // 12 commits; every third commit fails first and passes on the re-run.
  let hour = 0
  for (let commit = 0; commit < 12; commit++) {
    const attempts = commit % 3 === 0 ? 2 : 1
    for (let attempt = 1; attempt <= attempts; attempt++) {
      const flaky = commit % 3 === 0 && attempt === 1 ? 'failed' : 'passed'
      const timestamp = `2026-11-${String(10 + Math.floor(hour / 24)).padStart(2, '0')}T${String(hour % 24).padStart(2, '0')}:00:00`
      const response = await request.post(`/api/v1/projects/${slug}/uploads`, {
        headers: { Authorization: `Bearer ${token}` },
        multipart: {
          file: {
            name: 'report.xml',
            mimeType: 'application/xml',
            buffer: Buffer.from(report({ test_flaky_payment: flaky, test_total: 'passed' }, timestamp)),
          },
          commit_sha: `commit${commit}`,
          branch: 'main',
          attempt: String(attempt),
        },
      })
      expect(response.status()).toBe(202)
      hour++
    }
  }
}

test('sign up, find a flaky test and quarantine it', async ({ page, request }) => {
  // Sign up
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Log in to FlakeRadar' })).toBeVisible()
  await page.getByRole('button', { name: 'Create an account' }).click()
  await page.getByLabel('Email').fill(email)
  await page.getByLabel('Password').fill(password)
  await page.getByRole('button', { name: 'Create account' }).click()

  // First project
  await expect(page.getByText('Create your first project')).toBeVisible()
  await page.getByLabel('Project name').fill('E2E shop')
  await page.getByRole('button', { name: 'Create project' }).click()

  // CI token (shown once)
  await expect(page.getByRole('heading', { name: 'Settings' })).toBeVisible()
  await page.getByRole('button', { name: 'Create token' }).click()
  const token = (await page.locator('.token-value').textContent())?.trim() ?? ''
  expect(token).toMatch(/^fr_[0-9a-f]{8}_/)

  // CI uploads 16 reports; the worker processes and scores them in the background
  await uploadHistory(request, 'e2e-shop', token)
  await expect
    .poll(
      async () => {
        const res = await page.request.get('/api/v1/projects/e2e-shop/runs?limit=50')
        return res.ok() ? (await res.json()).items.length : -1
      },
      { timeout: 60_000, message: 'all 16 uploads processed' },
    )
    .toBe(16)
  const overview = await page.request.get('/api/v1/projects/e2e-shop/quarantine')
  expect((await overview.json()).suggestions.length).toBe(1)

  // Runs page
  await page.getByRole('link', { name: 'Runs' }).click()
  await expect(page.locator('table.runs tbody tr')).toHaveCount(16)

  // Tests page: the flaky test is ranked first, with its reason
  await page.getByRole('link', { name: 'Tests', exact: true }).click()
  const firstRow = page.locator('table.tests tbody tr').first()
  await expect(firstRow).toContainText('test_flaky_payment')
  await expect(firstRow).toContainText('flaky')
  await expect(firstRow).toContainText('Passed and failed on the same commit 4 times')

  // Quarantine it from the test page
  await firstRow.getByRole('link', { name: 'test_flaky_payment' }).click()
  await page.getByRole('button', { name: 'Quarantine this test' }).click()
  await expect(page.getByRole('button', { name: 'Release from quarantine' })).toBeVisible()

  // CI sees it in quarantine.json
  const ci = await request.get('/api/v1/projects/e2e-shop/quarantine.json', {
    headers: { Authorization: `Bearer ${token}` },
  })
  expect(ci.ok()).toBeTruthy()
  const quarantine = await ci.json()
  expect(quarantine.tests.map((t: { name: string }) => t.name)).toEqual(['test_flaky_payment'])

  // Quarantine page lists it
  await page.getByRole('link', { name: 'Quarantine', exact: true }).click()
  await expect(page.getByRole('heading', { name: /In quarantine/ })).toBeVisible()
  await expect(page.locator('table').last()).toContainText('test_flaky_payment')

  // Log out
  await page.getByRole('button', { name: 'Log out' }).click()
  await expect(page.getByRole('heading', { name: 'Log in to FlakeRadar' })).toBeVisible()
})

test('a wrong password is rejected with a clear message', async ({ page }) => {
  await page.goto('/')
  await page.getByLabel('Email').fill('nobody@example.com')
  await page.getByLabel('Password').fill('wrong-password-123')
  await page.getByRole('button', { name: 'Log in' }).click()
  await expect(page.getByRole('alert')).toHaveText('Email or password is incorrect.')
})
