cmake_minimum_required(VERSION 3.25)
project(translucent_backgrounds CXX)

set(CMAKE_CXX_STANDARD 23)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_AUTOMOC ON)

find_package(ECM REQUIRED NO_MODULE)
list(APPEND CMAKE_MODULE_PATH ${ECM_MODULE_PATH})
find_package(Qt6 REQUIRED COMPONENTS Core DBus Gui Quick Widgets) # KWin links them all
set(KDE_INSTALL_USE_QT_SYS_PATHS ON) # /usr/lib/qt6/plugins, where KWin looks
include(KDEInstallDirs)
include(KDECMakeSettings)
set(CMAKE_LIBRARY_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin") # kcoreaddons_add_plugin asks for it

find_package(KF6 REQUIRED COMPONENTS CoreAddons)
find_package(KWin REQUIRED)

kcoreaddons_add_plugin(x86-64-setup-translucent-backgrounds
    SOURCES translucent_backgrounds.cpp
    INSTALL_NAMESPACE "kwin/effects/plugins")
qt_add_resources(x86-64-setup-translucent-backgrounds shaders
    PREFIX "/translucent_backgrounds" FILES background.frag)
target_link_libraries(x86-64-setup-translucent-backgrounds Qt6::Core Qt6::Gui KF6::CoreAddons KWin::kwin)
