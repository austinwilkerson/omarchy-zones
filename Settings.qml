import QtQuick
import QtQuick.Controls as Controls
import Quickshell
import Quickshell.Io
import qs.Commons as Commons
import qs.Ui

Panel {
    id: root
    moduleName: "io.github.austinwilkerson.zones"
    ipcTarget: "zones"
    implicitWidth: button.implicitWidth
    implicitHeight: button.implicitHeight
    readonly property color fg: Commons.Color.popups.text
    readonly property string family: bar ? bar.fontFamily : Commons.Style.font.family
    property bool manageBackend: true
    property var runtime: null
    Component.onCompleted: if (manageBackend) runtime = Runtime.acquire()
    Component.onDestruction: if (runtime) Runtime.release()
    property string page: "layout"

    // Deduplicate Appearance: share Runtime.coordinator.appearance in production;
    // only instantiate an isolated fallback when manageBackend is false (tests).
    Loader {
        id: fallbackAppearanceLoader
        active: !root.manageBackend
        sourceComponent: Component { Appearance {} }
    }
    readonly property var preferences: root.runtime
        ? root.runtime.appearance
        : (manageBackend ? Runtime.coordinator.appearance : fallbackAppearanceLoader.item)

    // Neutralize markup before passing dynamic text to shared bar tooltip sinks.
    function plainText(value) {
        return String(value === undefined || value === null ? "" : value)
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
    }

    Commons.Translations { id: strings; directory: Qt.resolvedUrl("i18n") }
    onOpenedChanged: if (opened) {
        var window = button.QsWindow.window
        if (window && window.screen) layouts.monitorName = window.screen.name
    }
    BarIconButton {
        id: button
        anchors.fill: parent
        bar: root.bar
        text: "󰕰"
        active: !!root.runtime && root.runtime.setupState === "error"
        tooltipText: (root.runtime && root.runtime.setupState === "error")
            ? root.plainText(root.runtime.setupMessage
                ? strings.t("tooltip_error_detail").arg(root.runtime.setupMessage)
                : strings.t("tooltip_error"))
            : strings.t("tooltip")
        onPressed: root.toggle()
    }
    component Label: Text {
        textFormat: Text.PlainText
        color: root.fg
        font.family: root.family
        font.pixelSize: Commons.Style.font.body
        wrapMode: Text.WordWrap
    }
    KeyboardPanel {
        anchorItem: button
        bar: root.bar
        owner: root
        open: root.opened
        focusTarget: content
        contentWidth: fittedContentWidth(Commons.Style.space(350))
        contentHeight: fittedContentHeight(body.implicitHeight, Commons.Style.space(760))
        Item {
            id: content
            anchors.fill: parent
            focus: true
            Keys.onEscapePressed: root.close()
            Flickable {
                anchors.fill: parent
                contentHeight: body.implicitHeight
                clip: true
                boundsBehavior: Flickable.StopAtBounds
                flickableDirection: Flickable.VerticalFlick
                Controls.ScrollBar.vertical: Controls.ScrollBar { policy: Controls.ScrollBar.AsNeeded }
                Column {
                    id: body
                    width: parent.width
                    spacing: Commons.Style.space(14)
                    PanelHero {
                        width: parent.width
                        title: strings.t("title")
                        meta: strings.t("subtitle")
                        foreground: root.fg
                        fontFamily: root.family
                    }
                    Label {
                        width: parent.width
                        visible: !!root.runtime && root.runtime.setupState !== "ready"
                        text: root.runtime && root.runtime.setupState === "error" ? root.runtime.setupMessage : strings.t("preparing")
                    }
                    Button {
                        visible: !!root.runtime && root.runtime.setupState === "error"
                        text: strings.t("retry")
                        bordered: true
                        foreground: root.fg
                        onClicked: root.runtime.retrySetup()
                    }
                    ButtonGroup {
                        width: parent.width
                        options: [{value: "layout", label: strings.t("layouts")}, {value: "appearance", label: strings.t("appearance")}]
                        value: root.page
                        onChanged: value => root.page = value
                    }
                    LayoutSettings {
                        id: layouts
                        width: parent.width
                        visible: root.page === "layout"
                        active: root.opened && visible
                        appearance: root.preferences
                    }
                    Column {
                        width: parent.width
                        visible: root.page === "appearance"
                        spacing: Commons.Style.space(14)
                        NumberField {
                            id: padding
                            label: strings.t("padding")
                            from: 0
                            to: 64
                            value: root.preferences ? root.preferences.gap : 4
                            foreground: root.fg
                            fontFamily: root.family
                            fieldWidth: Commons.Style.space(120)
                            onModified: value => { if (root.preferences) root.preferences.save({gap_px: value}) }
                        }
                        Label { width: parent.width; text: strings.t("padding_help"); opacity: .7 }
                        Label { text: strings.t("color") }
                        Grid {
                            width: parent.width
                            columns: 2
                            spacing: Commons.Style.space(8)
                            Repeater {
                                model: ["accent", "foreground", "urgent", "custom"]
                                Button {
                                    required property string modelData
                                    readonly property color roleColor: modelData === "accent"
                                        ? Commons.Color.accent
                                        : modelData === "foreground"
                                            ? Commons.Color.foreground
                                            : modelData === "urgent"
                                                ? Commons.Color.urgent
                                                : (root.preferences ? root.preferences.custom : "#4488ff")
                                    width: (parent.width - parent.spacing) / 2
                                    text: strings.t(modelData)
                                    foreground: modelData === "custom" ? root.fg : roleColor
                                    fontFamily: root.family
                                    selected: !!root.preferences && root.preferences.choice === modelData
                                    bordered: true
                                    focusable: true
                                    iconText: "●"
                                    accent: roleColor
                                    onClicked: if (root.preferences) root.preferences.save({preview: {color: modelData}})
                                }
                            }
                        }
                        Column {
                            visible: !!root.preferences && root.preferences.choice === "custom"
                            width: parent.width
                            spacing: Commons.Style.space(10)
                            ColorPicker {
                                width: parent.width
                                value: root.preferences ? root.preferences.custom : "#4488ff"
                                onPicked: color => { if (root.preferences) root.preferences.save({preview: {color: "custom", custom: color}}) }
                            }
                            Label { text: strings.t("hex") }
                            Row {
                                width: parent.width
                                spacing: Commons.Style.space(8)
                                TextField {
                                    id: hex
                                    property int revision: 0
                                    property int pasteRevision: -1
                                    readonly property bool validColor: /^#[0-9a-fA-F]{6}$/.test(text)
                                    width: Math.max(100, parent.width - apply.implicitWidth - parent.spacing)
                                    text: root.preferences ? root.preferences.custom : "#4488ff"
                                    foreground: root.fg
                                    font.family: root.family
                                    // Keep Qt's native clipboard reads disabled in the shared shell;
                                    // explicit pastes use bounded external wl-paste reading.
                                    readOnly: true
                                    cursorVisible: activeFocus
                                    selectByMouse: true
                                    onTextChanged: revision++
                                    onActiveFocusChanged: revision++
                                    Keys.onPressed: event => {
                                        if (event.matches(StandardKey.Paste)) {
                                            if (!paste.running && root.preferences) {
                                                pasteRevision = revision
                                                paste.command = [
                                                    "timeout", "--kill-after=1s", "3s",
                                                    "python3", "-B", root.preferences.settingsScriptPath,
                                                    "--clipboard-color"
                                                ]
                                                paste.running = true
                                            }
                                        } else if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter) {
                                            if (validColor && root.preferences)
                                                root.preferences.save({preview: {custom: text, color: "custom"}})
                                        } else if (event.key === Qt.Key_Backspace || event.key === Qt.Key_Delete) {
                                            var start = selectionStart
                                            var end = selectionEnd
                                            if (start === end) {
                                                if (event.key === Qt.Key_Backspace) start = Math.max(0, start - 1)
                                                else end = Math.min(text.length, end + 1)
                                            }
                                            text = text.slice(0, start) + text.slice(end)
                                            cursorPosition = start
                                        } else if (/^[#0-9a-fA-F]$/.test(event.text)
                                                   && !(event.modifiers & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier))) {
                                            var next = text.slice(0, selectionStart) + event.text + text.slice(selectionEnd)
                                            var position = selectionStart + 1
                                            if (/^#?[0-9a-fA-F]{0,6}$/.test(next)) {
                                                text = next
                                                cursorPosition = position
                                            }
                                        } else return
                                        event.accepted = true
                                    }
                                    Process {
                                        id: paste
                                        stdout: StdioCollector { id: clipboard }
                                        onExited: function(code) {
                                            var color = clipboard.text.trim()
                                            if (code === 0 && hex.activeFocus && hex.revision === hex.pasteRevision
                                                && /^#[0-9a-fA-F]{6}$/.test(color)) {
                                                hex.text = color
                                            }
                                        }
                                    }
                                }
                                Button {
                                    id: apply
                                    text: strings.t("apply")
                                    foreground: root.fg
                                    fontFamily: root.family
                                    bordered: true
                                    focusable: true
                                    enabled: hex.validColor
                                    onClicked: if (root.preferences) root.preferences.save({preview: {custom: hex.text, color: "custom"}})
                                }
                            }
                        }
                        Label {
                            text: strings.t("opacity", "Opacity · %1%").arg(Commons.I18n.formatNumber(Math.round(opacity.liveValue)))
                        }
                        PanelSlider {
                            id: opacity
                            width: parent.width
                            bar: root.bar
                            minimum: 5
                            maximum: 80
                            step: 1
                            integer: true
                            value: Math.round((root.preferences ? root.preferences.previewOpacity : 0.35) * 100)
                            fillColor: Commons.Color.accent
                            knobColor: root.fg
                            onMoved: value => { if (root.preferences) root.preferences.save({preview: {opacity: Math.round(value) / 100}}) }
                            onReleased: value => { if (root.preferences) root.preferences.save({preview: {opacity: Math.round(value) / 100}}) }
                        }
                        Rectangle {
                            width: parent.width
                            height: Commons.Style.space(68)
                            radius: Commons.Style.cornerRadius
                            color: Commons.Color.popups.background
                            border.width: 1
                            border.color: Commons.Color.muted
                            Rectangle {
                                anchors.fill: parent
                                anchors.margins: Commons.Style.space(4)
                                radius: Commons.Style.cornerRadius
                                color: root.preferences ? root.preferences.shade : Commons.Util.alpha(Commons.Color.accent, 0.35)
                                border.width: 2
                                border.color: root.preferences ? root.preferences.baseColor : Commons.Color.accent
                            }
                            Label { anchors.centerIn: parent; text: strings.t("sample") }
                        }
                        Label { width: parent.width; text: (root.preferences && root.preferences.error) || strings.t("saved"); opacity: .7 }
                    }
                }
            }
        }
    }
}
