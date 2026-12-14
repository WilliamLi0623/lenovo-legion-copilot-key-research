# Lenovo Legion Pro 7 Copilot Key EC Firmware Research

Hardware architecture, ACPI/WMI interoperability, and keyboard remapping research for remapping the Copilot (AI) key to **Right Ctrl** on the **Lenovo Legion Pro 7 16AFR10H (`83RU`)** (BIOS: `SMCN20WW`, EC: `ITE IT8380DX V1.43`).

> 📖 **中文完整技术总览**: [`docs/PROJECT_OVERVIEW_ZH.md`](docs/PROJECT_OVERVIEW_ZH.md) | **EC Architecture**: [`docs/EC_ARCHITECTURE.md`](docs/EC_ARCHITECTURE.md) | **ACPI/WMI Reference**: [`docs/ACPI_WMI_REFERENCE.md`](docs/ACPI_WMI_REFERENCE.md) | **Remap Suite**: [`remap/README.md`](remap/README.md)

## Summary

The Copilot key on this laptop is **not** a software-triggered key. It is the **ITE IT8380DX embedded controller's hardware keyboard matrix** that directly emits the `Win+Shift+F23` PS/2 chord. No Windows-level software hook (including PowerToys) sees an "injected" flag — the chord comes from below kbdclass.

This research mapped the complete data path:

```
Copilot key press
  → ITE EC keyboard matrix (internal code 0x68)
    → EC word table handler (word = FF 2A = special chord)
      → EC emits PS/2 chord: 0x5B(ext) + 0x2A + 0x6E
        → i8042 → kbdclass → Windows sees Win+Shift+F23
```

## Key Findings

### EC Architecture & Keyboard Matrix (`ITE IT8380DX`)
> Full architectural reference: [`docs/EC_ARCHITECTURE.md`](docs/EC_ARCHITECTURE.md)

- **CPU Core & ISA**: 32-bit **AndesCore™ N8 (`nds32` / AndeStar™ V3m)** RISC core (data stored little-endian, 16/32-bit instructions fetched MSB-first/big-endian; 192 KB internal XIP eFlash `0x00000000–0x0002FFFF`, 64 KB SRAM `0x00100000–0x0010FFFF`, MMIO `0x00F01000–0x00F03FFF`).
- **eFlash Base Mapping**: Physical `eFlash 0x00000000` maps to `bank + 0x00E30` (`fd 0x00260E30` in Bank 1 / `fd 0x00299E30` in Bank 2), verified by the 26-entry NDS32 exception vector table (`_start` at `eFlash 0x03800` / `bank + 0x04630`, `$gp = 0x00108000`, `$sp = 0x0010F800`).
- **16×8 Scan Matrix**: `bank1+0x28FE5` (`fd 0x00288FE5`, hardware base `bank1+0x28FE4`), 128 entries (16 rows × 8 columns).
- **Copilot (AI) Key**: Row 4, Col 7 (`KSO 5, KSI 0`, `fd 0x0028900C`), internal code `0x68`.
- **Word Lookup Tables (3 copies)**: `bank1+0x277C0` (73 entries), `0x278E4` (44 entries), `0x27994` (43 entries).
- **Dual-State Chord Handlers**: Key `0x68` maps to `(FF,2A)` (State A: emits `E0 5B` + `2A` + `6E`), `(FF,00)` (State B when `LShift` is already held: omits `2A` and emits `E0 5B` + `6E`), and `(FF,40)`.
- **Descriptor Marker**: `0x5AA5C33C` (`3C C3 A5 5A`) at `bank+0xEE8` is a static complementary magic marker (`0x3C = ~0xC3`, `0xA5 = ~0x5A`) shared across ITE blocks (`ITE8380-EC-V1.43` and `ITE5508-SB-V0.04`), not a bank CRC-32.

### Proposed EC Patch (10 bytes)
| Location | Original | Patched | Meaning |
|----------|----------|---------|---------|
| Matrix fd 0x0028900C | 0x68 | 0x5A | AI key → Right Ctrl candidate |
| Matrix fd 0x002C200C | 0x68 | 0x5A | bank2 sync |
| Word table 0x00287876-77 | FF 2A | 00 00 | Disable chord handler |
| Word table 0x00287946-47 | FF 00 | 00 00 | Layout 2 |
| Word table 0x002879F2-F3 | FF 40 | 00 00 | Layout 3 |
| Word table 0x002C0876-77 | FF 2A | 00 00 | bank2 sync |

### ACPI / WMI Dual-Path Notification & Embedded BMOF Analysis
> Full reference & standalone parser: [`docs/ACPI_WMI_REFERENCE.md`](docs/ACPI_WMI_REFERENCE.md) & [`tools/parse_wmae.py`](tools/parse_wmae.py)

```
EC writes EC0.LSKV (0xFEEC241F) → SCI _QDF → \LSKD = LSKV
  → Notify(WMIU, 0xD0) → _WED(0xD0) → LENOVO_UTILITY_EVENT (8FC0DE0C-B4E4-43FD-B0F3-8871711C1294)
  → queried via LENOVO_UTILITY_DATA (CE6C0974-0407-4F50-88BA-4FC3B6559AD8) by FnHotkeyUtility.exe
```

Decompressing the embedded `FOMB` Binary MOF buffers (`WQDA` / `WQDD`, **35 Lenovo WMI classes**) and parsing `WMAE` (`LENOVO_OTHER_METHOD`, **57 feature IDs**) established ground-truth semantics:
- `WMAE 0x000A0000`: Software synthetic `WMIU 0xD0` event injection (`LSKD = 0x31/0x32`); `WMIU.WMSK` `SetFeature` (`Arg1=2`) is an empty stub `{}` in `SMCN20WW`.
- `WMAE 0x001A0000` (`PANT & 0x02` → `WECM(0x7F, x); M010(0x4A, x)`): **LCD Panel OverDrive** toggle (SoC GPIO `0x4A` to TCON), *not* an AI key hardware toggle.
- `WMAE 0x00030000` (`EC0.FLBT`): **FlipToStart** (hardware FnLock is `EC0.HKDB` bit 3); `AISF` (`0x000E0200` / `0x000E0300`) controls **Legion AI Engine+** power tuning.
- Because the PS/2 chord is synthesized autonomously inside the EC keyboard scanner below ACPI, WMI methods cannot replace key `0x68` with `Right Ctrl` (`E0 1D`).

### H2OFFT64.sys Driver IOCTLs (Fully Reversed)

| IOCTL | Function | Handler VA |
|-------|----------|-----------|
| 0x222280 | CMOS read (port 0x70/0x71) | 0x21F0 |
| 0x222284 | CMOS write | 0x2B0C |
| 0x222288 | Extended CMOS read (port 0x72/0x73) | 0x2278 |
| 0x22228C | Extended CMOS write | 0x2B98 |
| 0x222290 | PCI config space read | 0x23BC |
| 0x222298 | **Physical memory read/write** (>= 0xFE000000) | 0x2300 |
| 0x22229C | Extended CMOS read | 0x2278 |

### IHISI SMI Protocol

```
Context struct (via IOCTL 0x222298):
  [0x00] = EAX (IHISI function)
  [0x04] = EBX (parameter)
  [0x08] = ECX (function number)
  [0x0C] = EDX (SMI port = 0xB2)
  [0x10] = ESI
  [0x14] = EDI
Trigger: OUT DX, AL (SMI)
Buffer: Physical address 0xFE000000 (via MmMapIoSpace)
UEFI variable: IhisiParamBuffer = 0xB8D81000 (GUID: 92E59835-5F42-4E0B-9A84-47C7810EA806)
```

### Secure Flash Signature Verification

**Verified** the PE Authenticode digest calculation:
- `SPC_INDIRECT_DATA` digest = `SHA-256(PE file minus CheckSum field minus Certificate Directory)`
- Verified: `633d25d1affa88d439f78e24b6dff177b89c1a1354217ce9be974d86eac41de3` ✓

**Enforcement Boundary**: CMS/PKCS#7 RSA-2048 signature covers `DER(signedAttributes)` (including `messageDigest`). Without Lenovo's private signing key, any modified `.fd` image fails SMM cryptographic signature verification.

### Flashing Attempts (11 experiments)

| # | Method | Result |
|---|--------|--------|
| 1 | Patched .fd + intact signature | ❌ Checksum incorrect! |
| 2 | Patched .fd + erased signature | ❌ Invalid Firmware (BIOS) |
| 3 | + SkipSecureBootProtectionCheck | ❌ Invalid Firmware |
| 4 | + SkipBootGuardVersionVerification | ❌ Invalid Firmware |
| 5 | + -mfg (manufacture mode) | ❌ Invalid Firmware |
| 6 | + Embedded platform.ini modified | ❌ Invalid Firmware |
| 7 | -ecupdate:FILE | ❌ Invalid parameters |
| 8 | -ec | ❌ Invalid parameters |
| 9 | -ecp | ❌ No effect |
| 10 | IHISI direct via IOCTL | ⚠️ SMI triggered, format wrong |
| 11 | Original .fd (reference) | ✅ **Flash succeeded** |

### Why EC Update is Blocked

The H2OFFT.log reveals:
```
Platform [Secure]
BIOS Guard (PFAT) [NOT Support]
[UpdateEC] Flag=1 does not valid in secure flash mode, revised to 0
```

Even though PFAT is **NOT** supported, the BIOS still validates the firmware image. The `UpdateEC` flag is **forcefully overridden to 0** in Secure mode by H2OFFT-W.exe itself (hard-coded logic, not ini-controlled).

## Working Solutions (`remap/`)

Because the EC emits an uninjected hardware chord (`Win+Shift+F23` normally, or `Win+F23` via State B `0xFF00` when physical `LShift` is already held), naive `*F23::` scripts accidentally release intentional `LShift` holds and break `Ctrl+Shift+T` / `Ctrl+Shift+Esc`.

See **[`remap/README.md`](remap/README.md)** for full setup guides and a side-by-side comparison of:
1. **[`remap/kanata.kbd`](remap/kanata.kbd)** — **Kanata** configuration using a 20 ms `defchordsv2` window + `@f23_rctl` State-B fallback (zero Start Menu flash, full `Ctrl+Shift` chord fidelity, optional Interception backend for games/RawInput).
2. **[`remap/copilot_rctrl_v2.ahk`](remap/copilot_rctrl_v2.ahk)** — **Enhanced AutoHotkey v2** script with `LShift` timestamp window detection, `#MenuMaskKey vkE8` Start Menu suppression, non-blocking typematic repeat handling, and clean exit release.
3. **[`remap/register_startup_task.ps1`](remap/register_startup_task.ps1)** — Opt-in PowerShell helper (`-WhatIf` supported) to register an At-Logon `Highest` privileges Scheduled Task so remapping works seamlessly inside elevated/Administrator windows.
4. **PowerToys Keyboard Manager** — GUI shortcut remap (`Win+Shift+F23` → `Right Ctrl`).

## Repository Structure

```
├── docs/
│   ├── PROJECT_OVERVIEW_ZH.md   # Comprehensive Chinese technical overview
│   ├── EC_ARCHITECTURE.md       # ITE IT8380DX (AndesCore N8 / nds32) & matrix architecture
│   ├── ACPI_WMI_REFERENCE.md    # Decoded WMAE (57 IDs) & decompressed BMOF (35 WMI classes)
│   ├── FINAL_REPORT.md          # Archived Secure Flash & IHISI experiment log
│   └── ANALYSIS_REPORT.md       # Archived initial DSDT/EC milestone notes
├── remap/                       # Production-ready Windows Copilot -> Right Ctrl solutions
│   ├── README.md                # Bilingual comparison & setup guide
│   ├── kanata.kbd               # Kanata chord + State-B fallback configuration
│   ├── copilot_rctrl_v2.ahk     # Enhanced AutoHotkey v2 remapper (preserves Ctrl+Shift)
│   └── register_startup_task.ps1# Opt-in Scheduled Task helper for elevated window support
├── tools/                       # 33 Python analysis & verification scripts
│   ├── README.md                # Full catalog of all 33 scripts & iterative lineages
│   ├── parse_wmae.py            # Standalone ASL + DoubleSpace BMOF parser (markdown/json)
│   ├── fd_scan.py               # UEFI FV/FFS recursive scanner
│   ├── fn_tables2.py            # 15-byte Fn-combo multi-layout table decoder
│   ├── key_hook.py              # Win32 WH_KEYBOARD_LL scancode capture tool
│   └── ...
├── analysis/                    # Extracted static artifacts from SMCN20WW
│   ├── dsdt.dsl                 # Decompiled ACPI DSDT (24,400 lines, includes WQDA/WQDD BMOF)
│   ├── wmae.dsl                 # Extracted LENOVO_OTHER_METHOD WMAE ASL (1,607 lines)
│   └── index.json               # 763 extracted UEFI FFS section metadata records
├── patches/                     # Archived EC offset notes & minimal AHK prototype
└── README.md
```

## Hardware Details

| Component | Detail |
|-----------|--------|
| Laptop | Lenovo Legion Pro 7 16AFR10H (83RU) |
| BIOS | Insyde H2O SMCN20WW (2026-03-26) |
| EC | ITE IT8380DX V1.43 (32-bit AndesCore™ N8 `nds32`, 192 KB internal XIP eFlash, dual-bank) |
| EC bank1 | fd 0x260000–0x28B000 (176KB; `eFlash 0x0` = `bank1+0x00E30` = `fd 0x260E30`) |
| EC bank2 | fd 0x299000–0x2C4000 (176KB, backup) |
| EC descriptor | bank1+0xEB0: `A5A5A5A5A5A5 A494 8512 5A5A AA00 5555` + "ITE8380-EC-V1.43" |
| BIOS FV main | fd 0x1328E30 (10MB) |
| ACPI DSDT | INSYDE, 112KB decompiled |

## Tools Used

- Python 3.12 + capstone 5.0.7
- iasl (ACPICA 20260930) via WSL
- 7-Zip
- ctypes (Windows API: LL hooks, UEFI variables, DeviceIoControl)
- H2OFFT-W.exe v6.7.3.0 (Insyde flash tool)

## Disclaimer

This research is for **educational and hardware-interoperability purposes** on **your own hardware**. Flashing EC firmware carries brick risk: unlike external SOP-8 SPI NOR flash, the `ITE IT8380DX` stores firmware in internal eFlash (standard `CH341A` SPI clips cannot program it directly; recovery requires an ITE eSPI/SMBus programmer via the keyboard FPC header). Use the user-space solutions in [`remap/`](remap/README.md) for safe daily operation.

## License

MIT
