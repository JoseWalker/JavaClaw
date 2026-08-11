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
"""
import hashlib
import json
import os
import random
import shutil
import sys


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

    with open(os.path.join(out, "answer-key.json"), "w") as fh:
        json.dump({"run": run, "mapping": key}, fh, indent=2)

    print(f"paired {len(paired)} states into {out}")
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
