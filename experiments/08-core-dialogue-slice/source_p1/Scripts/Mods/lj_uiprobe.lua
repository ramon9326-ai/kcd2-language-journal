-- KCD2 Language Journal — Phase P1 Native Scaleform Screen Controller (v1.0-p1)
-- Opens the full-screen LanguageJournal UIElement (Libs/UI/LanguageJournal.gfx, layer 46)
-- with 3 simultaneous independent language lanes, independent selectors, and original audio hooks.

LJUIProbe = {
  journalVisible = false,
  version = "1.4-final"
}

local function log(message)
  System.LogAlways("[LJ_P1_UI] " .. tostring(message))
end

local function emitPlaybackMarker(language, seq)
  local seqNum = tonumber(seq)
  if seqNum and math.floor(seqNum) == 99 then
    System.LogAlways("[LJBRIDGE_PLAY_MULTI] seqs=1,2,4,6,7,8,10,11 lang=" .. tostring(language))
  elseif seqNum and seqNum >= 1 then
    System.LogAlways("[LJBRIDGE_PLAY] seq=" .. tostring(math.floor(seqNum)) .. " lang=" .. tostring(language))
  else
    log("PLAY_SKIPPED_INVALID_SEQ seq=" .. tostring(seq) .. " lang=" .. tostring(language))
    return
  end
  System.LogAlways("[LJBRIDGE_TEST] FLUSH")
end

local function isDesktopOverlayMode()
  LJ_UI_MODE = nil
  loadLuaFromDisk("Scripts/lj_ui_mode.lua")
  if type(LJ_UI_MODE) ~= "string" and Script.LoadScript then
    pcall(function()
      Script.LoadScript("Scripts/lj_ui_mode.lua", true)
    end)
  end
  return tostring(LJ_UI_MODE or "") == "desktop_overlay"
end

function LJUIProbe.ShowDialog()
  if isDesktopOverlayMode() then
    log("SHOW_SKIPPED_DESKTOP_OVERLAY")
    if LJUIProbe.journalVisible then
      LJUIProbe.CloseDialog()
    end
    return
  end
  log("JOURNAL_OPEN_REQUEST")
  -- Ensure legacy ApseModalDialog is hidden so it never overlaps
  pcall(function()
    UIAction.HideElement("ApseModalDialog", -1)
  end)

  local showOk, showResult = pcall(function()
    return UIAction.ShowElement("LanguageJournal", -1)
  end)
  log("SHOW_ELEMENT_LANGUAGE_JOURNAL " .. tostring(showResult))

  local callOk, callResult = pcall(function()
    return UIAction.CallFunction("LanguageJournal", -1, "OpenJournal")
  end)
  log("CALL_OPEN_JOURNAL " .. tostring(callResult))
  LJUIProbe.journalVisible = showOk and showResult == true
  if LJUIProbe.journalVisible then
    pcall(function()
      System.ExecuteCommand("bind 'space' lj_journal_space")
    end)
    LJUIProbe.PollDownloadStatus()
  end
end

LJUIProbe._lastStatusRaw = ""
LJUIProbe._lastProfileId = ""
LJUIProbe._lastContextKey = ""
LJUIProbe._pollActive = false
LJUIProbe._maxLiveSeq = 0

LJUIProbe._diskLogged = {}
LJUIProbe._diskDiagDone = false

local function loadLuaFromDisk(relName)
  if not LJUIProbe._diskDiagDone then
    LJUIProbe._diskDiagDone = true
    log("DISK_DIAG io=" .. tostring(io ~= nil) .. " open=" .. tostring(io and io.open ~= nil) .. " ls=" .. tostring((loadstring or load) ~= nil))
  end
  if io and io.open then
    local prefixes = { "../../Mods/lj_uiprobe/Data/", "Mods/lj_uiprobe/Data/", "../../Data/", "Data/", "" }
    for _, pref in ipairs(prefixes) do
      local fh = io.open(pref .. relName, "rb")
      if fh then
        local body = fh:read("*a")
        fh:close()
        if body and body ~= "" then
          local loader = loadstring or load
          if loader then
            local fn = loader(body)
            if fn then
              local okRun = pcall(fn)
              if okRun then
                if not LJUIProbe._diskLogged[relName] then
                  LJUIProbe._diskLogged[relName] = true
                  log("LOAD_LUA_DISK " .. relName .. " -> " .. pref)
                end
                return true
              end
            end
          end
        end
      end
    end
  end
  pcall(function()
    Script.ReloadScript(relName)
  end)
  return false
end

function LJUIProbe.PollDownloadStatus()
  if not LJUIProbe.journalVisible then
    LJUIProbe._pollActive = false
    return
  end
  pcall(function()
    UIAction.CallFunction("LanguageJournal", -1, "PollDiskStatus")
  end)
  pcall(function()
    LJ_DL_STATUS = nil
    loadLuaFromDisk("Scripts/lj_dl_status.lua")
    if type(LJ_DL_STATUS) ~= "table" and Script.LoadScript then
      Script.LoadScript("Scripts/lj_dl_status.lua", true)
    end
    if type(LJ_DL_STATUS) == "table" then
      local sLang = tostring(LJ_DL_STATUS.lang or "none")
      local sPct = tonumber(LJ_DL_STATUS.pct or 0) or 0
      local sGib = tostring(LJ_DL_STATUS.gib or "")
      local sInst = tostring(LJ_DL_STATUS.installed or "")
      local sAct = tostring(LJ_DL_STATUS.active or "")
      local pId = tostring(LJ_DL_STATUS.profile_id or "default")
      local ptId = tostring(LJ_DL_STATUS.playthrough_id or "")
      local hGen = tostring(LJ_DL_STATUS.history_generation or 0)
      local ctxKey = pId .. "|" .. ptId .. "|" .. hGen
      local pName = tostring(LJ_DL_STATUS.profile_name or "Default")
      local pCnt = tonumber(LJ_DL_STATUS.profile_count or 0) or 0
      local raw = sLang .. "|" .. tostring(sPct) .. "|" .. sGib .. "|" .. sInst .. "|" .. sAct .. "|" .. ctxKey .. "|" .. tostring(pCnt)
      if raw ~= LJUIProbe._lastStatusRaw then
        LJUIProbe._lastStatusRaw = raw
        UIAction.CallFunction("LanguageJournal", -1, "SetDownloadProgress", sLang, sPct, sGib, sInst, sAct)
        if LJUIProbe._lastContextKey ~= "" and LJUIProbe._lastContextKey ~= ctxKey then
          LJUIProbe._maxLiveSeq = 0
          UIAction.CallFunction("LanguageJournal", -1, "ResetLiveEvents")
        end
        LJUIProbe._lastProfileId = pId
        LJUIProbe._lastContextKey = ctxKey
        UIAction.CallFunction("LanguageJournal", -1, "SetProfileState", pId, pName, pCnt)
      end
    end
  end)
  pcall(function()
    LJ_LIVE_EVENTS = nil
    loadLuaFromDisk("Scripts/lj_live_events.lua")
    if type(LJ_LIVE_EVENTS) ~= "table" and Script.LoadScript then
      Script.LoadScript("Scripts/lj_live_events.lua", true)
    end
    if type(LJ_LIVE_EVENTS) == "table" then
      for _, ev in ipairs(LJ_LIVE_EVENTS) do
        local sq = tonumber(ev.seq or 0) or 0
        if sq > LJUIProbe._maxLiveSeq then
          local sep = string.char(31)
          local metaTab = tostring(ev.time or "") .. sep .. tostring(ev.game_time or "") .. sep .. tostring(ev.role or "npc") .. sep .. tostring(ev.source_kind or "conversation") .. sep .. tostring(ev.confidence or "inferred") .. sep .. tostring(ev.key or "") .. sep .. tostring(ev.cs_dur_ms or 0) .. sep .. tostring(ev.en_dur_ms or 0)
          local spkTab = tostring(ev.speaker_ru or "") .. sep .. tostring(ev.speaker_en or "") .. sep .. tostring(ev.speaker_cs or "") .. sep .. tostring(ev.speaker_pl or "")
          local txTab = tostring(ev.ru or "") .. sep .. tostring(ev.cs or "") .. sep .. tostring(ev.en or "") .. sep .. tostring(ev.pl or "") .. sep .. tostring(ev.fr or "") .. sep .. tostring(ev.de or "") .. sep .. tostring(ev.ja or "") .. sep .. tostring(ev.es or "")
          local okL, resL = pcall(function()
            return UIAction.CallFunction("LanguageJournal", -1, "AppendLiveEventPack", sq, metaTab, spkTab, txTab)
          end)
          if okL then
            LJUIProbe._maxLiveSeq = sq
          end
          log("APPEND_LIVE seq=" .. tostring(sq) .. " ok=" .. tostring(okL) .. " res=" .. tostring(resL))
        end
      end
    end
  end)
end

function LJUIProbe.StartProgressPoll()
  LJUIProbe.PollDownloadStatus()
end

function LJUIProbe.CloseDialog()
  log("JOURNAL_CLOSE_REQUEST")
  LJUIProbe.journalVisible = false
  pcall(function()
    UIAction.HideElement("LanguageJournal", -1)
  end)
  pcall(function()
    UIAction.HideElement("ApseModalDialog", -1)
  end)
end

function LJUIProbe.ToggleDialog()
  if isDesktopOverlayMode() then
    log("TOGGLE_SKIPPED_DESKTOP_OVERLAY")
    if LJUIProbe.journalVisible then
      LJUIProbe.CloseDialog()
    end
    return
  end
  if LJUIProbe.journalVisible then
    LJUIProbe.CloseDialog()
  else
    LJUIProbe.ShowDialog()
  end
end

function LJUIProbe.SpaceToggle()
  if not LJUIProbe.journalVisible then
    return
  end
  pcall(function()
    UIAction.CallFunction("LanguageJournal", -1, "TogglePause")
  end)
end

local function getSelectedSeqFromUI()
  local ok, res = pcall(function()
    return UIAction.CallFunction("LanguageJournal", -1, "GetSelectedSeq")
  end)
  if ok and tonumber(res) then
    return tonumber(res)
  end
  return nil
end

function LJUIProbe:OnPlayCzech(elementName, instanceId, eventName, argTable)
  local seq = (type(argTable) == "table" and (argTable.Seq or argTable[0] or argTable[1])) or getSelectedSeqFromUI()
  log("EVENT_PLAY_CZECH seq=" .. tostring(seq))
  emitPlaybackMarker("czech", seq)
end

function LJUIProbe:OnPlayEnglish(elementName, instanceId, eventName, argTable)
  local seq = (type(argTable) == "table" and (argTable.Seq or argTable[0] or argTable[1])) or getSelectedSeqFromUI()
  log("EVENT_PLAY_ENGLISH seq=" .. tostring(seq))
  emitPlaybackMarker("english", seq)
end

function LJUIProbe:OnCloseJournal(elementName, instanceId, eventName, argTable)
  log("EVENT_CLOSE_JOURNAL")
  LJUIProbe.CloseDialog()
end

function LJUIProbe:OnJournalAction(elementName, instanceId, eventName, argTable)
  local act = (type(argTable) == "table" and (argTable.Action or argTable[0] or argTable[1])) or "unknown"
  local val = (type(argTable) == "table" and (argTable.Value or argTable[1] or argTable[2])) or ""
  log("ACTION=" .. tostring(act) .. " VALUE=" .. tostring(val))
  if act == "stop" then
    System.LogAlways("[LJBRIDGE_STOP]")
    System.LogAlways("[LJBRIDGE_TEST] FLUSH")
  elseif act == "pause_voice" then
    System.LogAlways("[LJBRIDGE_PAUSE]")
    System.LogAlways("[LJBRIDGE_TEST] FLUSH")
  elseif act == "repeat_voice" then
    System.LogAlways("[LJBRIDGE_REPEAT]")
    System.LogAlways("[LJBRIDGE_TEST] FLUSH")
  elseif act == "seek_ratio" then
    System.LogAlways("[LJBRIDGE_SEEK] ratio=" .. tostring(val))
    System.LogAlways("[LJBRIDGE_TEST] FLUSH")
  elseif act == "set_speed" then
    System.LogAlways("[LJBRIDGE_SPEED] rate=" .. tostring(val))
    System.LogAlways("[LJBRIDGE_TEST] FLUSH")
  elseif act == "save_word" then
    local sSeq, sStatus, sA, sB = string.match(tostring(val), "^(%d+):(%a+):([%d%.]+):([%d%.]+)$")
    if sSeq then
      System.LogAlways("[LJBRIDGE_SAVE_WORD] seq=" .. sSeq .. " status=" .. sStatus .. " a=" .. sA .. " b=" .. sB)
    else
      System.LogAlways("[LJBRIDGE_SAVE_WORD] seq=" .. tostring(val) .. " status=learning a=0 b=0")
    end
    System.LogAlways("[LJBRIDGE_TEST] FLUSH")
  elseif act == "copy_text" then
    System.LogAlways("[LJBRIDGE_COPY] payload=" .. tostring(val))
    System.LogAlways("[LJBRIDGE_TEST] FLUSH")
  elseif act == "export_vocab" then
    System.LogAlways("[LJBRIDGE_EXPORT_VOCAB]")
    System.LogAlways("[LJBRIDGE_TEST] FLUSH")
  elseif act == "open_export_dir" then
    System.LogAlways("[LJBRIDGE_OPEN_EXPORT_DIR]")
    System.LogAlways("[LJBRIDGE_TEST] FLUSH")
  elseif act == "preload_seq" then
    System.LogAlways("[LJBRIDGE_PRELOAD] seq=" .. tostring(val))
    System.LogAlways("[LJBRIDGE_TEST] FLUSH")
  elseif act == "install_voice" then
    System.LogAlways("[LJBRIDGE_INSTALL_VOICE] lang=" .. tostring(val))
    System.LogAlways("[LJBRIDGE_TEST] FLUSH")
  elseif act == "remove_voice" then
    System.LogAlways("[LJBRIDGE_REMOVE_VOICE] lang=" .. tostring(val))
    System.LogAlways("[LJBRIDGE_TEST] FLUSH")
  elseif act == "poll_status" then
    LJUIProbe.PollDownloadStatus()
  elseif act == "rescan_packs" then
    System.LogAlways("[LJBRIDGE_RESCAN_PACKS]")
    System.LogAlways("[LJBRIDGE_TEST] FLUSH")
    LJUIProbe.PollDownloadStatus()
  elseif act == "clear_dl_cache" then
    System.LogAlways("[LJBRIDGE_CLEAR_DL_CACHE]")
    System.LogAlways("[LJBRIDGE_TEST] FLUSH")
  elseif act == "install_desktop" then
    System.LogAlways("[LJBRIDGE_INSTALL_DESKTOP]")
    System.LogAlways("[LJBRIDGE_TEST] FLUSH")
  elseif act == "lv_diag" then
    LJUIProbe._lvDiagCount = (LJUIProbe._lvDiagCount or 0) + 1
    if LJUIProbe._lvDiagCount <= 8 then
      log("LV_DIAG " .. tostring(val))
    end
  elseif act == "select_profile" then
    System.LogAlways("[LJBRIDGE_SELECT_PROFILE] id=" .. tostring(val))
    System.LogAlways("[LJBRIDGE_TEST] FLUSH")
  elseif act == "cycle_profile" then
    System.LogAlways("[LJBRIDGE_CYCLE_PROFILE]")
    System.LogAlways("[LJBRIDGE_TEST] FLUSH")
  elseif act == "new_profile" then
    System.LogAlways("[LJBRIDGE_NEW_PROFILE]")
    System.LogAlways("[LJBRIDGE_TEST] FLUSH")
  elseif act == "confirm_delete_profile" then
    System.LogAlways("[LJBRIDGE_DELETE_PROFILE] id=" .. tostring(val))
    System.LogAlways("[LJBRIDGE_TEST] FLUSH")
  elseif act == "confirm_clear_dialogs" then
    System.LogAlways("[LJBRIDGE_CLEAR_DIALOGS] id=" .. tostring(val))
    System.LogAlways("[LJBRIDGE_TEST] FLUSH")
  elseif act == "toggle_ambient" then
    System.LogAlways("[LJBRIDGE_TOGGLE_AMBIENT]")
    System.LogAlways("[LJBRIDGE_TEST] FLUSH")
  elseif act == "play_seq" then
    local sSeq, sLang = string.match(tostring(val), "^(%d+):([%a]+)$")
    local langMap = { fr = "french", de = "german", ja = "japanese", es = "spanish" }
    if sSeq and sLang and langMap[sLang] then
      System.LogAlways("[LJBRIDGE_PLAY] seq=" .. sSeq .. " lang=" .. langMap[sLang])
      System.LogAlways("[LJBRIDGE_TEST] FLUSH")
    end
  end
end

function LJUIProbe.SetPrimary(lang)
  pcall(function()
    UIAction.CallFunction("LanguageJournal", -1, "SetPrimaryLang", tostring(lang))
  end)
end

function LJUIProbe.SetLane1(lang)
  pcall(function()
    UIAction.CallFunction("LanguageJournal", -1, "SetLane1Lang", tostring(lang))
  end)
end

function LJUIProbe.SetLane2(lang)
  pcall(function()
    UIAction.CallFunction("LanguageJournal", -1, "SetLane2Lang", tostring(lang))
  end)
end

function LJUIProbe.SetUi(lang)
  pcall(function()
    UIAction.CallFunction("LanguageJournal", -1, "SetUiLang", tostring(lang))
  end)
end

System.AddCCommand("lj_journal_toggle", "LJUIProbe.ToggleDialog()", "Toggle KCD2 Language Journal P1 screen")
System.AddCCommand("lj_journal_space", "LJUIProbe.SpaceToggle()", "Toggle play/pause in KCD2 Language Journal")
System.AddCCommand("lj_dialog_probe", "LJUIProbe.ShowDialog()", "Open KCD2 Language Journal P1 screen")
System.AddCCommand("lj_dialog_close", "LJUIProbe.CloseDialog()", "Close KCD2 Language Journal P1 screen")
System.AddCCommand("lj_ui_probe", "LJUIProbe.ShowDialog()", "Open KCD2 Language Journal P1 screen")

local r1Ok, r1Res = pcall(function()
  return UIAction.RegisterElementListener(LJUIProbe, "LanguageJournal", -1, "OnPlayCzech", "OnPlayCzech")
end)
log("REGISTER_PLAY_CZECH " .. tostring(r1Res))

local r2Ok, r2Res = pcall(function()
  return UIAction.RegisterElementListener(LJUIProbe, "LanguageJournal", -1, "OnPlayEnglish", "OnPlayEnglish")
end)
log("REGISTER_PLAY_ENGLISH " .. tostring(r2Res))

local r3Ok, r3Res = pcall(function()
  return UIAction.RegisterElementListener(LJUIProbe, "LanguageJournal", -1, "OnCloseJournal", "OnCloseJournal")
end)
log("REGISTER_CLOSE_JOURNAL " .. tostring(r3Res))

local r4Ok, r4Res = pcall(function()
  return UIAction.RegisterElementListener(LJUIProbe, "LanguageJournal", -1, "OnJournalAction", "OnJournalAction")
end)
log("REGISTER_JOURNAL_ACTION " .. tostring(r4Res))

local bindOk, bindResult = pcall(function()
  return System.ExecuteCommand("bind 'home' lj_journal_toggle")
end)
log("HOME_BIND " .. tostring(bindResult))

local spBindOk, spBindResult = pcall(function()
  return System.ExecuteCommand("bind 'space' lj_journal_space")
end)
log("SPACE_BIND " .. tostring(spBindResult))
log("BOOTSTRAP_READY v1.4-final")
