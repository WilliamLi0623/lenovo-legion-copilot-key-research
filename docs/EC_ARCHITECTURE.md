# ITE IT8380DX Embedded Controller Architecture & Keyboard Matrix Reference

**Target Platform:** Lenovo Legion Pro 7 16AFR10H (Type 83RU)  
**System Firmware Image:** Insyde H2O `SMCN20WW` (`WinSMCN20WW.fd`)  
**Embedded Controller:** ITE Tech. Inc. `IT8380DX` (`ITE8380-EC-V1.43`)  
**Companion Sub-Board Controller:** ITE Tech. Inc. `IT5508` (`ITE5508-SB-V0.04`)

---

## 1. Microcontroller Architecture Overview

### 1.1 ITE Embedded Controller Processor Generations

Publicly documented open-source firmware trees—specifically the ChromiumOS Embedded Controller (`chromiumos/platform/ec`) and Zephyr RTOS (`soc/ite/ec` / `soc/riscv/riscv-ite/it8xxx2`)—divide ITE Tech laptop embedded controllers into three distinct CPU instruction set architecture (ISA) generations:

| ITE Series | Representative Silicon | CPU Core Architecture | Word Width & Endianness | Open-Source Support / Toolchain |
| :--- | :--- | :--- | :--- | :--- |
| **`IT85xx` / `IT89xx` / `IT55xx`** | IT8587E, IT8987E, IT5570E, IT5508 | Intel 8051 / 8032-compatible CISC | 8-bit | Coreboot / System76 Open EC (`sdcc -mmcs51`) |
| **`IT83xx`** | **IT8380DX**, IT8380E, IT8380VG, IT8320 | **AndesCore™ N8 (`nds32` / AndeStar™ V3m)** | 32-bit RISC (LE data, MSB-first instructions) | ChromiumOS EC `core/nds32/` & `chip/it83xx/` (`nds32le-elf-gcc`) |
| **`IT8xxx2`** | IT81202, IT81302, IT82202 | AndesCore™ N22 RISC-V (`RV32IMC` + XAndes) | 32-bit RISC (pure little-endian) | Zephyr RTOS `ite_it8xxx2` (`riscv32-zephyr-elf-gcc`) |

According to ITE product briefs for the IT8380 family (covering the 128-pin LQFP `IT8380E`, 128-ball VFBGA `IT8380VG`, and OEM revision `IT8380DX`), the device integrates:

- A **32-bit AndesCore™ N8 (`nds32`)** processor core implementing the mixed 16/32-bit **AndeStar™ V3m** RISC ISA with a 3-stage pipeline.
- **192 KB of on-chip embedded Flash (eFlash)** supporting Execute-In-Place (XIP) operation, eliminating an external EC SPI ROM.
- **64 KB of on-chip Data Local Memory (DLM / SRAM)** mapped at `0x00100000`.
- Integrated mobile platform peripherals mapped at `0x00F01000`–`0x00F03FFF`, including an eSPI/LPC host bridge, an i8042-compatible Keyboard Controller (`KBC`), an 18×8 hardware Keyboard Matrix Scan controller (`KBS`), ACPI Power Management Channels (`PMC1`–`PMC5`), SMBus/I2C sensor-fusion channels, PECI, PWM, and ADC/DAC blocks.

### 1.2 Clarification of CPU ISA and `tools/ec_riscv.py` Disassembly Results

In an earlier exploratory pass (`docs/ANALYSIS_REPORT.md`), `tools/ec_riscv.py` tested whether the `ITE8380-EC-V1.43` image contained RISC-V (`RV32IMAC`) instructions, observed zero decoded instructions, and tentatively hypothesized an unknown proprietary 8-bit core. Cross-referencing the binary against the AndeStar V3m ISA specification establishes three concrete reasons why `ec_riscv.py` produced no output:

1. **ISA Generation Difference (`nds32` vs. `RV32`):** ITE introduced RISC-V cores only in the subsequent `IT8xxx2` generation. The `IT8380DX` belongs to the `IT83xx` family and executes **AndeStar V3m (`nds32`)** machine code.
2. **AndeStar V3m Mixed-Endian Instruction Stream (`nds32le`):** A defining architectural property of `nds32` in little-endian data mode (`nds32le-elf`) is that **data words and pointers in memory are stored little-endian**, whereas **all 16-bit and 32-bit instructions are encoded and fetched MSB-first (big-endian byte order)**, where bit 31 (the MSB of the first byte at the lowest address) selects 32-bit (`0`) vs. compressed 16-bit (`1`) encoding.
3. **Slice-Bound Calculation in `tools/ec_riscv.py`:** In `ec_riscv.py`, `dis(lo, hi, label)` sliced `d[B1+lo : B1+hi]` and was invoked as `dis(0xFEE0, 0x0040, ...)` and `dis(0xFF20, 0x0100, ...)`, passing byte lengths (`0x40`, `0x100`) into the end-offset parameter `hi`. Because `lo > hi`, Python evaluated an empty byte slice `b''`. Furthermore, the standard Capstone 5.x distribution does not include an `nds32` disassembly backend.

Direct manual decoding of code regions inside `ITE8380-EC-V1.43` confirms textbook AndeStar V3m (`nds32le`) code generation throughout the image:

| Raw Bytes (MSB-First) | Width | AndeStar V3m Mnemonic | Architectural Function in `ITE8380-EC-V1.43` |
| :--- | :--- | :--- | :--- |
| `fc 00` / `fc 30` | 16-bit | `push25 {$r6..}, #imm` | Function entry prologue (push callee-saved registers & `$lp`) |
| `fc 80` / `fc a0` | 16-bit | `pop25 {$r6..}, #imm` | Function exit epilogue (restore registers & return via `$lp`) |
| `dd 9e` | 16-bit | `ret5 $lp` | Leaf-function return (`jr5 $r30`); also used as 2-byte code alignment fill |
| `48 00 1c 00` | 32-bit | `j +0x3800` | Unconditional 24-bit halfword-scaled PC-relative jump (Reset vector at `eFlash 0x00000`) |
| `49 ff d2 89` | 32-bit | `jal -0x5AEE` | 24-bit halfword-scaled PC-relative subroutine call (`PC + (sign_ext(imm24) << 1)`) |
| `46 00 01 00` | 32-bit | `sethi $r0, 0x00100` | Loads `0x00100 << 12 = 0x00100000` (on-chip SRAM base address) |
| `46 00 0f 01` | 32-bit | `sethi $r0, 0x00F01` | Loads `0x00F01 << 12 = 0x00F01000` (on-chip MMIO register base address) |
| `44 12 81 b4` | 32-bit | `movi $r1, 0x281B4` | Loads 20-bit signed immediate `0x0281B4` (16×8 keyboard matrix base in eFlash) |
| `00 10 06 06` | 32-bit | `lbi $r1, [$r0 + 0x606]` | Byte load from MMIO (`0x00F01606`, GPIO Port G data register) |
| `10 10 06 06` | 32-bit | `sbi $r1, [$r0 + 0x606]` | Byte store to MMIO (`0x00F01606`, GPIO Port G data register) |

### 1.3 Physical Memory Map and eFlash Base Alignment (`bank + 0x00E30`)

Resolving internal 32-bit pointers and `_start` initialization constants establishes the exact address translation between the Insyde `.fd` container, the 176 KB bank window, and the IT8380DX physical 32-bit address bus:

$$\text{eFlash\_Addr} = \text{Bank\_Offset} - \text{0x00E30} = \text{FD\_Bank1\_Offset} - \text{0x00260E30}$$

Four independent structural invariants in the firmware binary verify that **eFlash physical address `0x00000000` begins at `bank + 0x00E30`** (`fd 0x00260E30` in Bank 1; `fd 0x00299E30` in Bank 2):

1. **NDS32 Hardware Exception Vector Table (`eFlash 0x00000000`):** Bytes `bank + 0x00000` through `0x00E2F` are `0xFF` container padding. At `bank + 0x00E30`, 26 consecutive 4-byte NDS32 `j` instructions occupy `eFlash 0x00000`–`0x00067`. Entry 0 (`48 00 1c 00` = `j +0x3800`) branches to `eFlash 0x00003800` (`bank + 0x04630`), which is the C runtime `_start` entry point.
2. **C Runtime Initialization (`_start` at `eFlash 0x00003800` / `bank + 0x04630`):** At `eFlash 0x03864`–`0x038D0`, `_start` initializes:
   - Global Pointer `$gp` (`$r29`) = `0x00108000` (`47 d0 01 00; 59 de 80 00`)
   - Stack Pointer `$sp` (`$r31`) = `0x0010F800` (`47 f0 01 0f; 59 ff 88 00`)
   - `.data` Load Memory Address (LMA) = `0x00029758` (`46 00 00 29; 58 00 07 58`), copying `0x10` bytes to VMA `0x00108000`. Adding `0x00E30` to `0x029758` yields `bank + 0x2A588`, whose 16-byte block ends at `bank + 0x2A597`—the exact final non-`0xFF` byte of the EC image.
3. **Hardware Signature Placement (`eFlash 0x00000080`):** Subtracting `0x00E30` from `bank + 0x00EB0` places the 16-byte `A5 A5...` ITE hardware signature at **`eFlash 0x00000080`**, matching the standard 32-bit ITE eFlash signature offset directly past the 4-byte exception vector table.
4. **32-Bit Little-Endian Data Pointers:** In the Fn-table layout directory at `bank + 0x272D0` (`eFlash 0x264A0`), entry 0 stores little-endian pointer `74 59 02 00` (`0x00025974`). Adding `0x00E30` yields `bank + 0x267A4` (`fd 0x002867A4`), the exact first byte of Fn combination table copy 0. Likewise, `movi $r5, 0x26990` at `eFlash 0x10A82` resolves to `0x26990 + 0x0E30 = bank + 0x277C0` (Word Table A).

The resulting IT8380DX physical memory map is summarized below:

| Physical Address Range | Size | Region | Description |
| :--- | :--- | :--- | :--- |
| `0x00000000`–`0x0002FFFF` | 192 KB | **Internal eFlash (XIP)** | Active `ITE8380-EC-V1.43` image occupies `0x00000000`–`0x00029767` (`169,832` B); remainder `0xFF` |
| `0x00100000`–`0x0010FFFF` | 64 KB | **Internal SRAM (DLM)** | Runtime state (`0x00100000`+), `.data`/`.bss` & `$gp` (`0x00108000`), stack top `$sp` (`0x0010F800`) |
| `0x00F01000`–`0x00F03FFF` | 12 KB | **Peripheral MMIO** | Memory-mapped ITE hardware blocks (`INTC`, `KBC`, `PMC`, `GPIO`, `WUC`, `SMBus`, `KBS`) |

Key IT8380DX MMIO peripheral blocks referenced by the firmware's register initialization tables (`bank + 0x273C0`–`0x2774F` and `bank + 0x27A40`–`0x27CB3`) and runtime code include:

| MMIO Base | Block | Key Registers Observed in Firmware |
| :--- | :--- | :--- |
| `0x00F01100` | `INTC` | Interrupt Status / Enable / Polarity registers (`0x00F01100`–`0x00F0115D`, mapped in IRQ table at `bank + 0x29388`) |
| `0x00F01200` | `KBC` | i8042 Host Interface: `KBHISR` (`+0x00` status), `KBHIKDOR` (`+0x02` keyboard data out), `KBHIMDOR` (`+0x05` mouse data out) |
| `0x00F01300` | `EC2I` | Super I/O Host Configuration index/data bridge (`0x00F01300`, `0x00F01302`) |
| `0x00F01500` | `PMC` | ACPI Embedded Controller (`0x62`/`0x66`) & private OEM command channels (`PM1STS`/`PM1DO`/`PM1DI`, `PM2`–`PM5`) |
| `0x00F01600` | `GPIO` | Port Data (`GPDRA`–`GPDRJ` `+0x01`..`+0x0A`) and Pin Control/Multiplexing (`GPCRx` `+0x10`..`+0x5F`) |
| `0x00F01B00` | `WUC` | Wake-Up Controller edge/enable/status registers (`0x00F01B00`–`0x00F01B39`) |
| `0x00F01C00` | `SMB` | SMBus master/slave controllers (battery, charger, thermal/PD controllers) |
| `0x00F01D00` | `KBS` | Keyboard Matrix Scan controller: `KSOL` (`+0x00`), `KSOH1` (`+0x01`), `KSOCTRL` (`+0x02`), `KSOH2` (`+0x04`), `KSICTRL` (`+0x05`), `KSI` (`+0x08`), `KSOHGCTRL`/`KSIGCTRL` (`+0x0A`–`+0x0E`) |

### 1.4 Dual-Bank Container Layout in `WinSMCN20WW.fd`

Within the UEFI capsule image `WinSMCN20WW.fd` (gap region `0x00200000`–`0x00400000` outside the main UEFI Firmware Volumes), three controller partitions are stored back-to-back:

```
WinSMCN20WW.fd Offset
0x00258000 ┌──────────────────────────────────────────────────────────────┐
           │ Companion Sub-Board EC: ITE5508-SB-V0.04 (32 KB slot)        │
           │  • +0x0EB0 (0x00258EB0): ITE 16B signature + version + desc  │
0x00260000 ├──────────────────────────────────────────────────────────────┤
           │ Primary EC Bank 1: ITE8380-EC-V1.43 (228 KB stride 0x39000)  │
           │  • 0x00260000–0x00260E2F: 0xFF container prefix (3,632 B)    │
           │  • 0x00260E30–0x00260E97: NDS32 exception vectors (eFlash 0) │
           │  • 0x00260EB0–0x00260EFF: ITE 16B sig + version + descriptor │
           │  • 0x00260E30–0x0028A597: Active eFlash image (169,832 B)    │
           │  • 0x0028A598–0x00298FFF: 0xFF erased flash padding          │
0x00299000 ├──────────────────────────────────────────────────────────────┤
           │ Backup EC Bank 2: ITE8380-EC-V1.43 (228 KB stride 0x39000)   │
           │  • 0x00299000–0x00299A2F: 0xFF container prefix (2,608 B)    │
           │  • 0x00299A30–0x00299B2F: 256-byte verification block        │
           │  • 0x00299B30–0x00299E2F: 0xFF padding (768 B)               │
           │  • 0x00299E30–0x002C3597: Active eFlash image (identical B1) │
           │  • 0x002C3598–0x002D1FFF: 0xFF erased flash padding          │
0x002D2000 └──────────────────────────────────────────────────────────────┘
```

Note that previous analysis scripts (`tools/ec_analyze3.py`, `tools/ec_next.py`) sliced each bank as a 176 KB (`0x2B000`) window (`0x00260000`–`0x0028B000` and `0x00299000`–`0x002C4000`), which completely encloses the `0x2A598`-byte populated region. Across the entire 176 KB slice, **Bank 1 and Bank 2 are byte-for-byte identical except for exactly 256 bytes at `bank + 0x00A30`–`0x00B2F`** (`fd 0x00299A30`–`0x00299B2F`, positioned `0x0400` bytes before `eFlash 0x00000000`), where Bank 1 contains `0xFF` and Bank 2 stores a 256-byte (`2048`-bit) high-entropy cryptographic verification block (`2c 25 8a 64 65 ae 74 bb...`).

### 1.5 ITE 16-Byte Firmware Signature Header & Partition Descriptor

ITE embedded controllers incorporate a hardware boot/mirror state machine that validates a **16-byte signature block** in flash prior to code execution or eFlash auto-mirroring. On 8-bit 8051-based `IT85xx` parts (such as those in `system76/ec`), this block typically resides at offset `0x0040` (or `0x0080` when extended interrupt vectors are enabled). On 32-bit `IT83xx` (`nds32`) and `IT8xxx2` (`riscv32`) parts, it resides at **`eFlash 0x0080`** (`bank + 0x00EB0`, `fd 0x00260EB0` / `0x00299EB0`).

Immediately following the 16-byte hardware signature are a 32-byte null-padded ASCII version label and a 32-byte Insyde/Lenovo EC partition descriptor:

```
Bank Offset   eFlash    Hex Bytes
+0x00EB0      0x00080   A5 A5 A5 A5 A5 A5 A4 94  85 12 5A 5A AA 00 55 55
+0x00EC0      0x00090   49 54 45 38 33 38 30 2D  45 43 2D 56 31 2E 34 33  ("ITE8380-EC-V1.43")
+0x00ED0      0x000A0   00 00 00 00 00 00 00 00  00 00 00 00 00 00 00 00
+0x00EE0      0x000B0   3C C3 A5 5A 01 00 00 00  00 00 00 00 00 8C 03 00
+0x00EF0      0x000C0   00 04 00 00 00 00 00 00  00 00 00 00 00 00 00 00
```

| Offset (`bank+` / `eFlash`) | Size | Value (`IT8380DX`) | Value (`IT5508-SB`) | Architectural Meaning |
| :--- | :--- | :--- | :--- | :--- |
| `+0x0EB0` / `0x0080` `[0..5]` | 6 B | `A5 A5 A5 A5 A5 A5` | `A5 A5 A5 A5 A5 A5` | Primary ITE hardware sync preamble (`0xA5 = 0b10100101`). Scanned by boot ROM and UEFI SMM flasher (`p00472_PE32`). |
| `+0x0EB6` / `0x0086` `[6]` | 1 B | `0xA4` | `0x85` | Hardware `FLAG0`: internal oscillator/PLL clock divider & internal eFlash XIP mode configuration. |
| `+0x0EB7` / `0x0087` `[7]` | 1 B | `0x94` | `0x95` | Hardware `FLAG1`: eFlash/SPI mirror mode, vector-offset strapping (`0x80`), and boot-time check flags. |
| `+0x0EB8` / `0x0088` `[8..9]` | 2 B | `85 12` | `85 12` | Fixed ITE EC silicon family magic (`0x85, 0x12`, inherited across IT85xx/IT83xx/IT55xx/IT8xxx2). |
| `+0x0EBA` / `0x008A` `[10..11]` | 2 B | `5A 5A` | `5A 5A` | Bitwise-complement sync marker (`0x5A = ~0xA5 = 0b01011010`). |
| `+0x0EBC` / `0x008C` `[12..13]` | 2 B | `AA 00` | `AA AA` | Mirror range / block-count configuration (`0xAA` marker + mirror block parameter `0x00`). |
| `+0x0EBE` / `0x008E` `[14..15]` | 2 B | `55 55` | `55 55` | Alternating-bit tail marker (`0x55 = ~0xAA = 0b01010101`). |
| `+0x0EC0` / `0x0090` | 32 B | `"ITE8380-EC-V1.43\0..."` | `"ITE5508-SB-V0.0420240520\0..."` | Null-padded ASCII firmware build identifier inspected by UEFI SMM EC update routines. |
| `+0x0EE0` / `0x00B0` | 4 B | `0x5AA5C33C` (`3C C3 A5 5A`) | `0x5AA5C33C` (`3C C3 A5 5A`) | **Static partition descriptor magic** (`0x3C = ~0xC3`, `0xA5 = ~0x5A`)—not a computed CRC (identical across both ECs). |
| `+0x0EE4` / `0x00B4` | 4 B | `0x00000001` | `0x00000021` | Target controller ID / partition type (`0x01` = Primary EC IT8380DX; `0x21` = Sub-board IT5508). |
| `+0x0EE8` / `0x00B8` | 4 B | `0x00000000` | `0x00008000` | Target flash base / slot offset parameter. |
| `+0x0EEC` / `0x00BC` | 4 B | `0x00038C00` (227 KB) | `0x00038C00` | Partition payload window size. |
| `+0x0EF0` / `0x00C0` | 4 B | `0x00000400` (1 KB) | `0x00040C00` | Prefix header reservation (`0x038C00 + 0x000400 = 0x039000` = 228 KB exact Bank 1→Bank 2 stride; matches `0x0E30 - 0x0A30 = 0x0400`). |

---

## 2. Keyboard Scan Matrix Architecture (`16×8` KSO/KSI)

### 2.1 Hardware KBS Scanner and i8042 Host Interface

Physical key detection and host delivery on the Legion Pro 7 16AFR10H traverse two dedicated hardware blocks inside the IT8380DX:

1. **Keyboard Matrix Scan Controller (`KBS`, MMIO `0x00F01D00`):**
   - **Outputs (`KSO[15:0]`):** Sixteen scan output lines controlled via `KBS_KSOL` (`0x00F01D00`, `KSO[7:0]`) and `KBS_KSOH1` (`0x00F01D01`, `KSO[15:8]`). In the hardware initialization table at `bank + 0x27700`–`0x2774F` and `bank + 0x27AB0`, `KSOCTRL` (`0x00F01D02`) is programmed to `0x05` (open-drain output, active-low strobe), while `0x00F01D0A`–`0x00F01D0E` configure GPIO-to-KBS pin multiplexing and internal pull-ups.
   - **Inputs (`KSI[7:0]`):** Eight scan sense lines read from `KBS_KSI` (`0x00F01D08`) with `KSICTRL` (`0x00F01D05`) set to `0x04` and WUC wake-up sensing enabled so any active-low column/row closure wakes the AndesCore N8 from idle and triggers a debounced scan cycle.
2. **i8042 Keyboard Controller (`KBC`, MMIO `0x00F01200`) & Parallel ACPI SCI Channel (`PMC1`, `0x00F01500`):**
   - Super I/O Logical Device `0x05` (configured at `bank + 0x27758`: `07 05 70 0C 71 03 30 01` / `bank + 0x2906A`) exposes legacy x86 I/O ports `0x60` (Data) and `0x64` (Status/Command) over the eSPI bus to the host processor.
   - When the EC firmware writes a scancode byte to `KBHIKDOR` (`0x00F01202`, e.g., in the output routine at `eFlash 0x10624` / `bank + 0x11454`), hardware sets `KBHISR.OBF` (Output Buffer Full) and asserts keyboard interrupt `IRQ1` (eSPI virtual wire) to the Windows `i8042prt` → `kbdclass` driver stack. Because bytes arrive through the physical 8042 hardware output buffer, OS-level `WH_KEYBOARD_LL` hooks observe `LLKHF_INJECTED = 0`.
   - For OEM hotkeys and the Copilot/AI key, the EC additionally updates ACPI Embedded Controller (`EC0`, ports `0x62`/`0x66`) event register `LSKV` and asserts an SCI, causing DSDT `_Qxx` methods (DSDT line 13027) to copy `LSKD = LSKV` and issue `Notify(WMIU, 0xD0)` to user-mode Lenovo services (`FnHotkeyUtility.exe`).

```
  16×8 Switch Matrix (KSO[15:0] × KSI[7:0])
                    │
                    ▼
     IT8380DX KBS Block (0x00F01D00)
     Debounce & (KSO, KSI) Index 0..127
                    │
                    ▼
   matrix_lookup() @ eFlash 0x220F4
   128-Byte Matrix Table (fd 0x00288FE4)
        │                       │
  Standard Key            Internal Code 0x68
  (0x01..0x58, E0-ext)    (Copilot / AI Key)
        │                       │
        │                       ├──► Word Table A/B/C Lookup
        │                       │    (FF 2A / FF 00 / FF 40)
        ▼                       ▼
  i8042 KBC (0x00F01202) ◄── Multi-Key PS/2 Chord Emitter
  Ports 0x60/0x64, IRQ1      E0 5B (LWin) + 2A (LShift) + 6E (F23)
                                │
                                └──► ACPI EC0 LSKV + SCI (_Qxx)
                                     Notify(WMIU, 0xD0) → WMI Event
```

### 2.2 Matrix Table Base Alignment (`bank + 0x28FE4` vs. `bank + 0x28FE5`)

In the NDS32 matrix lookup function `matrix_lookup(index)` at `eFlash 0x220F4` (`bank + 0x22F24`), the firmware loads the table base and bound directly via 20-bit `movi` instructions:

```
eFlash 0x220F4:  fc 30        push25 {$r6}, #0
eFlash 0x220F6:  44 20 00 80  movi   $r2, 0x80       ; 128 matrix entries (16 × 8)
...
eFlash 0x220FE:  44 12 81 b4  movi   $r1, 0x281B4    ; eFlash 0x281B4 = bank + 0x28FE4 (fd 0x00288FE4)
```

- **Hardware 0-Indexed Base (`bank + 0x28FE4`, `fd 0x00288FE4`–`0x00289063`, `eFlash 0x281B4`–`0x28233`):** Entry `0` (`KSO=0, KSI=0` at `fd 0x00288FE4`) is `0x00` (unpopulated intersection), and entry `127` (`KSO=15, KSI=7` at `fd 0x00289063`) is `0x54` (`SysRq`), terminating cleanly one byte before the Super I/O PnP configuration block (`07 06 70 01 30 01...`) at `fd 0x00289064`. Under this alignment, every column aligns orthogonally with hardware sense lines (`KSI=0` carries sequential OEM codes `0x64`–`0x6D` across `KSO 1`–`10`, and `KSI=7` carries sequential extended codes `0x59`–`0x61` across `KSO 1`–`9`).
- **Project 1-Byte-Shifted Convention (`bank + 0x28FE5`, `fd 0x00288FE5`–`0x00289064`):** Earlier analysis scripts (`tools/chord_hunt.py`, `patches/ec_patch_offsets.md`) indexed 128 bytes starting at the first non-zero entry `0x43` (`bank + 0x28FE5`), shifting `(row, col)` labels by `-1` cell.
- **Invariant Physical Offset of the Copilot Key (`0x68`):** Both conventions address the **exact same physical byte** in the firmware image:
  - **Bank 1 file offset:** `0x0028900C` (`bank + 0x2900C`, `eFlash 0x281DC`)
  - **Bank 2 file offset:** `0x002C200C` (`bank2 + 0x2900C`)
  - Relative to `bank + 0x28FE5`: offset `+39` (`4 × 8 + 7`) → **Row 4, Column 7**
  - Relative to hardware base `bank + 0x28FE4`: offset `+40` (`5 × 8 + 0`) → **`KSO 5`, `KSI 0`**

### 2.3 Complete 16×8 Keyboard Matrix Map (`fd 0x00288FE4`–`0x00289063`)

Internal keycodes `0x01`–`0x58` correspond directly to **IBM PC XT / PS/2 Scancode Set 1** make codes, while `0x59`–`0x7F` represent extended (`0xE0`-prefixed), modifier (`Fn = 0x70`), navigation, numpad-aux, and OEM function keys:

| KSO (`bank+` / `fd`) | `KSI 0` | `KSI 1` | `KSI 2` | `KSI 3` | `KSI 4` | `KSI 5` | `KSI 6` | `KSI 7` |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **KSO 0** (`+28FE4` / `288FE4`) | `00` *(---)* | `43` (F9) | `41` (F7) | `3F` (F5) | `3D` (F3) | `3B` (F1) | `3C` (F2) | `58` (F12) |
| **KSO 1** (`+28FEC` / `288FEC`) | `64` (Ext64) | `44` (F10) | `42` (F8) | `40` (F6) | `3E` (F4) | `0F` (Tab) | `29` (`` ` ``) | `59` (Ext59) |
| **KSO 2** (`+28FF4` / `288FF4`) | `65` (Ext65) | `38` (LAlt) | `2A` (LShift) | `70` (Fn) | `1D` (LCtrl) | `10` (Q) | `02` (1) | `5A` (RCtrl\*) |
| **KSO 3** (`+28FFC` / `288FFC`) | `66` (Ext66) | `71` (Ext71) | `2C` (Z) | `1F` (S) | `1E` (A) | `11` (W) | `03` (2) | `5B` (LWin) |
| **KSO 4** (`+29004` / `289004`) | `67` (Ext67) | `2E` (C) | `2D` (X) | `20` (D) | `12` (E) | `05` (4) | `04` (3) | `5C` (RAlt/Ext) |
| **KSO 5** (`+2900C` / `28900C`) | **`68` (Copilot)** | `39` (Space) | `2F` (V) | `21` (F) | `14` (T) | `13` (R) | `06` (5) | `5D` (Ext5D) |
| **KSO 6** (`+29014` / `289014`) | `69` (Ext69) | `31` (N) | `30` (B) | `23` (H) | `22` (G) | `15` (Y) | `07` (6) | `5E` (Ext5E) |
| **KSO 7** (`+2901C` / `28901C`) | `6A` (Ext6A) | `72` (Ext72) | `32` (M) | `24` (J) | `16` (U) | `08` (7) | `09` (8) | `5F` (Ext5F) |
| **KSO 8** (`+29024` / `289024`) | `6B` (Ext6B) | `33` (`,`) | `25` (K) | `17` (I) | `18` (O) | `0B` (0) | `0A` (9) | `60` (Ext60) |
| **KSO 9** (`+2902C` / `28902C`) | `6C` (Ext6C) | `34` (`.`) | `35` (`/`) | `26` (L) | `27` (`;`) | `19` (P) | `0C` (`-`) | `61` (Ext61) |
| **KSO 10** (`+29034` / `289034`) | `6D` (Ext6D) | `73` (Ext73) | `28` (`'`) | `74` (Ext74) | `1A` (`[`) | `0D` (`=`) | `62` (Ext62) | `6E` (F23/Ext) |
| **KSO 11** (`+2903C` / `28903C`) | `3A` (CapsLk) | `36` (RShift) | `1C` (Enter) | `1B` (`]`) | `75` (Ext75) | `2B` (`\`) | `63` (Ext63) | `76` (Ext76) |
| **KSO 12** (`+29044` / `289044`) | `55` (Ext55) | `56` (ISO `\`) | `77` (Ext77) | `78` (Ext78) | `79` (Ext79) | `7A` (Ext7A) | `0E` (Bksp) | `7B` (Ext7B) |
| **KSO 13** (`+2904C` / `28904C`) | `7C` (Ext7C) | `4F` (KP1) | `7D` (Ext7D) | `4B` (KP4) | `47` (KP7) | `7E` (Ext7E) | `7F` (Ext7F) | `6F` (Ext6F) |
| **KSO 14** (`+29054` / `289054`) | `52` (KP0) | `53` (KP`.`) | `50` (KP2) | `4C` (KP5) | `4D` (KP6) | `48` (KP8) | `01` (Esc) | `45` (NumLk) |
| **KSO 15** (`+2905C` / `28905C`) | `57` (F11) | `4E` (KP`+`) | `51` (KP3) | `4A` (KP`-`) | `37` (KP`*`) | `49` (KP9) | `46` (ScrLk) | `54` (SysRq) |

*(Note: Under the `bank + 0x28FE5` convention, each cell's flat offset `0..126` shifts left by one column; e.g., `0x68` at `fd 0x0028900C` is `(row 4, col 7)` relative to `bank + 0x28FE5` and `(KSO 5, KSI 0)` relative to `bank + 0x28FE4`. `0x5A` at `fd 0x00288FFB` sits adjacent to `LWin` `0x5B` and `RAlt` `0x5C` along `KSI 7`.)*

---

## 3. Lookup Tables, Fn Combination Tables, and Multi-Key PS/2 Chord Encoding

### 3.1 Multi-Layout Sparse Word Lookup Tables (`bank + 0x277C0`, `0x278E4`, `0x27994`)

Three contiguous sparse lookup tables reside in `.rodata` immediately following the Super I/O PnP logical-device configuration block (`bank + 0x27750`–`0x277BF`). Their exact base addresses and entry counts are explicitly hardcoded in the NDS32 table-loader routine at `eFlash 0x10A78`–`0x10B90` (`bank + 0x118A8`–`0x119C0`):

- **Table A:** `slti $r15, $r3, 0x49` (`73` entries) + `movi $r5, 0x26990` (`bank + 0x277C0`)
- **Table B:** `slti $r15, $r3, 0x2C` (`44` entries) + `movi $r5, 0x26AB4` (`bank + 0x278E4`)
- **Table C:** `slti $r15, $r3, 0x2B` (`43` entries) + `movi $r5, 0x26B64` (`bank + 0x27994`)

| Table | `bank+` Range | `eFlash` Range | Bank 1 `.fd` Range | Bank 2 `.fd` Range | Entries (Size) | Key `0x68` Offset (Bank 1 / Bank 2) | Key `0x68` Record |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Table A** | `+0x277C0`–`0x278E3` | `0x26990`–`0x26AB3` | `0x002877C0`–`0x002878E3` | `0x002C07C0`–`0x002C08E3` | 73 (`292` B) | `0x00287874` / `0x002C0874` | `68 00 FF 2A` |
| **Table B** | `+0x278E4`–`0x27993` | `0x26AB4`–`0x26B63` | `0x002878E4`–`0x00287993` | `0x002C08E4`–`0x002C0993` | 44 (`176` B) | `0x00287944` / `0x002C0944` | `68 00 FF 00` |
| **Table C** | `+0x27994`–`0x27A3F` | `0x26B64`–`0x26C0F` | `0x00287994`–`0x00287A3F` | `0x002C0994`–`0x002C0A3F` | 43 (`172` B) | `0x002879F0` / `0x002C09F0` | `68 00 FF 40` |

Each record is a 4-byte structure sorted in ascending order of `key_id` (`0x21` through `0x85`):

```
Byte 0       Byte 1       Byte 2 (Tag / Hi)   Byte 3 (Param / Lo)
┌────────────┬────────────┬───────────────────┬───────────────────┐
│   key_id   │    0x00    │   handler_tag     │   handler_param   │
└────────────┴────────────┴───────────────────┴───────────────────┘
```

Representative entries across the three tables illustrate how standard keys contrast with internal code `0x68`:

| `key_id` | Matrix Role | Table A (`+0x277C0`) | Table B (`+0x278E4`) | Table C (`+0x27994`) | Structural Interpretation |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `0x38`–`0x3F` | `LAlt`, `Space`, `Caps`, `F1`–`F5` | `A5 7C` | *(omitted)* | *(omitted)* | Shared standard parameter `0x7CA5` / `A5 7C` |
| `0x59` | Extended key (`KSO 1, KSI 7`) | `00 80` | `00 80` | `00 80` | Extended flag bit `0x80` |
| `0x5A` | Extended key (`KSO 2, KSI 7`, RCtrl\*) | `00 00` | *(omitted)* | *(omitted)* | Direct standard extended scancode passthrough |
| `0x5B` | `LWin` (`KSO 3, KSI 7`) | `00 00` | *(omitted)* | *(omitted)* | Direct standard extended scancode (`E0 5B`) |
| `0x5C` | `RAlt` / Ext (`KSO 4, KSI 7`) | `00 00` | `01 00` | `00 00` | Layout-dependent modifier flag (`LTKB`, e.g., AltGr vs. RAlt) |
| **`0x68`** | **Copilot / AI Key (`KSO 5, KSI 0`)** | **`FF 2A`** | **`FF 00`** | **`FF 40`** | **Unique `0xFF`-prefixed chord/mode descriptor** |
| `0x6E` | `F23` / Ext (`KSO 10, KSI 7`) | `EF 18` | `EF 18` | `EF 18` | Extended function key descriptor |
| `0x70` | `Fn` modifier (`KSO 2, KSI 3`) | `10 00` | `40 00` | `4D 00` | Internal EC `Fn` layer shift state |

Across all 160 combined records in Tables A, B, and C, **internal code `0x68` is the sole entry carrying the `0xFF` prefix byte in Byte 2**.

### 3.2 Multi-Layout Fn Combination & Ghost-Key Tables (`bank + 0x267A4`–`0x273BF`)

*(Note on offset notation: `docs/ANALYSIS_REPORT.md` referred to the Fn combination region in shorthand as `+0x2AD2`, a single-digit hex truncation of `bank + 0x26AD7` / `0x26AC8`; `bank + 0x02AD2` itself lies inside a zero-padded code gap. The actual multi-layout Fn tables span **`bank + 0x267A4`–`0x272CF`**, indexed by a 15-entry pointer directory at **`bank + 0x272D0`–`0x273BF`**.)*

At `eFlash 0x0F660`–`0x0F700` (`bank + 0x10490`–`0x10530`), the EC firmware loads the **15-entry layout directory** at `eFlash 0x264A0` (`bank + 0x272D0`, `fd 0x002872D0`) via `movi $r4, 0x264A0` and indexes it using the active keyboard layout variable (`LTKB` in EC RAM, synchronized from UEFI/Windows via `FnHotkeyCapsLKNumLK.exe`). Each 16-byte directory entry selects two sub-tables (`ptr1` with `n1` records, and `ptr2` with `n2` records) totaling **22 table copies** of **15-byte records**:

```
16-Byte Directory Entry @ bank + 0x272D0 (eFlash 0x264A0):
  [0x00] layout_id (0x00..0x0E)
  [0x01] flag_a    (0x22, 0x34, or 0x7F)
  [0x02] flag_b    (0x20, 0x28, or 0x7F)
  [0x03] count_1   (4, 6, or 11 records)
  [0x04] ptr_1     (uint32_le eFlash address: 0x00025974 .. 0x000263AC)
  [0x08] count_2   (uint32_le: 1, 8, 9, 10, or 11 records)
  [0x0C] ptr_2     (uint32_le eFlash address: 0x000259B0 .. 0x00026408)
```

Each 15-byte record in `bank + 0x267A4`–`0x272CF` (`tools/fn_tables2.py`) encodes a 2-key or 3-key combination rule using internal Set-1 keycodes (`0x7F` = unused output slot):

```
Offset:  +00     +01   +02   +03   +04    +05  +06   +07  +08  +09  +0A  +0B  +0C  +0D  +0E
       ┌───────┬─────┬─────┬─────┬──────┬─────┬─────┬────┬────┬────┬────┬────┬────┬────┬────┐
       │rec_idx│ key1│ key2│ key3│ 0x00 │ p1  │ p2  │out1│out2│out3│out4│out5│out6│out7│pad │
       └───────┴─────┴─────┴─────┴──────┴─────┴─────┴────┴────┴────┴────┴────┴────┴────┴────┘
Ex #1:   0x01    0x11  0x11  0x0F  0x00  0x05  0x05  0x41 0x3E 0x36 0x33 0x29 0x23 0x7F 0x7F
         (W + Tab region → F7, F4, RShift, ',', '`', H; anti-ghosting / key-combination mask)
```

In addition, two parallel TLV-style configuration tables appear at `bank + 0x27FD0`–`0x28230` (records prefixed with `0xFF <id> 0x00 <len> ...`) and `bank + 0x287F0`–`0x28A70` (records prefixed with `0x0F <id> 0x00 <len> ...`), storing per-feature timing, backlight, and thermal/power parameters.

### 3.3 Single-Key PS/2 Scancodes vs. `0xFF`-Prefixed Multi-Key Chord Synthesis

The EC keyboard pipeline distinguishes standard single-key scancodes from synthesized multi-key sequences as follows:

| Key Category | Matrix Code | Word Table Entry | Wire Protocol Delivered to Host (`i8042` Port `0x60` / Set 1 Seen by OS) |
| :--- | :--- | :--- | :--- |
| **Standard Base Key** | `0x01`–`0x58` (e.g., `A` = `0x1E`, `LShift` = `0x2A`) | None or standard param | **Make:** 1 byte (`c`, e.g., `0x1E`)<br>**Break:** 1 byte (`c \| 0x80`, e.g., `0x9E`) *(translated from Set 2 by i8042 KBC)* |
| **Extended Single Key** | `0x59`–`0x67`, `0x69`–`0x6F` (e.g., `LWin` = `0x5B`, `RCtrl` = `0x5A`) | `00 00` or flag word | **Make:** 2 bytes (`0xE0, sc`, e.g., `E0 5B` for `LWin`, `E0 1D` for `RCtrl`)<br>**Break:** 2 bytes (`0xE0, sc \| 0x80`, e.g., `E0 DB`, `E0 9D`) |
| **Copilot Chord (Mode A)** | **`0x68`** (`fd 0x0028900C`) | **`FF 2A`** (`fd 0x00287876`) | **Make (3 keys):** `E0 5B` (`LWin`) → `2A` (`LShift`) → `6E` (`F23`)<br>**Break (3 keys):** `EE` (`F23` up) → `AA` (`LShift` up) → `E0 DB` (`LWin` up) |
| **Copilot Alt Modes (B / C)** | **`0x68`** (`fd 0x0028900C`) | **`FF 00` / `FF 40`** | Chord modifier suppressed (`0x00`, e.g., `Win + F23` or WMI-only SmartKey mode) or alternate flag (`0x40`); paired with ACPI `Notify(WMIU, 0xD0)` |

Key architectural details of the `0x68` Copilot chord mechanism:

1. **Role of Parameter Byte `0x2A` in `(FF, 2A)`:** In Table A (`bank + 0x27874`), `0xFF` acts as an escape prefix indicating a synthesized chord handler, while `0x2A` is the **PS/2 Set 1 make code for Left Shift (`0x2A`)**. In Table B (`bank + 0x27944`), this parameter is `0x00` (omitting `LShift`), and in Table C (`bank + 0x279F0`), it is `0x40`.
2. **PS/2 Set 2 ↔ Set 1 Translation of `F23` (`0x5F` → `0x6E`):** Under PS/2 Scancode Set 2 (used internally between EC KBC firmware and the i8042 translation layer), `LWin` is `E0 1F`, `LShift` is `0x12`, and `F23` is `0x5F`. When the i8042 controller's Set-2-to-Set-1 translation (`XLAT`) is active, `E0 1F` becomes `E0 5B` (`VK_LWIN = 0x5B`, `ext = 1`), `0x12` becomes `0x2A` (`VK_LSHIFT = 0xA0`, `ext = 0`), and `0x5F` translates via the standard IBM 8042 table to **`0x6E`** (`VK_F23 = 0x86`, `ext = 0`). This matches the exact three-event sequence captured by `tools/key_hook.py`:
   - `DOWN vk=0x5B scan=0x05B ext=1 injected=0` (`LWIN`)
   - `DOWN vk=0xA0 scan=0x02A ext=0 injected=0` (`LSHIFT`)
   - `DOWN vk=0x86 scan=0x06E ext=0 injected=0` (`F23`)
3. **Dual-State ACPI / WMI Notification Path (`bank + 0x0FF24` & `0x0FF4C`):** Alongside the PS/2 chord, the firmware contains paired NDS32 event-dispatch templates (identified by `tools/template_hunt.py` and `tools/handler_diff.py` at `bank + 0x0FF24` / `eFlash 0x0F0F4` and `bank + 0x0FF4C` / `eFlash 0x0F11C`). These two 40-byte routines differ only in their state constant (`movi55` `0x2C` vs. `0x2D` written to EC SRAM `0x0010041F`, mapped to host ACPI `EC0.LSKV` at `0xFEEC241F`) before calling the common notification dispatcher at `eFlash 0x09626` (`bank + 0x0A456`) with event code `0xDF` (`movi $r0, 0xDF`). On the host ACPI side (`analysis/dsdt.dsl`, see [`docs/ACPI_WMI_REFERENCE.md`](ACPI_WMI_REFERENCE.md)), `_QDF` latches `\LSKD = LSKV` and issues `Notify(WMIU, 0xD0)` to user-mode Lenovo services.

---

## 4. Open Architectural Questions for Static Analysis

While the processor architecture (`nds32le`), eFlash base offset (`bank + 0x00E30`), memory map, 16×8 scan matrix, and lookup tables are fully established, four purely analytical questions remain open for offline static binary research:

1. **Full NDS32 Call-Graph Disassembly (`nds32le-elf` / Ghidra Sleigh):**
   - Because standard Capstone builds omit `nds32`, complete control-flow reconstruction of the keyboard task requires disassembling the extracted eFlash payload `WinSMCN20WW.fd[0x260E30 : 0x28A598]` at base VMA `0x00000000` using GNU Binutils (`nds32le-elf-objdump -D -b binary -m nds32 -EL`) or Ghidra with an AndeStar V3m Sleigh specification, setting `$gp = 0x00108000` so `$gp`-relative data references resolve automatically.
   - Specifically, tracing callers from `matrix_lookup` (`eFlash 0x220F4`) and the post-matrix function-pointer table (`eFlash 0x282AC`–`0x28327`, pointing to `0x22050`, `0x2265A`, `0x232A8`, `0x23A62`, `0x23F54`) to the KBC output routine (`eFlash 0x10624`, writing `KBHIKDOR` at `0x00F01202`) will document the exact state machine that sequences the 3-key make/break timing delays.

2. **Exact Role and Selector Condition of Word Tables A, B, and C:**
   - The NDS32 loader at `eFlash 0x10A78`–`0x10BC0` references Word Tables A (`0x26990`), B (`0x26AB4`), and C (`0x26B64`) with exact bounds (`73`, `44`, `43`) alongside constants `0x88`, `0x8C`, and `0x40`. Full decompilation of `eFlash 0x10A40`–`0x10C40` and its parent callers is needed to confirm how runtime NVRAM/CMOS variables (`LTKB`, `LTCC`, `PANT`, or Extended CMOS `0x72`/`0x73`) select between `(FF, 2A)`, `(FF, 00)`, and `(FF, 40)`, and to verify whether all three tables serve keyboard scancode translation exclusively or whether any sub-table is shared with another EC subsystem.

3. **Static Verification of Internal Keycode `0x5A` → Right Ctrl (`E0 1D`):**
   - In the 16×8 matrix (`KSO 2, KSI 7`, `fd 0x00288FFB`), internal code `0x5A` occupies the extended-modifier column immediately preceding `0x5B` (`LWin`, `KSO 3, KSI 7`) and `0x5C` (`RAlt`, `KSO 4, KSI 7`), and has `00 00` in Word Table A (`bank + 0x2783C`). Disassembling the extended-keycode (`0x59`–`0x6F`) Set-2/Set-1 translation routine in NDS32 code will deterministically confirm whether `0x5A` maps unconditionally to `E0 14` (Set 2) / `E0 1D` (Set 1 Right Ctrl) across all `LTKB` regional layouts without requiring hardware testing.

4. **Internal EC Integrity Digests and Bank 2 Verification Block:**
   - `tools/checksum_hunt.py` and `tools/checksum_sweep.py` demonstrated that `0x5AA5C33C` (`3C C3 A5 5A` at `bank + 0x00EE0`) does not match CRC-32, CRC-16, or additive sums over 15+ tested ranges; comparison with `ITE5508-SB-V0.04` (`fd 0x00258EE0`) proves `0x5AA5C33C` is a static magic constant rather than a checksum.
   - Static reverse engineering of the UEFI SMM EC flash module (`p00472_PE32_F08747359`, which embeds strings `"ITE8380-ECROM"` and `"ITE EC-V!"`) is required to determine:
     - How SMM validates the **256-byte block at `bank2 + 0x00A30`** (`fd 0x00299A30`–`0x00299B2F`) during internal eFlash updates.
     - What ranges are covered by the 32-byte digest-like structures framed by `03 00 EA AC` inside the EC data segment (`bank + 0x27F98` and `bank + 0x28794`–`0x287E4`), independent of the outer UEFI capsule's RSA-2048 Authenticode signature.
