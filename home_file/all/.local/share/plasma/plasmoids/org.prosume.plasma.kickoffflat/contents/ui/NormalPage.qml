/*
 * SPDX-FileCopyrightText: 2021 Noah Davis <noahadvs@gmail.com>
 * SPDX-License-Identifier: LGPL-2.0-or-later
 */

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Templates as T

EmptyPage {
    id: root
    property real preferredSideBarWidth: 0

    contentItem: HorizontalStackView {
        id: stackView
        focus: true
        initialItem: ApplicationsPage {
            id: applicationsPage
            preferredSideBarWidth: 0
        }
        Connections {
            target: footer.tabBar
            function onCurrentIndexChanged() {
                if (applicationsPage.sideBarItem) {
                    applicationsPage.sideBarItem.currentIndex = footer.tabBar.currentIndex
                }
            }
        }
    }

    footer: Footer {
        id: footer
        preferredTabBarWidth: root.preferredSideBarWidth
        Binding {
            target: kickoff
            property: "footer"
            value: footer
            restoreMode: Binding.RestoreBinding
        }
        // Eat down events to prevent them from reaching the contentArea or searchField
        Keys.onDownPressed: event => {}
    }
}
