#!/usr/bin/env python3
# Enable KDE Night Color with timing-based mode via DBus
# This ensures Night Color is actually activated, not just configured

import dbus

# NightColorMode enum from KWin source
# https://github.com/KDE/kwin/blob/master/colorcorrection/manager.h#L49
NIGHT_COLOR_MODES = {
    'Automatic': 0,  # Automatic based on location
    'Location': 1,   # Based on location (sunrise/sunset)
    'Timings': 2,    # Based on fixed times
    'Constant': 3,   # Always on
}

def enable_night_color():
    """Enable Night Color using DBus interface."""
    try:
        bus = dbus.SessionBus()
        obj = bus.get_object('org.kde.KWin', '/ColorCorrect')
        iface = dbus.Interface(obj, dbus_interface='org.kde.kwin.ColorCorrect')

        # Set Night Color configuration
        # Mode 2 = Timings (uses fixed times from kwinrc)
        # Temperature: 2500K for night (slightly warmer than blue light)
        config = {
            'Active': True,
            'Mode': NIGHT_COLOR_MODES['Timings'],
            'NightTemperature': 2500,
            'DayTemperature': 6500,
            'TransitionTime': 30,
        }

        iface.setNightColorConfig(config)
        print("Night Color enabled with timing-based mode (2500K)")

    except Exception as e:
        print(f"Failed to enable Night Color: {e}")
        return 1

    return 0

if __name__ == '__main__':
    exit(enable_night_color())
