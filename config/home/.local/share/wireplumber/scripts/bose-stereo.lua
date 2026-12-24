-- These Bose headphones are playback-only on every managed computer.
-- Keep other Bluetooth headsets' microphone and profile policies unchanged.
local cutils = require ("common-utils")
local address = "60:AB:D2:B0:FF:71"

local function is_bose(device)
  local props = device.properties
  return props["api.bluez5.address"] == address or
      props["device.name"] == "bluez_card." .. address:gsub(":", "_")
end

-- Plain SBC first: on AAC, WirePlumber's own pick, the sound crackled during games
-- (2026-12-23); SBC lowers its bitrate when the radio link is poor instead.
-- Any other stereo profile, by priority, if the headphones offer no SBC.
local preferred = "a2dp-sink-sbc"

local function stereo_profile(device)
  local best = nil
  for param in device:iterate_params("EnumProfile") do
    local profile = cutils.parseParam(param, "EnumProfile")
    if profile and profile.name:find("^a2dp%-sink") and
        profile.available ~= "no" then
      if profile.name == preferred then return profile end
      if not best or profile.priority > best.priority then best = profile end
    end
  end
  return best
end

SimpleEventHook {
  name = "custom/bose-stereo-select",
  before = { "device/find-calling-profile", "device/find-stored-profile",
      "device/find-preferred-profile", "device/find-best-profile" },
  interests = {
    EventInterest { Constraint { "event.type", "=", "select-profile" } },
  },
  execute = function(event)
    local device = event:get_subject()
    if is_bose(device) then
      local profile = stereo_profile(device)
      if profile then event:set_data("selected-profile", profile) end
    end
  end,
}:register()

-- WirePlumber normally exposes a virtual microphone even in A2DP mode, and
-- switches to HFP when an application records from it. Do not create it here.
SimpleEventHook {
  name = "custom/bose-no-microphone",
  before = "monitor/bluez/create-loopback-node",
  interests = {
    EventInterest {
      Constraint { "event.type", "=", "create-bluez-device-loopback-node" },
    },
  },
  execute = function(event)
    if is_bose(event:get_subject()) then event:stop_processing() end
  end,
}:register()

-- Also suppress the real SCO microphone node if a client explicitly requests
-- a call profile. Normal recording applications have no Bose source to open.
SimpleEventHook {
  name = "custom/bose-no-capture-node",
  before = "monitor/bluez/name-node",
  interests = {
    EventInterest {
      Constraint { "event.type", "=", "create-bluez-device-node" },
    },
  },
  execute = function(event)
    if is_bose(event:get_subject()) and
        event:get_data("factory") == "api.bluez5.sco.source" then
      event:stop_processing()
    end
  end,
}:register()
