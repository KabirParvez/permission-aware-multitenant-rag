"""Optional CI browser smoke test over the live demo, not mocked API responses.

Only synthetic fixture output appears in screenshots. Playwright is a CI-only
dependency; end users open the workbench in their existing browser.
"""
from pathlib import Path
import asyncio

import uvicorn

from demo.fixtures import BREAKFAST_QUERY, HARBOR, SUMMIT


async def verify_browser(site, fixture, unlock, port):
    from playwright.async_api import async_playwright, expect

    config = uvicorn.Config(site, host="127.0.0.1", port=port, log_level="warning",
                            access_log=False, proxy_headers=False)
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())
    try:
        for _ in range(100):
            if server.started:
                break
            if task.done():
                await task
                raise RuntimeError("Demo browser smoke server stopped early.")
            await asyncio.sleep(.1)
        if not server.started:
            raise RuntimeError("Demo browser smoke server did not start.")
        out = Path("demo-results")
        out.mkdir(exist_ok=True)
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(headless=True)
            try:
                page = await browser.new_page(viewport={"width":1440,"height":1000})
                errors = []
                page.on("pageerror",lambda error: errors.append(str(error)))
                await page.goto(f"http://127.0.0.1:{port}/")
                await expect(page.locator("#answer")).to_be_disabled()

                async def login(key, label):
                    await page.locator("#code").fill(unlock)
                    await page.locator("#persona").select_option(key)
                    await page.locator("#login").click()
                    await expect(page.locator("#active-persona")).to_have_text(label,timeout=15000)
                    await expect(page.locator("#code")).to_have_value("")
                    await expect(page.locator("#answer")).to_be_enabled()

                async def breakfast(expected):
                    await page.locator('[data-query="When does breakfast start?"]').click()
                    await page.locator("#answer").click()
                    await expect(page.locator("#result-badge")).to_have_text("Answered",timeout=120000)
                    await expect(page.locator("#response")).to_contain_text(expected)
                    await expect(page.locator("#citation-section")).to_be_visible()

                await login("harbor-admin","Harbor administrator")
                await breakfast("Breakfast starts at seven in the morning.")
                await page.screenshot(path=str(out/"authorized-answer.png"),full_page=True)
                await login("summit-admin","Summit administrator")
                await breakfast("Breakfast starts at nine in the morning.")
                await login("harbor-member","Harbor member")
                summit = next(uid for uid,label in fixture.tenants.items() if label == SUMMIT)
                await page.locator("#target").select_option(summit)
                await page.locator('[data-query="When does breakfast start?"]').click()
                await page.locator("#answer").click()
                await expect(page.locator("#result-badge")).to_have_text("Access denied",timeout=15000)
                await expect(page.locator("#response")).to_have_text("Active tenant membership required.")
                await expect(page.locator("#citation-section")).to_be_hidden()
                await page.screenshot(path=str(out/"cross-tenant-denied.png"),full_page=True)
                await page.set_viewport_size({"width":390,"height":844})
                if await page.evaluate("document.documentElement.scrollWidth") > 390:
                    raise AssertionError("Demo viewport has horizontal overflow.")
                await page.screenshot(path=str(out/"mobile-denied.png"),full_page=True)
                await page.locator("#lock").click()
                await expect(page.locator("#answer")).to_be_disabled()
                if errors:
                    raise AssertionError("Browser JavaScript errors encountered.")
            finally:
                await browser.close()
        print("Live Chromium demo smoke verified actual authenticated answers, tenant denial, responsive layout and lock. Screenshots captured.",flush=True)
    finally:
        server.should_exit = True
        await task
