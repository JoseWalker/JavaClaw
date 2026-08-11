"""Capture JavaClaw in exactly the states the Open WebUI reference was captured in.

The state names here must stay identical to the ones in the reference corpus, because that is what
lets `pair-shots.py` put the two side by side. If a state is renamed on one side and not the other,
the pair silently disappears from the comparison rather than failing loudly, so the name list is
treated as a contract between the two scripts.

Both sides are driven against the same Ollama and the same model, and asked the same two questions,
so a difference between the two images is a difference in the interface.

Usage:
    python3 tools/capture-javaclaw.py <run-name>
"""
import os
import sys
import time
from playwright.sync_api import sync_playwright

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.path.join(REPO, ".ui-shots")
URL = "http://localhost:8080/ui/"

PROSE_PROMPT = "Explain virtual threads in exactly two sentences."
# The streaming state gets its own, deliberately long prompt. With a short one the cloud model
# finishes inside the poll interval, and the capture shows a completed answer wearing the streaming
# chrome - technically a streaming state, but useless for judging how partial text renders.
STREAM_PROMPT = (
    "List the 15 most significant features added to Java between version 8 and version 21, "
    "one per line, each starting with a bold name followed by one sentence."
)
RICH_PROMPT = (
    "In markdown: a level-2 heading, one short paragraph, a bulleted list of three build tools "
    "with bold names, a java code block of four lines, a two-column table with two rows, and a "
    "blockquote. Keep it under 150 words."
)

log = lambda m: print(m, flush=True)


def shoot(page, run, state):
    path = os.path.join(SHOTS, f"{run}-{state}.png")
    # Vaadin's dev-mode overlay is not ours and would appear in one image of every pair.
    page.evaluate("document.querySelectorAll('vaadin-dev-tools,copilot-main').forEach(e=>e.remove())")
    neutralise_branding(page)
    page.wait_for_timeout(200)
    page.screenshot(path=path, full_page=False)
    log(f"  wrote {run}-{state}.png")


def composer(page):
    loc = page.locator("textarea")
    if not loc.count():
        raise RuntimeError("composer not found - the view did not render")
    return loc.first


def answer_text(page):
    turns = page.locator('[data-role="assistant"]')
    return turns.last.inner_text() if turns.count() else ""


def wait_for_answer(page, timeout_s=240):
    """Settle on length rather than on the composer being re-enabled.

    The composer is re-enabled by the completion callback, which also fires on the error path, so
    on its own it cannot distinguish a finished answer from a failed one.
    """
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


def send(page, text):
    box = composer(page)
    box.click()
    page.keyboard.type(text, delay=5)
    page.wait_for_timeout(300)
    page.keyboard.press("Enter")


def neutralise_branding(page):
    """Blank the product wordmark so a paired image cannot be identified by its label alone.

    Perfect blinding is not achievable - a reviewer who knows either product will recognise its
    layout - and the wordmark is part of the design being judged, so this is deliberately narrow:
    only the name and the two-letter mark are covered, with their boxes left in place so nothing
    reflows and no geometry under review changes. The critic is still required to declare it if it
    works out which side is which.
    """
    page.evaluate(
        """
        // Walk text nodes rather than elements. Matching on element.textContent misses a name that
        // sits in a text node beside a sibling element - which is exactly how the composer hint and
        // the sidebar brand are built - and an earlier version of this silently left both in place.
        const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
        const hits = [];
        while (walker.nextNode()) {
          if (walker.currentNode.nodeValue.includes('JavaClaw')) { hits.push(walker.currentNode); }
        }
        hits.forEach(n => { n.nodeValue = n.nodeValue.replace(/JavaClaw/g, 'the assistant'); });

        // The two-letter mark is an image of the brand, so it is covered rather than reworded. Its
        // box stays, so nothing under review reflows.
        document.querySelectorAll('[class*="brand"], [class*="mark"], [class*="logo"]')
          .forEach(el => { el.style.visibility = 'hidden'; });
        """
    )
    page.wait_for_timeout(150)


def session(browser, size, theme):
    # The theme is held in the Vaadin session, not in local storage, and nothing is stamped on the
    # document until the visitor makes an explicit choice - before then the stylesheet's
    # prefers-color-scheme rule decides. So the honest way to capture the dark theme as a first-time
    # visitor sees it is to emulate the OS preference, not to fake a stored choice that does not
    # exist. The explicitly-toggled path is a different state and is covered by the critic driving
    # the toggle, not here.
    ctx = browser.new_context(
        viewport={"width": size[0], "height": size[1]},
        color_scheme=theme,
    )
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.goto(URL, wait_until="networkidle")
    page.wait_for_timeout(1500)
    return ctx, page, errors


def main():
    if len(sys.argv) != 2:
        sys.exit("usage: capture-javaclaw.py <run-name>")
    run = sys.argv[1]
    os.makedirs(SHOTS, exist_ok=True)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)

        for theme in ["light", "dark"]:
            log(f"desktop / {theme}")
            ctx, page, errors = session(browser, (1440, 900), theme)
            shoot(page, run, f"desktop-{theme}-empty")

            # Streaming first and on its own prompt, so the mid-stream shot is genuinely mid-stream.
            send(page, STREAM_PROMPT)
            streaming = wait_for_streaming(page)
            mid = len(answer_text(page))
            shoot(page, run, f"desktop-{theme}-streaming")
            wait_for_answer(page)
            end = len(answer_text(page))
            log(f"  streaming observed={streaming} chars at shot={mid} final={end}"
                + ("  WARNING: shot taken at full length" if mid >= end else ""))

            send(page, PROSE_PROMPT)
            ok = wait_for_answer(page)
            shoot(page, run, f"desktop-{theme}-answered")
            log(f"  prose settled={ok} chars={len(answer_text(page))}")

            send(page, RICH_PROMPT)
            ok = wait_for_answer(page)
            shoot(page, run, f"desktop-{theme}-rich")
            log(f"  rich settled={ok} chars={len(answer_text(page))}")

            if errors:
                log(f"  CONSOLE ERRORS: {errors[:5]}")
            ctx.close()

        for label, size in [("tablet", (834, 1112)), ("mobile", (390, 844))]:
            log(f"{label} / light")
            ctx, page, errors = session(browser, size, "light")
            shoot(page, run, f"{label}-light-empty")
            opened = False
            # Class first, label second. The label is user-facing copy and will be reworded; the
            # class is structural. Both are listed so a rename of either does not silently drop the
            # pair from the comparison.
            for sel in [".jc-topbar__toggle",
                        "button[aria-label*='conversation list' i]",
                        "button[aria-label*='sidebar' i]",
                        "button[aria-label*='menu' i]"]:
                loc = page.locator(sel)
                if loc.count() and loc.first.is_visible():
                    loc.first.click()
                    page.wait_for_timeout(800)
                    shoot(page, run, f"{label}-light-drawer")
                    opened = True
                    break
            if not opened:
                log(f"  WARNING: no drawer toggle found at {label} - pair will be missing")
            if errors:
                log(f"  CONSOLE ERRORS: {errors[:5]}")
            ctx.close()

        browser.close()
    log("done")


if __name__ == "__main__":
    main()
