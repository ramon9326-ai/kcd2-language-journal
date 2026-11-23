-- Core vertical-slice probe for the Language Journal.
-- Russian is always visible as the reference line. The two fixed actions
-- display Czech/English text and play that language's original voice.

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
  System.LogAlways("[LJBRIDGE_TEST] FLUSH")
end

local function buildDialogText()
  return string.format("RU: %s", LJUIProbe.dialogue.russian)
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
      "CS: " .. LJUIProbe.dialogue.czech,
      "EN: " .. LJUIProbe.dialogue.english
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

local function refreshDialog()
  LJUIProbe.CloseDialog()
  LJUIProbe.ShowDialog()
end

function LJUIProbe.PlayCzech(elementName, instanceId, eventName, argTable)
  log("PLAY_CZECH_TEXT_AND_VOICE")
  emitPlaybackMarker("czech")
  refreshDialog()
end

function LJUIProbe.PlayEnglish(elementName, instanceId, eventName, argTable)
  log("PLAY_ENGLISH_TEXT_AND_VOICE")
  emitPlaybackMarker("english")
  refreshDialog()
end

function LJUIProbe.ShowHudProbe()
  pcall(function()
    UIAction.CallFunction("hud", -1, "ShowInfoText", "LANGUAGE JOURNAL UI TEST", 10, 6000, true)
  end)
end

System.AddCCommand("lj_ui_probe", "LJUIProbe.ShowHudProbe()", "Language Journal UI test")
System.AddCCommand("lj_dialog_probe", "LJUIProbe.ShowDialog()", "Open Language Journal core slice")
System.AddCCommand("lj_dialog_close", "LJUIProbe.CloseDialog()", "Close Language Journal core slice")
System.AddCCommand("lj_journal_toggle", "LJUIProbe.ToggleDialog()", "Toggle Language Journal core slice")

local czechListenerOk, czechListenerResult = pcall(function()
  return UIAction.RegisterElementListener(
    LJUIProbe,
    "ApseModalDialog",
    -1,
    "OnQuestionDialogConfirmClicked",
    "PlayCzech"
  )
end)
log("CZECH_LISTENER " .. tostring(czechListenerResult))

local englishListenerOk, englishListenerResult = pcall(function()
  return UIAction.RegisterElementListener(
    LJUIProbe,
    "ApseModalDialog",
    -1,
    "OnQuestionDialogCancelClicked",
    "PlayEnglish"
  )
end)
log("ENGLISH_LISTENER " .. tostring(englishListenerResult))

local bindOk, bindResult = pcall(function()
  return System.ExecuteCommand("bind 'home' lj_journal_toggle")
end)
log("HOME_BIND " .. tostring(bindResult))
log("BOOTSTRAP_READY")
