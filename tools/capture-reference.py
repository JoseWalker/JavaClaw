"""Capture the Open WebUI reference corpus: one image per state JavaClaw is judged against.

Run this once, and again whenever the reference container is replaced. The state names must stay
identical to the ones in `capture-javaclaw.py`, because that pairing is what `pair-shots.py` relies
on; a name that matches on only one side removes the pair from the comparison instead of failing.

The reference runs against the same local Ollama and the same model as JavaClaw, so a difference
between two paired images is a difference in the interface rather than in the answer.

Requires the container:
    docker run -d --name owui-ref -p 3111:8080 \
      -e WEBUI_AUTH=False -e OLLAMA_BASE_URL=http://host.docker.internal:11434 \
      ghcr.io/open-webui/open-webui:main
"""
import os
import time
from playwright.sync_api import sync_playwright

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(REPO, ".ui-shots", "ref")
URL = "http://localhost:3111/"
# Cloud-hosted, so it needs no local VRAM. Open WebUI otherwise defaults to whichever model it
# lists first, which here is a 30b that does not fit in available memory and renders an error card
# where the answer should be - a reference that silently stops being a reference.
MODEL = "gemma4:31b-cloud"

PROSE_PROMPT = "Explain virtual threads in exactly two sentences."
# Same reason as on the JavaClaw side: a short prompt completes inside the poll interval, so the
# "streaming" capture ends up showing a finished answer.
STREAM_PROMPT = (
    "List the 15 most significant features added to Java between version 8 and version 21, "
    "one per line, each starting with a bold name followed by one sentence."
)
RICH_PROMPT = (
    "In markdown: a level-2 heading, one short paragraph, a bulleted list of three build tools "
    "with bold names, a java code block of four lines, a two-column table with two rows, and a "
    "blockquote. Keep it under 150 words."
)

os.makedirs(OUT, exist_ok=True)
log = lambda m: print(m, flush=True)


def neutralise_branding(page):
    """Blank the wordmark, for the same narrow reason as on the JavaClaw side.

    Only the name and the mark are covered, and their boxes stay in place so nothing reflows. This
    does not hide which product this is from anyone who knows it; it removes the label that would
    otherwise let a critic sort the pair without looking at the design at all.
    """
    page.evaluate(
        """
        // Text nodes, for the same reason as on the JavaClaw side: an element-level match misses a
        // name sitting beside a sibling element.
        const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
        const hits = [];
        while (walker.nextNode()) {
          if (walker.currentNode.nodeValue.includes('Open WebUI')) { hits.push(walker.currentNode); }
        }
        hits.forEach(n => { n.nodeValue = n.nodeValue.replace(/Open WebUI/g, 'the assistant'); });

        document.querySelectorAll('img[alt*="logo" i], [class*="logo" i], [class*="brand" i]')
          .forEach(el => { el.style.visibility = 'hidden'; });
        """
    )
    page.wait_for_timeout(150)


def shoot(page, name):
    neutralise_branding(page)
    page.screenshot(path=f"{OUT}/{name}.png", full_page=False)
    log(f"  wrote {name}.png")


def dismiss_overlays(page):
    for label in ["Okay, Let's Go!", "Got it", "Close", "Dismiss", "Confirm"]:
        try:
            btn = page.get_by_role("button", name=label)
            if btn.count() and btn.first.is_visible():
                btn.first.click()
                page.wait_for_timeout(400)
        except Exception:
            pass
    try:
        page.keyboard.press("Escape")
        page.wait_for_timeout(300)
    except Exception:
        pass


def select_model(page):
    """Pick MODEL explicitly. Returns False rather than proceeding with whatever was default."""
    try:
        trigger = page.locator("button[aria-label*='Select a model' i], #model-selector-0-button")
        if not trigger.count():
            trigger = page.locator("button").filter(has_text="glimmer")
        if not trigger.count():
            log("  model selector not found")
            return False
        trigger.first.click()
        page.wait_for_timeout(700)
        search = page.locator("input[placeholder*='Search a model' i], input[type='search']")
        if search.count():
            search.first.fill(MODEL)
            page.wait_for_timeout(900)
        option = page.locator(f"button:has-text('{MODEL}'), [role='option']:has-text('{MODEL}')")
        if not option.count():
            log(f"  model {MODEL} not offered")
            page.keyboard.press("Escape")
            return False
        option.first.click()
        page.wait_for_timeout(900)
        return MODEL in page.locator("body").inner_text()
    except Exception as e:
        log(f"  select_model failed: {e}")
        return False


def composer(page):
    for sel in ["#chat-input", "div[contenteditable='true']", "textarea"]:
        loc = page.locator(sel)
        if loc.count() and loc.first.is_visible():
            return loc.first
    raise RuntimeError("composer not found")


def answer_text(page):
    try:
        turns = page.locator(".chat-assistant, [data-message-role='assistant']")
        if turns.count():
            return turns.last.inner_text()
    except Exception:
        pass
    return ""


def wait_for_streaming(page, min_chars=350, timeout_s=90):
    """Return mid-stream, once enough of the answer is on screen to be worth looking at.

    Two failure modes bracket this, and both were observed before it was written this way. A fixed
    sleep produced captures byte-identical to the finished answer, because a cloud model completes
    inside the delay. Returning on the first sign of growth produced a capture holding 11 characters
    of a 1396-character answer - a genuine streaming state showing nothing to judge.

    So it waits for growth *and* for a readable amount of text, and gives up the wait as soon as
    growth stalls, which is how an answer shorter than min_chars still gets captured rather than
    hanging until the timeout.
    """
    deadline = time.time() + timeout_s
    first, last, stalls = -1, -1, 0
    while time.time() < deadline:
        n = len(answer_text(page))
        if n > 0:
            if first < 0:
                first = n
            grew = n > first
            if grew and n >= min_chars:
                return True
            if n == last:
                stalls += 1
                # Three quiet samples means the answer is already as long as it will get.
                if stalls >= 3 and grew:
                    return True
            else:
                stalls = 0
        last = n
        page.wait_for_timeout(120)
    log(f"  WARNING: never observed a growing answer (first sample {first})")
    return False


def wait_for_answer(page, timeout_s=240):
    """Settle on length. Watching for the stop control is unreliable - it is swapped in and out
    faster than a poll can see, which makes an error card read as a finished answer."""
    deadline = time.time() + timeout_s
    last, stable = -1, 0
    while time.time() < deadline:
        n = len(answer_text(page))
        if n == last and n > 40:
            stable += 1
            if stable >= 4:
                return True
        else:
            stable = 0
        last = n
        page.wait_for_timeout(600)
    log(f"  WARNING: answer never settled (last length {last})")
    return False


def send(page, text):
    box = composer(page)
    box.click()
    page.keyboard.type(text, delay=5)
    page.wait_for_timeout(400)
    page.keyboard.press("Enter")


def session(browser, size, theme):
    ctx = browser.new_context(viewport={"width": size[0], "height": size[1]}, color_scheme=theme)
    ctx.add_init_script(f"try {{ localStorage.setItem('theme', '{theme}'); }} catch (e) {{}}")
    page = ctx.new_page()
    page.on("pageerror", lambda e: log(f"  pageerror: {e}"))
    page.goto(URL, wait_until="networkidle")
    page.wait_for_timeout(2500)
    dismiss_overlays(page)
    page.wait_for_timeout(800)
    return ctx, page


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)

        for theme in ["light", "dark"]:
            log(f"desktop / {theme}")
            ctx, page = session(browser, (1440, 900), theme)
            if not select_model(page):
                log("  ABORTING this pass: no usable model selected")
                ctx.close()
                continue
            shoot(page, f"owui-desktop-{theme}-empty")

            send(page, STREAM_PROMPT)
            streaming = wait_for_streaming(page)
            mid = len(answer_text(page))
            shoot(page, f"owui-desktop-{theme}-streaming")
            wait_for_answer(page)
            end = len(answer_text(page))
            log(f"  streaming observed={streaming} chars at shot={mid} final={end}"
                + ("  WARNING: shot taken at full length" if mid >= end else ""))

            send(page, PROSE_PROMPT)
            ok = wait_for_answer(page)
            shoot(page, f"owui-desktop-{theme}-answered")
            log(f"  prose settled={ok} chars={len(answer_text(page))}")

            send(page, RICH_PROMPT)
            ok = wait_for_answer(page)
            shoot(page, f"owui-desktop-{theme}-rich")
            log(f"  rich settled={ok} chars={len(answer_text(page))}")
            ctx.close()

        for label, size in [("tablet", (834, 1112)), ("mobile", (390, 844))]:
            log(f"{label} / light")
            ctx, page = session(browser, size, "light")
            # Selected here too. Leaving it to the default put a different model in the reference
            # than in JavaClaw on these viewports, so four of twelve pairs were not comparing the
            # same exchange at all.
            if not select_model(page):
                log(f"  WARNING: {label} captured with the default model, not {MODEL}")
            shoot(page, f"owui-{label}-light-empty")
            opened = False
            for sel in ["button[aria-label*='sidebar' i]", "button[aria-label*='menu' i]",
                        "#sidebar-toggle-button"]:
                loc = page.locator(sel)
                if loc.count() and loc.first.is_visible():
                    loc.first.click()
                    page.wait_for_timeout(900)
                    shoot(page, f"owui-{label}-light-drawer")
                    opened = True
                    break
            if not opened:
                log(f"  WARNING: no drawer toggle found at {label} - pair will be missing")
            ctx.close()

        browser.close()
    log("done")


if __name__ == "__main__":
    main()
