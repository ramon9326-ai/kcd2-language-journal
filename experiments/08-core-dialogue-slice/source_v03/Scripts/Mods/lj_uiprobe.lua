-- Core vertical-slice probe for the Language Journal.
-- The displayed dialogue is a real event from logs/capture_first_enriched.jsonl.
-- Voice audio remains in the game's original language PAKs and is played by
-- the already-tested local audio bridge after this UI logs a fixed marker.

LJUIProbe = {
  dialogVisible = false,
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
  -- The follow-up line flushes the request through the game file logger.
  System.LogAlways("[LJBRIDGE_TEST] FLUSH")
end

local function buildDialogText()
  local line = LJUIProbe.dialogue
  return string.format(
    "LANGUAGE JOURNAL • %d/%d\n\nRU: %s\nCS: %s\nEN: %s\n\nKEY: %s",
    LJUIProbe.lineNumber,
    LJUIProbe.totalCapturedLines,
    line.russian,
    line.czech,
    line.english,
    line.textKey
  )
end

function LJUIProbe.ShowDialog()
  log("DIALOG_OPEN_REQUEST")
  local showOk, showResult = pcall(function()
    return UIAction.ShowElement("ApseModalDialog", -1)
  end)
  log("SHOW_ELEMENT " .. tostring(showResult))

  local callOk, callResult = pcall(function()
    return UIAction.CallFunction(
      "ApseModalDialog",
      -1,
      "OpenQuestionDialog",
      buildDialogText(),
      "confirm",
      "cancel",
      "PLAY CZECH AUDIO",
      "PLAY ENGLISH AUDIO"
    )
  end)
  log("OPEN_QUESTION_DIALOG " .. tostring(callResult))
  LJUIProbe.dialogVisible = showOk and showResult == true and callOk
end

function LJUIProbe.CloseDialog()
  log("DIALOG_CLOSE_REQUEST")
  LJUIProbe.dialogVisible = false
  pcall(function()
    UIAction.CallFunction("ApseModalDialog", -1, "CloseQuestionDialog")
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

local function playAndRefresh(language)
  log("PLAY_BUTTON_CLICKED " .. language)
  emitPlaybackMarker(language)
  LJUIProbe.CloseDialog()
  LJUIProbe.ShowDialog()
end

function LJUIProbe.OnCzechSelected(elementName, instanceId, eventName, argTable)
  playAndRefresh("czech")
end

function LJUIProbe.OnEnglishSelected(elementName, instanceId, eventName, argTable)
  playAndRefresh("english")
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

local listenerConfirmOk, listenerConfirmResult = pcall(function()
  return UIAction.RegisterElementListener(
    LJUIProbe,
    "ApseModalDialog",
    -1,
    "OnQuestionDialogConfirmClicked",
    "OnCzechSelected"
  )
end)
log("CZECH_LISTENER " .. tostring(listenerConfirmResult))

local listenerCancelOk, listenerCancelResult = pcall(function()
  return UIAction.RegisterElementListener(
    LJUIProbe,
    "ApseModalDialog",
    -1,
    "OnQuestionDialogCancelClicked",
    "OnEnglishSelected"
  )
end)
log("ENGLISH_LISTENER " .. tostring(listenerCancelResult))

local bindOk, bindResult = pcall(function()
  return System.ExecuteCommand("bind 'home' lj_journal_toggle")
end)
log("HOME_BIND " .. tostring(bindResult))
log("BOOTSTRAP_READY")
