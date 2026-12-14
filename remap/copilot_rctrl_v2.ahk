#Requires AutoHotkey v2.0
#SingleInstance Force
#UseHook True
; Use unassigned virtual key vkE8 instead of AHK's default Ctrl mask key so
; suppressing LWin never triggers the Windows Start Menu or injects stray
; LCtrl events during modifier chords.
#MenuMaskKey vkE8

; ==============================================================================
; Lenovo Legion Pro 7 (16AFR10H) — Copilot Key -> Right Ctrl (AutoHotkey v2)
; ==============================================================================
; Hardware Background:
;   The ITE IT8380DX EC emits PS/2 scancodes `LWin (E0 5B) + LShift (2A) + F23 (6E)`
;   within < 5 ms when the physical Copilot key is pressed (or `LWin + F23` via
;   EC state handler 0xFF00 if physical Left Shift is already held down).
;
; Improvements over `patches\copilot_to_rctrl.ahk`:
;   1. Preserves intentional `LShift`: Tracks the initial `UP -> DOWN` timestamp
;      of `LShift`. If `LShift` was held > CHORD_WINDOW_MS (35 ms) prior to `F23`
;      arriving, `{LShift up}` is NOT sent and `{Blind}` keeps `LShift` active,
;      so `LShift + Copilot + Esc` (`Ctrl+Shift+Esc`) and `LShift + Copilot + T`
;      (`Ctrl+Shift+T`) work reliably.
;   2. Also supports `Copilot -> LShift -> Key`: When `LShift` arrived as part of
;      the synthetic Copilot burst (<= 35 ms), `{LShift up}` clears only that
;      synthetic press and resets the tracker so a subsequent physical `LShift`
;      press while holding Copilot passes straight through.
;   3. Start Menu suppression: `#MenuMaskKey vkE8` + explicit `{vkE8}` sent
;      *before* `{LWin up}` guarantees even a solo tap of the Copilot key never
;      pops up the Windows Start Menu.
;   4. Non-blocking repeat suppression: Uses an explicit `g_CopilotHeld` state
;      flag with `*F23::` / `*F23 up::` instead of blocking a hotkey thread in
;      `KeyWait("F23")`, cleanly absorbing PS/2 `F23` typematic repeats.
;
; Prerequisite:
;   Disable any conflicting `Win+Shift+F23 -> Right Ctrl` rule in PowerToys
;   Keyboard Manager (and any AI-key action in Lenovo Hotkeys / Vantage) first.
; ==============================================================================

; Maximum interval (ms) between `LShift down` and `F23 down` to classify `LShift`
; as part of the hardware Copilot chord rather than an intentional user hold.
; Hardware EC burst is < 5 ms; 35 ms gives generous scheduling margin on Windows
; while remaining well below human sequential modifier hold timing (~80-300+ ms).
global CHORD_WINDOW_MS := 35

global g_LShiftDownTick := 0
global g_CopilotHeld    := false

; Ensure logical RCtrl is never left stuck down if the script reloads or exits
; while the user is holding the Copilot key.
OnExit(ReleaseRCtrlOnExit)
ReleaseRCtrlOnExit(*) {
    if GetKeyState("RCtrl") {
        SendInput("{Blind}{RCtrl up}")
    }
}

; Pass-through (`~`) tracking of initial physical Left Shift press timestamp.
; Guarding with `g_LShiftDownTick = 0` ensures typematic auto-repeats (or a
; redundant EC chord make code while LShift is already held) do not overwrite
; the original press time.
~*LShift:: {
    global g_LShiftDownTick
    if (g_LShiftDownTick = 0) {
        g_LShiftDownTick := A_TickCount
    }
}

~*LShift up:: {
    global g_LShiftDownTick
    g_LShiftDownTick := 0
}

*F23:: {
    global CHORD_WINDOW_MS, g_LShiftDownTick, g_CopilotHeld

    ; Ignore hardware typematic repeats of F23 while Copilot remains held.
    if g_CopilotHeld {
        return
    }
    g_CopilotHeld := true

    now := A_TickCount
    preserveLShift := (g_LShiftDownTick != 0) && ((now - g_LShiftDownTick) > CHORD_WINDOW_MS)

    if preserveLShift {
        ; User was already holding physical Left Shift before pressing Copilot:
        ; mask LWin with vkE8, release synthetic LWin, keep LShift held via {Blind},
        ; and assert RCtrl.
        SendInput("{Blind}{vkE8}{LWin up}{RCtrl down}")
    } else {
        ; LShift came from the Copilot EC chord itself (< 35 ms ago):
        ; reset tracker so pressing physical LShift *after* holding Copilot also
        ; works, mask LWin with vkE8, clear synthetic LShift + LWin, assert RCtrl.
        g_LShiftDownTick := 0
        SendInput("{Blind}{vkE8}{LShift up}{LWin up}{RCtrl down}")
    }
}

*F23 up:: {
    global g_CopilotHeld
    g_CopilotHeld := false
    SendInput("{Blind}{vkE8}{RCtrl up}")
}
