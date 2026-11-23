-- Source-only probe for KCD2ModLoader; not part of the official PAK mod.
-- Run `lj_overlay_probe_toggle` from the game console to show or hide the window.

LanguageJournalOverlayProbe = {
  visible = false
}

function LanguageJournalOverlayProbe.Toggle()
  LanguageJournalOverlayProbe.visible = not LanguageJournalOverlayProbe.visible
  rom.log.info("[LJ_OVERLAY_PROBE] visible=" .. tostring(LanguageJournalOverlayProbe.visible))
end

System.AddCCommand(
  "lj_overlay_probe_toggle",
  "LanguageJournalOverlayProbe.Toggle()",
  "Toggle the Language Journal ImGui overlay probe"
)

rom.gui.add_always_draw_imgui(function()
  if not LanguageJournalOverlayProbe.visible then
    return
  end

  local imgui = rom.ImGui
  if imgui.Begin("Language Journal - Overlay Probe") then
    imgui.Text("UI route: KCD2ModLoader / ImGui")
    imgui.Separator()
    imgui.Text("RU: Проверка русского текста")
    imgui.Text("CS: Zkouška českého textu")
    imgui.Text("EN: English text check")
    imgui.Spacing()
    imgui.TextDisabled("Dialogue capture and audio are not connected in this probe.")
    if imgui.Button("Close") then
      LanguageJournalOverlayProbe.visible = false
    end
  end
  imgui.End()
end)

rom.log.info("[LJ_OVERLAY_PROBE] READY; command=lj_overlay_probe_toggle")
