import { chromium } from 'playwright';
import { createServer } from 'vite';
import { fileURLToPath } from 'url';
import { dirname, resolve } from 'path';
import fs from 'fs';
import { FINAL_RESULT_FIXTURE, PARTLY_UNPRICED_FIXTURE, ERROR_FIXTURE } from './fixtures.mjs';

const __filename = fileURLToPath(import.meta.url);
const __dirname = dirname(__filename);
const frontendDir = resolve(__dirname, '..');
const screenshotsDir = resolve(__dirname, 'screenshots');

if (!fs.existsSync(screenshotsDir)) {
  fs.mkdirSync(screenshotsDir, { recursive: true });
}

async function run() {
  console.log('Starting Vite server for visual verification...');
  const server = await createServer({
    root: frontendDir,
    server: { port: 5199, strictPort: true },
    logLevel: 'error',
  });
  await server.listen();
  const port = server.config.server.port;
  const baseUrl = `http://localhost:${port}`;
  console.log(`Vite running at ${baseUrl}`);

  const browser = await chromium.launch({ headless: true });

  const viewports = [
    { name: '1440', width: 1440, height: 900 },
    { name: '390', width: 390, height: 844 },
  ];

  try {
    // 1. Empty State
    console.log('Capturing: Empty State...');
    for (const vp of viewports) {
      const page = await browser.newPage({ viewport: { width: vp.width, height: vp.height } });
      await page.goto(baseUrl, { waitUntil: 'networkidle' });
      const path = resolve(screenshotsDir, `empty-state-${vp.name}.png`);
      await page.screenshot({ path, fullPage: true });
      console.log(`Saved: ${path}`);
      await page.close();
    }

    // 2. Running State
    console.log('Capturing: Running State...');
    for (const vp of viewports) {
      const page = await browser.newPage({ viewport: { width: vp.width, height: vp.height } });
      await page.route('**/api/plan', async (route) => {
        const sseBody =
          `event: tool_start\ndata: ${JSON.stringify({ step: 1, tool: 'get_weather', args: { city: 'Paris' } })}\n\n` +
          `event: tool_start\ndata: ${JSON.stringify({ step: 2, tool: 'search_places', args: { city: 'Paris', query: 'art' } })}\n\n`;
        await route.fulfill({
          status: 200,
          headers: { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache' },
          body: sseBody,
        });
      });

      await page.goto(baseUrl, { waitUntil: 'networkidle' });
      await page.fill('#origin', 'New York');
      await page.fill('#destination', 'Paris');
      await page.fill('#start_date', '2027-06-01');
      await page.fill('#end_date', '2027-06-05');
      await page.fill('#budget', '2500');
      await page.click('button[type="submit"]');

      await page.waitForSelector('.tool-progress-panel', { timeout: 7000 });
      await page.waitForTimeout(500); // let rendering settle
      const path = resolve(screenshotsDir, `running-state-${vp.name}.png`);
      await page.screenshot({ path, fullPage: true });
      console.log(`Saved: ${path}`);
      await page.close();
    }

    // 3. Final Result State
    console.log('Capturing: Final Result State...');
    for (const vp of viewports) {
      const page = await browser.newPage({ viewport: { width: vp.width, height: vp.height } });
      await page.route('**/api/plan', async (route) => {
        const payload = {
          itinerary: FINAL_RESULT_FIXTURE.itinerary,
          summary: FINAL_RESULT_FIXTURE.summary,
          verdict: FINAL_RESULT_FIXTURE.verdict,
          trip_id: FINAL_RESULT_FIXTURE.trip_id,
        };
        const sseBody =
          `event: tool_start\ndata: ${JSON.stringify({ step: 1, tool: 'submit_itinerary', args: {} })}\n\n` +
          `event: tool_end\ndata: ${JSON.stringify({ step: 1, tool: 'submit_itinerary', result: { ok: true } })}\n\n` +
          `event: final\ndata: ${JSON.stringify(payload)}\n\n`;
        await route.fulfill({
          status: 200,
          headers: { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache' },
          body: sseBody,
        });
      });

      await page.goto(baseUrl, { waitUntil: 'networkidle' });
      await page.fill('#origin', 'New York');
      await page.fill('#destination', 'Paris');
      await page.fill('#start_date', '2027-06-01');
      await page.fill('#end_date', '2027-06-05');
      await page.fill('#budget', '2500');
      await page.click('button[type="submit"]');

      await page.waitForSelector('.itinerary-view', { timeout: 7000 });
      await page.waitForTimeout(500);
      const path = resolve(screenshotsDir, `final-result-${vp.name}.png`);
      await page.screenshot({ path, fullPage: true });
      console.log(`Saved: ${path}`);
      await page.close();
    }

    // 4. Partly-Unpriced Result State
    console.log('Capturing: Partly-Unpriced State...');
    for (const vp of viewports) {
      const page = await browser.newPage({ viewport: { width: vp.width, height: vp.height } });
      await page.route('**/api/plan', async (route) => {
        const payload = {
          itinerary: PARTLY_UNPRICED_FIXTURE.itinerary,
          summary: PARTLY_UNPRICED_FIXTURE.summary,
          verdict: PARTLY_UNPRICED_FIXTURE.verdict,
          trip_id: PARTLY_UNPRICED_FIXTURE.trip_id,
        };
        const sseBody =
          `event: tool_start\ndata: ${JSON.stringify({ step: 1, tool: 'submit_itinerary', args: {} })}\n\n` +
          `event: tool_end\ndata: ${JSON.stringify({ step: 1, tool: 'submit_itinerary', result: { ok: true } })}\n\n` +
          `event: final\ndata: ${JSON.stringify(payload)}\n\n`;
        await route.fulfill({
          status: 200,
          headers: { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache' },
          body: sseBody,
        });
      });

      await page.goto(baseUrl, { waitUntil: 'networkidle' });
      await page.fill('#origin', 'Seattle');
      await page.fill('#destination', 'Tokyo');
      await page.fill('#start_date', '2027-07-10');
      await page.fill('#end_date', '2027-07-14');
      await page.fill('#budget', '3000');
      await page.click('button[type="submit"]');

      await page.waitForSelector('.unpriced-card', { timeout: 7000 });
      await page.waitForTimeout(500);
      const path = resolve(screenshotsDir, `partly-unpriced-${vp.name}.png`);
      await page.screenshot({ path, fullPage: true });
      console.log(`Saved: ${path}`);
      await page.close();
    }

    // 5. Error State
    console.log('Capturing: Error State...');
    for (const vp of viewports) {
      const page = await browser.newPage({ viewport: { width: vp.width, height: vp.height } });
      await page.route('**/api/plan', async (route) => {
        const sseBody = `event: error\ndata: ${JSON.stringify(ERROR_FIXTURE)}\n\n`;
        await route.fulfill({
          status: 200,
          headers: { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache' },
          body: sseBody,
        });
      });

      await page.goto(baseUrl, { waitUntil: 'networkidle' });
      await page.fill('#origin', 'London');
      await page.fill('#destination', 'Atlantis');
      await page.fill('#start_date', '2027-08-01');
      await page.fill('#end_date', '2027-08-04');
      await page.fill('#budget', '1000');
      await page.click('button[type="submit"]');

      await page.waitForSelector('.error-banner', { timeout: 7000 });
      await page.waitForTimeout(500);
      const path = resolve(screenshotsDir, `error-state-${vp.name}.png`);
      await page.screenshot({ path, fullPage: true });
      console.log(`Saved: ${path}`);
      await page.close();
    }

    console.log('\nAll 10 visual screenshots captured successfully.');
  } finally {
    await browser.close();
    await server.close();
  }
}

run().catch((err) => {
  console.error('Visual capture error:', err);
  process.exit(1);
});
