#!/usr/bin/env bash
# Isolated settings/runtime checks using a fake runner.
set -euo pipefail
plugin_dir="$(cd -- "$(dirname -- "$0")/.." && pwd)"
check_dir="$(mktemp -d)"
trap 'rm -rf -- "$check_dir"' EXIT
shell_dir="${OMARCHY_PATH:-/usr/share/omarchy}/shell"
ln -s "$shell_dir/Commons" "$check_dir/Commons"
ln -s "$shell_dir/Ui" "$check_dir/Ui"
cp "$plugin_dir/"{Settings,Appearance,LayoutSettings,ColorPicker,Runtime,Service,ServiceEntry}.qml "$check_dir/"
cp "$plugin_dir/"{qmldir,layouts.json,settings.py} "$check_dir/"
cp -r "$plugin_dir/i18n" "$check_dir/"
cp -r "$plugin_dir/zones" "$check_dir/"
cat > "$check_dir/runner.py" <<'PY'
import json
from pathlib import Path
import sys
import time

count_file = Path(__file__).with_name("attempts")
attempt = int(count_file.read_text()) + 1 if count_file.exists() else 1
count_file.write_text(str(attempt))
assert ("--rebuild-observer" in sys.argv) == (attempt == 2)
if attempt == 1:
    print(json.dumps({"event": "setup", "state": "error", "message": "Install headers <img src=\"https://example.invalid/tracker\"> & <b>retry</b>"}), flush=True)
    sys.exit(78)
print(json.dumps({"event": "ready"}), flush=True)
if attempt == 2:
    print(json.dumps({"event": "preview", "zone": "fixture", "rect": {"w": 20, "h": 20}}), flush=True)
if attempt == 3:
    time.sleep(.2)
    sys.exit(1)
time.sleep(30)
PY
cat > "$check_dir/shell.qml" <<'QML'
import QtQuick
import Quickshell
ShellRoot {
  Settings { id: isolatedSettingsA; manageBackend: false; manageIpc: false }
  Settings { id: isolatedSettingsB; manageBackend: false; manageIpc: false }
  Service { id: service; backendEnabled: false }
  Appearance {
    id: prefs
    configPath: decodeURIComponent(String(Qt.resolvedUrl("preferences.json")).replace(/^file:\/\//, ""))
  }
  LayoutSettings { id: chooser; appearance: prefs }
  ColorPicker {
    id: picker
    property int edits: 0
    property int picks: 0
    value: "#3366cc"
    onEditingStarted: edits++
    onPicked: picks++
  }
  Loader { id: serviceEntryLoader; active: false; sourceComponent: Component { ServiceEntry {} } }
  Timer {
    interval: 700; running: true
    onTriggered: {
      if (chooser.presets.length !== 8) throw new Error("Missing vertical presets")
      if (Runtime.users !== 0 || Runtime.coordinator.backendEnabled) throw new Error("Unexpected startup")
      // Verify ColorPicker preserves hue on achromatic colors and does not commit on Tab/focus loss.
      var initialHue = picker.hue
      picker.value = "#ffffff"
      if (Math.abs(picker.hue - initialHue) > 0.001) throw new Error("ColorPicker reset hue on white")
      picker.sync(Qt.color("#000000"))
      if (Math.abs(picker.hue - initialHue) > 0.001) throw new Error("ColorPicker reset hue on black")
      if (picker.picks !== 0) throw new Error("ColorPicker committed spuriously")
      // Verify Settings markup neutralization helper for shared tooltip sinks.
      var neutralized = isolatedSettingsA.plainText('<img src="https://example.invalid/tracker"> & <b>bad</b>')
      if (neutralized.indexOf("<") >= 0 || neutralized.indexOf(">") >= 0)
        throw new Error("Markup was not neutralized for tooltip sink")
      if (neutralized.indexOf("&lt;img") < 0 || neutralized.indexOf("&amp;") < 0)
        throw new Error("Neutralized tooltip text missing escaped entities")
      // Verify -B flag is always passed to python3.
      var cmd = service.backendCommand()
      if (cmd[0] !== "python3" || cmd[1] !== "-B")
        throw new Error("Service backendCommand missing python3 -B")
      // Verify Runtime sharing, ServiceEntry lifecycle, and Appearance deduplication.
      Runtime.coordinator.initialized = false
      serviceEntryLoader.active = true
      if (!serviceEntryLoader.item || Runtime.users !== 1 || !Runtime.coordinator.backendEnabled) throw new Error("ServiceEntry did not acquire Runtime")
      var first = Runtime.acquire(), second = Runtime.acquire()
      if (first !== second || Runtime.users !== 3 || !first.backendEnabled) throw new Error("Backend not shared")
      if (!first.appearance) throw new Error("Coordinator did not expose shared Appearance")
      isolatedSettingsA.runtime = first
      if (isolatedSettingsA.preferences !== first.appearance) throw new Error("Settings did not bind shared Appearance")
      isolatedSettingsA.runtime = null
      Runtime.release()
      if (!first.backendEnabled) throw new Error("Stopped while another monitor needs it")
      Runtime.release()
      if (!first.backendEnabled || Runtime.users !== 1) throw new Error("Stopped while ServiceEntry still holds Runtime")
      serviceEntryLoader.active = false
      if (first.backendEnabled || Runtime.users !== 0) throw new Error("Last holder did not stop backend")
      console.log("ZONES_SHARED_RUNTIME_AND_SETUP_UI_OK")
      prefs.save({gap_px: 12})
      prefs.load()
      if (prefs.gap !== 12) throw new Error("Reload replaced an unsaved setting")
      verifyPrefs.start()
      service.backendEnabled = true
      verifyWorker.start()
    }
  }
  Timer {
    id: verifyWorker
    property int step: 0
    interval: 50; repeat: true
    onTriggered: {
      if (step === 0 && service.backendPhase === "failed") {
        if (service.setupMessage.indexOf("Install headers") !== 0) throw new Error("Setup error was lost")
        // Verify markup-shaped setupMessage is neutralized in bar tooltip!
        isolatedSettingsA.runtime = service
        var sanitized = isolatedSettingsA.plainText(service.setupMessage)
        if (sanitized.indexOf("<") >= 0 || sanitized.indexOf(">") >= 0)
          throw new Error("Bar error tooltip did not neutralize markup")
        isolatedSettingsA.runtime = null
        service.retrySetup()
        if (!service.rebuildRequested || service.backendCommand().indexOf("--rebuild-observer") < 0)
          throw new Error("Retry did not request a rebuild")
        step++
      } else if (step === 1 && service.previewVisible) {
        if (service.setupState !== "ready") throw new Error("No ready state")
        service.backendEnabled = false
        service.handleZonesdLine('{"event":"ready"}')
        service.handleZonesdLine('{"event":"preview","zone":"stale","rect":{"w":20,"h":20}}')
        if (service.previewVisible || service.previewZone || service.setupState === "ready")
          throw new Error("Stopping worker published stale output")
        service.backendEnabled = true
        if (service.backendPhase !== "stopping") throw new Error("Re-enabled before old worker exited")
        step++
      } else if (step === 2 && service.backendPhase === "running") {
        step++
      } else if (step === 3 && service.backendPhase === "backoff") {
        if (service.setupState === "ready" || service.previewVisible)
          throw new Error("Exited worker still appeared ready")
        step++
      } else if (step === 4 && service.backendPhase === "running") {
        service.backendEnabled = false
        step++
      } else if (step === 5 && service.backendPhase === "idle") {
        console.log("ZONES_WORKER_LIFECYCLE_OK")
        Qt.quit()
      }
    }
  }
  Timer {
    id: verifyPrefs
    property int step: 0
    interval: 500
    repeat: true
    onTriggered: {
      if (step === 0) {
        if (prefs.gap !== 12 || prefs.error) throw new Error("Initial save failed")
        prefs.save({gap_px: -1})
      } else if (step === 1) {
        if (prefs.gap !== 12 || !prefs.error) throw new Error("Failed write did not restore saved preferences and retain its error")
        prefs.save({gap_px: 16})
      } else {
        if (prefs.gap !== 16 || prefs.error) throw new Error("Successful retry did not clear save error")
        console.log("ZONES_PREFERENCE_WRITE_ORDERING_OK")
        stop()
      }
      step++
    }
  }
}
QML
timeout 15 quickshell -p "$check_dir" --no-duplicate > "$check_dir/check.log" 2>&1 || { cat "$check_dir/check.log"; exit 1; }
cat "$check_dir/check.log"
rg -q 'ZONES_SHARED_RUNTIME_AND_SETUP_UI_OK' "$check_dir/check.log"
rg -q 'ZONES_WORKER_LIFECYCLE_OK' "$check_dir/check.log"
rg -q 'ZONES_PREFERENCE_WRITE_ORDERING_OK' "$check_dir/check.log"
if rg -q 'TypeError|ReferenceError|Unable to assign|Failed to load configuration|Error:' "$check_dir/check.log"; then
    exit 1
fi
