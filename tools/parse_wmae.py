#!/usr/bin/env python3
"""Offline ACPI ASL / WMI parser for Lenovo Legion WMAE & DSDT tables.

Parses plain-text IASL decompiled files (`analysis/wmae.dsl` and `analysis/dsdt.dsl`)
without touching live WMI, CMOS, or EC hardware interfaces.

Extracted structures:
  1. `WMAE` (`LENOVO_OTHER_METHOD`, GUID `DC2A8805-3A8C-41BA-A6F7-092E0089CD3B`)
     top-level `Arg1` command classes (`0x11`, `0x12`, `0x13`, `0x63`) and all
     `Arg2` (`GFDI` / `SFV0` / `GIDS` / `GCMD`) feature and subcommand IDs.
  2. Companion `GZFD.WMAA` (`LENOVO_GAMEZONE_DATA`) `Arg1` methods (including
     `0x31`/`0x32`/`0x33` mirroring `WMAE` `0x001A0000`) and `GZFD.WQA9`
     (`LENOVO_CAPABILITY_DATA_00`) 12-byte capability descriptors.
  3. `_WDG` WMI GUID-to-method/event mappings for `WMIU` (`_UID "LSK20"`),
     `GZFD` (`_UID "GMZN"`), and `WMI4`, enriched by decompressing the embedded
     Binary MOF (`WQDA`, `WQDD`, `WQBD` `FOMB`/`DS\\x00\\x01`) buffers offline.
  4. `WMIU.WMSK` (`LENOVO_UTILITY_DATA`) feature query indices (`Arg1 == 1`),
     `EC0._QDF` SCI handler, and `WMIU._WED(0xD0)` hotkey event flow.
  5. EC MMIO (`0xFEEC2400..0xFEEC2EFF`), BIOS NVS (`LFCN`), SystemIO (`0x72/0x73`),
     and external ACPI symbols related to keyboard and Copilot/AI key behavior
     (`PANT`, `AISF`, `LSKV`, `LSKD`, `LTKB`, `LTCC`, `M009`, `M010`, `FNCE`,
     `FLBT`, `HKDB`, `GFPB`, `GFPP`, `KBID`).
"""

from __future__ import annotations

import argparse
import json
import re
import struct
import sys
import uuid
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_WMAE = REPO_ROOT / "analysis" / "wmae.dsl"
DEFAULT_DSDT = REPO_ROOT / "analysis" / "dsdt.dsl"

WMI_FLAG_NAMES: list[tuple[int, str]] = [
    (0x01, "EXPENSIVE"),
    (0x02, "METHOD"),
    (0x04, "STRING"),
    (0x08, "EVENT"),
]

DOMAIN_DESCRIPTIONS: dict[int, str] = {
    0x00: "General Platform / Keyboard / Display / AI Sub-features",
    0x01: "CPU Power Limits (SPL/SPPT/FPPT), Tau & Overclocking",
    0x02: "dGPU Power Limits (cTGP/Dynamic Boost), Temp & Total Power Tier",
    0x03: "Power Delivery & Instant Boot (AC / USB-PD)",
    0x04: "Fan Control (Full Speed Mode & Per-Fan RPM)",
    0x05: "Thermal Sensor Telemetry (CPU / System / dGPU Temperatures)",
    0x06: "Hardware Switch via EC LECR(0xC0) + WSMI(0x01/0x02)",
    0x08: "Battery Firmware Validation & Multi-Rail Telemetry",
    0x0A: "Reserved / No-op Stub Domain",
}

# Semantic annotations cross-referenced against embedded WQDD BMOF, WQA9, VPC0, and LLT.
FEATURE_ANNOTATIONS: dict[int, dict[str, str]] = {
    0x00010000: {
        "name": "IGPUMode (Hybrid MUX Mode)",
        "summary": "Reads/writes EC0.IGPS via REJF(1)/WEJF(1, val) and invokes HTPL() dGPU hotplug logic.",
    },
    0x00030000: {
        "name": "FlipToStart / FlipToBoot (note: ANALYSIS_REPORT R2 tentatively labeled FnLock)",
        "summary": (
            "Reads/writes EC0.FLBT under LFCM mutex and triggers WSMI(0x05/0x06). "
            "(Hardware FnLock is EC0.HKDB via VPC0.HALS bit 10 / VPC0.SALS 0x0E-0x0F.)"
        ),
    },
    0x00070000: {
        "name": "Supported Thermal Power Modes Mask",
        "summary": "Returns constant bitmask 0x0001001F.",
    },
    0x00080000: {
        "name": "LENOVO_OTHER_METHOD Interface Version",
        "summary": "Returns constant version 0x0101.",
    },
    0x00090000: {
        "name": "Thermal / Smart Fan Spec Version",
        "summary": "Returns constant version 0x05.",
    },
    0x000A0000: {
        "name": "Synthetic WMIU Hotkey / AI Key Event Injector",
        "summary": (
            "Write-only: SFV1=1 sets LSKD=0x31, SFV1=2 sets LSKD=0x32, and fires Notify(WMIU, 0xD0) "
            "to emit LENOVO_UTILITY_EVENT (PressTypeDataVal) without pressing the physical key."
        ),
    },
    0x000C0000: {
        "name": "Supported Sub-mode Capability Mask",
        "summary": "Returns constant mask 0x0307.",
    },
    0x000E0200: {
        "name": "Legion AI Engine+ / AI Chip Sub-feature (Balanced Mode)",
        "summary": (
            "Gated by AISF==1 in WQA9[0x08]; reads/writes EC0.GFPB and fires Notify(GZFD, 0xEC) "
            "(LENOVO_AI_CHIP_EVENT) when active in Balanced mode (ODV1==0 or 0x05..0x09)."
        ),
    },
    0x000E0300: {
        "name": "Legion AI Engine+ / AI Chip Sub-feature (Performance Mode)",
        "summary": (
            "Gated by AISF==1 in WQA9[0x09]; reads/writes EC0.GFPP and fires Notify(GZFD, 0xEC) "
            "(LENOVO_AI_CHIP_EVENT) when active in Performance mode (ODV1==1 or 0x0A..0x0E)."
        ),
    },
    0x000F0000: {
        "name": "dGPU Power-Off / D3cold Status",
        "summary": "Returns 1 when PCI0.GPP0.PG00._STA() == 0 (dGPU powered down), else 0.",
    },
    0x00100000: {
        "name": "GodModeFnQSwitchable (Fn+Q Custom Mode Switch Enable)",
        "summary": "Reads/writes EC0.FNCE under LFCM mutex.",
    },
    0x001A0000: {
        "name": "Panel OverDrive (mirrored in WMAA 0x32/0x33; previously hypothesized as AI-key switch)",
        "summary": (
            "Gated by (PANT & 0x02): read queries M009(0x4A); write persists WECM(0x7F, 0/1) "
            "(Extended CMOS port 0x72/0x73 idx 0x7F) and calls M010(0x4A, 0/1). "
            "Matches WMAA WmiMethodId 0x32/0x33 ('Get/Set Over Drive status' in WQDD BMOF)."
        ),
    },
    0x001C0001: {
        "name": "EC Subcommand 0xD3 Toggle",
        "summary": "Write-only: sends EC0.LECR(0xD3, 0x00, 0/1, 0x02).",
    },
    0x001C0002: {
        "name": "EC Subcommand 0xD2 16-bit Parameter",
        "summary": "Write-only: unpacks SFV1 low/high bytes (ATSL/ATSH) to EC0.LECR(0xD2, ATSH, ATSL, 0x02).",
    },
    0x001E0200: {
        "name": "Balanced Mode Scenario Sub-profile",
        "summary": "Maps sub-profile 1..5 <-> ODV1 0x05..0x09; calls LECR(0xD9,...), FNQT(0xFF,0xFF), Notify(NPCF,0xC0).",
    },
    0x001E0300: {
        "name": "Performance Mode Scenario Sub-profile",
        "summary": "Maps sub-profile 1..5 <-> ODV1 0x0A..0x0E; calls LECR(0xD9,...), FNQT(0xFF,0xFF), Notify(NPCF,0xC0).",
    },
    0x001F0000: {
        "name": "Always-Active / Smart Feature Flag (EC0.AASS, active-low)",
        "summary": "Inverted boolean wrapper around EC0.AASS (1 when AASS==0, 0 when AASS==1).",
    },
    0x00210000: {
        "name": "Tri-state Mode Flag (EC0.GMDM)",
        "summary": "Maps user value {0, 1, other} <-> EC0.GMDM {2, 1, 0}.",
    },
    0x00230000: {
        "name": "SoC GPIO 0x03 State Query",
        "summary": "Read-only: returns 2 if M009(0x03) == 1 else 1.",
    },
    0x00260000: {
        "name": "System / Boot Sound or Energy Saving Toggle (EC0.ESSD)",
        "summary": "Gated by SMSD==1 in WQA9[0x2C]; reads/writes EC0.ESSD and fires WSMI(0x0D/0x0E).",
    },
    0x00270000: {
        "name": "Keyboard Hardware / Layout ID (KBID)",
        "summary": "Read-only: returns NVS byte \\KBID (LFCN+0x001).",
    },
    0x01010000: {
        "name": "CPU Fast PPT / Short-Term Power Limit (FPPT)",
        "summary": "Reads/writes EC0.F5E0 (W); in Custom mode (ODV1==3) updates FNQT(0x07, F5E0*1000).",
    },
    0x01020000: {
        "name": "CPU Sustained Power Limit (SPL / PL1)",
        "summary": "Reads/writes EC0.CCP1 (W); in Custom mode updates FNQT(0x05, ...).",
    },
    0x01030000: {
        "name": "CPU Slow PPT Power Limit (SPPT / PL2)",
        "summary": "Reads/writes EC0.ADCP (W); in Custom mode updates FNQT(0x06, ADCP*1000).",
    },
    0x01040000: {
        "name": "CPU Temperature Limit",
        "summary": "Reads/writes EC0.F5E2 (deg C); in Custom mode updates FNQT(0x03, F5E2).",
    },
    0x01060000: {
        "name": "CPU Cross-Loading Power Limit",
        "summary": "Reads/writes EC0.CCP2 (W); in Custom mode updates FNQT(0x05, ...).",
    },
    0x01070000: {
        "name": "CPU Tau / PL1 Time Window",
        "summary": "Translates seconds (0x14..0xA0) <-> encoded EC0.F5E4 byte (0x2E..0x31).",
    },
    0x01080100: {
        "name": "CPU OC / Boost State (Quiet Mode)",
        "summary": "No-op stub returning 0.",
    },
    0x01080200: {
        "name": "CPU OC / Undervolt State (Balanced Mode)",
        "summary": "Read checks ACTY()==1 and SOCC==2; write invokes WSMI(0x0B) enable / WSMI(0x0C) disable.",
    },
    0x01080300: {
        "name": "CPU OC / Undervolt State (Performance Mode)",
        "summary": "Read checks ACTY()==1 and SOCC==2; write invokes WSMI(0x0B) enable / WSMI(0x0C) disable.",
    },
    0x0108FF00: {
        "name": "CPU OC / Undervolt State (Custom Mode)",
        "summary": "Read returns 0x12 when ACTY()==1 and SOCC==2; write invokes WSMI(0x0B/0x0C).",
    },
    0x02010000: {
        "name": "dGPU Dynamic Boost Power (GPL1)",
        "summary": "Reads/writes EC0.GPL1; notifies NPCF (0xC0) when ODV1==3.",
    },
    0x02020000: {
        "name": "dGPU Configurable TGP (GPL2)",
        "summary": "Reads/writes EC0.GPL2; notifies NPCF (0xC0) when ODV1==3.",
    },
    0x02030000: {
        "name": "dGPU Temperature Limit (NTCC)",
        "summary": "Reads/writes EC0.NTCC; notifies PCI0.GPP0.PEGP (0xC0) when ODV1==3 and CHNG()!=0.",
    },
    0x02040000: {
        "name": "CPU-to-GPU Total Power Target / Gap (GGAP)",
        "summary": "Reads/writes EC0.GGAP; notifies NPCF (0xC0) when ODV1==3.",
    },
    0x02050100: {
        "name": "dGPU Boost State (Quiet Mode)",
        "summary": "No-op stub returning 0.",
    },
    0x02050200: {
        "name": "dGPU Boost State (Balanced Mode)",
        "summary": "Reads/writes BGPS (0x10/0x11; gated on ACTY()==1 for read).",
    },
    0x02050300: {
        "name": "dGPU Boost State (Performance Mode)",
        "summary": "Reads/writes PGPS (0x10/0x11; gated on ACTY()==1 for read).",
    },
    0x0205FF00: {
        "name": "dGPU Boost State (Custom Mode)",
        "summary": "Reads/writes MGPS (0x10/0x12; gated on ACTY()==1 for read).",
    },
    0x02070000: {
        "name": "dGPU Hotplug / Activity State Notification",
        "summary": "Write-only: sets EC0.GSTA = (SFV1==0 ? 1 : 0) and calls HTPL().",
    },
    0x02080000: {
        "name": "Platform Combined Power Tier Calculation",
        "summary": "Read-only: computes tier 1..4 vs QTPP/BTPP/PTPP, writes EC0.F9FA, calls LECR(0xD0,1,2,2).",
    },
    0x02090000: {
        "name": "dGPU Hardware Device ID (DGID)",
        "summary": "Read-only: returns NVS 32-bit \\DGID.",
    },
    0x020A0000: {
        "name": "dGPU VBIOS Base Power Threshold (GVBT)",
        "summary": "Read-only: returns EC0.GVBT.",
    },
    0x020B0000: {
        "name": "dGPU Power Delta / Offset (G1PL)",
        "summary": "Reads/writes EC0.G1PL; notifies NPCF (0xC0) when ODV1==3.",
    },
    0x03010001: {
        "name": "Instant Boot on AC Adapter (EACS)",
        "summary": "Reads/writes EC0.EACS and triggers WSMI(0x07/0x08).",
    },
    0x03010002: {
        "name": "Instant Boot on USB Type-C PD (ETCS)",
        "summary": "Reads/writes EC0.ETCS and triggers WSMI(0x09/0x0A).",
    },
    0x03030000: {
        "name": "AC / USB-PD Adapter Power State (APTS / PDTT)",
        "summary": "Read-only: returns EC0.APTS (ORed with 0x0100 when PDTT != 1 and APTS != 0).",
    },
    0x04020000: {
        "name": "Fan Full Speed Mode (FNST)",
        "summary": "Reads/writes EC0.FNST under LFCM mutex.",
    },
    0x04020001: {
        "name": "Fan Mode Auxiliary Subcommand (Stub)",
        "summary": "Write-only no-op returning 0.",
    },
    0x04030001: {
        "name": "Fan 1 (CPU) Speed RPM",
        "summary": "Read returns EC0.FANS * 100; write sends LECR(0xD1, 1, SFV1 / 100, 2).",
    },
    0x04030002: {
        "name": "Fan 2 (GPU) Speed RPM",
        "summary": "Read returns EC0.FA2S * 100; write sends LECR(0xD1, 2, SFV1 / 100, 2).",
    },
    0x04030004: {
        "name": "Fan 3 (System / PCH) Speed RPM",
        "summary": "Gated by (GSKU & 0x40) in WQA9[0x24]; read EC0.FASF * 100, write LECR(0xD1, 3, SFV1 / 100, 2).",
    },
    0x05010000: {
        "name": "System / CPU Die Sensor Temperature (CPUS)",
        "summary": "Read-only: returns EC0.CPUS under LFCM mutex.",
    },
    0x05040000: {
        "name": "CPU Package Temperature (CPUT)",
        "summary": "Read-only: returns EC0.CPUT under LFCM mutex.",
    },
    0x05050000: {
        "name": "dGPU Temperature (GPUT)",
        "summary": "Read-only: returns EC0.GPUT under LFCM mutex.",
    },
    0x06010000: {
        "name": "EC LECR(0xC0) + WSMI(0x01/0x02) Hardware Switch",
        "summary": "Read queries LECR(0xC0,0x12,0xFF,1); write 1->LECR(0xC0,0x11)+WSMI(1), 2->LECR(0xC0,0x10)+WSMI(2).",
    },
    0x08010001: {
        "name": "Battery Presence & Firmware Validation",
        "summary": "Read-only: checks EC0.BA1P and low byte of EC0.FWBT (1 if 1/6/8, 2 otherwise, 0 if absent).",
    },
}

KEY_SYMBOL_NOTES: dict[str, str] = {
    "PANT": (
        "BIOS NVS panel capability bitmask (LFCN+0x09C). Bit 1 (0x02) gates WMAE 0x001A0000 and "
        "WMAA 0x31/0x32/0x33 ('Over Drive' in WQDD BMOF; previously hypothesized as AI-key presence). "
        "Bits 2 (0x04), 3 (0x08), and 6 (0x40) gate WQA9 display descriptors 0x03, 0x01, and 0x0D."
    ),
    "AISF": (
        "BIOS NVS AI Support Flag (LFCN+0x353). Gates WQA9[0x08] (0x000E0200, GFPB) and WQA9[0x09] "
        "(0x000E0300, GFPP) for Legion AI Engine+ dynamic tuning (LENOVO_AI_CHIP_EVENT 0xEC)."
    ),
    "LSKV": (
        "EC MMIO special/utility key event code register (ERAX+0x01F @ 0xFEEC241F). Written by EC "
        "before raising SCI _QDF; cleared to Zero by _QDF after latching into \\LSKD."
    ),
    "LSKD": (
        "Root-scope ACPI global integer (\\LSKD) latching the latest utility/Copilot key event value "
        "(from EC0.LSKV in _QDF, or synthetic 0x31/0x32 from WMAE 0x000A0000). Returned by WMIU._WED(0xD0)."
    ),
    "LTKB": (
        "BIOS NVS Keyboard Lighting Type (LFCN+0x357). Values 0x02/0x03 enable WMSK(1, 0x0E/0x0F) -> 0x15 "
        "and select 4-level backlight descriptor in GZFD.WQA4(0)."
    ),
    "LTCC": (
        "BIOS NVS C-Cover / Chassis Lighting Type (LFCN+0x356). Non-zero enables WMSK(1, 0x17) -> 0x1B "
        "and selects zone descriptor in GZFD.WQA4(2)."
    ),
    "M009": (
        "External 1-arg AML method (External(_SB_.M009, MethodObj), defined in vendor/AGESA SSDT) "
        "reading SoC GPIO pin state (pins 0x03, 0x04, 0x4A, 0x54)."
    ),
    "M010": (
        "External 2-arg AML method (External(_SB_.M010, MethodObj), defined in vendor/AGESA SSDT) "
        "driving SoC GPIO pin 0x4A (M010(0x4A, 0/1)) alongside WECM(0x7F, 0/1) in WMAE 0x001A0000 / WMAA 0x33."
    ),
    "FNCE": "EC MMIO bit (ERAX+0x020 bit 7 @ 0xFEEC2420) enabling Fn+Q switching (WMAE 0x00100000).",
    "FLBT": "EC MMIO bit (ERAX+0x08D bit 0 @ 0xFEEC248D) controlling Flip-to-Start / Flip-to-Boot (WMAE 0x00030000).",
    "HKDB": "EC MMIO bit (ERAX+0x0A1 bit 3 @ 0xFEEC24A1) controlling hardware FnLock via VPC0.HALS/SALS(0x0E/0x0F).",
    "GFPB": "EC MMIO bit (F8FT+0x008 bit 1 @ 0xFEEC2808) for Legion AI Engine+ in Balanced mode (WMAE 0x000E0200).",
    "GFPP": "EC MMIO bit (F8FT+0x008 bit 2 @ 0xFEEC2808) for Legion AI Engine+ in Performance mode (WMAE 0x000E0300).",
    "KBID": "BIOS NVS Keyboard Hardware/Layout ID byte (LFCN+0x001), queried via WMAE 0x00270000.",
    "WECM": "Serialized AML helper writing Extended CMOS via SystemIO 0x72 (INDX) / 0x73 (DATA); bank 0x7F used by 0x001A0000.",
    "RECM": "Serialized AML helper reading Extended CMOS via SystemIO 0x72 (INDX) / 0x73 (DATA).",
}


def asl_int(token: str) -> int:
    """Convert an ASL integer literal (`Zero`, `One`, `Ones`, decimal, or hex) to int."""
    tok = token.strip()
    if tok == "Zero":
        return 0
    if tok == "One":
        return 1
    if tok == "Ones":
        return 0xFFFFFFFF
    return int(tok, 0)


def strip_asl_comments(text: str) -> str:
    """Strip `/* ... */` and `// ...` comments while preserving newlines."""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"//[^\n]*", "", text)
    return text


def find_matching_brace(lines: list[str], start_line_idx: int) -> tuple[int, int]:
    """Given a line index at or before an opening `{`, return `(open_idx, close_idx)` (0-based)."""
    depth = 0
    open_idx = -1
    for idx in range(start_line_idx, len(lines)):
        clean = strip_asl_comments(lines[idx])
        for ch in clean:
            if ch == "{":
                if depth == 0:
                    open_idx = idx
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0 and open_idx != -1:
                    return open_idx, idx
    raise ValueError(f"Unmatched brace starting near line {start_line_idx + 1}")


def extract_direct_children(
    lines: list[str],
    block_open_idx: int,
    block_close_idx: int,
    header_pattern: re.Pattern[str],
) -> list[tuple[re.Match[str], int, int, int]]:
    """Find direct child blocks matching `header_pattern` at brace depth 1 inside `[open, close]`."""
    results: list[tuple[re.Match[str], int, int, int]] = []
    idx = block_open_idx + 1
    while idx < block_close_idx:
        clean = strip_asl_comments(lines[idx]).strip()
        m = header_pattern.match(clean)
        if m:
            c_open, c_close = find_matching_brace(lines, idx)
            results.append((m, idx, c_open, c_close))
            idx = c_close + 1
            continue
        # Skip any unrelated nested blocks so we only inspect depth-1 statements
        if "{" in clean:
            _, c_close = find_matching_brace(lines, idx)
            idx = c_close + 1
            continue
        idx += 1
    return results


def summarize_aml_body(body_lines: list[str]) -> dict[str, Any]:
    """Extract referenced EC/NVS symbols, helper calls, conditions, returns, and Notify targets."""
    clean = strip_asl_comments("\n".join(body_lines))
    ec_reads_writes = sorted(set(re.findall(r"EC0\.([A-Z0-9_]{3,4})\b", clean)))
    calls: list[str] = []
    for pat in [
        r"\b(WSMI\s*\([^)]+\))",
        r"\b(WECM\s*\([^)]+\))",
        r"\b(RECM\s*\([^)]+\))",
        r"\b(M009\s*\([^)]+\))",
        r"\b(M010\s*\([^)]+\))",
        r"(?:EC0\.)?(LECR\s*\([^)]+\))",
        r"(?:EC0\.)?(FNQT\s*\([^)]+\))",
        r"(?:EC0\.)?(REJF\s*\([^)]+\))",
        r"(?:EC0\.)?(WEJF\s*\([^)]+\))",
        r"(?:EC0\.)?(NCMD\s*\([^)]+\))",
        r"\b(HTPL\s*\(\s*\))",
    ]:
        for hit in re.findall(pat, clean):
            norm = re.sub(r"\s+", " ", hit.strip())
            if norm not in calls:
                calls.append(norm)

    notifies = [
        f"Notify({dev.strip()}, {code.strip()})"
        for dev, code in re.findall(r"Notify\s*\(\s*([^,]+?)\s*,\s*([^)]+?)\s*\)", clean)
    ]
    returns = []
    for ret in re.findall(r"Return\s*\(\s*([^()\n]+(?:\([^()\n]*\))?)\s*\)", clean):
        norm = re.sub(r"\s+", " ", ret.strip())
        if norm not in returns:
            returns.append(norm)

    conditions = []
    for cond in re.findall(r"If\s*\(\s*(.+?)\s*\)\s*$", clean, flags=re.M):
        norm = re.sub(r"\s+", " ", cond.strip())
        if "Acquire" not in norm and "SFV0 ==" not in norm and "ToInteger (Arg2) ==" not in norm:
            if norm not in conditions:
                conditions.append(norm)

    globals_used = [
        sym
        for sym in ("PANT", "AISF", "LSKD", "LSKV", "KBID", "ODV1", "ODV5", "SOCC", "DGID", "BGPS", "PGPS", "MGPS", "QTPP", "BTPP", "PTPP")
        if re.search(rf"\b{sym}\b", clean)
    ]

    return {
        "ec_fields": ec_reads_writes,
        "global_symbols": globals_used,
        "helper_calls": calls,
        "notifications": list(dict.fromkeys(notifies)),
        "conditions": conditions,
        "returns": returns,
        "uses_lfcm_mutex": "LFCM" in clean,
    }


def parse_wmae_dsl(wmae_path: Path) -> dict[str, Any]:
    """Parse `analysis/wmae.dsl` into structured command classes and unified feature catalog."""
    lines = wmae_path.read_text(encoding="utf-8").splitlines()
    method_idx = next(
        (i for i, ln in enumerate(lines) if "Method (WMAE" in ln),
        0,
    )
    m_open, m_close = find_matching_brace(lines, method_idx)

    arg1_pat = re.compile(r"^If\s*\(\(\s*Arg1\s*==\s*(0x[0-9A-Fa-f]+|Zero|One|\d+)\s*\)\)")
    cmd_blocks = extract_direct_children(lines, m_open, m_close, arg1_pat)

    command_classes: list[dict[str, Any]] = []
    read_features: dict[int, dict[str, Any]] = {}
    write_features: dict[int, dict[str, Any]] = {}
    data_by_cmd_entries: list[dict[str, Any]] = []
    package_entries: list[dict[str, Any]] = []

    switch_pat = re.compile(r"^Switch\s*\((.+)\)$")
    case_pat = re.compile(r"^(?:Case\s*\(\s*(0x[0-9A-Fa-f]+|Zero|One|\d+)\s*\)|Default)$")
    read_if_pat = re.compile(r"^If\s*\(\(\s*ToInteger\s*\(\s*Arg2\s*\)\s*==\s*(0x[0-9A-Fa-f]+|Zero|One|\d+)\s*\)\)$")
    write_if_pat = re.compile(r"^If\s*\(\(\s*SFV0\s*==\s*(0x[0-9A-Fa-f]+|Zero|One|\d+)\s*\)\)$")

    for m, hdr_idx, b_open, b_close in cmd_blocks:
        cmd_id = asl_int(m.group(1))
        block_clean = strip_asl_comments("\n".join(lines[b_open : b_close + 1]))
        field_defs = [
            {"type": ftype, "offset": asl_int(foff), "name": fname}
            for ftype, foff, fname in re.findall(
                r"Create(Byte|Word|DWord)Field\s*\(\s*Arg2\s*,\s*(0x[0-9A-Fa-f]+|Zero|One|\d+)\s*,\s*(\w+)\s*\)",
                block_clean,
            )
        ]

        if cmd_id in (0x11, 0x12):
            switches = extract_direct_children(lines, b_open, b_close, switch_pat)
            domains_found: list[dict[str, Any]] = []
            feat_pat = read_if_pat if cmd_id == 0x11 else write_if_pat
            target_map = read_features if cmd_id == 0x11 else write_features

            for _, _, sw_open, sw_close in switches:
                cases = extract_direct_children(lines, sw_open, sw_close, case_pat)
                for cm, c_hdr, c_open, c_close in cases:
                    if cm.group(1) is None:
                        continue
                    dom_id = asl_int(cm.group(1))
                    feat_blocks = extract_direct_children(lines, c_open, c_close, feat_pat)
                    dom_ids: list[str] = []
                    for fm, f_hdr, f_open, f_close in feat_blocks:
                        fid = asl_int(fm.group(1))
                        dom_ids.append(f"0x{fid:08X}")
                        summary = summarize_aml_body(lines[f_open + 1 : f_close])
                        target_map[fid] = {
                            "feature_id": f"0x{fid:08X}",
                            "feature_id_int": fid,
                            "domain": f"0x{dom_id:02X}",
                            "domain_int": dom_id,
                            "line_start": f_hdr + 1,
                            "line_end": f_close + 1,
                            **summary,
                        }
                    domains_found.append(
                        {
                            "domain": f"0x{dom_id:02X}",
                            "description": DOMAIN_DESCRIPTIONS.get(dom_id, "Unknown"),
                            "line_start": c_hdr + 1,
                            "line_end": c_close + 1,
                            "feature_count": len(dom_ids),
                            "feature_ids": dom_ids,
                        }
                    )

            command_classes.append(
                {
                    "arg1": f"0x{cmd_id:02X}",
                    "arg1_int": cmd_id,
                    "wmi_method": "GetFeatureValue" if cmd_id == 0x11 else "SetFeatureValue",
                    "direction": "Read" if cmd_id == 0x11 else "Write",
                    "line_start": hdr_idx + 1,
                    "line_end": b_close + 1,
                    "arg2_fields": field_defs,
                    "domains": domains_found,
                    "subcommand_count": len(target_map),
                }
            )

        elif cmd_id == 0x13:
            gids_pat = re.compile(
                r"^If\s*\(\(\s*ToInteger\s*\(\s*GIDS\s*\)\s*==\s*(0x[0-9A-Fa-f]+|Zero|One|\d+)\s*\)\)$"
            )
            gdmd_pat = re.compile(
                r"^If\s*\(\(\s*ToInteger\s*\(\s*GDMD\s*\)\s*==\s*(0x[0-9A-Fa-f]+|Zero|One|\d+)\s*\)\)$"
            )
            for gm, _, g_open, g_close in extract_direct_children(lines, b_open, b_close, gids_pat):
                gids_val = asl_int(gm.group(1))
                for dm, d_hdr, d_open, d_close in extract_direct_children(lines, g_open, g_close, gdmd_pat):
                    gdmd_val = asl_int(dm.group(1))
                    body_str = strip_asl_comments("\n".join(lines[d_open + 1 : d_close]))
                    buf_m = re.search(r"Name\s*\(\s*(\w+)\s*,\s*Buffer\s*\(\s*(0x[0-9A-Fa-f]+|\d+)\s*\)", body_str)
                    summary = summarize_aml_body(lines[d_open + 1 : d_close])
                    data_by_cmd_entries.append(
                        {
                            "gids": f"0x{gids_val:08X}",
                            "gdmd": f"0x{gdmd_val:02X}",
                            "buffer_name": buf_m.group(1) if buf_m else None,
                            "buffer_size": asl_int(buf_m.group(2)) if buf_m else None,
                            "line_start": d_hdr + 1,
                            "line_end": d_close + 1,
                            "ec_fields": summary["ec_fields"],
                        }
                    )
            command_classes.append(
                {
                    "arg1": f"0x{cmd_id:02X}",
                    "arg1_int": cmd_id,
                    "wmi_method": "GetDataByCommand",
                    "direction": "Read Buffer",
                    "line_start": hdr_idx + 1,
                    "line_end": b_close + 1,
                    "arg2_fields": field_defs,
                    "subcommand_count": len(data_by_cmd_entries),
                    "subcommands": data_by_cmd_entries,
                }
            )

        elif cmd_id == 0x63:
            gcmd_pat = re.compile(
                r"^If\s*\(\(\s*ToInteger\s*\(\s*GCMD\s*\)\s*==\s*(0x[0-9A-Fa-f]+|Zero|One|\d+)\s*\)\)$"
            )
            for pm, p_hdr, p_open, p_close in extract_direct_children(lines, b_open, b_close, gcmd_pat):
                gcmd_val = asl_int(pm.group(1))
                summary = summarize_aml_body(lines[p_open + 1 : p_close])
                package_entries.append(
                    {
                        "gcmd": f"0x{gcmd_val:02X}",
                        "line_start": p_hdr + 1,
                        "line_end": p_close + 1,
                        "helper_calls": summary["helper_calls"],
                    }
                )
            command_classes.append(
                {
                    "arg1": f"0x{cmd_id:02X}",
                    "arg1_int": cmd_id,
                    "wmi_method": "GetDataByPackage",
                    "direction": "TAC / EC Handshake Tunnel (GKHF toggle)",
                    "line_start": hdr_idx + 1,
                    "line_end": b_close + 1,
                    "arg2_fields": field_defs,
                    "subcommand_count": len(package_entries),
                    "subcommands": package_entries,
                }
            )

    # Merge read (0x11) and write (0x12) feature tables into a unified catalog
    all_fids = sorted(set(read_features) | set(write_features))
    unified_features: list[dict[str, Any]] = []
    for fid in all_fids:
        r_info = read_features.get(fid)
        w_info = write_features.get(fid)
        access = "R/W" if (r_info and w_info) else ("R" if r_info else "W")
        dom_int = (fid >> 24) & 0xFF
        ann = FEATURE_ANNOTATIONS.get(fid, {})

        ec_syms = sorted(
            set((r_info or {}).get("ec_fields", [])) | set((w_info or {}).get("ec_fields", []))
        )
        glob_syms = sorted(
            set((r_info or {}).get("global_symbols", [])) | set((w_info or {}).get("global_symbols", []))
        )
        helpers = list(
            dict.fromkeys((r_info or {}).get("helper_calls", []) + (w_info or {}).get("helper_calls", []))
        )
        notifies = list(
            dict.fromkeys((r_info or {}).get("notifications", []) + (w_info or {}).get("notifications", []))
        )
        conds = list(
            dict.fromkeys((r_info or {}).get("conditions", []) + (w_info or {}).get("conditions", []))
        )

        unified_features.append(
            {
                "feature_id": f"0x{fid:08X}",
                "domain": f"0x{dom_int:02X}",
                "access": access,
                "name": ann.get("name", f"Feature 0x{fid:08X}"),
                "summary": ann.get("summary", ""),
                "read_lines": f"L{r_info['line_start']}-L{r_info['line_end']}" if r_info else None,
                "write_lines": f"L{w_info['line_start']}-L{w_info['line_end']}" if w_info else None,
                "ec_fields": ec_syms,
                "global_symbols": glob_syms,
                "helper_calls": helpers,
                "notifications": notifies,
                "conditions": conds,
            }
        )

    return {
        "source": str(wmae_path),
        "total_lines": len(lines),
        "command_classes": command_classes,
        "features": unified_features,
    }


def decompress_bmof_ds1(buf: bytes) -> bytes | None:
    """Decompress a Microsoft BMOF (`FOMB` + `DS\\x00\\x01` MRCI/DoubleSpace) buffer offline."""
    if len(buf) < 20:
        return None
    magic, _ver, _comp_sz, uncomp_sz, ds_hdr = struct.unpack("<4sIII4s", buf[:20])
    if magic != b"FOMB" or ds_hdr != b"DS\x00\x01":
        return None

    data = buf[20:]
    bitbuf = 0
    bitcnt = 0
    pos = 0

    def getbits(n: int) -> int:
        nonlocal bitbuf, bitcnt, pos
        while bitcnt < n:
            b = data[pos] if pos < len(data) else 0
            pos += 1
            bitbuf |= b << bitcnt
            bitcnt += 8
        res = bitbuf & ((1 << n) - 1)
        bitbuf >>= n
        bitcnt -= n
        return res

    out = bytearray()
    while len(out) < uncomp_sz and (pos < len(data) or bitcnt > 0):
        b0 = getbits(1)
        b1 = getbits(1)
        if b0 == 0 and b1 == 1:
            out.append(getbits(7))
            continue
        if b0 == 1 and b1 == 0:
            out.append(0x80 | getbits(7))
            continue
        if b0 == 0 and b1 == 0:
            off = getbits(6)
        else:
            if getbits(1) == 0:
                off = 64 + getbits(8)
            else:
                raw12 = getbits(12)
                if raw12 == 0xFFF:
                    # 512-byte DoubleSpace sector boundary marker
                    continue
                off = 320 + raw12
        if off == 0 or off > len(out):
            break
        k = 0
        while getbits(1) == 0:
            k += 1
            if k > 16:
                return bytes(out)
        length = ((1 << k) - 1 + (getbits(k) if k else 0)) + 2
        for _ in range(length):
            if len(out) >= uncomp_sz:
                break
            out.append(out[-off])
    return bytes(out)


def extract_bmof_classes(dsdt_text: str) -> dict[str, dict[str, str]]:
    """Decompress embedded `WQDA`/`WQDD`/`WQBD` BMOF buffers and map GUID -> WMI class & description."""
    guid_map: dict[str, dict[str, str]] = {}
    for bname in ("WQDA", "WQDD", "WQBD"):
        m = re.search(rf"Name\s*\(\s*{bname}\s*,\s*Buffer\s*\(0x[0-9A-Fa-f]+\)\s*\{{(.*?)\}}\)", dsdt_text, re.S)
        if not m:
            continue
        raw = bytes(int(b, 16) for b in re.findall(r"0x([0-9A-Fa-f]{2})", m.group(1)))
        dec = decompress_bmof_ds1(raw)
        if not dec:
            continue
        tokens = [s.decode("utf-16le") for s in re.findall(rb"(?:[ -~]\x00){2,}", dec)]
        for idx, tok in enumerate(tokens):
            if tok.lower() == "guid" and idx + 1 < len(tokens):
                g_tok = tokens[idx + 1]
                if not (g_tok.startswith("{") and g_tok.endswith("}") and len(g_tok) == 38):
                    continue
                guid_key = g_tok.strip("{}").upper()
                desc = ""
                if idx >= 2 and tokens[idx - 2] == "Description":
                    desc = tokens[idx - 1].strip()
                cname = ""
                for j in range(idx + 2, len(tokens) - 1):
                    if tokens[j] == "__CLASS" and tokens[j + 1] != "__PARAMETERS":
                        cname = tokens[j + 1]
                        break
                if cname:
                    guid_map[guid_key] = {
                        "wmi_class": cname,
                        "bmof_description": desc,
                        "bmof_buffer": bname,
                    }
    return guid_map


def decode_wdg_buffer(raw_bytes: bytes, device_name: str, bmof_map: dict[str, dict[str, str]]) -> list[dict[str, Any]]:
    """Decode an ACPI `_WDG` buffer (20 bytes per GUID mapping entry)."""
    entries: list[dict[str, Any]] = []
    for idx in range(0, len(raw_bytes) - 19, 20):
        chunk = raw_bytes[idx : idx + 20]
        guid_str = str(uuid.UUID(bytes_le=chunk[:16])).upper()
        oid0, oid1, instance_count, flags = chunk[16], chunk[17], chunk[18], chunk[19]
        flag_list = [name for bit, name in WMI_FLAG_NAMES if flags & bit]

        if flags & 0x08:
            kind = "Event"
            object_id = f"0x{oid0:02X}"
            acpi_method = f"_WED(0x{oid0:02X})"
        elif flags & 0x02:
            kind = "Method"
            object_id = bytes([oid0, oid1]).decode("ascii", errors="replace")
            acpi_method = f"WM{object_id}"
        else:
            kind = "Data"
            object_id = bytes([oid0, oid1]).decode("ascii", errors="replace")
            acpi_method = f"WQ{object_id}"

        bmof_info = bmof_map.get(guid_str, {})
        wmi_class = bmof_info.get("wmi_class") or (
            "BinaryMofResource" if guid_str == "05901221-D566-11D1-B2F0-00A0C9062910" else ""
        )
        entries.append(
            {
                "index": idx // 20,
                "device": device_name,
                "guid": guid_str,
                "kind": kind,
                "object_id": object_id,
                "acpi_handler": acpi_method,
                "instance_count": instance_count,
                "flags": f"0x{flags:02X}",
                "flag_names": flag_list,
                "wmi_class": wmi_class,
                "description": bmof_info.get("bmof_description", ""),
            }
        )
    return entries


def parse_operation_regions_and_fields(lines: list[str]) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """Parse all `OperationRegion` and `Field` definitions with exact byte and bit offsets."""
    opregs: dict[str, dict[str, Any]] = {}
    for idx, line in enumerate(lines, 1):
        clean = strip_asl_comments(line)
        m = re.search(r"\bOperationRegion\s*\(\s*(\w+)\s*,\s*(\w+)\s*,\s*([^,]+?)\s*,\s*([^)]+?)\s*\)", clean)
        if m and m.group(1) not in opregs:
            opregs[m.group(1)] = {
                "name": m.group(1),
                "space": m.group(2),
                "base": m.group(3).strip(),
                "length": m.group(4).strip(),
                "line": idx,
            }

    fields: dict[str, dict[str, Any]] = {}
    i = 0
    while i < len(lines):
        clean = strip_asl_comments(lines[i])
        m = re.search(r"\bField\s*\(\s*(\w+)\s*,\s*(\w+)\s*,", clean)
        if m:
            reg_name = m.group(1)
            access_type = m.group(2)
            f_open, f_close = find_matching_brace(lines, i)
            bit_pos = 0
            for j in range(f_open + 1, f_close):
                stmt = strip_asl_comments(lines[j]).strip().rstrip(",")
                if not stmt:
                    continue
                om = re.match(r"^Offset\s*\(\s*(0x[0-9A-Fa-f]+|\d+|Zero|One)\s*\)$", stmt)
                if om:
                    bit_pos = asl_int(om.group(1)) * 8
                    continue
                fm = re.match(r"^(\w+)?\s*,\s*(\d+)$", stmt)
                if fm:
                    fname, width = fm.group(1), int(fm.group(2))
                    if fname:
                        reg_info = opregs.get(reg_name, {})
                        base_str = reg_info.get("base", "")
                        byte_off = bit_pos // 8
                        abs_addr = None
                        if re.match(r"^0x[0-9A-Fa-f]+$", base_str):
                            abs_addr = f"0x{int(base_str, 16) + byte_off:08X}"
                        fields[fname] = {
                            "symbol": fname,
                            "kind": "OperationRegion Field",
                            "region": reg_name,
                            "space": reg_info.get("space", "Unknown"),
                            "region_base": base_str,
                            "byte_offset": f"+0x{byte_off:03X}",
                            "bit_offset": bit_pos % 8,
                            "bit_width": width,
                            "effective_address": abs_addr,
                            "access": access_type,
                            "line": j + 1,
                        }
                    bit_pos += width
            i = f_close + 1
            continue
        i += 1
    return opregs, fields


def parse_wmsk(lines: list[str], wmiu_open: int, wmiu_close: int) -> dict[str, Any]:
    """Parse `WMIU.WMSK` (`LENOVO_UTILITY_DATA`) feature support/version table."""
    wmsk_idx = next(
        (i for i in range(wmiu_open, wmiu_close) if "Method (WMSK" in lines[i]),
        -1,
    )
    if wmsk_idx < 0:
        return {}
    m_open, m_close = find_matching_brace(lines, wmsk_idx)
    body = strip_asl_comments("\n".join(lines[m_open : m_close + 1]))

    queries: list[dict[str, Any]] = []
    branch_pat = re.compile(
        r"(?:If|ElseIf)\s*\(\(\s*ToInteger\s*\(\s*Arg2\s*\)\s*==\s*(0x[0-9A-Fa-f]+|Zero|One|\d+)\s*\)\)\s*\{([^{}]*(?:\{[^{}]*\}[^{}]*)*)\}",
        re.S,
    )
    for bm in branch_pat.finditer(body):
        q_idx = asl_int(bm.group(1))
        b_body = bm.group(2)
        cond_m = re.search(r"If\s*\((.+)\)\s*$", b_body, flags=re.M)
        rets = [f"0x{asl_int(r):02X}" for r in re.findall(r"Return\s*\(\s*(0x[0-9A-Fa-f]+|Zero|One|\d+)\s*\)", b_body)]
        queries.append(
            {
                "arg2_index": f"0x{q_idx:02X}",
                "arg2_int": q_idx,
                "condition": re.sub(r"\s+", " ", cond_m.group(1).strip()) if cond_m else None,
                "returns": rets,
            }
        )

    set_feature_stub = bool(re.search(r"If\s*\(\(\s*Arg1\s*==\s*0x02\s*\)\)\s*\{\s*\}", body))
    return {
        "line_start": wmsk_idx + 1,
        "line_end": m_close + 1,
        "arg1_0x01_method": "GetIfSupportOrVersion",
        "arg1_0x02_method": "SetFeature (empty stub in SMCN20WW)" if set_feature_stub else "SetFeature",
        "queries": queries,
    }


def parse_wmaa_ai_od_commands(lines: list[str], gzfd_open: int, gzfd_close: int) -> list[dict[str, Any]]:
    """Parse `GZFD.WMAA` (`LENOVO_GAMEZONE_DATA`) `Arg1` commands relevant to keyboard/MUX/OD."""
    wmaa_idx = next(
        (i for i in range(gzfd_open, gzfd_close) if "Method (WMAA" in lines[i]),
        -1,
    )
    if wmaa_idx < 0:
        return []
    m_open, m_close = find_matching_brace(lines, wmaa_idx)
    arg1_pat = re.compile(r"^If\s*\(\(\s*Arg1\s*==\s*(0x[0-9A-Fa-f]+|Zero|One|\d+)\s*\)\)$")

    wmaa_names = {
        0x15: "IsSupportDisableWinKey",
        0x16: "SetWinKeyStatus (EC0.NCMD 0x59, 0x78/0x79)",
        0x17: "GetWinKeyStatus (EC0.GDST & 0x02)",
        0x18: "IsSupportDisableTP",
        0x19: "SetTPStatus (EC0.NCMD 0x59, 0x7B/0x7A)",
        0x1A: "GetTPStatus (EC0.GDST & 0x04)",
        0x1E: "GetKeyboardfeaturelist (returns 0xF054)",
        0x2C: "SetSmartFanMode",
        0x2D: "GetSmartFanMode",
        0x31: "IsSupportOD ('Over Drive feature capability': PANT & 0x02 && GPRC == 1)",
        0x32: "GetODStatus ('Get Over Drive status': PANT & 0x02 -> M009(0x4A))",
        0x33: "SetODStatus ('Set Over Drive status': PANT & 0x02 -> WECM(0x7F, Arg2); M010(0x4A, Arg2))",
        0x37: "GetRealThermalMode",
        0x40: "GetIGPUModeStatus",
        0x41: "SetIGPUMode",
    }

    entries: list[dict[str, Any]] = []
    for m, hdr_idx, b_open, b_close in extract_direct_children(lines, m_open, m_close, arg1_pat):
        cid = asl_int(m.group(1))
        if cid in wmaa_names:
            summary = summarize_aml_body(lines[b_open + 1 : b_close])
            entries.append(
                {
                    "arg1": f"0x{cid:02X}",
                    "name": wmaa_names[cid],
                    "lines": f"L{hdr_idx + 1}-L{b_close + 1}",
                    "helper_calls": summary["helper_calls"],
                    "conditions": summary["conditions"],
                }
            )
    return entries


def parse_wqa9_descriptors(lines: list[str], gzfd_open: int, gzfd_close: int) -> list[dict[str, Any]]:
    """Parse `GZFD.WQA9` (`LENOVO_CAPABILITY_DATA_00`) 12-byte capability descriptors."""
    wqa9_idx = next(
        (i for i in range(gzfd_open, gzfd_close) if "Method (WQA9" in lines[i]),
        -1,
    )
    if wqa9_idx < 0:
        return []
    m_open, m_close = find_matching_brace(lines, wqa9_idx)
    arg0_pat = re.compile(r"^If\s*\(\(\s*Arg0\s*==\s*(0x[0-9A-Fa-f]+|Zero|One|\d+)\s*\)\)$")
    out: list[dict[str, Any]] = []
    for m, hdr_idx, b_open, b_close in extract_direct_children(lines, m_open, m_close, arg0_pat):
        idx_val = asl_int(m.group(1))
        body = strip_asl_comments("\n".join(lines[b_open + 1 : b_close]))
        cond_m = re.search(r"If\s*\((.+)\)\s*$", body, flags=re.M)
        bufs = re.findall(r"Buffer\s*\(\s*0x0C\s*\)\s*\{(.*?)\}", body, flags=re.S)
        if not bufs:
            continue
        first_bytes = [int(b, 16) for b in re.findall(r"0x([0-9A-Fa-f]{2})", bufs[0])]
        if len(first_bytes) == 12:
            feat_id, cap_val, def_val = struct.unpack("<III", bytes(first_bytes))
            out.append(
                {
                    "index": f"0x{idx_val:02X}",
                    "feature_id": f"0x{feat_id:08X}",
                    "capability_mask": f"0x{cap_val:04X}",
                    "default_value": def_val,
                    "gate_condition": re.sub(r"\s+", " ", cond_m.group(1).strip()) if cond_m else None,
                    "line": hdr_idx + 1,
                }
            )
    return out


def parse_dsdt_dsl(dsdt_path: Path) -> dict[str, Any]:
    """Parse `analysis/dsdt.dsl` for WMIU, GZFD, _WDG GUIDs, WMSK, _QDF, and EC/NVS symbols."""
    text = dsdt_path.read_text(encoding="utf-8")
    lines = text.splitlines()
    bmof_map = extract_bmof_classes(text)

    # Locate WMI devices (WMIU, GZFD, WMI4)
    wmi_devices: dict[str, dict[str, Any]] = {}
    for dev_name in ("WMIU", "GZFD", "WMI4"):
        dev_idx = next(
            (i for i, ln in enumerate(lines) if re.search(rf"\bDevice\s*\(\s*{dev_name}\s*\)", ln)),
            -1,
        )
        if dev_idx < 0:
            continue
        d_open, d_close = find_matching_brace(lines, dev_idx)
        dev_block = "\n".join(lines[d_open : d_close + 1])
        uid_m = re.search(r'Name\s*\(\s*_UID\s*,\s*("[^"]+"|0x[0-9A-Fa-f]+|Zero|One|\d+)\s*\)', dev_block)
        wdg_m = re.search(r"Name\s*\(\s*_WDG\s*,\s*Buffer\s*\(0x[0-9A-Fa-f]+\)\s*\{(.*?)\}\)", dev_block, re.S)
        raw_wdg = (
            bytes(int(b, 16) for b in re.findall(r"0x([0-9A-Fa-f]{2})", wdg_m.group(1)))
            if wdg_m
            else b""
        )
        wmi_devices[dev_name] = {
            "device": dev_name,
            "uid": uid_m.group(1).strip('"') if uid_m else None,
            "line_start": dev_idx + 1,
            "line_end": d_close + 1,
            "open_idx": d_open,
            "close_idx": d_close,
            "wdg_count": len(raw_wdg) // 20,
            "wdg_entries": decode_wdg_buffer(raw_wdg, dev_name, bmof_map),
        }

    wmsk_info = (
        parse_wmsk(lines, wmi_devices["WMIU"]["open_idx"], wmi_devices["WMIU"]["close_idx"])
        if "WMIU" in wmi_devices
        else {}
    )
    wmaa_info = (
        parse_wmaa_ai_od_commands(lines, wmi_devices["GZFD"]["open_idx"], wmi_devices["GZFD"]["close_idx"])
        if "GZFD" in wmi_devices
        else []
    )
    wqa9_info = (
        parse_wqa9_descriptors(lines, wmi_devices["GZFD"]["open_idx"], wmi_devices["GZFD"]["close_idx"])
        if "GZFD" in wmi_devices
        else []
    )

    # Locate EC0._QDF and WMIU._WED
    qdf_idx = next((i for i, ln in enumerate(lines) if "Method (_QDF" in ln), -1)
    qdf_info: dict[str, Any] = {}
    if qdf_idx >= 0:
        q_open, q_close = find_matching_brace(lines, qdf_idx)
        qdf_info = {
            "method": "\\_SB.PCI0.LPC0.EC0._QDF",
            "ec_query_code": "0xDF",
            "line_start": qdf_idx + 1,
            "line_end": q_close + 1,
            **summarize_aml_body(lines[q_open + 1 : q_close]),
        }

    wed_info: dict[str, Any] = {}
    if "WMIU" in wmi_devices:
        u_open, u_close = wmi_devices["WMIU"]["open_idx"], wmi_devices["WMIU"]["close_idx"]
        wed_idx = next((i for i in range(u_open, u_close) if "Method (_WED" in lines[i]), -1)
        if wed_idx >= 0:
            w_open, w_close = find_matching_brace(lines, wed_idx)
            wed_info = {
                "method": "\\_SB.WMIU._WED",
                "notify_id": "0xD0",
                "line_start": wed_idx + 1,
                "line_end": w_close + 1,
                "returns": "LSKD",
            }

    # Parse OperationRegions, Fields, Globals, and Externals
    _opregs, all_fields = parse_operation_regions_and_fields(lines)
    tracked_symbols = [
        "PANT",
        "AISF",
        "LSKV",
        "LSKD",
        "LTKB",
        "LTCC",
        "M009",
        "M010",
        "WECM",
        "RECM",
        "FNCE",
        "FLBT",
        "HKDB",
        "GFPB",
        "GFPP",
        "KBID",
    ]
    symbols_catalog: list[dict[str, Any]] = []
    for sym in tracked_symbols:
        if sym in all_fields:
            entry = {**all_fields[sym], "notes": KEY_SYMBOL_NOTES.get(sym, "")}
            symbols_catalog.append(entry)
            continue

        # Check root Name(...) or External(...) or Method(...)
        name_line = next(
            (i + 1 for i, ln in enumerate(lines) if re.search(rf"\bName\s*\(\s*{sym}\b", ln)),
            None,
        )
        if name_line is not None:
            symbols_catalog.append(
                {
                    "symbol": sym,
                    "kind": "ACPI Global Integer (Name)",
                    "region": "\\ (Root Scope)",
                    "space": "ACPI Namespace",
                    "region_base": None,
                    "byte_offset": None,
                    "bit_offset": None,
                    "bit_width": 64,
                    "effective_address": None,
                    "line": name_line,
                    "notes": KEY_SYMBOL_NOTES.get(sym, ""),
                }
            )
            continue

        meth_line = next(
            (i + 1 for i, ln in enumerate(lines) if re.search(rf"\bMethod\s*\(\s*{sym}\b", ln)),
            None,
        )
        if meth_line is not None:
            symbols_catalog.append(
                {
                    "symbol": sym,
                    "kind": "ACPI Method (SystemIO 0x72/0x73 ECMS)",
                    "region": "ECMS",
                    "space": "SystemIO",
                    "region_base": "0x72",
                    "byte_offset": "+0x000..0x001",
                    "bit_offset": 0,
                    "bit_width": 8,
                    "effective_address": "IO 0x72/0x73",
                    "line": meth_line,
                    "notes": KEY_SYMBOL_NOTES.get(sym, ""),
                }
            )
            continue

        ext_m = next(
            (
                (i + 1, ln.strip())
                for i, ln in enumerate(lines)
                if re.search(rf"\bExternal\s*\([^,]*\b{sym}\b", ln)
            ),
            None,
        )
        if ext_m is not None:
            symbols_catalog.append(
                {
                    "symbol": sym,
                    "kind": "External MethodObj (Unresolved in DSDT; SSDT GPIO helper)",
                    "region": "External SSDT",
                    "space": "SoC MMIO / GPIO",
                    "region_base": None,
                    "byte_offset": None,
                    "bit_offset": None,
                    "bit_width": None,
                    "effective_address": None,
                    "line": ext_m[0],
                    "declaration": ext_m[1],
                    "notes": KEY_SYMBOL_NOTES.get(sym, ""),
                }
            )

    # Strip internal line indices before serializing wmi_devices
    clean_devices = {
        k: {dk: dv for dk, dv in v.items() if dk not in ("open_idx", "close_idx")}
        for k, v in wmi_devices.items()
    }

    return {
        "source": str(dsdt_path),
        "total_lines": len(lines),
        "bmof_classes_decoded": len(bmof_map),
        "wmi_devices": clean_devices,
        "wmsk": wmsk_info,
        "hotkey_event_path": {
            "ec_sci_query": qdf_info,
            "wmiu_wed": wed_info,
        },
        "wmaa_selected_commands": wmaa_info,
        "wqa9_capability_descriptors": wqa9_info,
        "keyboard_ai_symbols": symbols_catalog,
    }


def render_markdown(report: dict[str, Any]) -> str:
    """Render the parsed WMAE + DSDT data as clean GitHub-Flavored Markdown."""
    wmae = report["wmae"]
    dsdt = report["dsdt"]
    out: list[str] = []

    out.append("# Lenovo Legion ACPI / WMI Offline Parser Summary")
    out.append("")
    out.append(f"- **WMAE ASL**: `{wmae['source']}` ({wmae['total_lines']} lines)")
    out.append(f"- **DSDT ASL**: `{dsdt['source']}` ({dsdt['total_lines']} lines)")
    out.append(f"- **Embedded BMOF WMI Classes Decoded**: {dsdt['bmof_classes_decoded']}")
    out.append("")

    # 1. WMAE Top-level Arg1 Command Classes
    out.append("## 1. `WMAE` (`LENOVO_OTHER_METHOD`) Top-Level `Arg1` Command Classes")
    out.append("")
    out.append("| `Arg1` | WMI Method Name | Direction / Role | `Arg2` Buffer Layout | Subcommands | Lines (`wmae.dsl`) |")
    out.append("|--------|-----------------|------------------|----------------------|-------------|--------------------|")
    for cls in wmae["command_classes"]:
        fields_str = ", ".join(f"`{f['name']}` ({f['type']} @ `0x{f['offset']:02X}`)" for f in cls["arg2_fields"])
        out.append(
            f"| `{cls['arg1']}` | `{cls['wmi_method']}` | {cls['direction']} | "
            f"{fields_str or 'Raw'} | {cls['subcommand_count']} | L{cls['line_start']}-L{cls['line_end']} |"
        )
    out.append("")

    # 2. WMAE Unified Feature / Subcommand Catalog (Arg1 0x11 / 0x12)
    out.append("## 2. `WMAE` Feature & Subcommand IDs (`Arg1 = 0x11` / `0x12`)")
    out.append("")
    out.append("| Feature ID (`SFV0`/`Arg2`) | Domain | R/W | Feature / Function | EC / Global Symbols | Helpers & Notifications | Lines (`wmae.dsl`) |")
    out.append("|----------------------------|--------|-----|--------------------|---------------------|-------------------------|--------------------|")
    for feat in wmae["features"]:
        syms = [f"`EC0.{s}`" for s in feat["ec_fields"]] + [f"`{g}`" for g in feat["global_symbols"]]
        hooks = [f"`{h}`" for h in feat["helper_calls"]] + [f"`{n}`" for n in feat["notifications"]]
        ln_parts = []
        if feat["read_lines"]:
            ln_parts.append(f"R:{feat['read_lines']}")
        if feat["write_lines"]:
            ln_parts.append(f"W:{feat['write_lines']}")
        out.append(
            f"| `{feat['feature_id']}` | `{feat['domain']}` | {feat['access']} | "
            f"**{feat['name']}** — {feat['summary']} | {', '.join(syms) or '-'} | "
            f"{', '.join(hooks) or '-'} | {', '.join(ln_parts)} |"
        )
    out.append("")

    # 2b. Arg1 0x13 & 0x63
    for cls in wmae["command_classes"]:
        if cls["arg1_int"] == 0x13:
            out.append("### `WMAE` `Arg1 = 0x13` (`GetDataByCommand`) Subcommands")
            out.append("")
            out.append("| `GIDS` | `GDMD` | Return Buffer | Size | EC Fields | Lines |")
            out.append("|--------|--------|---------------|------|-----------|-------|")
            for sc in cls["subcommands"]:
                ecs = ", ".join(f"`EC0.{e}`" for e in sc["ec_fields"])
                out.append(
                    f"| `{sc['gids']}` | `{sc['gdmd']}` | `{sc['buffer_name']}` | "
                    f"`0x{sc['buffer_size']:02X}` ({sc['buffer_size']} B) | {ecs} | L{sc['line_start']}-L{sc['line_end']} |"
                )
            out.append("")
        elif cls["arg1_int"] == 0x63:
            out.append("### `WMAE` `Arg1 = 0x63` (`GetDataByPackage`) Subcommands")
            out.append("")
            out.append("| `GCMD` | EC Tunnel / Action | Lines |")
            out.append("|--------|--------------------|-------|")
            for sc in cls["subcommands"]:
                calls = ", ".join(f"`{c}`" for c in sc["helper_calls"]) or "Static 8-byte header `{04,00,00,00, 03,00,02,00}`"
                out.append(f"| `{sc['gcmd']}` | {calls} | L{sc['line_start']}-L{sc['line_end']} |")
            out.append("")

    # 3. Companion WMAA (LENOVO_GAMEZONE_DATA) Keyboard / MUX / OverDrive Commands
    if dsdt["wmaa_selected_commands"]:
        out.append("## 3. Companion `GZFD.WMAA` (`LENOVO_GAMEZONE_DATA`) Selected `Arg1` Commands")
        out.append("")
        out.append("| `Arg1` | BMOF Method / Role | Conditions | Helper Calls | DSDT Lines |")
        out.append("|--------|--------------------|------------|--------------|------------|")
        for cmd in dsdt["wmaa_selected_commands"]:
            conds = ", ".join(f"`{c}`" for c in cmd["conditions"]) or "-"
            calls = ", ".join(f"`{c}`" for c in cmd["helper_calls"]) or "-"
            out.append(f"| `{cmd['arg1']}` | {cmd['name']} | {conds} | {calls} | {cmd['lines']} |")
        out.append("")

    # 4. WMIU (LSK20) & GZFD (GMZN) _WDG GUID Tables
    out.append("## 4. WMI `_WDG` GUID-to-ACPI Object Mappings")
    out.append("")
    for sub_idx, dev_key in enumerate(("WMIU", "GZFD"), 1):
        dev = dsdt["wmi_devices"].get(dev_key)
        if not dev:
            continue
        out.append(
            f"### 4.{sub_idx} `{dev_key}` (`_UID \"{dev['uid']}\"`, "
            f"{dev['wdg_count']} entries, DSDT L{dev['line_start']}-L{dev['line_end']})"
        )
        out.append("")
        out.append("| # | GUID | Kind | ACPI Handler | Instances | Flags | WMI Class (from BMOF) | Description |")
        out.append("|---|------|------|--------------|-----------|-------|-----------------------|-------------|")
        for e in dev["wdg_entries"]:
            flags_desc = f"`{e['flags']}` ({'|'.join(e['flag_names']) or 'DATA'})"
            out.append(
                f"| {e['index']:02d} | `{e['guid']}` | {e['kind']} | `{e['acpi_handler']}` | "
                f"{e['instance_count']} | {flags_desc} | `{e['wmi_class'] or '-'}` | {e['description'] or '-'} |"
            )
        out.append("")

    # 5. WMIU.WMSK Feature Query Table
    wmsk = dsdt["wmsk"]
    if wmsk:
        out.append(
            f"## 5. `WMIU.WMSK` (`LENOVO_UTILITY_DATA`) Feature Query Table "
            f"(DSDT L{wmsk['line_start']}-L{wmsk['line_end']})"
        )
        out.append("")
        out.append(f"- `Arg1 == 0x01`: `{wmsk['arg1_0x01_method']}`")
        out.append(f"- `Arg1 == 0x02`: `{wmsk['arg1_0x02_method']}`")
        out.append("")
        out.append("| `Arg2` Query Index | Gating Condition | Returned Version / Code(s) |")
        out.append("|--------------------|------------------|----------------------------|")
        for q in wmsk["queries"]:
            cond = f"`{q['condition']}`" if q["condition"] else "Unconditional"
            rets = ", ".join(f"`{r}`" for r in q["returns"])
            out.append(f"| `{q['arg2_index']}` | {cond} | {rets} |")
        out.append("")

    # 6. Keyboard & Copilot / AI Key EC & NVS Symbols
    out.append("## 6. EC MMIO, BIOS NVS & External ACPI Symbols (Keyboard / Copilot / AI)")
    out.append("")
    out.append("| Symbol | Kind / Region | Address / Offset | Width | DSDT Line | Role & Hardware Behavior |")
    out.append("|--------|---------------|------------------|-------|-----------|--------------------------|")
    for sym in dsdt["keyboard_ai_symbols"]:
        loc = sym["region"]
        if sym.get("space"):
            loc = f"`{sym['region']}` ({sym['space']})"
        addr_parts = []
        if sym.get("effective_address"):
            addr_parts.append(f"`{sym['effective_address']}`")
        if sym.get("byte_offset"):
            bit_sfx = f" [bit {sym['bit_offset']}]" if sym.get("bit_width") == 1 else ""
            addr_parts.append(f"`{sym['byte_offset']}`{bit_sfx}")
        width_str = f"{sym['bit_width']}b" if sym.get("bit_width") else "-"
        out.append(
            f"| `{sym['symbol']}` | {loc} | {' '.join(addr_parts) or '-'} | "
            f"{width_str} | L{sym['line']} | {sym['notes']} |"
        )
    out.append("")

    return "\n".join(out)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Offline ACPI ASL parser for Lenovo Legion WMAE and DSDT WMI interfaces."
    )
    parser.add_argument(
        "--wmae",
        type=Path,
        default=DEFAULT_WMAE,
        help=f"Path to decompiled wmae.dsl (default: {DEFAULT_WMAE})",
    )
    parser.add_argument(
        "--dsdt",
        type=Path,
        default=DEFAULT_DSDT,
        help=f"Path to decompiled dsdt.dsl (default: {DEFAULT_DSDT})",
    )
    parser.add_argument(
        "--format",
        choices=("markdown", "json"),
        default="markdown",
        help="Output format: 'markdown' (default) or 'json'.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    args = build_parser().parse_args(argv)
    wmae_path = args.wmae.resolve()
    dsdt_path = args.dsdt.resolve()

    if not wmae_path.is_file():
        print(f"Error: WMAE ASL file not found: {wmae_path}", file=sys.stderr)
        return 1
    if not dsdt_path.is_file():
        print(f"Error: DSDT ASL file not found: {dsdt_path}", file=sys.stderr)
        return 1

    report = {
        "wmae": parse_wmae_dsl(wmae_path),
        "dsdt": parse_dsdt_dsl(dsdt_path),
    }

    if args.format == "json":
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(render_markdown(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
