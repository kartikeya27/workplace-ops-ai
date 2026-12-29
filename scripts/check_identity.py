"""Browser integration check for an isolated Keycloak demo with fictional claims."""
from shutil import which
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

from .identity import ISSUER, NORTH, USERS, credentials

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
    expect(page.locator("#tenant")).to_have_text("North" if name in NORTH else "South")
    return page


def submit(page, key):
    page.fill("#receipt", key)
    page.click("#start")
    expect(page.locator("#status")).to_have_text("Ready for human review", timeout=120000)
    expect(page.locator("#approve")).to_be_hidden()
    expect(page.locator("#permission")).to_contain_text("Another reviewer")
    return BASE + page.locator("#events").get_attribute("href").removesuffix("/events")


def check_receipts(employee, reviewer):
    employee.click("#sample-scan")
    expect(employee.locator("#status")).to_have_text("Receipt scanned")
    expect(employee.locator('#scan-rows [data-check="match"]')).to_have_count(4)
    employee.click("#start")
    expect(employee.locator("#status")).to_have_text("Ready for human review", timeout=120000)
    expect(employee.locator("#approve")).to_be_hidden()
    expect(employee.locator("#trace")).to_contain_text("four printed fields match")
    reviewer.click("#reload")
    reviewer.locator("#history button").filter(has_text="RAIL7284").first.click()
    expect(reviewer.locator('#scan-rows [data-check="match"]')).to_have_count(4)
    expect(reviewer.locator("#approve")).to_be_visible()
    employee.fill("#yen", "6900")
    expect(employee.locator("#status")).to_have_text("Receipt scanned")
    expect(employee.locator('#scan-rows [data-check="mismatch"]')).to_contain_text("Amount")
    employee.click("#start")
    expect(employee.locator("#status")).to_have_text("Needs attention")
    expect(employee.locator("#trace li")).to_have_count(1)
    expect(employee.locator('#scan-rows [data-check="mismatch"]')).to_contain_text("Amount")
    expect(employee.locator("#approve")).to_be_hidden()
    assert employee.evaluate("document.documentElement.scrollWidth <= innerWidth")
    print("PASS  Real OCR matched four fields. The amount mismatch stopped before policy selection.")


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

    ben.fill("#receipt", key)
    ben.click("#start")
    expect(ben.locator("#status")).to_have_text("Needs attention")
    expect(ben.locator("#trace")).to_contain_text("already have an approved claim")
    expect(ben.locator("#trace li")).to_have_count(2)
    expect(ben.locator("#approve")).to_be_hidden()
    print("PASS  North duplicate stopped at the ledger")

    maya = sign_in(browser, "maya", passwords["maya"])
    other = submit(maya, key)
    assert other != path
    leo = sign_in(browser, "leo", passwords["leo"])
    zoe = sign_in(browser, "zoe", passwords["zoe"])
    for page, hidden in ((admin, other), (reviewer, other), (leo, path), (zoe, path)):
        assert page.request.get(hidden).status == 404
        assert page.request.get(hidden + "/events").status == 404
    leo.locator("#history button").filter(has_text=key).filter(has_text="maya").first.click()
    leo.click("#approve")
    expect(leo.locator("#status")).to_have_text("Approved locally")
    events = zoe.request.get(other + "/events").json()
    assert events[0]["actor_name"] == "maya" and events[-1]["actor_name"] == "leo"
    assert events[-1]["action"] == "approved"
    assert admin.request.get(path + "/events").json()[-1]["actor_name"] == "riley"
    print("PASS  South approved the same receipt independently. Cross-organization reads returned 404.")

    check_receipts(ben, reviewer)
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
