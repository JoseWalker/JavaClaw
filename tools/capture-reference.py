"""Capture the Open WebUI reference corpus: one image per state JavaClaw is judged against.

Run this once, and again whenever the reference container is replaced. The state names must stay
identical to the ones in `capture-javaclaw.py`, because that pairing is what `pair-shots.py` relies
on; a name that matches on only one side removes the pair from the comparison instead of failing.

The reference runs against the same local Ollama and the same model as JavaClaw, so a difference
between two paired images is a difference in the interface rather than in the answer.

Blinding is not implemented here any more. The copy that used to live in this file hid
`img[alt*=logo]`, `[class*=logo]` and `[class*=brand]` - a selector list that matches exactly zero
elements in the live product, verified against the running container - so this side rewrote nothing
while the other side rewrote four elements per shot, and "the image whose name was removed" sorted
every pair in the corpus. Both sides now call one implementation in `blinding.py`, which refuses the
shot if the product is still identifiable rather than logging that it might be.

Requires the container:
    docker run -d --name owui-ref -p 3111:8080 \
      -e WEBUI_AUTH=False -e OLLAMA_BASE_URL=http://host.docker.internal:11434 \
      ghcr.io/open-webui/open-webui:main
"""
import os
import re
import time
from playwright.sync_api import sync_playwright

import blinding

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


def shoot(page, state, manifest):
    """Photograph one state, blinded, and record how it was blinded.

    @param state: the bare state name, without the `owui-` filename prefix. The manifest is keyed by
        this because it is the pairing contract shared with the other side; the prefix is only a
        filename convention on this one.
    @param manifest: the corpus `CaptureManifest`, which this appends to.
    @raise blinding.BlindingError: if the product is still identifiable after blinding, in which
        case no file is written. The old behaviour here was to log a warning and photograph anyway,
        and every image in the frozen corpus went out with its logo intact because of it.
    """
    counts = blinding.blind(page, blinding.REFERENCE, state)
    page.screenshot(path=f"{OUT}/owui-{state}.png", full_page=False)
    manifest.record(state, counts)
    log(f"  wrote owui-{state}.png  nav={counts['navWidth']}px blinded text={counts['text']}"
        f" attrs={counts['attrs']} marks={counts['marks']} images={counts['images']}")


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


# The control that opens the model list, and the control that reports which model is currently
# selected - the same element in this product, which is what makes it usable as both the trigger and
# the assertion. Verified against the running container: its `aria-label` reads
# "Selected model: <name>" and its text is the bare model name.
#
# The two selectors that used to be here, `button[aria-label*='Select a model' i]` and
# `#model-selector-0-button`, match zero elements in the live product. They belong to an older
# Open WebUI. The consequence was not a wrong model, it was no corpus: `main` aborts a desktop pass
# when this returns False, so both desktop passes were skipped entirely and the tablet and phone
# passes were captured against the container's default. Kept in the list behind the working one so
# that rolling the container back to an older image does not break this again in the other direction.
MODEL_TRIGGER = ("#model-selector-model-button, button[aria-label*='Selected model' i],"
                 " button[aria-label*='Select a model' i], #model-selector-0-button")

# The list's filter box. `#model-search-input` is what the live product renders; the placeholder
# match is the version-independent fallback.
MODEL_SEARCH = "#model-search-input, input[placeholder*='Search a model' i], input[type='search']"


def selected_model(page):
    """The model the reference is currently pointed at, read off its own chrome.

    Read from the selector control rather than from `document.body.innerText`, which is what this
    used to assert against. A body-text check passes while the dropdown is merely *open* showing the
    model in its list, so it reports success for a selection that never happened - and a false
    positive here is worse than the failure it hides, because `main` then photographs a whole pass
    believing the two sides are on one model.

    @param page: a Playwright page showing the reference.
    @return: the model name as the product reports it, or an empty string when the control is
        absent. Never None.
    """
    return page.evaluate(
        """(sel) => {
             const el = document.querySelector(sel);
             if (!el) { return ''; }
             const aria = el.getAttribute('aria-label') || '';
             const m = aria.match(/Selected model:\\s*(.+)$/i);
             return (m ? m[1] : el.textContent || '').trim();
           }""",
        MODEL_TRIGGER,
    )


def select_model(page):
    """Point the reference at MODEL, and confirm from its own chrome that it took.

    Returns False rather than proceeding with whatever was default. The two sides must answer the
    same prompts with the same model or a critic comparing rendering is partly comparing two
    language models' prose, and the model name is painted in both products' chrome, so a divergence
    is also a mechanical tell that sorts the pair.

    @param page: a Playwright page showing the reference, with any first-run overlay dismissed.
    @return: True only when the selector control itself reports MODEL afterwards. A short-circuit
        True is returned when it already does, so the dropdown is not opened for nothing.
    """
    try:
        already = selected_model(page)
        if already == MODEL:
            log(f"  model already {MODEL}")
            return True
        trigger = page.locator(MODEL_TRIGGER)
        if not trigger.count():
            log(f"  model selector not found (selectors: {MODEL_TRIGGER})")
            return False
        trigger.first.click()
        page.wait_for_timeout(700)
        search = page.locator(MODEL_SEARCH)
        if search.count():
            search.first.fill(MODEL)
            page.wait_for_timeout(900)
        # Restricted to `[role=option]`, and to an exact text match, on purpose. Filtering the list
        # for a model that is present also renders a `Pull "<model>" from Ollama.com` button whose
        # text contains the model name, so the previous `button:has-text(...)` matched two elements
        # and `.first` picked whichever the DOM happened to order first - a coin flip between
        # selecting the model and starting a download.
        option = page.get_by_role("option").filter(has_text=re.compile(
            rf"^\s*{re.escape(MODEL)}\s*$"))
        if not option.count():
            option = page.get_by_role("option").filter(has_text=MODEL)
        if not option.count():
            log(f"  model {MODEL} not offered")
            page.keyboard.press("Escape")
            return False
        option.first.click()
        page.wait_for_timeout(900)
        now = selected_model(page)
        if now != MODEL:
            log(f"  model selection did not take: chrome still reports {now!r}")
            return False
        return True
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
    """Capture the reference corpus, and leave behind proof that every shot in it was blinded."""
    manifest = blinding.CaptureManifest("reference")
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
            shoot(page, f"desktop-{theme}-empty", manifest)

            send(page, STREAM_PROMPT)
            streaming = wait_for_streaming(page)
            mid = len(answer_text(page))
            shoot(page, f"desktop-{theme}-streaming", manifest)
            wait_for_answer(page)
            end = len(answer_text(page))
            log(f"  streaming observed={streaming} chars at shot={mid} final={end}"
                + ("  WARNING: shot taken at full length" if mid >= end else ""))

            send(page, PROSE_PROMPT)
            ok = wait_for_answer(page)
            shoot(page, f"desktop-{theme}-answered", manifest)
            log(f"  prose settled={ok} chars={len(answer_text(page))}")

            send(page, RICH_PROMPT)
            ok = wait_for_answer(page)
            shoot(page, f"desktop-{theme}-rich", manifest)
            log(f"  rich settled={ok} chars={len(answer_text(page))}")
            ctx.close()

        for label, size in [("tablet", (834, 1112)), ("mobile", (390, 844))]:
            log(f"{label} / light")
            ctx, page = session(browser, size, "light")
            # Selected here too. Leaving it to the default put a different model in the reference
            # than in JavaClaw on these viewports, so four of twelve pairs were not comparing the
            # same exchange at all.
            #
            # Raises rather than warning, which is the change this line needed. A warning in a
            # capture log is not read by whoever is handed the images, and the divergence it
            # describes is not cosmetic: both products paint the model name in their chrome, so a
            # pair captured on two different models carries a mechanical tell that sorts it, on top
            # of comparing two models' prose under the heading of comparing two interfaces. Failing
            # the run leaves the state out of the manifest, and `pair-shots.py` then reports the
            # missing pair instead of publishing a mismatched one.
            if not select_model(page):
                raise RuntimeError(
                    f"{label}: could not select {MODEL}; the reference would be captured on the"
                    f" container's default model while the other side runs on {MODEL}."
                    f" Fix MODEL_TRIGGER/MODEL_SEARCH in this file rather than capturing anyway."
                )
            shoot(page, f"{label}-light-empty", manifest)
            opened = False
            for sel in ["button[aria-label*='sidebar' i]", "button[aria-label*='menu' i]",
                        "#sidebar-toggle-button"]:
                loc = page.locator(sel)
                if loc.count() and loc.first.is_visible():
                    loc.first.click()
                    page.wait_for_timeout(900)
                    shoot(page, f"{label}-light-drawer", manifest)
                    opened = True
                    break
            if not opened:
                log(f"  WARNING: no drawer toggle found at {label} - pair will be missing")
            ctx.close()

        browser.close()

    # The manifest is the corpus's proof of blinding, and `pair-shots.py` refuses to publish images
    # that have none. Written last so a run that aborted part way through leaves a manifest naming
    # only the states it actually completed, rather than vouching for images it never took.
    manifest.write(os.path.join(OUT, "capture-manifest.json"))
    log(f"done - blinding provenance for {len(manifest.states)} states written to"
        f" {os.path.join(OUT, 'capture-manifest.json')}")


if __name__ == "__main__":
    main()
