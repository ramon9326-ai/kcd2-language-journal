-- Temporary in-game probe for the documented KCD2 HUD UIAction.
LJUIProbe = {}
LJUIProbe.dialogVisible = false

function LJUIProbe.Show()
  System.LogAlways("[LJUI_PROBE] COMMAND_RECEIVED")

  local ok, err = pcall(function()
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

  if ok then
    System.LogAlways("[LJUI_PROBE] UI_CALL_SENT")
  else
    System.LogAlways("[LJUI_PROBE] UI_CALL_FAILED: " .. tostring(err))
  end
end

function LJUIProbe.ShowDialog()
  System.LogAlways("[LJUI_PROBE] DIALOG_COMMAND_RECEIVED")

  local showOk, showResult = pcall(function()
    return UIAction.ShowElement("ApseModalDialog", -1)
  end)

  System.LogAlways(
    "[LJUI_PROBE] DIALOG_SHOW_ELEMENT " ..
    (showOk and "RETURNED: " or "FAILED: ") .. tostring(showResult)
  )

  local callOk, callResult = pcall(function()
    return UIAction.CallFunction(
      "ApseModalDialog",
      -1,
      "OpenInfoDialog",
      "LANGUAGE JOURNAL DIALOG TEST",
      "confirm",
      "ui_invhint_confirm"
    )
  end)

  if callOk then
    System.LogAlways("[LJUI_PROBE] DIALOG_OPEN_CALL_RETURNED: " .. tostring(callResult))
  else
    System.LogAlways("[LJUI_PROBE] DIALOG_OPEN_CALL_FAILED: " .. tostring(callResult))
  end

  LJUIProbe.dialogVisible = showOk and showResult == true and callOk
end

function LJUIProbe.ToggleDialog()
  System.LogAlways("[LJUI_PROBE] TOGGLE_COMMAND_RECEIVED")
  if LJUIProbe.dialogVisible then
    LJUIProbe.CloseDialog()
  else
    LJUIProbe.ShowDialog()
  end
end

function LJUIProbe.OnDialogConfirmed(elementName, instanceId, eventName, argTable)
  System.LogAlways(
    "[LJUI_PROBE] DIALOG_CONFIRM_EVENT: " ..
    tostring(elementName) .. ", " .. tostring(instanceId) .. ", " .. tostring(eventName)
  )
  LJUIProbe.CloseDialog()
end

function LJUIProbe.CloseDialog()
  System.LogAlways("[LJUI_PROBE] DIALOG_CLOSE_COMMAND_RECEIVED")
  LJUIProbe.dialogVisible = false

  local callOk, callResult = pcall(function()
    return UIAction.CallFunction("ApseModalDialog", -1, "CloseInfoDialog")
  end)

  if callOk then
    System.LogAlways("[LJUI_PROBE] DIALOG_CLOSE_CALL_RETURNED: " .. tostring(callResult))
  else
    System.LogAlways("[LJUI_PROBE] DIALOG_CLOSE_CALL_FAILED: " .. tostring(callResult))
  end

  local hideOk, hideResult = pcall(function()
    return UIAction.HideElement("ApseModalDialog", -1)
  end)

  if hideOk then
    System.LogAlways("[LJUI_PROBE] DIALOG_HIDE_ELEMENT_RETURNED: " .. tostring(hideResult))
  else
    System.LogAlways("[LJUI_PROBE] DIALOG_HIDE_ELEMENT_FAILED: " .. tostring(hideResult))
  end
end

System.AddCCommand("lj_ui_probe", "LJUIProbe.Show()", "Show Language Journal UI probe")
System.AddCCommand("lj_dialog_probe", "LJUIProbe.ShowDialog()", "Show Language Journal modal dialog probe")
System.AddCCommand("lj_dialog_close", "LJUIProbe.CloseDialog()", "Close Language Journal modal dialog probe")
System.AddCCommand("lj_journal_toggle", "LJUIProbe.ToggleDialog()", "Toggle Language Journal UI probe")

local listenerOk, listenerResult = pcall(function()
  return UIAction.RegisterElementListener(
    LJUIProbe,
    "ApseModalDialog",
    -1,
    "OnInfoDialogConfirmClicked",
    "OnDialogConfirmed"
  )
end)

if listenerOk then
  System.LogAlways("[LJUI_PROBE] DIALOG_LISTENER_REGISTERED: " .. tostring(listenerResult))
else
  System.LogAlways("[LJUI_PROBE] DIALOG_LISTENER_FAILED: " .. tostring(listenerResult))
end

local bindOk, bindResult = pcall(function()
  return System.ExecuteCommand("bind 'home' lj_journal_toggle")
end)

if bindOk then
  System.LogAlways("[LJUI_PROBE] HOME_BIND_SENT: " .. tostring(bindResult))
else
  System.LogAlways("[LJUI_PROBE] HOME_BIND_FAILED: " .. tostring(bindResult))
end

System.LogAlways("[LJUI_PROBE] BOOTSTRAP_READY")
