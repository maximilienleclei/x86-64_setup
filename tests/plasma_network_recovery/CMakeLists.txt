cmake_minimum_required(VERSION 3.25)
project(plasma_network_recovery LANGUAGES CXX)
set(CMAKE_CXX_STANDARD 20)
set(CMAKE_AUTOMOC ON)
find_package(Qt6 REQUIRED COMPONENTS Core DBus Gui Network Qml Widgets Test)
find_package(KF6CoreAddons REQUIRED)
find_package(KF6KIO REQUIRED)
find_package(KF6Config REQUIRED)
find_package(KF6UnitConversion REQUIRED)
# Point PLASMA_SOURCE at the KDE source tree after applying our package patch.
set(weather "${PLASMA_SOURCE}/applets/weather")
set(potd "${PLASMA_SOURCE}/wallpapers/potd/plugins")
file(WRITE "${CMAKE_CURRENT_BINARY_DIR}/weathercontroller_debug.h" "#include <QLoggingCategory>\nnamespace WEATHER { Q_DECLARE_LOGGING_CATEGORY(CONTROLLER) }\n")
file(WRITE "${CMAKE_CURRENT_BINARY_DIR}/debug.h" "#include <QLoggingCategory>\nQ_DECLARE_LOGGING_CATEGORY(WALLPAPERPOTD)\n")
add_executable(recovery_test recovery_test.cpp
    "${weather}/forecastdata.cpp" "${weather}/forecastcontrol.cpp"
    "${weather}/weatherdatamonitor_p.h"
    "${potd}/potdengine.cpp" "${potd}/cachedprovider.cpp")
target_include_directories(recovery_test PRIVATE "${weather}" "${potd}"
    "${CMAKE_CURRENT_BINARY_DIR}" /usr/include/plasma/weather /usr/include/plasma/potdprovider)
# Exercise internal timer/state transitions without changing production visibility.
target_compile_options(recovery_test PRIVATE -fno-access-control)
target_link_libraries(recovery_test PRIVATE Qt6::Test Qt6::DBus Qt6::Qml Qt6::Widgets
    Qt6::Network KF6::UnitConversion KF6::CoreAddons KF6::KIOCore KF6::ConfigCore plasmaweatherdata plasmapotdprovidercore)
enable_testing()
add_test(NAME recovery COMMAND recovery_test)
