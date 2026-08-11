#!/usr/bin/env bash
# Deterministic rebuild / restart / screenshot harness for the Vaadin UI work.
#
# Every agent uses this instead of hand-rolling gradle and playwright invocations, so that a
# screenshot always corresponds to the code currently on disk and two agents never race the port.
#
#   ./tools/ui-harness.sh restart          rebuild and restart the app, wait until it serves /ui/
#   ./tools/ui-harness.sh shoot <name>     screenshot /ui/ at desktop, tablet and mobile widths
#   ./tools/ui-harness.sh verify           gradle test + architecture gates
#   ./tools/ui-harness.sh stop             stop the app
#
# Screenshots land in .ui-shots/<name>-{desktop,tablet,mobile}.png (git-ignored).
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO"
LOG="$REPO/.ui-shots/bootrun.log"
SHOTS="$REPO/.ui-shots"
URL="http://localhost:8080/ui/"
mkdir -p "$SHOTS"

stop_app() {
  pkill -f "JavaClawApplication" 2>/dev/null || true
  sleep 2
}

wait_for_app() {
  for _ in $(seq 1 120); do
    if curl -sf -o /dev/null "$URL"; then return 0; fi
    if grep -qE "BUILD FAILED|error:|Caused by" "$LOG" 2>/dev/null; then
      echo "APP FAILED TO START. Last lines:" >&2
      grep -E "error:|Caused by|BUILD FAILED" "$LOG" | head -20 >&2
      return 1
    fi
    sleep 1
  done
  echo "APP DID NOT COME UP within 120s" >&2
  tail -30 "$LOG" >&2
  return 1
}

case "${1:-}" in
  restart)
    stop_app
    : > "$LOG"
    nohup ./gradlew :app:bootRun > "$LOG" 2>&1 &
    wait_for_app
    echo "app up at $URL"
    ;;

  shoot)
    NAME="${2:?usage: ui-harness.sh shoot <name>}"
    curl -sf -o /dev/null "$URL" || { echo "app is not running - run 'restart' first" >&2; exit 1; }
    SHOTS="$SHOTS" NAME="$NAME" URL="$URL" python3 - <<'PY'
import os
from playwright.sync_api import sync_playwright

shots, name, url = os.environ["SHOTS"], os.environ["NAME"], os.environ["URL"]
sizes = {"desktop": (1440, 900), "tablet": (834, 1112), "mobile": (390, 844)}

with sync_playwright() as p:
    # Headless on purpose: these loops take dozens of screenshots and headed windows would fight
    # for the user's desktop. Console errors are captured below instead of being watched live.
    browser = p.chromium.launch(headless=True)
    for label, (w, h) in sizes.items():
        page = browser.new_page(viewport={"width": w, "height": h})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.goto(url, wait_until="networkidle")
        page.wait_for_timeout(1200)
        # The dev-mode banner is Vaadin's, not ours; it would pollute every critique.
        page.evaluate("document.querySelectorAll('vaadin-dev-tools,copilot-main').forEach(e=>e.remove())")
        page.wait_for_timeout(200)
        out = f"{shots}/{name}-{label}.png"
        page.screenshot(path=out, full_page=False)
        print(f"{out}")
        if errors:
            print(f"  CONSOLE ERRORS ({label}): {errors[:5]}")
        page.close()
    browser.close()
PY
    ;;

  verify)
    ./gradlew test 2>&1 | tail -5
    ./gradlew :app:test --tests '*ModularityTests' --tests '*ModuleBoundaryArchTest' 2>&1 | tail -3
    ;;

  stop)
    stop_app
    echo "stopped"
    ;;

  *)
    sed -n '2,14p' "$0"
    exit 1
    ;;
esac
