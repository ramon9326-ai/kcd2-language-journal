-- Sample documented dialogue state without changing the game dialogue.
LJDirectScene = {
  run = 0,
  sequence = 0,
  samplesLeft = 0,
  previous = nil
}

local function clean(value)
  return tostring(value or "-"):gsub("[%c]", " "):sub(1, 160)
end

local function emit(state, actor, source)
  local probe = LJDirectScene
  probe.sequence = probe.sequence + 1
  System.LogAlways(string.format("[LJ_DIRECT_SCENE] %d %d %s %s %s",
    probe.run, probe.sequence, state, (clean(actor):gsub("%s+", "_")), clean(source)))
  -- A second/terminal marker gives the game logger a chance to flush the event.
  System.LogAlways("[LJ_DIRECT_SCENE_FLUSH]")
end

local function readState()
  local actor = player or g_localActor
  local human = actor and actor.human
  if not human or type(human.IsInDialog) ~= "function" then
    return "unavailable", "-", nil
  end
  local ok, inDialog = pcall(human.IsInDialog)
  if not ok or type(inDialog) ~= "boolean" then
    return "unsupported", "-", nil
  end
  local source = nil
  if inDialog and type(human.GetDialogRequestSourceName) == "function" then
    local gotSource, name = pcall(human.GetDialogRequestSourceName)
    if gotSource and type(name) == "string" and name ~= "" then
      source = name
    end
  end
  return inDialog and "in_dialog_or_monologue" or "outside", actor.id, source
end

local function sample(run)
  local probe = LJDirectScene
  if probe.run ~= run or probe.samplesLeft <= 0 then return end
  local state, actor, source = readState()
  local signature = state .. "|" .. tostring(actor) .. "|" .. tostring(source)
  if signature ~= probe.previous then
    emit(state, actor, source)
    probe.previous = signature
  end
  probe.samplesLeft = probe.samplesLeft - 1
  if probe.samplesLeft > 0 then
    Script.SetTimer(100, function() sample(run) end)
  else
    emit("expired")
  end
end

function LJDirectScene.Start()
  local probe = LJDirectScene
  if probe.samplesLeft > 0 then LJDirectScene.Stop() end
  probe.run = probe.run + 1
  probe.sequence = 0
  probe.samplesLeft = 1800
  probe.previous = nil
  emit("started")
  sample(probe.run)
end

function LJDirectScene.Stop()
  if LJDirectScene.samplesLeft <= 0 then return end
  LJDirectScene.samplesLeft = 0
  emit("stopped")
end

System.AddCCommand("lj_direct_scene_start", "LJDirectScene.Start()", "Sample player dialogue state")
System.AddCCommand("lj_direct_scene_stop", "LJDirectScene.Stop()", "Stop dialogue state sampling")
