"""Optional browser test. Requires Playwright and a Chromium installation."""
import os
import threading
from playwright.sync_api import sync_playwright
from service import Mock, KEY, Backend, Runtime, Server, ThreadingHTTPServer

with ThreadingHTTPServer(("127.0.0.1",0), Mock) as fixture, sync_playwright() as pw:
    threading.Thread(target=fixture.serve_forever,daemon=True).start()
    rt = Runtime(Backend(fixture.server_port))
    srv = Server(0,rt,KEY)
    threading.Thread(target=srv.serve_forever,daemon=True).start()
    try:
        browser = pw.chromium.launch(executable_path=os.environ.get("CHROMIUM"))
        for width in (390,1260):
            p = browser.new_page(viewport={"width":width,"height":850})
            errors = []
            p.on("pageerror", lambda exc: errors.append(str(exc)))
            p.goto(f"http://127.0.0.1:{srv.server_port}/")
            p.fill("#key","wrong")
            p.click("#auth button")
            p.wait_for_selector("#error")
            p.fill("#key",KEY)
            p.click("#auth button")
            p.fill("#prompt", "Welche Aufgaben sind gerade aktiv?")
            p.click("#send")
            p.wait_for_selector("article .answer:not(:empty)")
            assert "Grüße" in p.inner_text(".answer")
            assert not errors, errors
            assert p.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            if os.environ.get("K8_SCREEN"):
                p.screenshot(path=f"{os.environ['K8_SCREEN']}-{width}.png",full_page=True)
            p.click("#clear")
            assert p.locator("article").count() == 0
            p.click("#leave")
            p.wait_for_selector("#auth button")
            p.close()
        browser.close()
        print("Desktop and mobile browser checks OK")
    finally:
        srv.shutdown()
        rt.close()
        srv.server_close()
        fixture.shutdown()
