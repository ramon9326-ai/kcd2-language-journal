-- Core vertical-slice probe for the Language Journal.
-- Text language and voice language are independent. Russian is the default
-- text language and intentionally has no audio action.

LJUIProbe = {
  dialogVisible = false,
  lineNumber = 1,
  totalCapturedLines = 1,
  textLanguage = "russian",
  voiceLanguage = "czech",
  dialogue = {
    russian = "Эй! Иди сюда!",
    czech = "Hej! Pojď sem!",
    english = "Hey! Come here!",
    textKey = "cert_suchy_cert_jsem_nast_JrzF"
  }
}

local textOrder = { "russian", "czech", "english" }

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

local function textCode()
  if LJUIProbe.textLanguage == "czech" then return "CS" end
  if LJUIProbe.textLanguage == "english" then return "EN" end
  return "RU"
end

local function voiceCode()
  return LJUIProbe.voiceLanguage == "english" and "EN" or "CS"
end

local function buildDialogText()
  local line = LJUIProbe.dialogue
  local text = line.russian
  if LJUIProbe.textLanguage == "czech" then
    text = line.czech
  elseif LJUIProbe.textLanguage == "english" then
    text = line.english
  end
  return string.format("TEST %d/%d  %s: %s  VOICE: %s", LJUIProbe.lineNumber,
    LJUIProbe.totalCapturedLines, textCode(), text, voiceCode())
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
      "TEXT",
      "VOICE"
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

function LJUIProbe.CycleTextLanguage(elementName, instanceId, eventName, argTable)
  local index = 1
  for i, language in ipairs(textOrder) do
    if language == LJUIProbe.textLanguage then
      index = i
      break
    end
  end
  index = index % #textOrder + 1
  LJUIProbe.textLanguage = textOrder[index]
  log("TEXT_LANGUAGE " .. textCode())
  refreshDialog()
end

function LJUIProbe.PlayCurrentVoice(elementName, instanceId, eventName, argTable)
  local language = LJUIProbe.voiceLanguage
  log("PLAY_VOICE " .. language .. " TEXT_STAYS_" .. textCode())
  emitPlaybackMarker(language)
  LJUIProbe.voiceLanguage = language == "czech" and "english" or "czech"
  refreshDialog()
end

function LJUIProbe.ShowHudProbe()
  pcall(function()
    UIAction.CallFunction("hud", -1, "ShowInfoText", "LANGUAGE JOURNAL UI TEST", 10, 6000, true)
  end)
end

System.AddCCommand("lj_ui_probe", "LJUIProbe.ShowDialog()", "Language Journal UI test")
System.AddCCommand("lj_dialog_probe", "LJUIProbe.ShowDialog()", "Open Language Journal core slice")
System.AddCCommand("lj_dialog_close", "LJUIProbe.CloseDialog()", "Close Language Journal core slice")
System.AddCCommand("lj_journal_toggle", "LJUIProbe.ToggleDialog()", "Toggle Language Journal core slice")

local textListenerOk, textListenerResult = pcall(function()
  return UIAction.RegisterElementListener(
    LJUIProbe,
    "ApseModalDialog",
    -1,
    "OnQuestionDialogConfirmClicked",
    "CycleTextLanguage"
  )
end)
log("TEXT_LISTENER " .. tostring(textListenerResult))

local voiceListenerOk, voiceListenerResult = pcall(function()
  return UIAction.RegisterElementListener(
    LJUIProbe,
    "ApseModalDialog",
    -1,
    "OnQuestionDialogCancelClicked",
    "PlayCurrentVoice"
  )
end)
log("VOICE_LISTENER " .. tostring(voiceListenerResult))

local bindOk, bindResult = pcall(function()
  return System.ExecuteCommand("bind 'home' lj_journal_toggle")
end)
log("HOME_BIND " .. tostring(bindResult))
log("BOOTSTRAP_READY")
