import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons as Commons
import qs.Ui

Column {
    id: root
    required property var appearance
    property bool active: false
    property string monitorName: ""
    property string scope: "monitor"
    property var monitors: []
    property var workspaceModes: ({})
    readonly property var selectedMonitor: monitors.find(m => m.name === monitorName) || null
    readonly property int workspace: selectedMonitor && selectedMonitor.activeWorkspace ? selectedMonitor.activeWorkspace.id : 0
    readonly property string workspaceMode: workspace > 0 ? String(workspaceModes[String(workspace)] || "") : ""
    readonly property bool workspaceIsFloating: workspaceMode === "floating"
    readonly property string workspaceStatusLabel: {
        if (workspaceMode === "floating") return strings.t("status_floating")
        if (workspaceMode === "scrolling") return strings.t("status_scrolling")
        if (workspaceMode === "dwindle" || workspaceMode === "master" || workspaceMode === "tiling")
            return strings.t("status_tiling")
        if (workspaceMode.length > 0)
            return strings.t("status_inactive").arg(workspaceMode.charAt(0).toUpperCase() + workspaceMode.slice(1))
        return ""
    }
    readonly property string selectedLayout: scope === "workspace" ? appearance.layoutFor(monitorName, workspace) :
        (appearance.config.monitors || {})[monitorName] || appearance.config.default || "columns-mid50"
    readonly property var presets: ["halves", "halves-vertical", "thirds", "thirds-vertical", "25-50-25", "quarters-cols", "grid-2x2", "columns-mid50"]
    spacing: Commons.Style.space(10)
    Commons.Translations { id: strings; directory: Qt.resolvedUrl("i18n") }
    function refresh() {
        if (!query.running && root.appearance && root.appearance.settingsScriptPath) {
            query.command = ["python3", "-B", root.appearance.settingsScriptPath, "--workspace-status"]
            query.running = true
        }
    }
    onActiveChanged: if (active) refresh()
    function choose(layout) {
        if (!monitorName || (scope === "workspace" && workspace <= 0)) return
        var values = {}
        values[scope === "workspace" ? monitorName + ":" + workspace : monitorName] = layout
        var patch = {}
        patch[scope === "workspace" ? "workspaces" : "monitors"] = values
        appearance.save(patch)
    }
    Process {
        id: query
        stdout: StdioCollector {
            onStreamFinished: {
                try {
                    var result = JSON.parse(text)
                    var list = Array.isArray(result) ? result : (result && Array.isArray(result.monitors) ? result.monitors : null)
                    if (!list) return
                    root.monitors = list
                    root.workspaceModes = (result && result.modes && typeof result.modes === "object") ? result.modes : ({})
                    if (!root.selectedMonitor && list.length) root.monitorName = list[0].name
                } catch (e) {
                    root.monitors = []
                    root.workspaceModes = ({})
                }
            }
        }
    }
    Timer { interval: 2000; repeat: true; running: root.active; onTriggered: root.refresh() }
    component Label: Text {
        textFormat: Text.PlainText
        color: Commons.Color.popups.text
        font.family: Commons.Style.font.family
        font.pixelSize: Commons.Style.font.body
        wrapMode: Text.WordWrap
    }
    Label { text: strings.t("monitor") }
    ButtonGroup {
        width: parent.width
        visible: root.monitors.length <= 3
        options: root.monitors.map(m => ({value: m.name, label: m.name}))
        value: root.monitorName
        onChanged: value => root.monitorName = value
    }
    Flow {
        width: parent.width
        visible: root.monitors.length > 3
        spacing: Commons.Style.space(8)
        Repeater {
            model: root.monitors
            Button {
                required property var modelData
                text: modelData.name
                foreground: Commons.Color.popups.text
                selected: root.monitorName === modelData.name
                bordered: true
                focusable: true
                onClicked: root.monitorName = modelData.name
            }
        }
    }
    ButtonGroup {
        width: parent.width
        options: [{value: "monitor", label: strings.t("scope_monitor")},
                  {value: "workspace", label: strings.t("scope_workspace", "Workspace %1").arg(Commons.I18n.formatNumber(root.workspace))}]
        value: root.scope
        onChanged: value => root.scope = value
    }
    Rectangle {
        id: statusPill
        visible: root.workspaceStatusLabel.length > 0
        width: Math.min(parent.width, statusRow.implicitWidth + Commons.Style.space(16))
        height: statusRow.implicitHeight + Commons.Style.space(8)
        radius: height / 2
        color: root.workspaceIsFloating
            ? Commons.Util.alpha(Commons.Color.accent, 0.14)
            : Commons.Util.alpha(Commons.Color.muted, 0.18)
        border.width: 1
        border.color: root.workspaceIsFloating
            ? Commons.Util.alpha(Commons.Color.accent, 0.5)
            : Commons.Util.alpha(Commons.Color.muted, 0.45)
        Row {
            id: statusRow
            anchors.centerIn: parent
            spacing: Commons.Style.space(6)
            Rectangle {
                width: Commons.Style.space(7)
                height: width
                radius: width / 2
                anchors.verticalCenter: parent.verticalCenter
                color: root.workspaceIsFloating ? Commons.Color.accent : Commons.Color.muted
            }
            Text {
                textFormat: Text.PlainText
                text: root.workspaceStatusLabel
                color: Commons.Color.popups.text
                font.family: Commons.Style.font.family
                font.pixelSize: Commons.Style.font.caption
            }
        }
    }
    Label {
        width: parent.width
        text: root.scope === "workspace" ? strings.t("workspace_help") : strings.t("monitor_help")
        opacity: .7
    }
    Grid {
        width: parent.width
        columns: 2
        spacing: Commons.Style.space(10)
        Repeater {
            model: root.presets
            Rectangle {
                id: card
                required property string modelData
                readonly property bool selected: root.selectedLayout === modelData
                readonly property bool hovered: cardMouse.containsMouse
                readonly property var zones: (root.appearance.config.layouts || {})[modelData] || []
                width: (parent.width - parent.spacing) / 2
                height: Commons.Style.space(96)
                radius: Commons.Style.cornerRadius
                color: selected
                    ? Commons.Util.alpha(Commons.Color.accent, .14)
                    : hovered
                        ? Commons.Util.alpha(Commons.Color.accent, .06)
                        : Commons.Color.popups.background
                border.width: selected ? 2 : 1
                border.color: selected
                    ? Commons.Color.accent
                    : hovered
                        ? Commons.Util.alpha(Commons.Color.accent, .6)
                        : Commons.Color.muted

                Behavior on color {
                    ColorAnimation { duration: Commons.Style.duration(120); easing.type: Easing.OutCubic }
                }
                Behavior on border.color {
                    ColorAnimation { duration: Commons.Style.duration(120); easing.type: Easing.OutCubic }
                }

                Item {
                    id: diagram
                    x: Commons.Style.space(10); y: x
                    width: parent.width - 2 * x
                    height: Commons.Style.space(46)
                    Repeater {
                        model: card.zones
                        Rectangle {
                            required property var modelData
                            readonly property bool overlap: modelData.id === "mid50"
                            x: modelData.x * diagram.width + 1
                            y: modelData.y * diagram.height + 1
                            width: modelData.w * diagram.width - 2
                            height: modelData.h * diagram.height - 2
                            radius: Math.max(1, Math.min(Commons.Style.cornerRadius, 3))
                            color: overlap ? Commons.Util.alpha(Commons.Color.accent, .5) : root.appearance.shade
                            border.color: Commons.Color.accent
                            border.width: overlap ? 2 : 1
                            // The center half covers two columns; its outline and badge remain crisp.
                            Rectangle {
                                anchors.centerIn: parent
                                visible: parent.overlap
                                width: centerBadgeText.implicitWidth + Commons.Style.space(10)
                                height: centerBadgeText.implicitHeight + Commons.Style.space(4)
                                radius: height / 2
                                color: Commons.Util.alpha(Commons.Color.popups.background, 0.86)
                                border.width: 1
                                border.color: Commons.Util.alpha(Commons.Color.accent, 0.65)
                                Text {
                                    id: centerBadgeText
                                    anchors.centerIn: parent
                                    text: strings.t("center_half", "%1%").arg(Commons.I18n.formatNumber(50))
                                    textFormat: Text.PlainText
                                    color: Commons.Color.popups.text
                                    font.family: Commons.Style.font.family
                                    font.pixelSize: Commons.Style.font.caption
                                    font.bold: true
                                }
                            }
                        }
                    }
                }
                Label {
                    x: Commons.Style.space(6)
                    y: diagram.y + diagram.height + Commons.Style.space(6)
                    width: parent.width - 2 * x
                    horizontalAlignment: Text.AlignHCenter
                    text: strings.t("layout_" + card.modelData)
                    font.pixelSize: Commons.Style.font.caption
                }
                MouseArea {
                    id: cardMouse
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onClicked: root.choose(card.modelData)
                }
                activeFocusOnTab: true
                Keys.onReturnPressed: root.choose(card.modelData)
                Keys.onSpacePressed: root.choose(card.modelData)
                Rectangle {
                    anchors.fill: parent
                    radius: card.radius
                    color: "transparent"
                    border.color: Commons.Color.accent
                    border.width: 2
                    visible: parent.activeFocus
                }
            }
        }
    }
    Button {
        visible: root.scope === "workspace" && !!(root.appearance.config.workspaces || {})[root.monitorName + ":" + root.workspace]
        text: strings.t("inherit")
        bordered: true
        foreground: Commons.Color.popups.text
        onClicked: root.choose(null)
    }
    Rectangle {
        width: parent.width
        height: edgeFooter.implicitHeight + Commons.Style.space(16)
        radius: Commons.Style.cornerRadius
        color: Commons.Util.alpha(Commons.Color.accent, 0.06)
        border.width: 1
        border.color: Commons.Util.alpha(Commons.Color.muted, 0.45)
        Column {
            id: edgeFooter
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            anchors.margins: Commons.Style.space(10)
            spacing: Commons.Style.space(4)
            Label { width: parent.width; text: strings.t("edge_title"); color: Commons.Color.accent; font.pixelSize: Commons.Style.font.caption; font.bold: true }
            Label { width: parent.width; text: strings.t("edge_help"); font.pixelSize: Commons.Style.font.caption; opacity: .85 }
        }
    }
    Label { width: parent.width; text: strings.t("overlap_help"); opacity: .7 }
    Label {
        width: parent.width
        visible: root.scope === "monitor" && root.workspace > 0 &&
            root.appearance.layoutFor(root.monitorName, root.workspace) !== root.selectedLayout
        text: strings.t("workspace_override")
        color: Commons.Color.accent
    }
    Label { width: parent.width; visible: !!root.appearance.error; text: root.appearance.error }
}
