"""Build blind A/B pairs from a JavaClaw capture and the Open WebUI reference.

The critic is handed a directory of pairs. Inside each pair, one image is JavaClaw and one is the
reference, assigned to A and B by a shuffle the critic does not see. The mapping is written to
`answer-key.json`, which the critic is instructed not to open and which is checked afterwards.

This does not make the reference unrecognisable to a reviewer who knows the product. It makes it
impossible for the reviewer to know which image its own team produced, which is the bias actually
worth removing: a critic that knows "A is ours" rounds towards A.

Usage:
    python3 tools/pair-shots.py <run-name>

Reads   .ui-shots/<run-name>-<state>.png   (JavaClaw, produced by ui-harness.sh)
        .ui-shots/ref/owui-<state>.png     (reference, produced by capture_reference_full.py)
Writes  .ui-shots/pairs/<run-name>/<state>/{A.png,B.png}
        .ui-shots/pairs/<run-name>/answer-key.json
        .ui-shots/pairs/<run-name>/corpus-notes.txt   known asymmetries, for the critic to read
"""
import hashlib
import json
import os
import random
import shutil
import sys


# Known asymmetries in the frozen reference corpus.
#
# The reference images in .ui-shots/ref are not recaptured between rounds - they are the fixed
# comparison target - so a defect found in how they were taken cannot be corrected by taking them
# again. It can only be declared. Both capture scripts have been corrected for the next time the
# reference is rebuilt; until then these three differences are properties of the corpus itself, and
# a critic scoring density, navigation or theming needs them in hand rather than having to infer
# them from the images.
CORPUS_NOTES = """\
Known asymmetries in this corpus. Read before scoring axes 3, 5 and 7.

1. Navigation state. The reference was captured with its navigation collapsed to a 41px icon rail
   in all six desktop states; JavaClaw is captured with its 280px conversation column open. Content
   per screen therefore differs by roughly 240px of horizontal room before any design decision is
   taken into account. Do not read a density or navigation difference off a desktop pair without
   accounting for it. capture-reference.py now opens the nav; this corpus predates that.

2. Anonymisation. The product name and mark are reworded on the JavaClaw side and were not on the
   reference side, because the reference script's selectors matched nothing in Open WebUI's chrome.
   Both scripts now do the same thing and report what they changed, but in this corpus one side is
   anonymised and one is not - so the anonymisation is itself a way to sort the pair. If you use it,
   say so in the report rather than letting it decide a score.

3. Dataset. In the reference corpus, the light and dark captures of the same named state were taken
   against different conversation histories, so a difference between them is not necessarily a
   theme difference. The JavaClaw side now photographs both themes against one dataset: the empty
   states are taken from an identical column, and the answered and rich states are one generated
   thread read back in both themes. Only the streaming state is produced live in each theme, and
   only there do the two transcripts legitimately differ.
"""

def digest(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.path.join(REPO, ".ui-shots")
REF = os.path.join(SHOTS, "ref")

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


def main():
    if len(sys.argv) != 2:
        sys.exit("usage: pair-shots.py <run-name>")
    run = sys.argv[1]
    if os.sep in run or run.startswith("."):
        sys.exit("run name must be a plain name, not a path")

    out = os.path.join(SHOTS, "pairs", run)
    # A stale pair directory would hand the critic images from an earlier round while the answer key
    # describes this one, so the whole directory is rebuilt rather than merged into.
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(out, exist_ok=True)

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

    with open(os.path.join(out, "corpus-notes.txt"), "w") as fh:
        fh.write(CORPUS_NOTES)

    with open(os.path.join(out, "answer-key.json"), "w") as fh:
        json.dump({"run": run, "mapping": key}, fh, indent=2)

    print(f"paired {len(paired)} states into {out}")
    print(f"  corpus notes written to {os.path.join(out, 'corpus-notes.txt')} - the critic must read them")
    for state in paired:
        print(f"  {state}")
    if missing:
        print(f"\nUNPAIRED - the comparison does not cover these ({len(missing)}):")
        for m in missing:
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


if __name__ == "__main__":
    main()
