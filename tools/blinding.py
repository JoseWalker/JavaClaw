"""The blinding contract: one implementation, shared by both capture scripts and the pairing step.

This module exists because of a specific failure. Each capture script used to carry its own
`neutralise_branding`, and each docstring promised to stay symmetric with the other one. They did
not. One side rewrote four elements per shot; the other side's selectors matched nothing in its
product's chrome and it rewrote zero, while reporting success by saying nothing. "The image whose
name was removed" then sorted every pair in the corpus without anyone looking at a design, and a
full review programme was scored on comparisons that were never blind.

Two matching functions in two files is not symmetry, it is a promise of symmetry. So the promise is
deleted and the code is shared: there is one anonymiser, one residue check, and one place where a
product's identifying surface is described. A side can still be wrong about its own selectors, but
it can no longer be wrong *differently* from the other side without the residue check saying so.

The residue check is the load-bearing part, not the rewrite count. A rewrite count answers "did the
selectors match something", which is a proxy. The residue check answers "is any identifying token of
this product still painted on the screen we are about to photograph", which is the actual question,
and it fails exactly in the case that broke the corpus: the brand is on screen and the selector
missed it.

Nothing here makes a product unrecognisable to a reviewer who knows it. That is not achievable and
is not the goal - see `ui-rubric.md`. The goal is that no *mechanical* property of an image sorts
the pair.

Known limit, stated because the last version of this code overclaimed in its docstring and that is
what let it rot: the residue check can only enforce what a `BrandProfile` declares. If a product
renames itself and the profile's `name_pattern` is not updated, the rewrite misses the new name and
so does the residue scan, and the shot is accepted. Verified deliberately against the running
reference - a stale pattern passes. What this design buys is that there is exactly one object to
keep current per side instead of two copies of a function in two files, and that every other kind of
drift (a renamed mark class, a moved logo asset, a monogram left behind) is caught. Re-verify the
profiles whenever either product is upgraded; `capture-manifest.json` records the counts that make a
sudden drop in what was rewritten visible.
"""
import json
import os
import re
import time

# Bumped when the shape of a capture manifest or the meaning of its fields changes. `pair-shots.py`
# refuses a manifest from a different contract rather than guessing at fields it does not recognise:
# a corpus captured under older blinding rules is not interchangeable with one captured under these.
CONTRACT = 1

# Both sides are renamed to the same string and their marks to the same initials. If the two
# replacements differed, the replacement itself would sort the pair - which is the whole failure
# this module was written to end, reintroduced one layer down.
NEUTRAL_NAME = "the assistant"
NEUTRAL_INITIALS = "TA"

# Any navigation column, on either product. Verified against both running applications: this matches
# `nav.jc-sidebar` at 280px on one side and the reference's own sidebar on the other, so nav state
# can be *measured* on both rather than asserted in prose by whoever last edited a note.
NAV_SELECTOR = '#sidebar, nav, [class*="sidebar" i]'


class BlindingError(RuntimeError):
    """A capture that cannot be blinded.

    Raised rather than logged. A warning next to a screenshot is indistinguishable from no warning
    once the screenshot is in a pair directory, and the previous version of this code warned
    correctly for weeks while publishing an identifiable corpus every round.
    """


class BrandProfile:
    """Everything that identifies one product on screen, in one place.

    Held as data rather than as code in each capture script so the two sides cannot drift apart in
    what they consider "identifying". Adding a new tell means editing one object here, and the
    residue check immediately starts enforcing it on that side.
    """

    def __init__(self, side, name_pattern, mark_selector, branded_image_pattern, initials=""):
        """Describe a product's identifying surface.

        @param side: manifest key for this side, "javaclaw" or "reference". Used as a filename and
            as a dictionary key, so it must stay a bare lowercase word.
        @param name_pattern: JavaScript regex source matching the product's name in rendered text
            and in text-bearing attributes. Case-insensitive; do not anchor it.
        @param mark_selector: CSS selector for the brand mark - the lockup, monogram or logo image.
            May legitimately match nothing on a given screen; the residue check, not this count, is
            what decides whether the shot is publishable.
        @param branded_image_pattern: JavaScript regex source matching the `src` of images that are
            the product's own artwork. Empty string when the product paints no such image.
        @param initials: the monogram a product paints in place of its full name, e.g. "JC". Listed
            separately because it is identifying but is not matched by `name_pattern`: when a mark
            selector drifts, the full name has already been rewritten everywhere else and the two
            letters left behind are the only thing on screen that still names the product. Empty
            when the product's mark is artwork rather than letters.
        """
        self.side = side
        self.name_pattern = name_pattern
        self.mark_selector = mark_selector
        self.branded_image_pattern = branded_image_pattern
        self.initials = initials


# The product name reaches the screen as "JavaClaw" in three places - the sidebar lockup, the empty
# state's greeting and an off-screen menu item - and the mark is `.jc-mark`, rendered as a monogram
# rather than as artwork, so there is no branded image to neutralise.
JAVACLAW = BrandProfile(
    side="javaclaw",
    name_pattern="JavaClaw",
    mark_selector=".jc-mark",
    branded_image_pattern="",
    initials="JC",
)

# The reference's mark is artwork, not text: it is served from the product's own static assets and
# painted as an `<img>` in the sidebar. The previous selector list here (`img[alt*=logo]`,
# `[class*=logo]`, `[class*=brand]`) matched zero elements in the live product - verified, not
# assumed - which is precisely how one side of the corpus ended up un-anonymised. The image is now
# matched by where it comes from rather than by what someone hoped it would be called.
REFERENCE = BrandProfile(
    side="reference",
    name_pattern="Open\\s?WebUI",
    mark_selector='img[src*="favicon" i], img[src*="logo" i], img[src*="splash" i],'
                  ' img[alt*="logo" i], [class*="logo" i], [class*="brand" i]',
    branded_image_pattern="(favicon|logo|splash)",
    initials="",
)

# Injected into the page for both the rewrite and the residue scan. Kept as one script taking a
# parameter object so nothing is interpolated into JavaScript source: a product name spliced into a
# regex literal is how a name containing a metacharacter would silently stop being matched.
_BLINDING_JS = """
(cfg) => {
  const painted = el => {
    if (!el || !el.getBoundingClientRect) { return false; }
    const box = el.getBoundingClientRect();
    if (box.width <= 0 || box.height <= 0) { return false; }
    const style = getComputedStyle(el);
    return style.visibility === 'visible' && style.display !== 'none';
  };
  const name = new RegExp(cfg.namePattern, 'gi');
  const nameOnce = new RegExp(cfg.namePattern, 'i');
  const branded = cfg.brandedImagePattern ? new RegExp(cfg.brandedImagePattern, 'i') : null;
  // Text-bearing attributes are part of the identifying surface even when they are not drawn: an
  // alt or aria-label naming the product leaks to any critic that inspects the image's metadata or
  // reads it with a screen reader, and costs nothing to rewrite.
  const ATTRS = ['alt', 'title', 'aria-label', 'placeholder'];

  // A neutral mark drawn at the element's own size. Replacing artwork with nothing would erase an
  // element that is under review - a critic previously reported an erased lockup as a blocking
  // defect, correctly, because from a still image an element the harness removed and an element
  // that never painted are the same picture. So the object is kept and only the identity inside it
  // is swapped, exactly as a monogram's letters are swapped on the other side.
  const placeholder = (w, h) => {
    const side = Math.max(1, Math.round(Math.min(w, h)));
    const svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ' + side + ' ' + side + '">'
      + '<rect width="' + side + '" height="' + side + '" rx="' + Math.round(side * 0.22) + '"'
      + ' fill="#8b8b8b"/>'
      + '<text x="50%" y="50%" dy="0.35em" text-anchor="middle" font-family="sans-serif"'
      + ' font-weight="600" font-size="' + Math.round(side * 0.46) + '" fill="#ffffff">'
      + cfg.initials + '</text></svg>';
    return 'data:image/svg+xml;utf8,' + encodeURIComponent(svg);
  };

  const rewrite = () => {
    // Text nodes rather than elements. Matching on element.textContent misses a name sitting in a
    // text node beside a sibling element - which is how both the composer hint and the sidebar
    // lockup are built - and an earlier version of this silently left both in place.
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    const nodes = [];
    while (walker.nextNode()) {
      if (nameOnce.test(walker.currentNode.nodeValue)) { nodes.push(walker.currentNode); }
    }
    nodes.forEach(n => { n.nodeValue = n.nodeValue.replace(name, cfg.neutralName); });

    let attrs = 0;
    document.querySelectorAll('*').forEach(el => {
      ATTRS.forEach(a => {
        const v = el.getAttribute && el.getAttribute(a);
        if (v && nameOnce.test(v)) { el.setAttribute(a, v.replace(name, cfg.neutralName)); attrs++; }
      });
    });

    let marks = 0;
    document.querySelectorAll(cfg.markSelector).forEach(el => {
      const box = el.getBoundingClientRect();
      if (el.tagName === 'IMG') {
        el.setAttribute('src', placeholder(box.width || 24, box.height || 24));
        el.setAttribute('alt', cfg.initials);
      } else if (!el.querySelector('img, svg')) {
        el.textContent = cfg.initials;
      } else {
        // A container wrapping artwork: recurse into the artwork rather than flattening the
        // container, so surrounding layout under review is left alone.
        el.querySelectorAll('img').forEach(img => {
          const b = img.getBoundingClientRect();
          img.setAttribute('src', placeholder(b.width || 24, b.height || 24));
          img.setAttribute('alt', cfg.initials);
        });
      }
      marks++;
    });

    // Artwork the mark selector did not reach. Matched on provenance - the product's own asset
    // paths - because that is a property of where a file comes from rather than of what a class was
    // named, and class names are what drifted last time.
    let images = 0;
    if (branded) {
      document.querySelectorAll('img').forEach(img => {
        const src = img.getAttribute('src') || '';
        if (src.indexOf('data:') === 0) { return; }
        if (branded.test(src)) {
          const b = img.getBoundingClientRect();
          img.setAttribute('src', placeholder(b.width || 24, b.height || 24));
          img.setAttribute('alt', cfg.initials);
          images++;
        }
      });
    }
    return {text: nodes.length, attrs: attrs, marks: marks, images: images};
  };

  // What is still identifying *after* the rewrite, restricted to what a screenshot can show. This
  // is the check that decides whether the shot may be published; the counts above are diagnostics.
  const residue = () => {
    const found = [];
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
      const n = walker.currentNode;
      if (nameOnce.test(n.nodeValue) && painted(n.parentElement)) {
        found.push('painted text: ' + n.nodeValue.trim().slice(0, 60));
      }
    }
    document.querySelectorAll('*').forEach(el => {
      ATTRS.forEach(a => {
        const v = el.getAttribute && el.getAttribute(a);
        if (v && nameOnce.test(v)) { found.push(a + '="' + v.slice(0, 60) + '" on ' + el.tagName); }
      });
    });
    if (branded) {
      document.querySelectorAll('img').forEach(img => {
        const src = img.getAttribute('src') || '';
        if (src.indexOf('data:') === 0) { return; }
        if (branded.test(src) && painted(img)) {
          found.push('painted artwork: ' + src.slice(0, 70));
        }
      });
    }
    // A monogram the mark selector failed to reach. Deliberately narrow: only an element whose
    // entire trimmed text is the initials and which has no element children, so two letters
    // occurring inside a sentence or inside a model's answer are not mistaken for a brand mark.
    // Without this a renamed mark class publishes the product's initials while every rewrite count
    // still looks healthy - which is the original failure with one indirection added.
    if (cfg.initialsSource) {
      document.querySelectorAll('*').forEach(el => {
        if (el.children.length === 0 && el.textContent.trim() === cfg.initialsSource && painted(el)) {
          found.push('painted monogram: "' + cfg.initialsSource + '" in ' + el.tagName
                     + '.' + (el.getAttribute('class') || ''));
        }
      });
    }
    return found;
  };

  const navWidth = () => {
    const n = document.querySelector(cfg.navSelector);
    return n ? Math.round(n.getBoundingClientRect().width) : 0;
  };

  const counts = cfg.rewrite ? rewrite() : {text: 0, attrs: 0, marks: 0, images: 0};
  return {counts: counts, residue: residue(), navWidth: navWidth()};
}
"""


def _config(profile, rewrite):
    """Marshal a profile into the shape the injected script expects."""
    return {
        "namePattern": profile.name_pattern,
        "markSelector": profile.mark_selector,
        "brandedImagePattern": profile.branded_image_pattern,
        "neutralName": NEUTRAL_NAME,
        "initials": NEUTRAL_INITIALS,
        "initialsSource": profile.initials,
        "navSelector": NAV_SELECTOR,
        "rewrite": rewrite,
    }


def blind(page, profile, state):
    """Rewrite every identifying token on the page, then refuse the shot if any survives.

    Call immediately before the shutter, and only after any check that reads the real product name -
    `assert_is_the_build` looks for the very strings this erases, so it has to run first.

    @param page: a Playwright page showing the product described by `profile`.
    @param profile: the `BrandProfile` for this side.
    @param state: the state name, used only to name the offending shot in the error.
    @return: a dict of `text`, `attrs`, `marks`, `images` rewrite counts plus the measured
        `navWidth`, to be recorded in the capture manifest. Never empty, never None.
    @raise BlindingError: if any identifying token is still painted after the rewrite. This is a
        hard stop by design: a capture that cannot be blinded must not reach a pair directory, and
        the previous warn-and-continue behaviour is what put an identifiable corpus in front of
        every critic of a full review programme.
    """
    result = page.evaluate(_BLINDING_JS, _config(profile, True))
    # The DOM mutation is synchronous but the paint that follows it is not, and the screenshot must
    # be taken of the repainted frame rather than of the one still holding the product's artwork.
    page.wait_for_timeout(150)
    verify = page.evaluate(_BLINDING_JS, _config(profile, False))
    if verify["residue"]:
        raise BlindingError(
            f"{profile.side}/{state}: the page still identifies the product after blinding, so this"
            f" shot cannot be published. Still visible: {verify['residue'][:5]}."
            f" The selectors in tools/blinding.py no longer match this product's chrome - fix the"
            f" profile, do not disable this check."
        )
    counts = dict(result["counts"])
    counts["navWidth"] = verify["navWidth"]
    return counts


class CaptureManifest:
    """Provenance for one side of a corpus: what was blinded, in every state, and under which rules.

    The point is not record-keeping. It is that `pair-shots.py` can refuse to publish images it
    cannot prove were blinded, which is the difference between "the capture scripts were fixed" and
    "an unblinded image cannot reach a critic". The frozen corpus that leaked was captured by a
    script whose author believed it was anonymising; a belief is not checkable at publish time and a
    manifest is.
    """

    def __init__(self, side):
        """Start an empty manifest for one side.

        @param side: "javaclaw" or "reference"; must match the profile used for the captures.
        """
        self.side = side
        self.states = {}

    def record(self, state, counts):
        """Note that `state` was captured, and what blinding it took.

        @param state: the bare state name shared by both sides, e.g. `desktop-light-empty`. The
            reference's `owui-` filename prefix is not part of it - the manifest is keyed by the
            pairing contract, not by either side's filenames.
        @param counts: the dict returned by `blind`.
        """
        self.states[state] = counts

    def write(self, path):
        """Write the manifest, replacing any earlier one.

        @param path: absolute path to the manifest file. Its directory must already exist.
        """
        with open(path, "w") as fh:
            json.dump({
                "contract": CONTRACT,
                "side": self.side,
                "captured": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "states": self.states,
            }, fh, indent=2)


def read_manifest(path, side):
    """Load a capture manifest, or explain precisely why the corpus cannot be published.

    @param path: absolute path to the manifest written by a capture script.
    @param side: the side this manifest must describe.
    @return: `(manifest_dict, None)` when the manifest is usable, otherwise `(None, reason)` with a
        reason naming the remedy. Never raises for a missing or malformed file - the caller turns
        this into a refusal with the rest of its diagnostics, and a stack trace here would say less.
    """
    if not os.path.exists(path):
        return None, (f"no capture manifest at {path} - this corpus was captured before blinding"
                      f" was enforced, or by something other than the capture scripts. Recapture"
                      f" the {side} side.")
    try:
        with open(path) as fh:
            data = json.load(fh)
    except (ValueError, OSError) as exc:
        return None, f"capture manifest at {path} is unreadable ({exc}) - recapture the {side} side."
    if data.get("contract") != CONTRACT:
        return None, (f"capture manifest at {path} was written under blinding contract"
                      f" {data.get('contract')!r}, this is contract {CONTRACT} - recapture the"
                      f" {side} side rather than mixing corpora captured under different rules.")
    if data.get("side") != side:
        return None, f"capture manifest at {path} describes side {data.get('side')!r}, expected {side!r}."
    if not isinstance(data.get("states"), dict) or not data["states"]:
        return None, f"capture manifest at {path} records no states - recapture the {side} side."
    return data, None


# Terms that sort a pair. Any of these in a critic-facing note hands over the mapping in prose,
# which is exactly how the last programme's corpus leaked: a "known asymmetries" file that named
# which product had its navigation collapsed, which script produced which side, and which side was
# anonymised. Every one of those is legitimate information for a *referee*; none of it can sit next
# to the images.
#
# Matched case-insensitively as whole words where the term is a word, so ordinary prose like "one
# side shows a collapsed rail" passes and "the reference shows a collapsed rail" does not.
FORBIDDEN_NOTE_TERMS = [
    # The products.
    "javaclaw", "java claw", "open webui", "openwebui", "owui", "vaadin", "ollama",
    # The roles. Naming either one identifies both.
    "reference", "upstream", "baseline", "incumbent", "competitor", "the real",
    "ours", "theirs", "our side", "their side", "our own", "the original",
    # The process. Which side the harness treated specially is a mapping.
    "anonymised", "anonymized", "anonymisation", "anonymization", "neutralised", "neutralized",
    "blinded", "unblinded", "answer key", "answer-key", "capture-javaclaw", "capture-reference",
    "pair-shots", "capture script", "harness",
    # Implementation tells that belong to exactly one side.
    "jc-", ".css", "stylesheet", "javaclaw.css",
]

# Terms above that are substrings of innocent words are matched as whole words instead. `jc-` and
# `.css` are deliberately not in here: they are fragments by nature and any occurrence is a tell.
_SUBSTRING_TERMS = {"jc-", ".css"}


def scan_notes_for_side_identifying_terms(text):
    """Find anything in a critic-facing note that would let a pair be sorted.

    Deliberately blunt. A cleverer scanner that understood context would pass prose a blunt one
    rejects, and the cost of a false positive is rewording a sentence while the cost of a false
    negative is another review programme scored on comparisons that were not blind. When a note
    genuinely needs to say something this rejects, that is the signal it belongs in the referee
    file instead.

    @param text: the critic-facing note, as it would be written next to the images.
    @return: a sorted list of `(term, excerpt)` pairs, one per distinct offending term. Empty when
        the note is safe to publish.
    """
    lowered = text.lower()
    found = {}
    for term in FORBIDDEN_NOTE_TERMS:
        if term in _SUBSTRING_TERMS:
            match = re.search(re.escape(term), lowered)
        else:
            match = re.search(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", lowered)
        if match:
            start = max(0, match.start() - 30)
            found[term] = text[start:match.end() + 30].replace("\n", " ").strip()
    return sorted(found.items())
