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


def assert_is_the_build(page):
    """Refuse to photograph a page that is not the build under review.

    The previous round was scored against a runtime that did not exist: the app was mid-restart
    behind DevTools, and the harness photographed whatever answered. A stale or half-rendered page
    is indistinguishable from a design defect once it is a PNG - two of the six blocking findings
    that came back were artefacts of it - so the check happens before the shutter, not after.

    Deliberately checked before neutralise_branding runs, because that rewrites the very strings
    this looks for.
    """
    state = page.evaluate(
        """
        () => {
          // Any painted mark, not the first one. The first in document order is the sidebar's, and
          // the sidebar is legitimately off-screen at tablet and phone widths - so checking that
          // one would have failed every drawer state for a reason that is the design working.
          const marks = [...document.querySelectorAll('.jc-mark')];
          const painted = marks.filter(m => {
            const box = m.getBoundingClientRect();
            return box.width > 0 && box.height > 0 && getComputedStyle(m).visibility === 'visible';
          });
          return {
            marks: marks.length,
            markPainted: painted.length > 0,
            greeting: document.body.innerText.includes('Ask JavaClaw anything'),
            shell: !!document.querySelector('.jc-shell'),
            composer: !!document.querySelector('textarea'),
          };
        }
        """
    )
    if not state["shell"] or not state["composer"]:
        raise RuntimeError(f"the served page is not the JavaClaw shell: {state}")
    if state["marks"] < 1 or not state["markPainted"]:
        raise RuntimeError(f"no brand mark is rendered - the page is stale or broken: {state}")
    return state


def history_size(page):
    """How many conversations the column is showing.

    Recorded at every shot because it is the variable that silently differed between the light and
    the dark capture of the same named state: two passes run one after the other, and the second one
    photographs everything the first one created. A theme-only diff taken across that is not a
    theme-only diff, and nothing in the corpus said so.
    """
    return page.evaluate("() => document.querySelectorAll('.jc-conv').length")


def shoot(page, run, state):
    path = os.path.join(SHOTS, f"{run}-{state}.png")
    # Vaadin's dev-mode overlay is not ours and would appear in one image of every pair.
    page.evaluate("document.querySelectorAll('vaadin-dev-tools,copilot-main').forEach(e=>e.remove())")
    assert_is_the_build(page)
    # Every state is photographed at rest.
    #
    # The session that types a prompt leaves the composer focused and the session that opens a
    # stored thread does not, so the light and dark shots of one state came back with and without a
    # focus ring on the largest control on screen - a difference in interaction state wearing the
    # costume of a theme difference, which is the fault this restructuring exists to remove. Focus
    # states are exercised by driving the interface, not by freezing one of them into a still.
    page.evaluate("() => { const a = document.activeElement; if (a && a.blur) { a.blur(); } }")
    # And the pointer is parked off the shell, for the same reason: a session that reached a state by
    # clicking leaves whatever it clicked under the cursor, so one image of a pair came back with a
    # hovered conversation row that the other did not have.
    page.mouse.move(0, 0)
    page.wait_for_timeout(200)
    rows = history_size(page)
    changed = neutralise_branding(page)
    page.wait_for_timeout(200)
    page.screenshot(path=path, full_page=False)
    log(f"  wrote {run}-{state}.png  history={rows} anonymised text={changed['text']}"
        f" marks={changed['marks']}")
    if not changed["text"] and not changed["marks"]:
        log("  WARNING: nothing was anonymised in this shot - the selectors no longer match")
    return rows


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
    """Rename the product so a paired image cannot be identified by its label alone.

    Perfect blinding is not achievable - a reviewer who knows either product will recognise its
    layout - and the wordmark is part of the design being judged, so this is deliberately narrow.
    The critic is still required to declare it if it works out which side is which.

    It has to stay symmetric with capture-reference.py, and it did not. That side hides only
    `img[alt*=logo]`, `[class*=logo]` and `[class*=brand]`, which matches nothing in Open WebUI's
    header - its mark and its reworded wordmark are both fully painted in the reference corpus. This
    side additionally matched `[class*=mark]`, so `.jc-mark` and `.jc-sidebar__brand` were both set
    to visibility:hidden and JavaClaw was photographed with an empty brand band and an empty state
    with no mark in it, in every image of every round, against a reference that kept both.

    A critic then reported the missing lockup as a blocking defect, and reasonably so: from a still
    image an element the harness erased is indistinguishable from an element that never painted.
    Verified with both applications running - the selector hides four visible elements here and zero
    on the reference.

    So the mark is now reworded rather than erased, exactly like the wordmark beside it: same fill,
    same size, same letterform, two letters that are not the product's. Nothing under review is
    hidden on either side, and nothing reflows.

    Returns what it changed, and the reference side now returns the same shape. A rewrite that
    silently matches nothing is how the two sides drifted apart in the first place, so the counts
    are printed at every shot rather than trusted.
    """
    changed = page.evaluate(
        """
        () => {
          // Walk text nodes rather than elements. Matching on element.textContent misses a name
          // that sits in a text node beside a sibling element - which is exactly how the composer
          // hint and the sidebar brand are built - and an earlier version of this silently left
          // both in place.
          const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
          const hits = [];
          while (walker.nextNode()) {
            if (walker.currentNode.nodeValue.includes('JavaClaw')) { hits.push(walker.currentNode); }
          }
          hits.forEach(n => { n.nodeValue = n.nodeValue.replace(/JavaClaw/g, 'the assistant'); });

          // The mark carries the initials, which are the identifying part; the square it sits in is
          // design under review. Swap the letters, keep the object.
          const marks = [...document.querySelectorAll('.jc-mark')];
          marks.forEach(el => { el.textContent = 'TA'; });
          return {text: hits.length, marks: marks.length};
        }
        """
    )
    page.wait_for_timeout(150)
    return changed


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


def open_newest_conversation(page):
    """Open the conversation at the top of the column - the one most recently used.

    Used to point the second theme's session at the thread the first theme's session just created,
    so the two are photographed against the same transcript instead of against two different answers
    from a non-deterministic model.
    """
    rows = page.locator('.jc-conv')
    for index in range(rows.count()):
        row = rows.nth(index)
        # The draft is always offered at the top and has no stored transcript behind it.
        if row.get_attribute("data-source") == "draft":
            continue
        row.click()
        page.wait_for_timeout(1200)
        return True
    return False


def main():
    if len(sys.argv) != 2:
        sys.exit("usage: capture-javaclaw.py <run-name>")
    run = sys.argv[1]
    os.makedirs(SHOTS, exist_ok=True)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)

        # --- Both themes, one dataset ------------------------------------
        #
        # The two theme passes used to run end to end one after the other, which meant the second
        # one photographed a column holding three conversations the first one had just created, and
        # a transcript holding a different answer to the same question. Two images of one named
        # state differed in their data as well as in their theme, so no theme-only comparison drawn
        # from the corpus was trustworthy - which is exactly the fault found in the reference.
        #
        # Both sessions are therefore opened before anything is sent. The empty state is
        # photographed in both while the column is identical; the two settled states are generated
        # once, in the light session, and the dark session is pointed at that same stored thread
        # rather than asked the question again. Only the streaming state has to be produced live in
        # each, because a finished conversation cannot be replayed mid-stream - and that one is
        # taken last, so it cannot contaminate anything above it.
        sessions = {}
        for theme in ["light", "dark"]:
            ctx, page, errors = session(browser, (1440, 900), theme)
            sessions[theme] = (ctx, page, errors)

        baseline = {}
        for theme in ["light", "dark"]:
            log(f"desktop / {theme} / empty")
            baseline[theme] = shoot(sessions[theme][1], run, f"desktop-{theme}-empty")
        if baseline["light"] != baseline["dark"]:
            log(f"  WARNING: the two empty shots hold different histories "
                f"({baseline['light']} vs {baseline['dark']} rows)")

        light = sessions["light"][1]
        dark = sessions["dark"][1]

        for state, prompt in [("answered", PROSE_PROMPT), ("rich", RICH_PROMPT)]:
            log(f"desktop / {state}")
            send(light, prompt)
            ok = wait_for_answer(light)
            written = answer_text(light)
            shoot(light, run, f"desktop-light-{state}")
            log(f"  light settled={ok} chars={len(written)}")

            # The dark session reads the same thread back out of the store rather than asking for
            # it again, so the only difference between the pair is the theme.
            dark.reload(wait_until="networkidle")
            dark.wait_for_timeout(1500)
            dark.evaluate("document.querySelectorAll('vaadin-dev-tools,copilot-main').forEach(e=>e.remove())")
            if not open_newest_conversation(dark):
                log("  WARNING: the dark session found no stored conversation to open")
            mirrored = answer_text(dark)
            shoot(dark, run, f"desktop-dark-{state}")
            # Compared rather than assumed: if the two sessions are not looking at the same answer,
            # the pair is a theme diff plus a content diff and the critic has to be told.
            if mirrored[:200] != written[:200]:
                log(f"  WARNING: the dark shot is not the same transcript "
                    f"(light {len(written)} chars, dark {len(mirrored)} chars)")

        # Streaming last, and live in each session: a stored thread cannot be replayed mid-answer.
        for theme in ["light", "dark"]:
            log(f"desktop / {theme} / streaming")
            page = sessions[theme][1]
            # A fresh thread, so the streaming shot is not appended under the settled ones above.
            new_chat = page.locator(".jc-new-chat")
            if new_chat.count() and new_chat.first.is_visible():
                new_chat.first.click()
                page.wait_for_timeout(800)
            send(page, STREAM_PROMPT)
            streaming = wait_for_streaming(page)
            mid = len(answer_text(page))
            shoot(page, run, f"desktop-{theme}-streaming")
            wait_for_answer(page)
            end = len(answer_text(page))
            log(f"  streaming observed={streaming} chars at shot={mid} final={end}"
                + ("  WARNING: shot taken at full length" if mid >= end else ""))

        for theme in ["light", "dark"]:
            ctx, _, errors = sessions[theme]
            if errors:
                log(f"  CONSOLE ERRORS ({theme}): {errors[:5]}")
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
