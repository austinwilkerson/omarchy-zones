import QtQuick
import qs.Commons as Commons

// Embedded HSV picker avoids losing the settings popup to a separate dialog.
Column {
    id: root
    property color value: "#4488ff"
    property real hue: value.hsvHue < 0 ? 0 : value.hsvHue
    property real saturation: value.hsvSaturation
    property real brightness: value.hsvValue
    readonly property color selectedColor: Qt.hsva(hue, saturation, brightness, 1)
    readonly property bool interacting: squareMouse.pressed || hueMouse.pressed
    onValueChanged: {
        // Preserve the user's hue when an achromatic color (white/black/gray) arrives.
        if (value.hsvHue >= 0) hue = value.hsvHue
        saturation = value.hsvSaturation
        brightness = value.hsvValue
    }
    signal editingStarted()
    signal picked(string color)
    function sync(color) {
        if (color.hsvHue >= 0) hue = color.hsvHue
        saturation = color.hsvSaturation
        brightness = color.hsvValue
    }
    spacing: Commons.Style.space(10)
    function commit() { picked(String(selectedColor)) }
    function select(x, y) {
        if (square.width <= 0 || square.height <= 0) return
        saturation = Math.max(0, Math.min(1, x / square.width))
        brightness = 1 - Math.max(0, Math.min(1, y / square.height))
    }
    function selectHue(x) {
        if (hueBar.width <= 0) return
        hue = Math.max(0, Math.min(1, x / hueBar.width))
    }
    function nudgeSV(ds, dv) {
        editingStarted()
        saturation = Math.max(0, Math.min(1, saturation + ds))
        brightness = Math.max(0, Math.min(1, brightness + dv))
        commit()
    }
    function nudgeHue(dh) {
        editingStarted()
        hue = Math.max(0, Math.min(1, hue + dh))
        commit()
    }

    Rectangle {
        id: square
        width: parent.width
        height: Commons.Style.space(130)
        radius: Commons.Style.cornerRadius
        clip: true
        color: Qt.hsva(root.hue, 1, 1, 1)
        activeFocusOnTab: true

        Keys.onPressed: event => {
            var step = (event.modifiers & Qt.ShiftModifier) ? 0.01 : 0.05
            if (event.key === Qt.Key_Left) root.nudgeSV(-step, 0)
            else if (event.key === Qt.Key_Right) root.nudgeSV(step, 0)
            else if (event.key === Qt.Key_Up) root.nudgeSV(0, step)
            else if (event.key === Qt.Key_Down) root.nudgeSV(0, -step)
            else return
            event.accepted = true
        }

        Rectangle {
            anchors.fill: parent
            radius: square.radius
            gradient: Gradient {
                orientation: Gradient.Horizontal
                GradientStop { position: 0; color: "white" }
                GradientStop { position: 1; color: "transparent" }
            }
        }
        Rectangle {
            anchors.fill: parent
            radius: square.radius
            gradient: Gradient {
                GradientStop { position: 0; color: "transparent" }
                GradientStop { position: 1; color: "black" }
            }
        }
        Item {
            id: reticle
            readonly property real size: Math.max(12, Commons.Style.space(14))
            x: root.saturation * square.width - width / 2
            y: (1 - root.brightness) * square.height - height / 2
            width: size
            height: size
            Rectangle {
                anchors.fill: parent
                radius: width / 2
                color: "transparent"
                border.color: Qt.rgba(0, 0, 0, 0.78)
                border.width: Math.max(2, Math.round(Commons.Style.space(3)))
            }
            Rectangle {
                anchors.fill: parent
                anchors.margins: Math.max(1, Math.round(Commons.Style.space(1.5)))
                radius: width / 2
                color: "transparent"
                border.color: "white"
                border.width: Math.max(1.5, Math.round(Commons.Style.space(2)))
            }
        }
        Rectangle {
            anchors.fill: parent
            radius: square.radius
            color: "transparent"
            border.color: Commons.Color.accent
            border.width: 2
            visible: square.activeFocus
        }
        MouseArea {
            id: squareMouse
            anchors.fill: parent
            cursorShape: Qt.CrossCursor
            onPressed: mouse => {
                square.forceActiveFocus()
                root.editingStarted()
                root.select(mouse.x, mouse.y)
            }
            onPositionChanged: mouse => { if (pressed) root.select(mouse.x, mouse.y) }
            onReleased: root.commit()
        }
    }

    Rectangle {
        id: hueBar
        width: parent.width
        height: Commons.Style.space(22)
        radius: Commons.Style.cornerRadius
        clip: true
        activeFocusOnTab: true
        gradient: Gradient {
            orientation: Gradient.Horizontal
            GradientStop { position: 0; color: "#ff0000" }
            GradientStop { position: 0.16667; color: "#ffff00" }
            GradientStop { position: 0.33333; color: "#00ff00" }
            GradientStop { position: 0.5; color: "#00ffff" }
            GradientStop { position: 0.66667; color: "#0000ff" }
            GradientStop { position: 0.83333; color: "#ff00ff" }
            GradientStop { position: 1; color: "#ff0000" }
        }

        Keys.onPressed: event => {
            var step = (event.modifiers & Qt.ShiftModifier) ? 0.01 : 0.05
            if (event.key === Qt.Key_Left) root.nudgeHue(-step)
            else if (event.key === Qt.Key_Right) root.nudgeHue(step)
            else return
            event.accepted = true
        }

        Item {
            id: hueHandle
            readonly property real handleWidth: Math.max(8, Commons.Style.space(10))
            width: handleWidth
            height: parent.height
            x: Math.max(0, Math.min(hueBar.width - width, root.hue * hueBar.width - width / 2))
            Rectangle {
                anchors.fill: parent
                radius: Math.max(2, Commons.Style.cornerRadius / 2)
                color: "transparent"
                border.color: Qt.rgba(0, 0, 0, 0.78)
                border.width: Math.max(2, Math.round(Commons.Style.space(3)))
            }
            Rectangle {
                anchors.fill: parent
                anchors.margins: Math.max(1, Math.round(Commons.Style.space(1.5)))
                radius: Math.max(1, Commons.Style.cornerRadius / 2)
                color: "transparent"
                border.color: "white"
                border.width: Math.max(1.5, Math.round(Commons.Style.space(2)))
            }
        }
        Rectangle {
            anchors.fill: parent
            radius: hueBar.radius
            color: "transparent"
            border.color: Commons.Color.accent
            border.width: 2
            visible: hueBar.activeFocus
        }
        MouseArea {
            id: hueMouse
            anchors.fill: parent
            cursorShape: Qt.PointingHandCursor
            onPressed: mouse => {
                hueBar.forceActiveFocus()
                root.editingStarted()
                root.selectHue(mouse.x)
            }
            onPositionChanged: mouse => { if (pressed) root.selectHue(mouse.x) }
            onReleased: root.commit()
        }
    }
}
