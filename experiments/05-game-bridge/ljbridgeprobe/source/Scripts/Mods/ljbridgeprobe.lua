-- One-way diagnostic markers, no file access and no game-state changes.
LJBridgeProbe = {}
local function EmitMarker(marker)
  System.LogAlways(marker)
  -- KCD2 may flush the previous System.LogAlways message only when another
  -- game-log message arrives. This harmless sentinel nudges the file logger.
  System.LogAlways("[LJBRIDGE_TEST] FLUSH")
end

function LJBridgeProbe.PlayCzech()
  EmitMarker("[LJBRIDGE_TEST] PLAY_CZECH")
end
function LJBridgeProbe.PlayEnglish()
  EmitMarker("[LJBRIDGE_TEST] PLAY_ENGLISH")
end
System.AddCCommand("lj_probe_cs", "LJBridgeProbe.PlayCzech()", "Language Journal bridge test: Czech")
System.AddCCommand("lj_probe_en", "LJBridgeProbe.PlayEnglish()", "Language Journal bridge test: English")
System.LogAlways("[LJBRIDGE_TEST] BOOTSTRAP_READY")
