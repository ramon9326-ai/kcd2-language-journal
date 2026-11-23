-- Core vertical-slice probe for the Language Journal.
-- One real captured line is shown in the selected language. The two native
-- APSE buttons both change the visible text and request the matching original
-- Czech or English recording through the already-tested local audio bridge.

LJUIProbe = {
  dialogVisible = false,
  lineNumber = 1,
  totalCapturedLines = 62,
  displayLanguage = "russian",
  dialogue = {
    russian = "Эй! Иди сюда!",
    czech = "Hej! Pojď sem!",
    english = "Hey! Come here!",
    textKey = "cert_suchy_cert_jsem_nast_JrzF"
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
  local language = LJUIProbe.displayLanguage
  local label = "RU"
  local text = LJUIProbe.dialogue.russian
  if language == "czech" then
    label = "CS"
    text = LJUIProbe.dialogue.czech
  elseif language == "english" then
    label = "EN"
    text = LJUIProbe.dialogue.english
  end
  return string.format("%d/%d  %s: %s", LJUIProbe.lineNumber, LJUIProbe.totalCapturedLines, label, text)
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
      "CZECH AUDIO",
      "ENGLISH AUDIO"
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
  LJUIProbe.displayLanguage = language
  LJUIProbe.CloseDialog()
  LJUIProbe.ShowDialog()
end

function LJUIProbe.OnCzechSelected(elementName, instanceId, eventName, argTable)
  playAndRefresh("czech")
end

function LJUIProbe.OnEnglishSelected(elementName, instanceId, eventName, argTable)
  playAndRefresh("english")
end

System.AddCCommand("lj_ui_probe", "LJUIProbe.ShowDialog()", "Language Journal UI test")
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
