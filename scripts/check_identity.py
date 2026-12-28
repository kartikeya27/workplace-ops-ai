"""Browser integration check for an isolated Keycloak demo with fictional claims."""
from shutil import which
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

from .identity import ISSUER, USERS, credentials

BASE = "http://127.0.0.1:8011"


def sign_in(browser, name, password):
    page = browser.new_page(viewport={"width": 390 if name == "ben" else 1280, "height": 880})
    page.set_default_timeout(20000)
    page.goto(BASE + "/expenses")
    if not page.url.startswith(ISSUER + "/"):
        raise RuntimeError("Unexpected identity provider")
    page.fill("#username", name)
    page.fill("#password", password)
    page.click("#kc-login")
    expect(page.locator("#name")).to_have_text(name, timeout=15000)
    expect(page.locator("#role")).to_have_text(USERS[name])
    return page


def submit(page, key):
    page.fill("#receipt", key)
    page.click("#start")
    expect(page.locator("#status")).to_have_text("Ready for human review", timeout=120000)
    expect(page.locator("#approve")).to_be_hidden()
    expect(page.locator("#permission")).to_contain_text("Another reviewer")
    return BASE + page.locator("#events").get_attribute("href").removesuffix("/events")


def check(browser, passwords):
    key = "ROLE" + uuid4().hex[:12].upper()
    alice = sign_in(browser, "alice", passwords["alice"])
    path = submit(alice, key)
    ben = sign_in(browser, "ben", passwords["ben"])
    assert ben.request.get(path).status == 404
    assert ben.request.get(path + "/events").status == 404
    assert all(item["receipt"] != key for item in ben.request.get(BASE + "/api/expenses").json())
    assert ben.evaluate("document.documentElement.scrollWidth <= innerWidth")
    print("PASS  Employee isolation and mobile layout")

    reviewer = sign_in(browser, "riley", passwords["riley"])
    own = submit(reviewer, key + "X")
    config = reviewer.request.get(BASE + "/api/ai/config").json()
    revision = reviewer.request.get(own).json()["version"]
    response = reviewer.request.post(own + "/decision", data=dict(version=revision, action="approve"),
                                     headers={"Origin": BASE, "X-Expense-CSRF": config["csrf"]})
    assert response.status == 403
    print("PASS  Reviewer cannot approve their own claim")
    reviewer.locator("#history button").filter(has_text=key).filter(has_text="alice").first.click()
    reviewer.click("#approve")
    expect(reviewer.locator("#status")).to_have_text("Approved locally")

    admin = sign_in(browser, "sam", passwords["sam"])
    expect(admin.locator("#claim")).to_be_hidden()
    admin.locator("#history button").filter(has_text=key + "X").first.click()
    expect(admin.locator("#permission")).to_contain_text("Read-only")
    expect(admin.locator("#approve")).to_be_hidden()
    events = admin.request.get(path + "/events").json()
    assert events[0]["actor_name"] == "alice" and events[-1]["actor_name"] == "riley"
    assert events[-1]["action"] == "approved" and events[0]["actor_sub"] != events[-1]["actor_sub"]
    print("PASS  Independent local approval and read-only audit")

    reviewer.click("#logout")
    reviewer.locator("#kc-logout").click()
    reviewer.wait_for_selector("#username")
    assert reviewer.request.get(BASE + "/api/expenses").status == 401
    print("PASS  Sign-out invalidated the session")


if __name__ == "__main__":
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=which("google-chrome"))
        try:
            check(browser, credentials())
        finally:
            browser.close()
