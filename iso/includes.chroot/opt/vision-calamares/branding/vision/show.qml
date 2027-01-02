import QtQuick 2.0
import calamares.slideshow 1.0

Presentation {
    id: presentation

    Rectangle {
        anchors.fill: parent
        color: "#090a10"
    }

    Slide {
        anchors.fill: parent
        Column {
            anchors.centerIn: parent
            spacing: 14
            width: parent.width * 0.82
            Image {
                anchors.horizontalCenter: parent.horizontalCenter
                source: "vision-logo.png"
                width: 96
                height: 96
                fillMode: Image.PreserveAspectFit
            }
            Text {
                anchors.horizontalCenter: parent.horizontalCenter
                text: "Installing Vision OS"
                font.pixelSize: 30
                font.bold: true
                color: "#ffffff"
            }
            Text {
                anchors.horizontalCenter: parent.horizontalCenter
                text: "Intelligence. Built In.  •  Built by Ansar Shaikh"
                font.pixelSize: 16
                color: "#fb7185"
            }
            Text {
                anchors.horizontalCenter: parent.horizontalCenter
                width: parent.width
                wrapMode: Text.WordWrap
                horizontalAlignment: Text.AlignHCenter
                text: "A sleek, animated Wayland desktop with offline AI, smart compressed memory management, and full Linux app compatibility."
                font.pixelSize: 14
                color: "#d4d4d8"
            }
        }
    }

    Slide {
        anchors.fill: parent
        Column {
            anchors.centerIn: parent
            spacing: 14
            width: parent.width * 0.8
            Text {
                anchors.horizontalCenter: parent.horizontalCenter
                text: "Smooth Desktop & Smart Memory"
                font.pixelSize: 28
                font.bold: true
                color: "#ffffff"
            }
            Text {
                anchors.horizontalCenter: parent.horizontalCenter
                width: parent.width
                wrapMode: Text.WordWrap
                horizontalAlignment: Text.AlignHCenter
                text: "Animated Wayfire windows, frosted top menu bar, floating dock, Vision Search (Super+Space), Mission Control (Super+Tab), 3-finger Space swipes, and zstd compressed RAM swap (zram)."
                font.pixelSize: 14
                color: "#d4d4d8"
            }
        }
    }

    Slide {
        anchors.fill: parent
        Column {
            anchors.centerIn: parent
            spacing: 14
            width: parent.width * 0.8
            Text {
                anchors.horizontalCenter: parent.horizontalCenter
                text: "Runs All Your Linux Apps"
                font.pixelSize: 28
                font.bold: true
                color: "#ffffff"
            }
            Text {
                anchors.horizontalCenter: parent.horizontalCenter
                width: parent.width
                wrapMode: Text.WordWrap
                horizontalAlignment: Text.AlignHCenter
                text: "Native Debian .deb packages, Flatpak with Flathub pre-configured, AppImage (FUSE2 & FUSE3), Wayland, XWayland, and Qt5/Qt6 desktop portals work out of the box."
                font.pixelSize: 14
                color: "#d4d4d8"
            }
        }
    }

    Slide {
        anchors.fill: parent
        Column {
            anchors.centerIn: parent
            spacing: 14
            width: parent.width * 0.8
            Text {
                anchors.horizontalCenter: parent.horizontalCenter
                text: "Private, Sealed Offline AI"
                font.pixelSize: 28
                font.bold: true
                color: "#ffffff"
            }
            Text {
                anchors.horizontalCenter: parent.horizontalCenter
                width: parent.width
                wrapMode: Text.WordWrap
                horizontalAlignment: Text.AlignHCenter
                text: "Local CPU-only LLM + offline Whisper STT + Piper TTS protected by read-only integrity verification and 3-tier safety approvals. Created by Ansar Shaikh."
                font.pixelSize: 14
                color: "#d4d4d8"
            }
        }
    }
}
