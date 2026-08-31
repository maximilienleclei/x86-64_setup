import logging
import os
import xml.etree.ElementTree as ET

from util.shell import build_path

log = logging.getLogger(__name__)

def _setup_numpad_xkb() -> None:
    """Add XKB variant that maps numpad keys to accented characters.

    Appends a 'numpad_accents' variant to the US symbols file and registers
    it in evdev.xml for every host. The KDE layout is set in
    o_configure_session.
    """
    # /usr/share/X11/xkb is an absolute symlink (-> /usr/share/xkeyboard-config-2)
    # that escapes the build root when followed. Resolve it within the build root.
    xkb_target = os.readlink(build_path("/usr/share/X11/xkb"))
    xkb_dir = build_path(xkb_target)

    # Append variant to US symbols file
    us_symbols = xkb_dir / "symbols" / "us"
    with open(us_symbols, "a") as f:
        f.write("""
// US layout with French accented characters on the numpad for desktop
partial xkb_symbols "numpad_accents" {
    include "us(basic)"
    key <NMLK> { [ acircumflex ] };
    key <KP1>  { [ idiaeresis ] };
    key <KP2>  { [ ocircumflex ] };
    key <KP3>  { [ ucircumflex ] };
    key <KP4>  { [ ecircumflex ] };
    key <KP5>  { [ egrave ] };
    key <KP6>  { [ icircumflex ] };
    key <KP7>  { [ agrave ] };
    key <KP8>  { [ ccedilla ] };
    key <KP9>  { [ eacute ] };
    key <KP0>  { [ ugrave ] };
};
""")
    log.info("Appended numpad_accents variant to %s", us_symbols)

    # Register variant in evdev.xml so KDE recognizes it
    evdev_xml = xkb_dir / "rules" / "evdev.xml"
    tree = ET.parse(evdev_xml)
    for layout in tree.findall(".//layoutList/layout"):
        name = layout.find("configItem/name")
        if name is not None and name.text == "us":
            vlist = layout.find("variantList")
            variant = ET.SubElement(vlist, "variant")
            config = ET.SubElement(variant, "configItem")
            ET.SubElement(config, "name").text = "numpad_accents"
            ET.SubElement(config, "description").text = "English (US, with French numpad accents)"
            break
    ET.indent(tree, space="  ")
    tree.write(str(evdev_xml), xml_declaration=True, encoding="UTF-8")
    log.info("Registered numpad_accents variant in %s", evdev_xml)
