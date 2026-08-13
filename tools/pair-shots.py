"""Build blind A/B pairs from a JavaClaw capture and the Open WebUI reference.

The critic is handed a directory of pairs. Inside each pair, one image is JavaClaw and one is the
reference, assigned to A and B by a shuffle the critic does not see.

The critic directory used to hold the answer key and a hand-written "known asymmetries" note, on the
understanding that the critic would not read the first and would not draw conclusions from the
second. Across a full review programme the critics identified which side was which in 100% of pairs,
and the note was the reason: it stated which product had its navigation collapsed, which capture
script produced which side, and that one side was anonymised and the other was not. That is an
answer key written in prose, shipped next to the images, and it made every "blind" comparison a
brand-recognition test.

So the two audiences are now separated by path rather than by instruction:

    .ui-shots/pairs/<run>/       the critic sees this, and it contains images and side-neutral notes
    .ui-shots/referee/<run>/     the referee sees this: the mapping, and every asymmetry that cannot
                                 be stated without naming a side

and three checks make the old failure structurally impossible rather than merely fixed:

  * every asymmetry note is machine-scanned for side-identifying terms before it is written, and a
    hit is a non-zero exit rather than a warning;
  * the published critic directory is compared against a permitted file list, so any file that is
    not an image or the notes stops the run - including a stray answer key;
  * each side must present a capture manifest proving its images were blinded, so a corpus captured
    before blinding was enforced cannot be published into a new round at all.

All three fail closed, following the precedent already set here: a streaming shot byte-identical to
its own answered shot is dropped and named rather than quietly paired.

Usage:
    python3 tools/pair-shots.py <run-name>            build the pairs
    python3 tools/pair-shots.py --audit <run-name>    re-check an already published directory

Reads   .ui-shots/<run-name>-<state>.png            (JavaClaw, produced by capture-javaclaw.py)
        .ui-shots/<run-name>-capture-manifest.json  (its blinding provenance)
        .ui-shots/ref/owui-<state>.png              (reference, produced by capture-reference.py)
        .ui-shots/ref/capture-manifest.json         (its blinding provenance)
Writes  .ui-shots/pairs/<run-name>/<state>/{A.png,B.png}
        .ui-shots/pairs/<run-name>/corpus-notes.txt
        .ui-shots/referee/<run-name>/answer-key.json
        .ui-shots/referee/<run-name>/corpus-asymmetries.txt
"""
import hashlib
import json
import os
import random
import shutil
import sys
import textwrap

import blinding

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.path.join(REPO, ".ui-shots")
REF = os.path.join(SHOTS, "ref")
PAIRS = os.path.join(SHOTS, "pairs")
REFEREE = os.path.join(SHOTS, "referee")

# Exactly what a critic directory may contain. Anything else is refused rather than ignored, because
# the leak this replaces was a file someone added next to the images in good faith. A permitted list
# holds against files nobody has thought of yet; a list of banned filenames would not.
PERMITTED_ROOT_FILES = {"corpus-notes.txt"}
PERMITTED_PAIR_FILES = {"A.png", "B.png"}

# Only states that exist on both sides can be paired. A state captured for JavaClaw with no
# counterpart is not silently dropped - it is reported, because an unpaired state is a hole in the
# comparison and the critic needs to know the comparison was partial.
STATES = [
    "desktop-light-empty",
    "desktop-light-streaming",
    "desktop-light-answered",
    "desktop-light-rich",
    "desktop-dark-empty",
    "desktop-dark-streaming",
    "desktop-dark-answered",
    "desktop-dark-rich",
    "tablet-light-empty",
    "tablet-light-drawer",
    "mobile-light-empty",
    "mobile-light-drawer",
]

# A navigation column open on one side and collapsed to an icon rail on the other changes content
# per screen by more than any design decision in the corpus, so it has to be declared. Below this
# many pixels the difference is a border or a scrollbar and declaring it would be noise.
NAV_DIVERGENCE_PX = 100

# Preamble to the critic's notes. It says why the notes are vague where they are vague, because a
# critic who thinks the harness is being careless will go looking for the missing detail, and the
# place it would look is the repository.
NOTES_PREAMBLE = """\
Known asymmetries in this corpus. Read before scoring axes 3, 5 and 7.

These are properties of how the two images were photographed, not design decisions by either
application. Each is stated without saying which of A and B it applies to. That omission is
deliberate and it is not an oversight: an asymmetry attributed to a named side is a way to sort the
pair without looking at the design, and a comparison that can be sorted is not a comparison. Where
an asymmetry is visible in the images you will see it for yourself; what you are being given here is
what it means, not which image has it.

Score from the images in this directory alone. Do not open the repository, its stylesheets or its
source to resolve a colour, a token or a measurement - see the rubric for why.
"""

# Always true by construction: `blinding.py` applies the same replacement name and the same initials
# to both sides and refuses the capture if either one still shows its product's name or artwork. The
# earlier corpus could not say this, which is why its note said one side was anonymised and the
# other was not - and thereby handed over the mapping.
NOTES_NAMING = """\
Product naming. Both images have had the product name, and the initials or artwork in the brand
mark, replaced with neutral text by the capture step - the same replacement on both sides. A generic
product name, or a mark reading "TA", is the capture step and not the design. Do not score a brand
lockup on its wording, and do not read a neutral name as evidence about which application you are
looking at: it is applied to both, and a capture in which it failed on either side is refused before
it reaches this directory.
"""

NOTES_DATASET = """\
Dataset. In some pairs the light and dark captures of one named state were taken against different
conversation histories, so a difference between two themes is not necessarily a theme difference.
Only the streaming state is produced live per theme, and only there do two transcripts legitimately
differ.
"""


def notes_navigation(divergences):
    """The navigation note, phrased so it cannot sort a pair, or nothing when it does not apply.

    Built from the widths the capture scripts measured rather than from a sentence someone wrote
    once and never revisited. The previous note asserted a collapsed navigation on a named side and
    went on asserting it after the capture script had been changed - it was simultaneously a leak
    and out of date, which are the two failure modes of hand-written provenance.

    @param divergences: list of `(state, javaclaw_px, reference_px)` for states whose two sides were
        photographed with differently sized navigation.
    @return: the note text, or an empty string when the two sides agree everywhere. Callers should
        skip an empty return rather than writing a blank section.
    """
    if not divergences:
        return ""
    widths = sorted({w for _, ours, theirs in divergences for w in (ours, theirs)})
    return textwrap.fill(
        "Navigation state. In {n} of the paired states the two applications were not photographed"
        " with their navigation at the same width; the measured widths across those pairs range"
        " from {lo}px to {hi}px. Content per screen therefore differs by up to {delta}px of"
        " horizontal room before any design decision is taken into account. Do not read a density"
        " or navigation verdict off such a pair without accounting for it. The affected states"
        " are: {states}.".format(
            n=len(divergences),
            lo=widths[0],
            hi=widths[-1],
            delta=widths[-1] - widths[0],
            states=", ".join(state for state, _, _ in divergences),
        ),
        width=97,
        # State names are hyphenated and are quoted back at the harness by whoever reads this, so a
        # name broken across two lines is a name that gets retyped wrong.
        break_on_hyphens=False,
    ) + "\n"


def build_notes(divergences):
    """Assemble the critic-facing notes and refuse to return anything that could sort a pair.

    The scan runs here, on assembled text, rather than over the constants above, so a note added by
    a future edit is scanned whether or not its author remembered this check existed. That is the
    whole design: the previous note was written by a careful person who did not think of it as an
    answer key.

    @param divergences: as for `notes_navigation`.
    @return: the complete note text, safe to write next to the images.
    @raise SystemExit: with a non-zero status if any section names a side. Not an exception the
        caller can decide to continue past - there is no correct way to publish a note that sorts
        the pairs.
    """
    sections = [notes_navigation(divergences), NOTES_NAMING, NOTES_DATASET]
    numbered, index = [], 0
    for body in sections:
        if not body.strip():
            continue
        index += 1
        # Numbered, with continuation lines hanging under the text rather than under the number, so
        # a note that grows past one line still reads as one item.
        numbered.append(f"{index}. " + textwrap.indent(body, "   ").lstrip())
    text = NOTES_PREAMBLE + "\n" + "\n".join(numbered)

    offenders = blinding.scan_notes_for_side_identifying_terms(text)
    if offenders:
        print("REFUSING TO PUBLISH: the corpus notes name a side, which hands the critic the"
              " mapping in prose.", file=sys.stderr)
        for term, excerpt in offenders:
            print(f"  {term!r} in: ...{excerpt}...", file=sys.stderr)
        print("Move anything that cannot be said side-neutrally into the referee file.",
              file=sys.stderr)
        sys.exit(2)
    return text


def digest(path):
    """SHA-256 of a file, used to recognise a capture that duplicates another one."""
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def audit_critic_directory(out):
    """List every way the published directory differs from what a critic may be given.

    Run after building, and again on demand, because the failure mode is a file arriving *later*:
    an agent writes its working notes beside the images, or an earlier layout of this script leaves
    an answer key behind. Neither is caught by reviewing the code that wrote the directory.

    @param out: absolute path to the critic directory for one run.
    @return: a list of human-readable problems, empty when the directory is publishable.
    """
    problems = []
    if not os.path.isdir(out):
        return [f"{out} does not exist"]
    for entry in sorted(os.listdir(out)):
        path = os.path.join(out, entry)
        if os.path.isdir(path):
            contents = set(os.listdir(path))
            extra = contents - PERMITTED_PAIR_FILES
            if extra:
                problems.append(f"{entry}/ contains {sorted(extra)}; only {sorted(PERMITTED_PAIR_FILES)} may be there")
            missing = PERMITTED_PAIR_FILES - contents
            if missing:
                problems.append(f"{entry}/ is missing {sorted(missing)}")
        elif entry not in PERMITTED_ROOT_FILES:
            problems.append(f"{entry} may not be in a critic directory; only {sorted(PERMITTED_ROOT_FILES)} may")

    notes = os.path.join(out, "corpus-notes.txt")
    if os.path.exists(notes):
        with open(notes) as fh:
            offenders = blinding.scan_notes_for_side_identifying_terms(fh.read())
        for term, excerpt in offenders:
            problems.append(f"corpus-notes.txt names a side: {term!r} in ...{excerpt}...")
    return problems


def require_blinding_provenance(run):
    """Load both capture manifests, or refuse the run.

    A capture script that cannot blind a shot now raises, so images produced by the current scripts
    are blinded by construction. That says nothing about images already on disk. The manifest is how
    the pairing step tells the two apart, and without it this script would happily publish the
    frozen corpus that leaked - which is the corpus most likely to be lying around.

    @param run: the run name.
    @return: `(javaclaw_manifest, reference_manifest)`.
    @raise SystemExit: non-zero, naming the side to recapture, if either is absent, stale or empty.
    """
    ours, ours_why = blinding.read_manifest(
        os.path.join(SHOTS, f"{run}-capture-manifest.json"), "javaclaw")
    theirs, theirs_why = blinding.read_manifest(
        os.path.join(REF, "capture-manifest.json"), "reference")
    reasons = [why for why in (ours_why, theirs_why) if why]
    if reasons:
        print("REFUSING TO PUBLISH: cannot prove these images were blinded.", file=sys.stderr)
        for why in reasons:
            print(f"  {why}", file=sys.stderr)
        print("An image whose blinding cannot be proved is an image that may still name its"
              " product, and a corpus with one such side sorts itself.", file=sys.stderr)
        sys.exit(3)

    for manifest, side in ((ours, "javaclaw"), (theirs, "reference")):
        rewritten = sum(
            counts.get("text", 0) + counts.get("attrs", 0)
            + counts.get("marks", 0) + counts.get("images", 0)
            for counts in manifest["states"].values()
        )
        if rewritten == 0:
            print(f"REFUSING TO PUBLISH: the {side} capture blinded nothing in any state.",
                  file=sys.stderr)
            print("  Its selectors no longer reach that product's chrome. Fix the profile in"
                  " tools/blinding.py and recapture.", file=sys.stderr)
            sys.exit(3)
    return ours, theirs


def navigation_divergences(ours, theirs, states):
    """Where the two sides were photographed with differently sized navigation.

    @param ours: the JavaClaw capture manifest.
    @param theirs: the reference capture manifest.
    @param states: the states that were actually paired.
    @return: `(divergences, unmeasured)` - the first a list of `(state, ours_px, theirs_px)` beyond
        `NAV_DIVERGENCE_PX`, the second the states where either side reported a width of zero and
        the comparison could not be made. An unmeasured state is reported rather than assumed equal:
        a selector that stopped matching would otherwise silently retire this note.
    """
    divergences, unmeasured = [], []
    for state in states:
        a = ours["states"].get(state, {}).get("navWidth", 0)
        b = theirs["states"].get(state, {}).get("navWidth", 0)
        if not a or not b:
            unmeasured.append(state)
        elif abs(a - b) > NAV_DIVERGENCE_PX:
            divergences.append((state, a, b))
    return divergences, unmeasured


def write_referee_file(path, run, key, divergences, unmeasured, ours, theirs):
    """Write everything that is true, useful, and impossible to say without naming a side.

    This is the other half of splitting the audience. The asymmetries the old note described are
    real and a referee needs them attributed; it was shipping them to the *critic* that leaked. So
    nothing is discarded here - it is addressed to the reader who is allowed to know.

    @param path: absolute path of the referee file to write.
    @param run: the run name.
    @param key: the A/B mapping, per state.
    @param divergences: as returned by `navigation_divergences`.
    @param unmeasured: states where navigation width could not be compared.
    @param ours: the JavaClaw capture manifest.
    @param theirs: the reference capture manifest.
    """
    lines = [
        f"Referee notes for run {run}.",
        "",
        "NOT FOR A CRITIC. Every line below attributes something to a named side, which is exactly",
        "what the critic-facing notes must never do. The critic gets the same facts phrased so they",
        "cannot sort a pair; this file is where the attribution lives.",
        "",
        "A/B mapping",
        "-----------",
    ]
    for state in sorted(key):
        lines.append(f"  {state}: A={key[state]['A']}  B={key[state]['B']}")

    lines += ["", "Navigation state", "----------------"]
    if divergences:
        lines.append("  These states were photographed with the two navigation columns at different")
        lines.append("  widths. The critic is told that some pairs diverge and by how much, but not")
        lines.append("  which side is wide, because in this corpus the wide side is always the same")
        lines.append("  product and naming it once would sort every desktop pair.")
        for state, a, b in divergences:
            lines.append(f"    {state}: javaclaw={a}px reference={b}px")
    else:
        lines.append("  No state diverged by more than "
                     f"{NAV_DIVERGENCE_PX}px; no navigation note was given to the critic.")
    if unmeasured:
        lines.append("  Not measurable on at least one side (treat as unknown, not as equal): "
                     + ", ".join(unmeasured))

    lines += [
        "",
        "Blinding provenance",
        "-------------------",
        f"  javaclaw captured {ours.get('captured')}, contract {ours.get('contract')}",
        f"  reference captured {theirs.get('captured')}, contract {theirs.get('contract')}",
        "  Per-state rewrite counts (text / attrs / marks / images):",
    ]
    for state in sorted(key):
        a = ours["states"].get(state, {})
        b = theirs["states"].get(state, {})
        lines.append(
            f"    {state}: javaclaw {a.get('text', 0)}/{a.get('attrs', 0)}/{a.get('marks', 0)}/"
            f"{a.get('images', 0)}  reference {b.get('text', 0)}/{b.get('attrs', 0)}/"
            f"{b.get('marks', 0)}/{b.get('images', 0)}"
        )
    lines += [
        "",
        "  Both sides are refused at capture time if any product name or artwork is still painted",
        "  after blinding, so these counts are diagnostics rather than the guarantee. The counts",
        "  are not expected to match across sides: the two products carry their identity in",
        "  different places, one as a monogram and one as artwork.",
        "",
        "Residual recognisability",
        "------------------------",
        "  Not fixable, and not claimed to be fixed. A critic that knows the reference product will",
        "  recognise its layout, its iconography and its model-avatar artwork regardless of any",
        "  renaming. The rubric concedes this and requires the critic to declare it when it",
        "  happens. What the harness removes is the mechanical tells - the name, the mark, the",
        "  answer key, the asymmetry note - so that a critic's identification is a judgement it has",
        "  to own rather than a fact the directory handed it.",
        "",
    ]
    with open(path, "w") as fh:
        fh.write("\n".join(lines))


def build(run):
    """Pair one run, publish the critic directory, and write the referee file.

    @param run: the run name; also the shuffle seed.
    @raise SystemExit: non-zero if provenance is missing, if a note names a side, if the published
        directory holds anything it should not, or if the corpus is incomplete.
    """
    # Everything that can refuse the run is checked before the output directory is touched. The
    # earlier ordering deleted the previous round's pairs and only then discovered it could not
    # build the new ones, which destroys evidence to report a problem.
    ours_manifest, theirs_manifest = require_blinding_provenance(run)

    out = os.path.join(PAIRS, run)
    ref_out = os.path.join(REFEREE, run)
    # A stale pair directory would hand the critic images from an earlier round while the answer key
    # describes this one, so the whole directory is rebuilt rather than merged into.
    shutil.rmtree(out, ignore_errors=True)
    shutil.rmtree(ref_out, ignore_errors=True)
    os.makedirs(out, exist_ok=True)
    os.makedirs(ref_out, exist_ok=True)

    # Seeded from the run name only, so a re-run of the same round reproduces its pairing while a
    # new round shuffles afresh. Deliberately not time-seeded: a resumed round must not silently
    # change which image is A.
    rng = random.Random(run)

    key, paired, missing, degenerate = {}, [], [], []
    for state in STATES:
        ours = os.path.join(SHOTS, f"{run}-{state}.png")
        theirs = os.path.join(REF, f"owui-{state}.png")
        if not os.path.exists(ours) or not os.path.exists(theirs):
            missing.append({
                "state": state,
                "javaclaw": os.path.exists(ours),
                "reference": os.path.exists(theirs),
            })
            continue

        # An image with no manifest entry was not produced by the blinded capture path, whatever
        # else is true of the run as a whole. Dropped rather than published unblinded.
        unproven = [side for side, manifest in (("javaclaw", ours_manifest),
                                                ("reference", theirs_manifest))
                    if state not in manifest["states"]]
        if unproven:
            missing.append({"state": state, "javaclaw": "javaclaw" not in unproven,
                            "reference": "reference" not in unproven, "unproven": unproven})
            continue

        # A "streaming" capture identical to its own "answered" capture is a timing failure in the
        # capture script, not a design with no streaming state - the shot was taken after the
        # answer completed. Pairing it anyway spends a critic's attention on a comparison of two
        # finished screens while reporting it as evidence about streaming, so the pair is dropped
        # and named rather than quietly included.
        if state.endswith("-streaming"):
            bad = [side for side, path, done in (
                ("javaclaw", ours, os.path.join(SHOTS, f"{run}-{state[:-len('-streaming')]}-answered.png")),
                ("reference", theirs, os.path.join(REF, f"owui-{state[:-len('-streaming')]}-answered.png")),
            ) if os.path.exists(done) and digest(path) == digest(done)]
            if bad:
                degenerate.append({"state": state, "sides": bad})
                continue

        pair_dir = os.path.join(out, state)
        os.makedirs(pair_dir, exist_ok=True)
        ours_is_a = rng.random() < 0.5
        shutil.copyfile(ours, os.path.join(pair_dir, "A.png" if ours_is_a else "B.png"))
        shutil.copyfile(theirs, os.path.join(pair_dir, "B.png" if ours_is_a else "A.png"))
        key[state] = {"A": "javaclaw" if ours_is_a else "reference",
                      "B": "reference" if ours_is_a else "javaclaw"}
        paired.append(state)

    divergences, unmeasured = navigation_divergences(ours_manifest, theirs_manifest, paired)

    with open(os.path.join(out, "corpus-notes.txt"), "w") as fh:
        fh.write(build_notes(divergences))

    # The mapping is written outside the critic's directory, not inside it with a request not to
    # look. A file a reader is asked not to open is a file a reader may open, and the harness has no
    # way to know whether one did.
    with open(os.path.join(ref_out, "answer-key.json"), "w") as fh:
        json.dump({"run": run, "mapping": key}, fh, indent=2)
    write_referee_file(os.path.join(ref_out, "corpus-asymmetries.txt"), run, key,
                       divergences, unmeasured, ours_manifest, theirs_manifest)

    # Checked on what was actually written, not on what this function believes it wrote.
    problems = audit_critic_directory(out)
    if problems:
        print(f"REFUSING TO PUBLISH: {out} is not a blind directory.", file=sys.stderr)
        for problem in problems:
            print(f"  {problem}", file=sys.stderr)
        sys.exit(2)

    print(f"paired {len(paired)} states into {out}")
    print(f"  critic reads  {os.path.join(out, 'corpus-notes.txt')}")
    print(f"  referee reads {ref_out} - never hand this path to a critic")
    for state in paired:
        print(f"  {state}")
    if divergences:
        print(f"\nnavigation differs on {len(divergences)} pairs; the critic is told side-neutrally")
    if unmeasured:
        print(f"navigation width unmeasurable on: {', '.join(unmeasured)}")

    if missing:
        print(f"\nUNPAIRED - the comparison does not cover these ({len(missing)}):")
        for m in missing:
            if m.get("unproven"):
                side = f"no blinding provenance for {', '.join(m['unproven'])}"
            else:
                side = "javaclaw missing" if not m["javaclaw"] else "reference missing"
            print(f"  {m['state']}: {side}")

    if degenerate:
        print(f"\nDROPPED - captured after the answer finished, so not a streaming state ({len(degenerate)}):")
        for d in degenerate:
            print(f"  {d['state']}: identical to the answered shot on {', '.join(d['sides'])}")
        print("  Re-run the capture scripts; wait_for_streaming should prevent this.")

    # A caller that pipes this into a report needs to know the corpus was incomplete without
    # parsing the text, so an incomplete run is an error exit even though the pairs it did build
    # are usable.
    if missing or degenerate:
        sys.exit(1)


def audit(run):
    """Re-check an already published critic directory.

    Exists because the build-time check only proves the directory was clean at the moment it was
    written. Anything that later drops a file beside the images - an agent's working notes, a
    reviewer's scratch file, a future edit of this script - is invisible to it. Run this
    immediately before handing the directory to a critic.

    @param run: the run name.
    @raise SystemExit: non-zero if the directory is not fit to be given to a critic.
    """
    out = os.path.join(PAIRS, run)
    problems = audit_critic_directory(out)
    if problems:
        print(f"NOT BLIND: {out}", file=sys.stderr)
        for problem in problems:
            print(f"  {problem}", file=sys.stderr)
        sys.exit(2)
    print(f"{out}: blind - only images and side-neutral notes, and the notes name no side")


def main():
    """Parse the two-form command line and dispatch. Rejects a run name that is a path."""
    args = sys.argv[1:]
    if len(args) == 2 and args[0] == "--audit":
        mode, run = "audit", args[1]
    elif len(args) == 1 and not args[0].startswith("-"):
        mode, run = "build", args[0]
    else:
        sys.exit("usage: pair-shots.py <run-name> | pair-shots.py --audit <run-name>")
    # The run name reaches the filesystem as a directory name and as part of a glob for the capture
    # images, so it is confined to a bare name here rather than sanitised at each use.
    if os.sep in run or run.startswith(".") or os.path.isabs(run):
        sys.exit("run name must be a plain name, not a path")
    if mode == "audit":
        audit(run)
    else:
        build(run)


if __name__ == "__main__":
    main()
