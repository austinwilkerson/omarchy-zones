import QtQuick

// Service entry point: keeps the shared Zones runtime alive while the plugin is enabled,
// even if the bar widget is hidden or removed from a monitor's bar.
Item {
    property var shell: null
    property var runtime: null
    Component.onCompleted: runtime = Runtime.acquire()
    Component.onDestruction: if (runtime) Runtime.release()
}
