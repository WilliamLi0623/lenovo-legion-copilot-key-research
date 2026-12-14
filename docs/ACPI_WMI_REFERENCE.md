# Lenovo Legion Pro 7 16AFR10H — ACPI & WMI Hardware Interoperability Reference

Offline reverse-engineering reference for the ACPI / WMI firmware interfaces, Embedded Controller (EC) memory-mapped registers, and dual-path Copilot (AI) key architecture on the **Lenovo Legion Pro 7 16AFR10H (83RU)**.

- **Target Firmware**: Insyde H2O BIOS `SMCN20WW` / ITE `IT8380DX` EC `V1.43`
- **Source Tables**:
  - `analysis/dsdt.dsl` — Full decompiled DSDT (24,400 lines, ACPICA `iasl 20260930`), including `Device (WMIU)` (`_UID "LSK20"`), `Device (GZFD)` (`_UID "GMZN"`), `Device (VPC0)` (`_HID "VPC2004"`), EC MMIO `OperationRegion` windows, and embedded Binary MOF (`WQDA`, `WQDD`, `WQBD`) schemas
  - `analysis/wmae.dsl` — Extracted `\_SB.GZFD.WMAE` method (1,607 lines) implementing `LENOVO_OTHER_METHOD` (`GUID DC2A8805-3A8C-41BA-A6F7-092E0089CD3B`)
- **Offline Reproduction**: Run `python tools/parse_wmae.py` (or `python tools/parse_wmae.py --format json`) to regenerate all decoded `_WDG` GUID mappings, BMOF class definitions, `WMAE` subcommands, `WMSK` query indices, and EC/NVS field offsets directly from the `.dsl` sources without touching live hardware.

---

## 1. Dual-Path Copilot / AI Key Notification Architecture

Pressing the physical Copilot (AI) key on the Legion Pro 7 16AFR10H triggers **two independent, parallel hardware-to-OS signaling paths** originating inside the ITE IT8380DX Embedded Controller:

```text
Physical Copilot Key Press (Matrix Row 4, Col 7 -> EC Internal Keycode 0x68)
 │
 ├── [Path 1: In-Band PS/2 Hardware Scan Chord] (Autonomous inside ITE IT8380DX EC)
 │     EC word-table lookup (bank1+0x277C0 / +0x278E4 / +0x27994 -> FF 2A / FF 00 / FF 40)
 │       ──► EC chord emitter (@ bank+0xFF2A / 0xFF00) shifts PS/2 bytes via KBC ports 0x60/0x64:
 │             Make : E0 5B (LWin) -> 2A (LShift) -> 6E (F23)
 │             Break: EE (F23 up)  -> AA (LShift up) -> E0 DB (LWin up)
 │       ──► i8042prt.sys ──► kbdclass.sys ──► Win32 Raw Input / WH_KEYBOARD_LL
 │             (VK_LWIN [91] + VK_LSHIFT [160] + VK_F23 [134], LLKHF_INJECTED == 0)
 │       ──► Windows 11 Shell launches Copilot (or PowerToys KBM intercepts -> VK_RCONTROL [163])
 │
 └── [Path 2: Out-of-Band ACPI SCI -> WMI Event] (Vendor Utility / OSD Telemetry)
       EC writes event code to MMIO register EC0.LSKV (0xFEEC241F, ERAX+0x01F)
       and asserts ACPI SCI (_GPE 0x07) with EC Query ID 0xDF
         ──► \_SB.PCI0.LPC0.EC0._QDF (DSDT L13023-L13038):
               LSKD = LSKV; LSKV = Zero
               ├── Notify (WMIU, 0xD0)
               │     ──► wmiacpi.sys evaluates \_SB.WMIU._WED(0xD0) (DSDT L24235-L24241) -> Return (LSKD)
               │     ──► Fires WMI Event LENOVO_UTILITY_EVENT (8FC0DE0C-B4E4-43FD-B0F3-8871711C1294)
               │         with payload uint32 PressTypeDataVal = LSKD
               │     ──► Consumed by FnHotkeyUtility.exe (Lenovo Hotkeys), LenovoSmartService,
               │         Lenovo Vantage, Legion Space, or Lenovo Legion Toolkit
               │
               └── Notify (GZFD, 0xE8)
                     ──► wmiacpi.sys evaluates \_SB.GZFD._WED(0xE8) (DSDT L21570-L21591)
                     ──► Fires WMI Event LENOVO_LIGHTING_EVENT (1E3391A1-2C89-464D-95D9-3028B72E7A33)
                         mapping LSKD ranges to uint8 Key_ID (0x00, 0x02, or 0x03)
```

### 1.1 Path 1 — PS/2 Hardware Scan Chord (`Win + Shift + F23`)

1. **Matrix Scan & Word-Table Dispatch**: The physical Copilot key sits at matrix row 4, column 7 (`bank1+0x28FE5` offset `+0x27`, file offset `0x0028900C`), mapped to internal EC keycode `0x68` (rather than `0x5A`, which is Right Ctrl).
2. **Firmware Chord Synthesis**: Indexing the EC's internal key-handler word tables (`FF 2A` / `FF 00` / `FF 40`) invokes a native ITE 8-bit core routine (`bank+0xFF2A` / `0xFF00`) that emits the standard Microsoft Copilot PS/2 scancode sequence (`E0 5B`, `2A`, `6E`) directly over the i8042 keyboard controller interface.
3. **Kernel & User-Mode Visibility**: Because the sequence arrives from `i8042prt.sys` below `kbdclass.sys`, low-level Windows hooks (`WH_KEYBOARD_LL`) observe genuine hardware keystrokes (`flags & LLKHF_INJECTED == 0`).

### 1.2 Path 2 — EC SCI `_QDF` to `WMIU` (`LENOVO_UTILITY_EVENT`)

In parallel with (or independently of) i8042 scancode delivery, special hotkeys notify Lenovo user-mode software through ACPI WMI:

```asl
// DSDT L13023-L13038 (\_SB.PCI0.LPC0.EC0._QDF)
Method (_QDF, 0, NotSerialized)  // _Qxx: EC Query, xx=0x00-0xFF
{
    P80B = 0xDF
    Sleep (0x05)
    LSKD = Zero
    If ((LSKV != Zero))
    {
        LSKD = LSKV /* \_SB_.PCI0.LPC0.EC0_.LSKV */
        If ((LSKD == 0x02)){}
        If ((LSKD == 0x03)){}
        LSKV = Zero
    }

    Notify (WMIU, 0xD0) // Hardware-Specific
    Notify (GZFD, 0xE8) // Hardware-Specific
}

// DSDT L24235-L24241 (\_SB.WMIU._WED)
Method (_WED, 1, NotSerialized)  // _Wxx: Wake Event, xx=0x00-0xFF
{
    If ((Arg0 == 0xD0))
    {
        Return (LSKD) /* External reference */
    }
}
```

- **Decompiled `WQDA` BMOF Event Schema** (`DSDT L24243`, 4,150 bytes uncompressed):
  - Class: `LENOVO_UTILITY_EVENT : WMIEvent` (WMI namespace `root\wmi`, MOF template `root\default`)
  - GUID: `{8FC0DE0C-B4E4-43FD-B0F3-8871711C1294}` (`Description`: *"Lenovo Utility Key Press Event"*)
  - Event Payload (`WmiDataId(1)`): `uint32 PressTypeDataVal` — receives the integer value of `\LSKD` returned by `_WED(0xD0)`.
- **Companion ACPI Stub Device**: `Device (HKDV)` (`_HID "LHK2019"`, DSDT L24132–L24140) exposes `_STA = 0x0F` so Windows binds Lenovo's Fn/Hotkey driver package (`FnHotkeyUtility.exe` / Lenovo Hotkeys).
- **Companion Lighting Notification**: `_QDF` also executes `Notify (GZFD, 0xE8)`, causing `GZFD._WED(0xE8)` (DSDT L21570–L21591) to classify `LSKD`:
  - `0x2B`, `0x2C`, `0x2F`, `0x30` -> returns `0x00`
  - `0x18..0x1A` or `0x26` -> returns `0x02`
  - `0x20..0x25` or any other value (including `0x31`/`0x32`) -> returns `0x03`

---

## 2. Decoded ACPI WMI Devices & `_WDG` GUID Tables

`dsdt.dsl` defines three `PNP0C14` WMI mapper devices. Decompressing their embedded `FOMB` (`DS\x00\x01` DoubleSpace/MRCI) Binary MOF buffers (`WQDA`, `WQDD`, and `WQBD`) yields the exact Lenovo WMI class names and descriptions for every `_WDG` entry.

### 2.1 `Device (WMIU)` — Lenovo Utility Hotkey Interface (`_UID "LSK20"`, DSDT L24142–L24397)

| # | GUID | Kind | Object / Notify ID | ACPI Handler | Inst | Flags | WMI Class (`WQDA` BMOF) | BMOF Description & Role |
|---|------|------|--------------------|--------------|------|-------|-------------------------|-------------------------|
| 00 | `CE6C0974-0407-4F50-88BA-4FC3B6559AD8` | Method | `"SK"` (`53 4B`) | `WMIU.WMSK` | 1 | `0x02` (`METHOD`) | `LENOVO_UTILITY_DATA` | `LENOVO_UTILITY_DATA class` — Utility 3.1 feature discovery (`GetIfSupportOrVersion`) & control (`SetFeature`). |
| 01 | `8FC0DE0C-B4E4-43FD-B0F3-8871711C1294` | Event | `0xD0` (`D0 00`) | `WMIU._WED(0xD0)` | 1 | `0x08` (`EVENT`) | `LENOVO_UTILITY_EVENT` | `Lenovo Utility Key Press Event` — Returns `uint32 PressTypeDataVal` (`\LSKD`) on `Notify(WMIU, 0xD0)`. |
| 02 | `05901221-D566-11D1-B2F0-00A0C9062910` | Data | `"DA"` (`44 41`) | `WMIU.WQDA` | 1 | `0x00` (`DATA`) | `BinaryMofResource` | 1,206-byte compressed BMOF blob (4,150 bytes uncompressed). |

#### `WMIU.WMSK` (`LENOVO_UTILITY_DATA`) Method & Query Table (DSDT L24157–L24233)

`WQDA` defines two WMI methods on `LENOVO_UTILITY_DATA`:
1. **`WmiMethodId(1)` (`Arg1 == 0x01`)**: `GetIfSupportOrVersion([in] uint32 datatype, [out] uint32 Data)` — *"0 is not support 1,2,3...version"*.
2. **`WmiMethodId(2)` (`Arg1 == 0x02`)**: `SetFeature([in] uint32 featuretype, [out] uint32 Data)` — Implemented as an empty no-op block `If ((Arg1 == 0x02)) {}` in `SMCN20WW` (which also explains why Linux's `lenovo-wmi-hotkey-utilities` mute-LED probe receives no data on affected Legion BIOS builds).

| `Arg2` (`datatype`) | AML Gating Condition | Returned `Data` (Support / Version) | Functional Interpretation |
|---------------------|----------------------|-------------------------------------|---------------------------|
| `0x01` | Unconditional | `0x03` | Core Lenovo Utility 3.x hotkey protocol version (`v3`) |
| `0x03` | Unconditional | `0x02` | OSD / Fn-hotkey notification capability (`v2`) |
| `0x07` | Unconditional | `0x02` | Touchpad / special hotkey state notification (`v2`) |
| `0x08` | Unconditional | `0x02` | Thermal / Fn+Q OSD notification support (`v2`) |
| `0x0E` | `(LTKB == 0x02) \|\| (LTKB == 0x03)` | `0x15` if true, else `0x00` | Keyboard backlight brightness hotkey OSD (`LTKB` = multi-level/RGB keyboard) |
| `0x0F` | `(LTKB == 0x02) \|\| (LTKB == 0x03)` | `0x15` if true, else `0x00` | Keyboard backlight state/step query (`LTKB` = `0x02` or `0x03`) |
| `0x13` | Unconditional | `0x00` | Unsupported utility feature (`0 = not supported`) |
| `0x15` | Unconditional | `0x1A` | Special / AI / CustomizeKey utility capability code (`0x1A`) |
| `0x16` | Unconditional | `0x1B` | System lighting / profile hotkey capability (`0x1B`) |
| `0x17` | `LTCC == Zero` | `0x00` if `LTCC == 0`, else `0x1B` | C-cover / chassis ambient lighting hotkey (`LTCC` != 0 required) |
| `0x26` | Unconditional | `0x24` | Extended utility hotkey descriptor (`0x24`) |
| *Other* | `Default` (`Else`) | `0x00` | Not supported |

---

### 2.2 `Device (GZFD)` — Lenovo GameZone & `LENOVO_OTHER_METHOD` (`_UID "GMZN"`, DSDT L13419–L24129)

`GZFD._WDG` (`Buffer (0x021C)`, 540 bytes) declares **27 WMI blocks** backed by the 19,816-byte compressed `WQDD` BMOF (`132,400` bytes uncompressed):

| # | GUID | Kind | Object / Notify ID | ACPI Handler | Inst | Flags | WMI Class (`WQDD` BMOF) | BMOF Description & Role |
|---|------|------|--------------------|--------------|------|-------|-------------------------|-------------------------|
| 00 | `887B54E3-DDDC-4B2C-8B88-68A26A8835D0` | Method | `"AA"` | `GZFD.WMAA` | 1 | `0x02` (`METHOD`) | `LENOVO_GAMEZONE_DATA` | Thermal modes (`0x2C`/`0x2D`/`0x37`), WinKey/TP lock (`0x15`–`0x1A`), Panel OverDrive (`0x31`–`0x33`), iGPU MUX (`0x40`–`0x42`). |
| 01 | `92549549-4BDE-4F06-AC04-CE8BF898DBAA` | Method | `"AB"` | `GZFD.WMAB` | 1 | `0x02` (`METHOD`) | `LENOVO_FAN_METHOD` | Custom fan curve get/set (`Arg1 = 0x05` `Fan_Get_Table`, `0x06` `Fan_Set_Table` -> `EC0.F9F0..F9F9`, `LECR 0xD0`). |
| 02 | `14AFD777-106F-4C9B-B334-D388DC7809BE` | Method | `"AC"` | `GZFD.WMAC` | 1 | `0x02` (`METHOD`) | `LENOVO_CPU_METHOD` | AMD CPU overclocking (`Arg1 = 0x0E`, `CNID = 0x414D4401..03` `"AMD\x01..\x03"` -> `PBOS`, `MCBC`, `CBCS`/`CCOM`, `WSMI(0x03)`). |
| 03 | `DC2A8805-3A8C-41BA-A6F7-092E0089CD3B` | Method | `"AE"` | `GZFD.WMAE` | 1 | `0x02` (`METHOD`) | `LENOVO_OTHER_METHOD` | Primary 32-bit feature ID multiplexer (`GetFeatureValue` `0x11`, `SetFeatureValue` `0x12`, `GetDataByCommand` `0x13`, `GetDataByPackage` `0x63`). |
| 04 | `8C5B9127-ECD4-4657-980F-851019F99CA5` | Method | `"AF"` | `GZFD.WMAF` | 1 | `0x02` (`METHOD`) | `LENOVO_LIGHTING_METHOD` | Lighting state/brightness get (`Arg1 = 0x01`) and set (`Arg1 = 0x02`) via `EC0.LECR(0xDA, ...)`. |
| 05 | `B7F3CA0A-ACDC-42D2-9217-77C6C628FBD2` | Data | `"A0"` | `GZFD.WQA0` | 27 | `0x01` (`EXPENSIVE`) | `LENOVO_GAMEZONE_CPU_OC_DATA` | Definition of CPU OC parameter list (declared in `_WDG`; no `WQA0` method body in DSDT). |
| 06 | `887B54E2-DDDC-4B2C-8B88-68A26A8835D0` | Data | `"A1"` | `GZFD.WQA1` | 2 | `0x01` (`EXPENSIVE`) | `LENOVO_GAMEZONE_GPU_OC_DATA` | Definition of GPU OC parameter list (core/memory clock OC ranges). |
| 07 | `3FA95AF6-F0FF-48A6-8943-2363B3FBB26D` | Data | `"A2"` | `GZFD.WQA2` | 5 | `0x01` (`EXPENSIVE`) | `LENOVO_MACHINE_LEARNING_LIST` | Game list for Intelligent sub-modes across thermal profiles. |
| 08 | `87FB2A6D-D802-48E7-9208-4576C5F5C8D8` | Data | `"A3"` | `GZFD.WQA3` | 15 | `0x01` (`EXPENSIVE`) | `LENOVO_FAN_TABLE_DATA` | Definition of Fan Table list (RPM/temperature curve limits per mode). |
| 09 | `4DD5BD84-15A9-47E2-AD65-CC61A5C62FD0` | Data | `"A4"` | `GZFD.WQA4` | 5 | `0x01` (`EXPENSIVE`) | `LENOVO_LIGHTING_DATA` | Lighting zone capability table (`Arg0 = 0..4`), parameterized by `LTKB`, `ULTY`, and `LTCC`. |
| 10 | `7A8F5407-CB67-4D6E-B547-39B3BE018154` | Data | `"A5"` | `GZFD.WQA5` | 70 | `0x01` (`EXPENSIVE`) | `LENOVO_CAPABILITY_DATA_01` | Dynamic min/max/step/default power & thermal slider ranges per thermal mode. |
| 11 | `4C90256D-44EA-D6A8-7650-63DF4FEB2CFF` | Data | `"A6"` | `GZFD.WQA6` | 3 | `0x01` (`EXPENSIVE`) | `LENOVO_CPU_OVERCLOCKING_DATA` | CPU overclocking parameter descriptors (`PBOS`, `MCBC`, `CCOM`). |
| 12 | `91433B17-B7B7-4640-BB40-34C67349FBEC` | Data | `"A7"` | `GZFD.WQA7` | 14 | `0x01` (`EXPENSIVE`) | `LENOVO_DISCRETE_DATA` | Discrete allowed values (e.g., PL1 Tau steps) for `WMAE` features. |
| 13 | `6260ECAD-0D7D-4201-A8BD-2552E812501F` | Data | `"A8"` | `GZFD.WQA8` | 1 | `0x01` (`EXPENSIVE`) | `LENOVO_INTERNAL_PANEL_REFRESH_RATE_DATA` | Per-panel (`Switch (LMPD)`) 12-byte refresh-rate descriptor (e.g., `60 Hz`–`165/180/240 Hz` + panel EDID HWID). |
| 14 | `362A3AFE-3D96-4665-8530-96DAD5BB300E` | Data | `"A9"` | `GZFD.WQA9` | 47 | `0x01` (`EXPENSIVE`) | `LENOVO_CAPABILITY_DATA_00` | Master 47-entry (`0x00..0x2E`) 12-byte static/NVS-gated feature capability table for `WMAE`. |
| 15 | `BBF1F790-6C2F-422B-BC8C-4E7369C7F6AB` | Data | `"AA"` | `GZFD.WQAA` | 8 | `0x01` (`EXPENSIVE`) | `LENOVO_CAPABILITY_DATA_02` | Variable-length capability buffers (`Arg0 = 0..7`). |
| 16 | `B642801B-3D21-45DE-90AE-6E86F164FB21` | Data | `"AB"` | `GZFD.WQAB` | 1 | `0x01` (`EXPENSIVE`) | `LENOVO_FAN_TEST_DATA` | Diagnostic fan min/max RPM bounds. |
| 17 | `10AFC6D9-EA8B-4590-A2E7-1CD3C84BB4B1` | Event | `0xE2` | `GZFD._WED(0xE2)` | 1 | `0x08` (`EVENT`) | `LENOVO_GAMEZONE_KEYLOCK_STATUS_EVENT` | Fired by `EC0._Q6B`; returns WinKey (`GDST & 0x02`) & Touchpad (`GDST & 0x04`) lock bitmask. |
| 18 | `D320289E-8FEA-41E0-86F9-611D83151B5F` | Event | `0xE3` | `GZFD._WED(0xE3)` | 1 | `0x08` (`EVENT`) | `LENOVO_GAMEZONE_SMART_FAN_MODE_EVENT` | Smart Fan mode change event; returns `FANQ`/`FANB`/`FANP`/`FANE`/`FANC` package. |
| 19 | `D320289E-8FEA-41E0-86F9-711D83151B5F` | Event | `0xE5` | `GZFD._WED(0xE5)` | 1 | `0x08` (`EVENT`) | `LENOVO_GAMEZONE_POWER_CHARGE_MODE_EVENT` | AC adapter / power charge mode change (`ACTY() == 1 ? 1 : 2`). |
| 20 | `D320289E-8FEA-41E0-86F9-811D83151B5F` | Event | `0xE6` | `GZFD._WED(0xE6)` | 1 | `0x08` (`EVENT`) | `LENOVO_GAMEZONE_LIGHT_PROFILE_CHANGE_EVENT` | Fired by `EC0._QDE` on `Fn+Space`; returns `1`. |
| 21 | `D320289E-8FEA-41E0-86F9-911D83151B5F` | Event | `0xE7` | `GZFD._WED(0xE7)` | 1 | `0x08` (`EVENT`) | `LENOVO_GAMEZONE_THERMAL_MODE_EVENT` | Real thermal mode change (`1`=Quiet, `2`=Balanced, `3`=Performance, `0xE0`=Extreme, `0xFF`=Custom). |
| 22 | `1E3391A1-2C89-464D-95D9-3028B72E7A33` | Event | `0xE8` | `GZFD._WED(0xE8)` | 1 | `0x08` (`EVENT`) | `LENOVO_LIGHTING_EVENT` | Fired by `EC0._QDE` and `EC0._QDF`; maps `LSKD` to `uint8 Key_ID` (`0`, `2`, `3`). |
| 23 | `BE1346E5-3A32-4A31-B8B0-2CD195E1F572` | Event | `0xE9` | `GZFD._WED(0xE9)` | 1 | `0x08` (`EVENT`) | `LENOVO_AC_PD_EVENT` | Fired by `EC0._Q78`; returns `EC0.APTS` (`\| 0x0100` when `PDTT != 1`). |
| 24 | `0F7B30EC-AC90-4B34-B62F-87F85115505D` | Event | `0xEA` | `GZFD._WED(0xEA)` | 1 | `0x08` (`EVENT`) | `LENOVO_DISPATCHER_EVENT` | Fired by `EC0._QA2` (*"Lenovo DISPATCHER AI Mode Event"*); returns `EC0.LSSD`. |
| 25 | `67A6C6CC-380A-4D25-AA35-A1397D1FBDFB` | Event | `0xEC` | `GZFD._WED(0xEC)` | 1 | `0x08` (`EVENT`) | `LENOVO_AI_CHIP_EVENT` | Fired by `WMAE` `0x000E0200`/`0x000E0300` (*"Lenovo AI Chip Enable Event"*); returns `GFPB` or `GFPP` per `SPMO`. |
| 26 | `05901221-D566-11D1-B2F0-00A0C9062910` | Data | `"DD"` | `GZFD.WQDD` | 1 | `0x00` (`DATA`) | `BinaryMofResource` | 19,816-byte compressed GameZone BMOF blob (132,400 bytes uncompressed). |

> **Note on `Device (WMI4)`** (DSDT L13193–L13249): A third `PNP0C14` device (`_UID 0x04`) exposes `GUID C3A03776-51AC-49AA-AD0F-F2F7D62C3F3C` (`WQAD`, 3 instances, `Lenovo_SystemElement` in `WQBD` BMOF) returning battery SMBus metadata strings (`"BAT0 BatMaker"`, `"BAT0 HwId "`, `"BAT0 MfgDate "`).

---

## 3. `WMAE` (`LENOVO_OTHER_METHOD`) Command Classes & Subcommands

`\_SB.GZFD.WMAE (Arg0, Arg1, Arg2)` (`analysis/wmae.dsl` L1–L1606; `analysis/dsdt.dsl` L19739–L21344) is bound to WMI class `LENOVO_OTHER_METHOD` (`DC2A8805-3A8C-41BA-A6F7-092E0089CD3B`), widely used by Lenovo Vantage, Legion Space, Lenovo Legion Toolkit, and Linux `lenovo-wmi-other`.

### 3.1 Top-Level `Arg1` (`WmiMethodId`) Command Classes

| `Arg1` | BMOF Method Signature | Buffer Fields Extracted from `Arg2` | Subcommands | `wmae.dsl` Lines |
|--------|-----------------------|-------------------------------------|-------------|------------------|
| `0x11` (17) | `GetFeatureValue([in] uint32 IDs, [out] uint32 value)` | `GFDI` (`Byte @ 0x03`, i.e. `(IDs >> 24) & 0xFF`); full 32-bit `ToInteger(Arg2)` matched as `IDs` | 52 | L3–L685 |
| `0x12` (18) | `SetFeatureValue([in] uint32 IDs, [in] uint32 value)` | `SFV0` (`DWord @ 0x00` = `IDs`), `SFDI` (`Byte @ 0x03` = domain), `SFV1` (`DWord @ 0x04` = `value`) | 42 | L687–L1428 |
| `0x13` (19) | `GetDataByCommand([in] uint32 IDs, [in] uint32 Command, [out] uint32 DataSize, [out] uint32 Data[])` | `GIDS` (`DWord @ 0x00`), `GDMD` (`DWord @ 0x04`) | 5 (`GIDS = 0x08010002`) | L1430–L1529 |
| `0x63` (99) | `GetDataByPackage([in] uint8 Input[], [out] uint32 DataSize, [out] uint8 Data[])` | `GCMD` (`Byte @ 0x00`), `HADL` (`Byte @ 0x01`), `HADH` (`Byte @ 0x02`), gated by `GKHF` handshake toggle | 4 | L1531–L1605 |

#### 32-Bit Feature Identifier (`IDs` / `SFV0`) Encoding

```text
  Bits [31:24]  GFDI / SFDI  : Subsystem domain (0x00=General, 0x01=CPU, 0x02=dGPU, 0x03=PD/Boot,
                               0x04=Fan, 0x05=Temp, 0x06=HW Switch, 0x08=Battery, 0x0A=Stub)
  Bits [23:16]  Feature ID   : Primary feature number within domain (e.g. 0x01=IGPUMode, 0x0A=UtilityEvent, 0x1A=OverDrive)
  Bits [15:08]  Mode / Type  : Thermal mode selector (0x00=Global, 0x01=Quiet, 0x02=Balanced, 0x03=Performance, 0xFF=Custom)
  Bits [07:00]  Instance     : Sub-index / sensor / fan / adapter index (e.g. 0x01=AC or Fan1, 0x02=USB-C or Fan2, 0x04=Fan3)
```

> **Note on `0x33` in `ANALYSIS_REPORT.md`**: Earlier notes referred to `"WMAE cmd 0x33 / SFV0=0x001A0000"`. In `dsdt.dsl`, `Arg1 == 0x33` is actually a method on sibling `GZFD.WMAA` (`LENOVO_GAMEZONE_DATA.SetODStatus`, DSDT L19468–L19485), while `WMAE` exposes the **exact same AML logic** under `Arg1 == 0x12, SFV0 == 0x001A0000` (`wmae.dsl` L764–L781). Both entry points are documented below.

---

### 3.2 Deep Dive: Keyboard, Hotkey, Display & AI-Related Subcommands

#### 1. `0x000A0000` — Synthetic `WMIU` Hotkey / AI Key Event Injector (`Arg1 = 0x12`, Write-Only)

```asl
// analysis/wmae.dsl L747-L762 (DSDT L20487-L20502)
If ((SFV0 == 0x000A0000))
{
    If ((ToInteger (SFV1) == One))
    {
        LSKD = 0x31
        Notify (WMIU, 0xD0) // Hardware-Specific
    }

    If ((ToInteger (SFV1) == 0x02))
    {
        LSKD = 0x32
        Notify (WMIU, 0xD0) // Hardware-Specific
    }

    Return (Zero)
}
```

- **What it controls**: Pure software-to-WMI event injection. Writing `SFV1 = 1` or `2` latches `0x31` or `0x32` into `\LSKD` and invokes `Notify (WMIU, 0xD0)`, causing Windows to broadcast `LENOVO_UTILITY_EVENT` (`PressTypeDataVal = 0x31` or `0x32`) to `FnHotkeyUtility.exe` / Lenovo Smart Service. It does **not** touch EC registers or alter physical key scancodes.

#### 2. `0x001A0000` (and `WMAA` `0x31`/`0x32`/`0x33`) — Panel OverDrive & `PANT & 0x02` Reconciliation

```asl
// analysis/wmae.dsl L105-L122 (Read: Arg1 == 0x11) — identical to GZFD.WMAA Arg1 == 0x32 (DSDT L19449)
If ((ToInteger (Arg2) == 0x001A0000))
{
    If ((PANT & 0x02))
    {
        If ((M009 (0x4A) == One)) { Return (One) }
        Else                      { Return (Zero) }
    }
    Else { Return (Zero) }
}

// analysis/wmae.dsl L764-L781 (Write: Arg1 == 0x12) — identical to GZFD.WMAA Arg1 == 0x33 (DSDT L19468)
If ((SFV0 == 0x001A0000))
{
    If ((PANT & 0x02))
    {
        If ((SFV1 == One))
        {
            WECM (0x7F, One)
            M010 (0x4A, One)
        }
        Else
        {
            WECM (0x7F, Zero)
            M010 (0x4A, Zero)
        }
    }

    Return (Zero)
}
```

- **BMOF Ground Truth vs. Earlier Hypothesis**:
  - Prior to decompressing `WQDD`, `docs/ANALYSIS_REPORT.md` (R2) tentatively hypothesized `0x001A0000` / `PANT & 0x02` as a firmware AI-key toggle because `WMSK(1, 0x15)` returns `0x1A` and `0x000A0000` sits immediately above `0x001A0000` in `wmae.dsl`.
  - Decompressing `GZFD.WQDD` proves that `WMAA` `WmiMethodId` `0x31`, `0x32`, and `0x33` — which execute the exact same `PANT & 0x02`, `M009(0x4A)`, `WECM(0x7F, ...)`, and `M010(0x4A, ...)` statements — are explicitly defined in Lenovo's MOF schema as:
    - `0x31` (49): *"Over Drive feature capability"* (`If ((PANT & 0x02) && (GPRC == One))`)
    - `0x32` (50): *"Get Over Drive status"*
    - `0x33` (51): *"Set Over Drive status"*
  - This matches `LenovoLegionToolkit`'s `CapabilityID.OverDrive = 0x001A0000` and `WQA9[0x14]` (`DSDT L18519`, returning `{IDs = 0x001A0000, Capability = 0x07, Default = 0}` when `PANT & 0x02` is non-zero).
- **Hardware Side Effects**:
  - `PANT` (`LFCN+0x09C`) is the BIOS NVS **Panel Type / Capability** bitmask (`& 0x02` = LCD OverDrive supported; `& 0x04`, `& 0x08`, `& 0x40` gate display descriptors `WQA9[0x03]`, `WQA9[0x01]`, `WQA9[0x0D]`).
  - `WECM(0x7F, val)` writes `0` or `1` to Extended CMOS offset `0x7F` via `SystemIO` ports `0x72` (`INDX`) / `0x73` (`DATA`) so the setting persists across reboots.
  - `M009(0x4A)` and `M010(0x4A, val)` are `External` AML methods (`DSDT L34-L35`, defined in the platform's AMD AGESA/CPM SSDT) that read and drive SoC GPIO pin `0x4A` feeding the panel TCON (`LTCN0001`, which likewise uses `M009(0x54)` in `_STA` at `DSDT L7204`).

#### 3. `0x00030000` (`FLBT`), `0x00100000` (`FNCE`), and `VPC0` (`HKDB`) — FlipToStart vs. Fn+Q vs. FnLock

- **`WMAE` `0x00030000` (`CapabilityID.FlipToStart`, `wmae.dsl` L39–L49 & L726–L745)**:
  - Acquires `EC0.LFCM`, reads/writes `EC0.FLBT` (`0xFEEC248D` bit 0, **FL**ip-to-**B**oo**T**), and triggers SMI `WSMI(0x05)` (enable) or `WSMI(0x06)` (disable). (`ANALYSIS_REPORT.md` R2 informally noted `0x00030000` as FnLock, whereas AML inspection of `VPC0` confirms `FLBT` is Flip-to-Start and `HKDB` is FnLock.)
- **`WMAE` `0x00100000` (`CapabilityID.GodModeFnQSwitchable`, `wmae.dsl` L27–L37 & L707–L724)**:
  - Acquires `EC0.LFCM` and reads/writes `EC0.FNCE` (`0xFEEC2420` bit 7), controlling whether `Fn+Q` cycles into Custom (`GodMode`) thermal profile.
- **Hardware FnLock (`VPC0.HALS` / `VPC0.SALS`, `DSDT L9965-L9969` & `L10015-L10031`)**:
  - Exposed on `\_SB.PCI0.LPC0.EC0.VPC0` (`_HID "VPC2004"`): `HALS()` sets bit 9 (`0x0200`, FnLock supported) and bit 10 (`0x0400` when `EC0.HKDB == Zero`, FnLock active). `SALS(0x0E)` enables FnLock (`HKDB = Zero; SMBB = 0x30; SMBA = 0xCA`), and `SALS(0x0F)` disables FnLock (`HKDB = One; SMBB = 0x31; SMBA = 0xCA`).
- **WinKey & Touchpad Hardware Locks (`GZFD.WMAA` `0x15`–`0x1A`, `DSDT L19235-L19303`)**:
  - `WMAA` `0x16` (`SetWinKeyStatus`) sends KBC auxiliary command `EC0.NCMD(0x59, 0x78)` (disable Left Win) or `0x79` (enable Left Win); state is reflected in `EC0.GDST & 0x02` (`WMAA` `0x17` and `_WED(0xE2)`). Note that disabling WinKey strips/blocks the `LWin` modifier for games, which breaks `Win+Shift+F23` chord recognition without turning key `0x68` into `Right Ctrl`.

#### 4. `0x000E0200` (`GFPB`) & `0x000E0300` (`GFPP`) — Legion AI Engine+ (`AISF` Gate)

```asl
// DSDT L18312-L18350 (\_SB.GZFD.WQA9 capability descriptors 0x08 and 0x09)
If ((Arg0 == 0x08))
{
    If ((AISF == One)) { Return (Buffer (0x0C) { 0x00, 0x02, 0x0E, 0x00, 0x01, 0x00, ... }) }
    Else               { Return (Buffer (0x0C) { 0x00, 0x02, 0x0E, 0x00, 0x00, 0x00, ... }) }
}
```

- **What they control**: Gated by `AISF == One` (`LFCN+0x353`, AI Support Flag), `0x000E0200` and `0x000E0300` read/write `EC0.GFPB` (Balanced mode AI Engine+) and `EC0.GFPP` (Performance mode AI Engine+) at `0xFEEC2808` bits 1–2, firing `Notify (GZFD, 0xEC)` (`LENOVO_AI_CHIP_EVENT`). These flags tune dynamic CPU/GPU power distribution (LA1/LA3 AI Engine+) and have zero interaction with the keyboard matrix.

#### 5. `0x00270000` (`KBID`) & `WMAA` `0x1E` (`GetKeyboardfeaturelist`)

- `WMAE(0, 0x11, 0x00270000)` (`wmae.dsl` L168–L171) returns `\KBID` (`LFCN+0x001`), the 8-bit keyboard layout/hardware ID recorded by BIOS at POST.
- `WMAA(0, 0x1E, 0)` (`DSDT L19305-L19313`) returns static capability bitmask `0xF054` (`0xF000 | 0x04 | 0x10 | 0x40`).

---

### 3.3 Complete `WMAE` Feature & Subcommand Catalog (`Arg1 = 0x11` & `0x12`)

All 57 distinct 32-bit feature IDs implemented in `analysis/wmae.dsl`:

| Feature ID | Domain | Access | Feature / Function | EC / Global State & Side Effects | `wmae.dsl` Lines |
|------------|--------|--------|--------------------|----------------------------------|------------------|
| `0x00010000` | `0x00` | R/W | `IGPUMode` (Hybrid MUX state) | `EC0.REJF(1)` (`IGPS`) / `EC0.WEJF(1, SFV1)` + `HTPL()` | R:L10–13, W:L696–705 |
| `0x00030000` | `0x00` | R/W | `FlipToStart` (lid-open power-on) | `EC0.FLBT` (`LFCM` mutex) + `WSMI(0x05)` on / `WSMI(0x06)` off | R:L39–49, W:L726–745 |
| `0x00070000` | `0x00` | R | Supported Thermal Modes Mask | Constant `0x0001001F` | R:L51–54 |
| `0x00080000` | `0x00` | R | `WMAE` Interface Version | Constant `0x0101` | R:L56–59 |
| `0x00090000` | `0x00` | R | Smart Fan / Thermal Spec Version | Constant `0x05` | R:L61–64 |
| `0x000A0000` | `0x00` | W | Synthetic `WMIU` Utility/AI Key Event | `SFV1=1 -> LSKD=0x31`, `SFV1=2 -> LSKD=0x32`, `Notify(WMIU, 0xD0)` | W:L747–762 |
| `0x000C0000` | `0x00` | R | Sub-mode Capability Mask | Constant `0x0307` | R:L66–69 |
| `0x000E0200` | `0x00` | R/W | Legion AI Engine+ (Balanced) | `EC0.GFPB` (`AISF` gated in `WQA9[0x08]`); `Notify(GZFD, 0xEC)` | R:L71–74, W:L783–807 |
| `0x000E0300` | `0x00` | R/W | Legion AI Engine+ (Performance) | `EC0.GFPP` (`AISF` gated in `WQA9[0x09]`); `Notify(GZFD, 0xEC)` | R:L76–79, W:L809–833 |
| `0x000F0000` | `0x00` | R | dGPU D3cold / Power-Off State | `1` if `PCI0.GPP0.PG00._STA() == 0`, else `0` | R:L15–25 |
| `0x00100000` | `0x00` | R/W | `GodModeFnQSwitchable` (`Fn+Q` Custom) | `EC0.FNCE` (`LFCM` mutex) | R:L27–37, W:L707–724 |
| `0x001A0000` | `0x00` | R/W | `OverDrive` (Panel OverDrive) | `If (PANT & 0x02)`: R=`M009(0x4A)`, W=`WECM(0x7F, 0/1)` + `M010(0x4A, 0/1)` | R:L105–122, W:L764–781 |
| `0x001C0001` | `0x00` | W | EC `0xD3` Feature Toggle | `EC0.LECR(0xD3, 0x00, 0/1, 0x02)` | W:L921–933 |
| `0x001C0002` | `0x00` | W | EC `0xD2` 16-bit Parameter | `EC0.LECR(0xD2, ATSH, ATSL, 0x02)` | W:L935–942 |
| `0x001E0200` | `0x00` | R/W | Balanced Scenario Sub-profile (`1..5`) | `ODV1` (`0x05..0x09`), `LECR(0xD9,...)`, `FNQT(0xFF,0xFF)`, `Notify(NPCF,0xC0)` | R:L81–91, W:L835–859 |
| `0x001E0300` | `0x00` | R/W | Performance Scenario Sub-profile (`1..5`) | `ODV1` (`0x0A..0x0E`), `LECR(0xD9,...)`, `FNQT(0xFF,0xFF)`, `Notify(NPCF,0xC0)` | R:L93–103, W:L861–885 |
| `0x001F0000` | `0x00` | R/W | Smart / Acoustic Flag (`AASS`, active-low) | Inverted `EC0.AASS` (`0 -> 1`, `1 -> 0`) | R:L124–134, W:L887–899 |
| `0x00210000` | `0x00` | R/W | Tri-State Mode Flag (`GMDM`) | Maps `{0, 1, 2}` <-> `EC0.GMDM` `{2, 1, 0}` | R:L136–151, W:L901–919 |
| `0x00230000` | `0x00` | R | SoC GPIO `0x03` Strap State | `2` if `M009(0x03) == 1`, else `1` | R:L153–161 |
| `0x00260000` | `0x00` | R/W | Boot / System Feature (`ESSD`) | `EC0.ESSD` (`SMSD` gated in `WQA9[0x2C]`) + `WSMI(0x0D/0x0E)` | R:L163–166, W:L944–963 |
| `0x00270000` | `0x00` | R | Keyboard Hardware / Layout ID | `\KBID` (`LFCN+0x001`) | R:L168–171 |
| `0x01010000` | `0x01` | R/W | CPU Short-Term Power Limit (FPPT, W) | `EC0.F5E0`; when `ODV1==3`, `FNQT(0x07, F5E0 * 1000)` | R:L177–180, W:L969–979 |
| `0x01020000` | `0x01` | R/W | CPU Sustained Power Limit (SPL/PL1, W) | `EC0.CCP1`; when `ODV1==3`, `FNQT(0x05, ...)` | R:L182–185, W:L981–999 |
| `0x01030000` | `0x01` | R/W | CPU Slow PPT Power Limit (SPPT/PL2, W) | `EC0.ADCP`; when `ODV1==3`, `FNQT(0x06, ADCP * 1000)` | R:L187–191, W:L1001–1011 |
| `0x01040000` | `0x01` | R/W | CPU Temperature Limit (°C) | `EC0.F5E2`; when `ODV1==3`, `FNQT(0x03, F5E2)` | R:L193–196, W:L1013–1022 |
| `0x01060000` | `0x01` | R/W | CPU Cross-Loading Power Limit (W) | `EC0.CCP2`; when `ODV1==3`, `FNQT(0x05, ...)` | R:L198–201, W:L1024–1042 |
| `0x01070000` | `0x01` | R/W | CPU PL1 Tau Window (s) | Lookup table `0x14..0xA0` s <-> `EC0.F5E4` (`0x2E..0x31`) | R:L203–268, W:L1044–1111 |
| `0x01080100` | `0x01` | R/W | CPU OC State (Quiet Mode) | Stub returning `0` | R:L270–273, W:L1113–1116 |
| `0x01080200` | `0x01` | R/W | CPU OC State (Balanced Mode) | R: `ACTY()==1` & `SOCC==2` -> `0x11`/`0x10`; W: `WSMI(0x0B/0x0C)` | R:L275–292, W:L1118–1130 |
| `0x01080300` | `0x01` | R/W | CPU OC State (Performance Mode) | R: `ACTY()==1` & `SOCC==2` -> `0x11`/`0x10`; W: `WSMI(0x0B/0x0C)` | R:L294–311, W:L1132–1144 |
| `0x0108FF00` | `0x01` | R/W | CPU OC State (Custom Mode) | R: `ACTY()==1` & `SOCC==2` -> `0x12`/`0x10`; W: `WSMI(0x0B/0x0C)` | R:L313–330, W:L1146–1158 |
| `0x02010000` | `0x02` | R/W | dGPU Dynamic Boost Power (W) | `EC0.GPL1`; `Notify(NPCF, 0xC0)` when `ODV1==3` | R:L336–339, W:L1179–1191 |
| `0x02020000` | `0x02` | R/W | dGPU Configurable TGP (W) | `EC0.GPL2`; `Notify(NPCF, 0xC0)` when `ODV1==3` | R:L341–344, W:L1193–1205 |
| `0x02030000` | `0x02` | R/W | dGPU Temperature Limit (°C) | `EC0.NTCC`; `Notify(PCI0.GPP0.PEGP, 0xC0)` when `ODV1==3` | R:L346–349, W:L1207–1222 |
| `0x02040000` | `0x02` | R/W | Total CPU+GPU Power Target (`GGAP`) | `EC0.GGAP`; `Notify(NPCF, 0xC0)` when `ODV1==3` | R:L351–354, W:L1224–1236 |
| `0x02050100` | `0x02` | R/W | dGPU Boost State (Quiet Mode) | Stub returning `0` | R:L356–359, W:L1252–1255 |
| `0x02050200` | `0x02` | R/W | dGPU Boost State (Balanced Mode) | `\BGPS` (`0x10`/`0x11`, R gated on `ACTY()==1`) | R:L361–371, W:L1257–1269 |
| `0x02050300` | `0x02` | R/W | dGPU Boost State (Performance Mode) | `\PGPS` (`0x10`/`0x11`, R gated on `ACTY()==1`) | R:L373–383, W:L1271–1283 |
| `0x0205FF00` | `0x02` | R/W | dGPU Boost State (Custom Mode) | `\MGPS` (`0x10`/`0x12`, R gated on `ACTY()==1`) | R:L385–395, W:L1285–1297 |
| `0x02070000` | `0x02` | W | dGPU Activity / Hotplug State | `EC0.GSTA = (SFV1==0 ? 1 : 0)` + `HTPL()` | W:L1164–1177 |
| `0x02080000` | `0x02` | R | Combined Power Tier (`1..4`) | Computes vs `QTPP`/`BTPP`/`PTPP`, sets `EC0.F9FA`, `LECR(0xD0,1,2,2)` | R:L397–471 |
| `0x02090000` | `0x02` | R | dGPU PCI Device ID | `\DGID` (`LFCN` 32-bit field) | R:L473–476 |
| `0x020A0000` | `0x02` | R | dGPU VBIOS Base Power (`GVBT`) | `EC0.GVBT` | R:L478–481 |
| `0x020B0000` | `0x02` | R/W | dGPU Power Offset (`G1PL`) | `EC0.G1PL`; `Notify(NPCF, 0xC0)` when `ODV1==3` | R:L483–486, W:L1238–1250 |
| `0x03010001` | `0x03` | R/W | Instant Boot on AC Adapter | `EC0.EACS` + `WSMI(0x07)` on / `WSMI(0x08)` off | R:L492–502, W:L1303–1317 |
| `0x03010002` | `0x03` | R/W | Instant Boot on USB-C PD | `EC0.ETCS` + `WSMI(0x09)` on / `WSMI(0x0A)` off | R:L504–514, W:L1319–1333 |
| `0x03030000` | `0x03` | R | AC / USB-PD Adapter Power State | `EC0.APTS` (`\| 0x0100` if `PDTT != 1 && APTS != 0`) | R:L516–535 |
| `0x04020000` | `0x04` | R/W | Fan Full Speed Mode | `EC0.FNST` (`LFCM` mutex) | R:L541–551, W:L1339–1356 |
| `0x04020001` | `0x04` | W | Fan Auxiliary Subcommand | No-op stub returning `0` | W:L1358–1361 |
| `0x04030001` | `0x04` | R/W | Fan 1 (CPU) RPM | R: `EC0.FANS * 100`; W: `LECR(0xD1, 1, SFV1 / 100, 2)` | R:L553–563, W:L1363–1368 |
| `0x04030002` | `0x04` | R/W | Fan 2 (GPU) RPM | R: `EC0.FA2S * 100`; W: `LECR(0xD1, 2, SFV1 / 100, 2)` | R:L565–575, W:L1370–1375 |
| `0x04030004` | `0x04` | R/W | Fan 3 (System/PCH) RPM | R: `EC0.FASF * 100`; W: `LECR(0xD1, 3, SFV1 / 100, 2)` (`GSKU & 0x40`) | R:L577–587, W:L1377–1382 |
| `0x05010000` | `0x05` | R | System / CPU Die Temp (°C) | `EC0.CPUS` (`LFCM` mutex) | R:L593–603 |
| `0x05040000` | `0x05` | R | CPU Package Temp (°C) | `EC0.CPUT` (`LFCM` mutex) | R:L605–615 |
| `0x05050000` | `0x05` | R | dGPU Temp (°C) | `EC0.GPUT` (`LFCM` mutex) | R:L617–627 |
| `0x06010000` | `0x06` | R/W | Hardware Switch (`LECR 0xC0` + `WSMI`) | R: `LECR(0xC0,0x12,0xFF,1)`; W: `1->0x11+WSMI(1)`, `2->0x10+WSMI(2)` | R:L633–636, W:L1392–1412 |
| `0x08010001` | `0x08` | R | Battery Firmware / Cell Check | `EC0.BA1P` & `EC0.FWBT & 0xFF` (`1` if `1/6/8`, `2` else, `0` absent) | R:L642–669 |

#### `Arg1 = 0x13` (`GetDataByCommand`) & `Arg1 = 0x63` (`GetDataByPackage`)

- **`Arg1 = 0x13`, `GIDS = 0x08010002`** (`wmae.dsl` L1430–L1529):
  - `GDMD = 0x30` -> `ES30` (16 B): Word fields `TTCG..HIHV` from `EC0.B301..B305` (`0xFEEC2634`).
  - `GDMD = 0x3E` -> `ES3E` (8 B): Word `(EC0.BTSB << 13) | EC0.LSSP` (`0xFEEC2456`).
  - `GDMD = 0x50` -> `ES50` (8 B): Byte `EC0.NTCG` (`0xFEEC2EFA`).
  - `GDMD = 0x60` -> `ES60` (36 B): Count `8` + DWords `EC0.BBA1..BBH1` (`0xFEEC2602`).
  - `GDMD = 0x62` -> `ES62` (20 B): Count `4` + DWords `EC0.BB61..BB64` (`0xFEEC2624`).
- **`Arg1 = 0x63`** (`wmae.dsl` L1531–L1605): Alternates on `\GKHF` (`0 -> returns 100-byte zero buffer GDBP and sets GKHF=1; 1 -> resets GKHF=0 and dispatches GCMD`):
  - `GCMD = 0x5A`: Returns `{04, 00, 00, 00, 03, 00, 02, 00}`.
  - `GCMD = 0x30`: `EC0.LECR(0xA8, HADH, HADL, 0x02)` -> 5-byte status (`0` if EC returns `0xAA`, else `1`).
  - `GCMD = 0x31`: `EC0.LECR(0xA9, 0xFF, 0xFF, 0x00)` -> 5-byte status.
  - `GCMD = 0x32`: `EC0.LECR(0xAA, 0xFF, 0xFF, 0x00)` -> 5-byte status.

---

## 4. EC MMIO, BIOS NVS & External ACPI Symbols

The ITE IT8380DX EC exposes internal RAM windows directly into host physical memory (`0xFEEC2200`–`0xFEEC2EFF`) over LPC/eSPI, while BIOS POST populates system capability flags into the `LFCN` ACPI NVS region (`0xFFFF0000` placeholder patched to the dynamic NVS physical base at boot):

| Symbol | Region (`Space`) | Base / Effective Address | Offset & Width | DSDT Line | Hardware Role |
|--------|------------------|--------------------------|----------------|-----------|---------------|
| `PANT` | `LFCN` (`SystemMemory`) | `LFCN + 0x09C` | `+0x09C` (8b) | L7286 | Panel capability bitmask: bit 1 (`0x02`) gates `WMAE` `0x001A0000` / `WMAA` `0x31`–`0x33` (`OverDrive`); bits 2, 3, 6 gate `WQA9` display descriptors. |
| `AISF` | `LFCN` (`SystemMemory`) | `LFCN + 0x353` | `+0x353` (8b) | L7313 | AI Support Flag (`1` enables `WQA9[0x08/0x09]` for `0x000E0200`/`0x000E0300` Legion AI Engine+). |
| `LTCC` | `LFCN` (`SystemMemory`) | `LFCN + 0x356` | `+0x356` (8b) | L7316 | C-cover / chassis RGB lighting controller type; gates `WMSK(1, 0x17)` and `WQA4(2)`. |
| `LTKB` | `LFCN` (`SystemMemory`) | `LFCN + 0x357` | `+0x357` (8b) | L7317 | Keyboard backlight hardware type (`0x02`/`0x03` enables `WMSK(1, 0x0E/0x0F) -> 0x15` and 4-step `WQA4(0)`). |
| `KBID` | `LFCN` (`SystemMemory`) | `LFCN + 0x001` | `+0x001` (8b) | L7248 | Keyboard layout / matrix ID byte returned by `WMAE` `0x00270000`. |
| `LSKV` | `ERAX` (`SystemMemory`) | `0xFEEC241F` | `+0x01F` (8b) | L7842 | EC utility/Copilot hotkey scancode mailbox read and cleared by `EC0._QDF`. |
| `LSKD` | `\` (Root ACPI Global) | ACPI Namespace `\LSKD` | 64b Integer | L7512 | Latches `LSKV` (in `_QDF`) or synthetic `0x31`/`0x32` (in `WMAE` `0x000A0000`); returned by `WMIU._WED(0xD0)`. |
| `FNCE` | `ERAX` (`SystemMemory`) | `0xFEEC2420` | `+0x020` bit 7 (1b) | L7848 | `Fn+Q` Custom-mode switching enable (`WMAE` `0x00100000`). |
| `FLBT` | `ERAX` (`SystemMemory`) | `0xFEEC248D` | `+0x08D` bit 0 (1b) | L7965 | Flip-to-Start / Flip-to-Boot flag (`WMAE` `0x00030000` + `WSMI 0x05/0x06`). |
| `HKDB` | `ERAX` (`SystemMemory`) | `0xFEEC24A1` | `+0x0A1` bit 3 (1b) | L7984 | Hardware FnLock disable bit (`0` = FnLock ON, `1` = FnLock OFF) via `VPC0.HALS`/`SALS(0x0E/0x0F)`. |
| `GFPB` | `F8FT` (`SystemMemory`) | `0xFEEC2808` | `+0x008` bit 1 (1b) | L7633 | Legion AI Engine+ toggle in Balanced mode (`WMAE` `0x000E0200` -> `Notify(GZFD, 0xEC)`). |
| `GFPP` | `F8FT` (`SystemMemory`) | `0xFEEC2808` | `+0x008` bit 2 (1b) | L7634 | Legion AI Engine+ toggle in Performance mode (`WMAE` `0x000E0300` -> `Notify(GZFD, 0xEC)`). |
| `RECM` / `WECM` | `ECMS` (`SystemIO`) | `IO 0x72` / `0x73` | `+0x00..0x01` (8b) | L8151 / L13526 | Extended CMOS index/data accessors (`WECM(0x7F, 0/1)` persists `0x001A0000` state). |
| `M009` | External SSDT Method | `\_SB.M009(pin)` | 1 Argument | L34 | SoC GPIO input reader (`0x03`, `0x04` MUX, `0x4A` OverDrive, `0x54` TCON presence). |
| `M010` | External SSDT Method | `\_SB.M010(pin, val)` | 2 Arguments | L35 | SoC GPIO output writer (`M010(0x4A, 0/1)` in `WMAE` `0x001A0000` and `WMAA` `0x33`). |

---

## 5. Why Disabling WMI or AI Feature Flags Cannot Turn the Copilot Key into Right Ctrl

A central question in firmware-level Copilot key remapping is whether toggling an ACPI WMI command, Extended CMOS byte, or EC NVRAM flag (`WMAE` `0x001A0000` / `WMAA` `0x33`, `0x000E0200`/`0x000E0300`, `AISF`, or `WMIU.WMSK`) can convert the physical Copilot key into **Right Ctrl** (`E0 1D`). Decompiled AML and EC firmware analysis prove this is **architecturally impossible** via WMI/ACPI alone for four independent reasons:

1. **Path 1 (`Win+Shift+F23` PS/2 Chord) Executes Below ACPI Inside the ITE EC Matrix Scanner**:
   - The `E0 5B + 2A + 6E` scancode chord is generated directly by the ITE IT8380DX internal keyboard scan engine (`matrix[row 4, col 7] = 0x68` -> word-table entry `FF 2A` -> native EC routine at `bank+0xFF2A`) and pushed out over legacy i8042 KBC ports `0x60`/`0x64`.
   - No AML method sits in the i8042 scancode path. Blocking, unsubscribing from, or disabling `WMIU` (`_WED(0xD0)` / `LENOVO_UTILITY_EVENT`) only silences **Path 2** (vendor OSD / Lenovo Hotkeys telemetry) while Windows continues to receive the full hardware `Win+Shift+F23` chord from `i8042prt.sys`.

2. **`0x001A0000` / `WMAA 0x33` (`PANT & 0x02` -> `WECM(0x7F, 0); M010(0x4A, 0)`) Controls LCD Panel OverDrive, Not Key Remapping**:
   - Embedded `WQDD` BMOF decompression unambiguously identifies `WMAA` `0x31`/`0x32`/`0x33` (and its `WMAE` `0x001A0000` mirror) as **Panel OverDrive** (`Get/Set Over Drive status`), driving SoC GPIO `0x4A` (`M010(0x4A, ...)`) to the panel timing controller and persisting state in Extended CMOS `0x7F`.
   - Even on hypothetical Lenovo models that expose a genuine firmware hotkey-disable bit, clearing a chord-enable flag only **suppresses** chord emission (resulting in a dead key) — the EC contains no fallback branch that dynamically rewrites internal keycode `0x68` (`Copilot`) into `0x5A` (`Right Ctrl`, PS/2 Set-1 `E0 1D`).

3. **`AISF`, `GFPB` (`0x000E0200`), and `GFPP` (`0x000E0300`) Govern Legion AI Engine+ Power Tuning**:
   - These fields toggle dynamic CPU/dGPU power-allocation heuristics (`LENOVO_AI_CHIP_EVENT` `0xEC`) and do not interact with `ERAX` keyboard registers or the EC matrix scanner.

4. **EC Internal Flash Modification Is Blocked by Secure Flash RSA-2048 Verification**:
   - Rewriting matrix entry `0x68 -> 0x5A` at `fd 0x0028900C` / `0x002C200C` requires flashing the IT8380DX internal flash, which Insyde `H2OFFT` blocks in `Platform [Secure]` mode (`UpdateEC` forced to `0` and PE/FD image protected by Lenovo's RSA-2048 Authenticode signature).
   - Consequently, intercepting Path 1's `Win+Shift+F23` chord in user mode via `WH_KEYBOARD_LL` (e.g., **PowerToys Keyboard Manager** mapping `91;160;134 -> 163` `VK_RCONTROL`) remains the complete, zero-risk solution on stock Secure Flash firmware.
