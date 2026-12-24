-- Exercise the policy's decisions without starting an audio server.
local hooks = {}
package.preload["common-utils"] = function()
  return { parseParam = function(param) return param end }
end
function Constraint(value) return value end
function EventInterest(value) return value end
function SimpleEventHook(hook)
  function hook:register() hooks[self.name] = self end
  return hook
end
dofile(arg[1])

local function device(address, without_sbc)
  return {
    properties = { ["api.bluez5.address"] = address },
    iterate_params = function()
      local profiles = {
        { name = "headset-head-unit", priority = 999, available = "yes" },
        { name = "a2dp-sink-sbc", priority = 10,
          available = without_sbc and "no" or "yes" },
        { name = "a2dp-sink-sbc_xq", priority = 15, available = "yes" },
        { name = "a2dp-sink", priority = 20, available = "yes" },
        { name = "a2dp-sink-missing", priority = 30, available = "no" },
      }
      local index = 0
      return function() index = index + 1; return profiles[index] end
    end,
  }
end

local function event(subject, factory)
  return {
    get_subject = function() return subject end,
    get_data = function() return factory end,
    set_data = function(self, key, value) self[key] = value end,
    stop_processing = function(self) self.stopped = true end,
  }
end

local bose = device("60:AB:D2:B0:FF:71")
local other = device("00:11:22:33:44:55")
local selection = event(bose)
hooks["custom/bose-stereo-select"].execute(selection)
assert(selection["selected-profile"].name == "a2dp-sink-sbc")
-- Without SBC, the stereo profile of the highest priority
local no_sbc = event(device("60:AB:D2:B0:FF:71", true))
hooks["custom/bose-stereo-select"].execute(no_sbc)
assert(no_sbc["selected-profile"].name == "a2dp-sink")
local untouched = event(other)
hooks["custom/bose-stereo-select"].execute(untouched)
assert(untouched["selected-profile"] == nil)

for _, subject in ipairs({bose, other}) do
  local loopback = event(subject)
  hooks["custom/bose-no-microphone"].execute(loopback)
  assert((loopback.stopped == true) == (subject == bose))
  for _, factory in ipairs({"api.bluez5.sco.source", "api.bluez5.a2dp.sink"}) do
    local node = event(subject, factory)
    hooks["custom/bose-no-capture-node"].execute(node)
    assert((node.stopped == true) ==
        (subject == bose and factory == "api.bluez5.sco.source"))
  end
end

-- Some PipeWire objects identify the same device by card name instead.
bose.properties = { ["device.name"] = "bluez_card.60_AB_D2_B0_FF_71" }
local named = event(bose)
hooks["custom/bose-no-microphone"].execute(named)
assert(named.stopped)
