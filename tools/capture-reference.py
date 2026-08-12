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
    """Reword the product's name and its mark, exactly as the JavaClaw side does.

    The two sides have to do the same thing or the anonymisation is itself a tell. They did not.
    This side used to hide `img[alt*=logo]`, `[class*=logo]` and `[class*=brand]`, none of which
    matches anything in Open WebUI's chrome - so it rewrote nothing at all while the JavaClaw side
    rewrote four elements, and "the image whose name was removed" became a reliable way to sort the
    pair without looking at the design.

    So: same text-node walk, same replacement string, and the mark is reworded rather than hidden -
    two letters that are not the product's, in the same box, at the same size. Nothing under review
    is hidden on either side and nothing reflows.

    Returns what it actually changed. A rewrite that silently matches nothing is the failure this
    function shipped with, so the count is reported at every shot and compared across the two sides.
    """
    changed = page.evaluate(
        """
        () => {
          const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
          const hits = [];
          while (walker.nextNode()) {
            if (/Open\\s?WebUI/i.test(walker.currentNode.nodeValue)) { hits.push(walker.currentNode); }
          }
          hits.forEach(n => { n.nodeValue = n.nodeValue.replace(/Open\\s?WebUI/gi, 'the assistant'); });

          // The mark carries the initials, which are the identifying part; the square it sits in is
          // design under review. Swap the letters, keep the object - the JavaClaw side's rule.
          const marks = [...document.querySelectorAll(
              'img[alt*="logo" i], [class*="logo" i], [class*="brand" i]')];
          marks.forEach(el => {
            if (el.tagName === 'IMG') { el.setAttribute('alt', 'TA'); }
            else if (!el.querySelector('img, svg')) { el.textContent = 'TA'; }
          });
          return {text: hits.length, marks: marks.length};
        }
        """
    )
    page.wait_for_timeout(150)
    return changed


def expand_nav(page):
    """Open the reference's navigation column before photographing a desktop state.

    The reference corpus this replaces was captured with the nav collapsed to a 41px icon rail in
    all six desktop states, against a JavaClaw side captured with its 280px column open. Density and
    navigation cannot be scored across that: one image is showing its conversation history and the
    other is showing five icons, and every "content per screen" comparison drawn from the pair is
    measuring the difference in nav state rather than the difference in layout.

    Both sides are photographed with navigation showing, because that is the state a reader who has
    a history is in. Reported rather than assumed - a toggle that stops matching would otherwise put
    the corpus back where it was without anything saying so.
    """
    width = page.evaluate(
        "() => {const n=document.querySelector('#sidebar, nav, [class*=\"sidebar\" i]');"
        " return n ? Math.round(n.getBoundingClientRect().width) : 0;}"
    )
    if width >= 160:
        log(f"  nav already open ({width}px)")
        return width
    for sel in ["#sidebar-toggle-button", "button[aria-label*='sidebar' i]",
                "button[aria-label*='menu' i]"]:
        loc = page.locator(sel)
        if loc.count() and loc.first.is_visible():
            loc.first.click()
            page.wait_for_timeout(700)
            break
    opened = page.evaluate(
        "() => {const n=document.querySelector('#sidebar, nav, [class*=\"sidebar\" i]');"
        " return n ? Math.round(n.getBoundingClientRect().width) : 0;}"
    )
    log(f"  nav {width}px -> {opened}px")
    if opened < 160:
        log("  WARNING: the nav is still collapsed - this corpus is not comparable on density")
    return opened


def shoot(page, name):
    changed = neutralise_branding(page)
    page.screenshot(path=f"{OUT}/{name}.png", full_page=False)
    log(f"  wrote {name}.png  anonymised text={changed['text']} marks={changed['marks']}")
    if not changed["text"] and not changed["marks"]:
        # Loud, because this is the exact way the two sides silently drifted apart: an anonymiser
        # whose selectors stop matching goes on reporting success by saying nothing.
        log("  WARNING: nothing was anonymised in this shot - the selectors no longer match")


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
            expand_nav(page)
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
