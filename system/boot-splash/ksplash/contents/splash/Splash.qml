/* Goes on with the loop of the boot animation while the desktop starts. The
   images are those of the Plymouth theme, put in images/ by scripts/boot-splash.sh. */
import QtQuick

Rectangle {
    id: root
    color: "black"

    property int stage          // set by ksplashqml
    property int frame: 0
    readonly property real size: Math.min(width / 1920, height / 1080)

    // places: from the centre of the screen, written by scripts/make-boot-splash.py
    readonly property point logoAt: Qt.point(-624, -228)
    readonly property point loopAt: Qt.point(-598, -200)
    readonly property int loopCount: 100
    // end of places

    Image {
        source: "images/logo.png"
        x: root.width / 2 + root.logoAt.x * root.size
        y: root.height / 2 + root.logoAt.y * root.size
        width: implicitWidth * root.size
        height: implicitHeight * root.size
    }

    Image {
        source: "images/loop-" + root.frame + ".png"
        x: root.width / 2 + root.loopAt.x * root.size
        y: root.height / 2 + root.loopAt.y * root.size
        width: implicitWidth * root.size
        height: implicitHeight * root.size
    }

    Timer {
        interval: 40
        running: true
        repeat: true
        onTriggered: root.frame = (root.frame + 1) % root.loopCount
    }
}
