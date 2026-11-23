-- Core vertical-slice probe for the Language Journal.
-- The displayed dialogue is a real event from logs/capture_first_enriched.jsonl.
-- Voice audio remains in the game's original language PAKs and is played by
-- the already-tested local audio bridge after this UI logs a fixed marker.

LJUIProbe = {
  dialogVisible = false,
  selectedVoice = "czech",
  lineNumber = 1,
  totalCapturedLines = 62,
  dialogue = {
    russian = "Эй! Иди сюда!",
    czech = "Hej! Pojď sem!",
    english = "Hey! Come here!",
    textKey = "cert_suchy_cert_jsem_nast_JrzF",
    voicePath = "Localization/dialog/kutnohorsko/hladAZmar/drus_cert_suchy_cert_jsem_nast_JrzF"
  }
}

local function log(message)
  System.LogAlways("[LJ_CORE_SLICE] " .. tostring(message))
end

local function emitPlaybackMarker(language)
  if language == "czech" then
    System.LogAlways("[LJBRIDGE_TEST] PLAY_CZECH")
  elseif language == "english" then
    System.LogAlways("[LJBRIDGE_TEST] PLAY_ENGLISH")
  else
    return
  end

  -- The game logger buffers the first line in some situations. The flush
  -- sentinel is harmless and was confirmed to make the audio bridge react
  -- immediately in the previous in-game test.
  System.LogAlways("[LJBRIDGE_TEST] FLUSH")
end

local function selectedVoiceLabel()
  if LJUIProbe.selectedVoice == "czech" then
    return "Čeština / Czech"
  end
  return "English"
end

local function buildDialogText()
  local line = LJUIProbe.dialogue
  return string.format(
    "LANGUAGE JOURNAL • %d/%d\n\nRU: %s\nCS: %s\nEN: %s\n\nVOICE: %s\nKEY: %s",
    LJUIProbe.lineNumber,
    LJUIProbe.totalCapturedLines,
    line.russian,
    line.czech,
    line.english,
    selectedVoiceLabel(),
    line.textKey
  )
end

function LJUIProbe.ShowDialog()
  log("DIALOG_OPEN_REQUEST")

  local showOk, showResult = pcall(function()
    return UIAction.ShowElement("ApseModalDialog", -1)
  end)
  log("SHOW_ELEMENT " .. (showOk and tostring(showResult) or tostring(showResult)))

  local callOk, callResult = pcall(function()
    return UIAction.CallFunction(
      "ApseModalDialog",
      -1,
      "OpenInfoDialog",
      buildDialogText(),
      "confirm",
      "PLAY CURRENT VOICE"
    )
  end)

  log("OPEN_DIALOG " .. (callOk and tostring(callResult) or tostring(callResult)))
  LJUIProbe.dialogVisible = showOk and showResult == true and callOk
end

function LJUIProbe.CloseDialog()
  log("DIALOG_CLOSE_REQUEST")
  LJUIProbe.dialogVisible = false

  pcall(function()
    UIAction.CallFunction("ApseModalDialog", -1, "CloseInfoDialog")
  end)
  pcall(function()
    UIAction.HideElement("ApseModalDialog", -1)
  end)
end

function LJUIProbe.ToggleDialog()
  if LJUIProbe.dialogVisible then
    LJUIProbe.CloseDialog()
  else
    LJUIProbe.ShowDialog()
  end
end

function LJUIProbe.OnDialogConfirmed(elementName, instanceId, eventName, argTable)
  log("PLAY_BUTTON_CLICKED " .. tostring(LJUIProbe.selectedVoice))
  emitPlaybackMarker(LJUIProbe.selectedVoice)

  if LJUIProbe.selectedVoice == "czech" then
    LJUIProbe.selectedVoice = "english"
  else
    LJUIProbe.selectedVoice = "czech"
  end

  -- Refresh the same built-in modal so its voice label follows the next click.
  LJUIProbe.CloseDialog()
  LJUIProbe.ShowDialog()
end

function LJUIProbe.ShowHudProbe()
  pcall(function()
    UIAction.CallFunction(
      "hud",
      -1,
      "ShowInfoText",
      "LANGUAGE JOURNAL UI TEST",
      10,
      6000,
      true
    )
  end)
end

System.AddCCommand("lj_ui_probe", "LJUIProbe.ShowHudProbe()", "Language Journal HUD test")
System.AddCCommand("lj_dialog_probe", "LJUIProbe.ShowDialog()", "Open Language Journal core slice")
System.AddCCommand("lj_dialog_close", "LJUIProbe.CloseDialog()", "Close Language Journal core slice")
System.AddCCommand("lj_journal_toggle", "LJUIProbe.ToggleDialog()", "Toggle Language Journal core slice")

local listenerOk, listenerResult = pcall(function()
  return UIAction.RegisterElementListener(
    LJUIProbe,
    "ApseModalDialog",
    -1,
    "OnInfoDialogConfirmClicked",
    "OnDialogConfirmed"
  )
end)
log("LISTENER " .. (listenerOk and tostring(listenerResult) or tostring(listenerResult)))

local bindOk, bindResult = pcall(function()
  return System.ExecuteCommand("bind 'home' lj_journal_toggle")
end)
log("HOME_BIND " .. (bindOk and tostring(bindResult) or tostring(bindResult)))
log("BOOTSTRAP_READY")
