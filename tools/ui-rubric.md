# JavaClaw UI review rubric

Every critic in the UI loop scores against this file and nothing else. It exists because the first
attempt at this program let each round's critic invent its own axes: two consecutive reviews of the
same screen came back 6 and 5, and the difference turned out to be which questions each reviewer
happened to ask, not a change in the work. A score that is not anchored is an opinion wearing a
number.

## The gate

A element ships when **both** of these hold. Neither substitutes for the other.

1. **The paired comparison.** For every state in the corpus, the critic is shown two screenshots
   labelled A and B - one JavaClaw, one the real Open WebUI - without being told which is which, and
   must say which it would rather use and why. The element ships only when JavaClaw wins or ties on
   at least 80% of the pairs, and loses no pair on a reason the critic calls serious.
2. **No open defect above severity 2.** Severity is defined below.

A numeric score is still recorded, but it is a summary of the two gates above, not an input to them.
Do not ship on a score.

## Blindness

The harness assigns A and B per pair with a shuffle the critic cannot see. The mapping is written to
a **referee directory outside the critic's tree** (`.ui-shots/referee/<run>/`), not to a file inside
it that the critic is asked not to open. The critic's directory contains images and one
side-neutral note, and `pair-shots.py` refuses to publish it if it contains anything else.

The point is not that the reference is unrecognisable. It is not, and no amount of tooling will make
it so. The point is that the critic cannot know **which image is the one its own team produced**, so
it cannot round in favour of the work. Recognising Open WebUI and preferring it are different acts,
and only the second is being measured.

### Score from the images alone

**A critic scoring a blind pair may not read anything outside its own pair directory.** Not the
repository's source, not `javaclaw.css` or any other stylesheet, not a component, not a previous
round's report, not the referee directory. Resolve colours, spacing and tokens by measuring the
pixels in A.png and B.png.

This is not process hygiene, it is the integrity of the measurement. A stylesheet belongs to exactly
one of the two sides, so a single token matched against a colour seen in an image identifies that
image, and every subsequent judgement in that review is made by a critic that knows which screen is
its own. In the review programme this rule was written after, critics identified the side correctly
in 100% of pairs, and reading the stylesheet to resolve colours was one of the two ways they did it.
Once the side is known the comparison has stopped measuring design quality and started measuring
brand preference, and the resulting number cannot be repaired afterwards - it can only be discarded.

Driving both live applications with Playwright, as the section below requires, is a different
activity and is still expected: it is measurement of behaviour that a still image cannot show, and
it is performed against two running products without reading either one's source.

### What blinding does not fix

Open WebUI is recognisable on sight to anyone who has used it, and the harness does not pretend
otherwise. Layout, iconography, the model-avatar artwork and a dozen smaller habits survive any
renaming. The harness removes the **mechanical** tells - the product names, the brand marks, the
answer key, and any asymmetry note that names a side - so that identifying a side becomes a
judgement the critic makes and must own, rather than a fact the directory handed it.

If a critic works out the mapping anyway, it must say so in its report, say which pair and by what
cue, and state whether the knowledge arrived before or after it recorded its preference. A concealed
guess is worse than a declared one. A critic that identifies the side by any route other than
looking at the design - a leaked note, a file it should not have read, a filename - should stop and
report the leak rather than complete the round, because a round scored after that point measures
nothing.

## Severity

| Severity | Meaning | Ships? |
|---|---|---|
| 1 | Function is wrong, absent, or lies about state. The user is misled or loses data. | Never |
| 2 | The interface is visibly unfinished at a glance: misalignment a reader notices, a state with no styling, text that overflows or truncates wrongly, contrast below WCAG AA. | Never |
| 3 | Correct but coarser than the reference: rhythm slightly off, a transition missing, a hover state that is merely adequate. | Yes, if listed |
| 4 | Taste. Reasonable people differ. | Yes |

Anything at severity 1 or 2 blocks the element regardless of how good everything else is. A
beautiful screen whose sidebar does not switch conversations is a severity 1, not an 8/10.

## Axes

Score each 1-10, and cite the reference image that justifies the score. A score with no citation is
not admissible.

**1. Truthfulness.** Does the interface tell the truth about what the system is doing? Placeholder
content presented as real, a title that does not track the thread on screen, a control that appears
to act and does not, a "stop" that does not stop - all severity 1. Sample or seeded data must be
visually distinguishable from real data by a reader who was not told to look.

**2. Layout and measure.** One optical axis. Header, transcript and composer align at every
viewport, or deliberately do not for a reason the critic can name. Measure the pixel offsets and
report them; "looks aligned" is not a finding. Compare against how the reference handles the same
width.

**3. Density and rhythm.** Content per screen against the reference, at the same viewport and the
same exchange. Vertical rhythm consistent across turns. Empty space earned rather than left over.

**4. Typography.** Hierarchy legible without colour. Line length inside a comfortable measure. Code,
prose, and UI chrome each in the right family and weight. No two tiers that render as the same
colour or size.

**5. State coverage.** Every interactive element has rest, hover, focus-visible, active, and
disabled, and each is distinguishable. Streaming, empty, error, and offline are designed states, not
whatever the markup does by default.

**6. Motion.** Transitions carry meaning and never block input. `prefers-reduced-motion` honoured.
Nothing animates on first paint.

**7. Responsiveness.** No horizontal scroll at any width. Reflow at each breakpoint is a rearranged
layout, not a shrunk one. Touch targets at least 44px on coarse pointers. First paint correct on a
phone without a round trip.

**8. Accessibility.** Keyboard reaches everything in a sensible order; focus is never trapped or
lost. Names and roles are correct for a screen reader. Contrast meets WCAG AA. Live regions announce
streamed content without stealing focus.

## What the critic must do, not just look at

A screenshot cannot show most of this. Drive both applications with Playwright and report measured
values, not impressions:

- Send the same prompt to both and watch the answer stream in. Sample the growth.
- Scroll up mid-stream in both and confirm the view is not yanked back down.
- Tab through the whole interface in both, recording the order.
- Resize across each breakpoint and assert `documentElement.scrollWidth == innerWidth`.
- Toggle the theme in both, including the case where the OS is dark and the user forces light.
- Reload and confirm the interface comes back in the state it was left.
- Read the console. A clean screenshot over a console full of errors is not a pass.

## Reporting

Return, for each defect: what is wrong, where (viewport, selector, measured numbers, the screenshot
that shows it), the severity, and the smallest fix that would resolve it. Return for each pair:
which of A or B was preferred, why, and how confident the call was.

State what was not checked. A critique that claims full coverage it did not perform is worse than a
short one that says where it stopped.
