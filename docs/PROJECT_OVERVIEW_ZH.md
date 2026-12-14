# Lenovo Legion Pro 7 16AFR10H (`83RU`) Copilot 键硬件机制与固件签名校验技术总览

本文档汇总了针对 **Lenovo Legion Pro 7 16AFR10H (`83RU`)** 笔记本电脑键盘上物理 **Copilot（AI）键** 的端到端逆向分析与硬件互操作性研究成果，涵盖嵌入式控制器（EC）16×8 硬件扫描矩阵、PS/2 合成和弦与 ACPI/WMI 双通道信号链路、Insyde Secure Flash 的 RSA-2048 固件签名校验机制，以及 Windows 平台下将该键重映射为 **右 Ctrl（`Right Ctrl`）** 的工程实践方案。

---

## 执行摘要

1. **硬件级 PS/2 和弦发射**：该机型的 Copilot 键并非由操作系统驱动或上层驻留程序软件注入，而是由 **ITE IT8380DX** 嵌入式控制器在 `i8042prt` / `kbdclass` 下方的硬件层直接按序发送 PS/2 扫描码和弦 `E0 5B` (`LWin`) + `2A` (`LShift`) + `6E` (`F23`)。Windows 低级键盘钩子实测 `LLKHF_INJECTED = 0`。
2. **双通道并行通知**：除 PS/2 键盘数据流外，EC 同时更新 `LSKV` 寄存器并触发 ACPI `SCI` 中断，经 DSDT `_Qxx` 与 `WMIU` (`PNP0C14` / `LSK20`) 向 Windows WMI (`LENOVO_UTILITY_DATA`) 广播 `0xD0` 事件，供 Lenovo 热键服务响应。
3. **EC 矩阵与查找表精确定位**：在 `WinSMCN20WW.fd` 固件镜像的双份 176 KB EC 分区（`bank1` / `bank2`）中，已完整定位 16×8 键盘扫描矩阵（`bank1+0x28FE5`，Copilot 键位于第 4 行第 7 列，内部键码 `0x68`）及三套 16 位字查找表（键 `0x68` 对应 `FF 2A` / `FF 00` / `FF 40` 和弦处理器入口）。
4. **固件签名校验边界**：尽管已完整验证固件镜像的 Authenticode SHA-256 摘要计算规则及 `H2OFFT64.sys` 驱动的 IOCTL / IHISI SMI 通信协议，但在零售量产机的 `Platform [Secure]` 模式下，BIOS SMM 严格校验 CMS/PKCS#7 块中的 **RSA-2048 数字签名**，且官方刷写工具在安全模式下硬编码强制关闭 `UpdateEC` 标志（`Flag=1 -> 0`）。在无厂商签名私钥的前提下，任何修改过的 `.fd` 镜像均会被固件校验机制拒绝。
5. **推荐工程落地方案**：由于 EC 输出的是标准、无注入标记的 `Win + Shift + F23` 硬件和弦（且在预先按住 `LShift` 时切换至状态 B 发出 `Win + F23`），本仓库在 [`remap/`](../remap/README.md) 目录下提供了完整解决 `Ctrl+Shift` 组合键兼容与高权限窗口问题的 **Kanata 状态机配置**（`remap/kanata.kbd`）、**增强版 AutoHotkey v2 脚本**（`remap/copilot_rctrl_v2.ahk`）以及开机计划任务注册脚本（`remap/register_startup_task.ps1`），配合 **PowerToys Keyboard Manager** 可零风险实现等效物理 `Right Ctrl` 的体验。

---

## 一、目标硬件与固件平台规格

| 组件 / 属性 | 详细规格 |
|---|---|
| **机型与平台代号** | Lenovo Legion Pro 7 16AFR10H（Machine Type / MTM：`83RU`） |
| **UEFI BIOS 版本** | Insyde H2O `SMCN20WW`（构建日期：2026-03-26） |
| **固件镜像文件** | `WinSMCN20WW.fd`（约 34 MB，PE/COFF 封装结构，尾部附带 `_BIOSCR2` 与 CMS/PKCS#7 签名块） |
| **BIOS 主固件卷 (Main FV)** | `fd 0x01328E30`（约 10 MB，含 `GUID991EFAC0` 内嵌 `zlib` 压缩子卷，共解包提取 763 个 FFS 节） |
| **嵌入式控制器 (EC)** | ITE `IT8380DX`，固件标识 `ITE8380-EC-V1.43`（32 位 **AndesCore™ N8 (`nds32` / AndeStar™ V3m)** RISC 核，片内 192 KB XIP eFlash + 64 KB SRAM，双 Bank 布局，`eFlash 0x0 == bank+0x00E30`） |
| **EC 主分区 (`bank1`)** | `fd 0x00260000 – 0x0028B000`（长度 `0x2B000` = 176 KB） |
| **EC 备份分区 (`bank2`)** | `fd 0x00299000 – 0x002C4000`（长度 `0x2B000` = 176 KB，`bank2+0xA30` 处含 256 B 附加签名/元数据差异块） |
| **EC 描述符结构** | `bank1+0xEB0` (`fd 0x00260EB0`)：`A5 A5 A5 A5 A5 A5 A4 94 85 12 5A 5A AA 00 55 55` + `"ITE8380-EC-V1.43"` + 标记字 `3C C3 A5 5A` |
| **ACPI DSDT 表** | OEM ID `INSYDE`（经 ACPICA `iasl 20260930` 反编译为 `analysis/dsdt.dsl` [约 1.1 MB]，核心 WMI 控制方法提取于 `analysis/wmae.dsl`） |
| **固件更新工具链** | Insyde `H2OFFT-W.exe` v6.7.3.0 + WDF 内核驱动 `H2OFFT64.sys` |

---

## 二、端到端按键信号链路分析

物理按下键盘右下角的 Copilot（AI）键时，硬件与固件层会并行触发**带内 PS/2 键盘和弦**与**带外 ACPI/WMI 事件**两条路径：

```mermaid
flowchart TD
    Key["物理按下 Copilot (AI) 键<br/>16x8 矩阵 Row 4, Col 7"] --> EC["ITE IT8380DX EC<br/>内部键码 0x68"]

    EC -->|"带内键盘数据流"| WordTbl["EC 16 位字表分发<br/>Table A: FF 2A / Table B: FF 00 / Table C: FF 40"]
    WordTbl --> PS2["EC 发射 PS/2 扫描码和弦<br/>E0 5B (LWin) + 2A (LShift) + 6E (F23)"]
    PS2 --> KbdStack["i8042prt.sys → kbdclass.sys<br/>Windows 输入栈 (LLKHF_INJECTED = 0)"]
    KbdStack --> Remap["PowerToys KBM / AutoHotkey v2<br/>拦截和弦并映射为 Right Ctrl (VK_RCONTROL)"]

    EC -->|"带外 ACPI 事件流"| SCI["写 EC LSKV 寄存器 → 触发 SCI 中断"]
    SCI --> DSDT["DSDT _Qxx (L13027): LSKD = LSKV<br/>Notify(WMIU, 0xD0) → _WED(0xD0)"]
    DSDT --> WMI["Windows WMI: LENOVO_UTILITY_DATA<br/>CE6C0974-0407-4F50-88BA-4FC3B6559AD8"]
    WMI --> App["Lenovo 热键组件<br/>FnHotkeyUtility.exe / LenovoSmartService"]
```

### 2.1 硬件层 PS/2 合成和弦路径

使用 `tools/key_hook.py` 注册 Win32 `WH_KEYBOARD_LL` 低级键盘钩子（`SetWindowsHookExW`）进行多次实测捕获，确认单次按下并释放物理 Copilot 键时，内核 `kbdclass` 向上层投递以下扫描码序列：

| 顺序 | 事件类型 | 虚拟键码 (`vkCode`) | 硬件扫描码 (`scanCode`) | 扩展标志 (`ext`) | 注入标志 (`injected`) | 对应按键 |
|---|---|---|---|---|---|---|
| 1 | `WM_KEYDOWN` | `0x5B` | `0x05B` (`E0 5B`) | `1` | `0` | `VK_LWIN` |
| 2 | `WM_KEYDOWN` | `0xA0` | `0x02A` (`2A`) | `0` | `0` | `VK_LSHIFT` |
| 3 | `WM_KEYDOWN` | `0x86` | `0x06E` (`6E`) | `0` | `0` | `VK_F23` |
| 4–6 | `WM_KEYUP` | `0x86` → `0xA0` → `0x5B` | `0x06E` → `0x02A` → `0x05B` | `0, 0, 1` | `0` | 按逆序释放 |

`injected=0`（即 `KBDLLHOOKSTRUCT.flags` 的 `LLKHF_INJECTED` 位为 `0`）证实该三键组合完全由 ITE EC 在 PS/2 控制器层合成，操作系统将其视为真实的物理组合键输入。这也符合微软针对 Windows 11 AI PC 键盘制定的 `Win + Shift + F23` 硬件规范。

### 2.2 ACPI DSDT 与 WMI 带外控制路径

对 `analysis/dsdt.dsl` 与 `analysis/wmae.dsl` 的反编译分析揭示了配套的 ACPI/WMI 交互逻辑：

- **`WMIU` 设备（`PNP0C14`, `_UID "LSK20"`, DSDT L24143）**：
  - 绑定 GUID `CE6C0974-0407-4F50-88BA-4FC3B6559AD8`（`LENOVO_UTILITY_DATA`，ObjectId `"SK"` → 方法 `WMSK(Arg0, Arg1, Arg2)`），根据 EC 命名空间中的键盘布局与机型配置位（`LTKB`、`LTCC`、`PANT`、`AISF`）向系统服务报告特殊按键能力支持表。
  - 当 AI 键触发时，EC 更新 `LSKV` 并产生 `SCI`，DSDT 查询方法（L13027）执行 `LSKD = LSKV; Notify(WMIU, 0xD0)`，Windows WMI 通过 `_WED(0xD0)` 读取 `LSKD` 键值并通知 `FnHotkeyUtility.exe`。
- **`LENOVO_OTHER_METHOD` 接口（GUID `DC2A8805-3A8C-41BA-A6F7-092E0089CD3B`，ObjectId `"AE"` → 方法 `WMAE`）**：
  - 使用 `tools/parse_wmae.py` 对 `analysis/wmae.dsl`（1,607 行 ASL）及 `analysis/dsdt.dsl` 内嵌的压缩 Binary MOF（`WQDA` / `WQDD`，共解压出 **35 个官方 Lenovo WMI MOF 类定义**）进行全量解析后确认：`WMAE` 共暴露 `0x11`（`GetFeatureValue`）、`0x12`（`SetFeatureValue`）、`0x13`（`GetDataByCommand`）、`0x63`（`GetDataByPackage`）4 类命令及 **57 个 32 位功能 ID**（完整列表见 [`docs/ACPI_WMI_REFERENCE.md`](ACPI_WMI_REFERENCE.md)）。
  - **基于官方 BMOF 元数据的关键字段甄别**：
    - `0x000A0000`：向 `LSKD` 写入 `0x31`/`0x32` 并触发软件模拟 `WMIU 0xD0` 热键事件；而 `WMIU.WMSK` 的 `Arg1=2` (`SetFeature`) 在 `SMCN20WW` 中为空桩 `{}`。
    - `0x001A0000`（及 `WMAA 0x31..0x33`，关联 `If (PANT & 0x02) { WECM(0x7F, x); M010(0x4A, x) }`）：`WQDD` 官方 MOF 明确定义其为 **LCD 屏幕 Panel OverDrive（OD 过驱动响应加速）** 开关（驱动 SoC GPIO `0x4A` 至屏幕 TCON 并持久化至扩展 CMOS `0x7F`），**并非**早期阶段推测的 AI 键开关。
    - `0x00030000`（`EC0.FLBT`）：对应 **FlipToStart（开盖开机）**，而硬件 `FnLock` 由 `EC0.HKDB` bit 3（经 `VPC0.HALS`/`SALS`）控制；`AISF`（门控 `0x000E0200` `GFPB` 与 `0x000E0300` `GFPP`）则对应 **Legion AI Engine+** 动态功耗调度（`LENOVO_AI_CHIP_EVENT` `0xEC`）。
  - **结论**：由于带内 PS/2 和弦（路径 1）由 EC 键盘矩阵扫描例程在硬件层自主发射，任何 ACPI/WMI 接口均无法将内部键码 `0x68` 的 PS/2 输出替换为 `Right Ctrl` (`E0 1D`)。

---

## 三、EC 16×8 键盘扫描矩阵与查找表结构分析

通过扫描 `WinSMCN20WW.fd` 中非 UEFI Firmware Volume 间隙（`tools/fd_regions.py`、`tools/ec_extract.py`）并检索连续字母区扫描码特征（`QWE` = `10 11 12`、`ASD` = `1E 1F 20`、`ZXC` = `2C 2D 2E`，见 `tools/ec_analyze3.py`），在 `bank1` (`0x260000`) 与 `bank2` (`0x299000`) 中完整还原了键盘处理相关表结构。

### 3.1 EC 内部表结构地址映射

| 结构名称 | `bank1` 相对偏移 | `.fd` 文件绝对偏移 (`bank1` / `bank2`) | 规模与结构说明 |
|---|---|---|---|
| **EC 固件描述符** | `+0x00EB0` | `0x00260EB0` / `0x00299EB0` | `A5A5x3` 魔数头、版本串 `"ITE8380-EC-V1.43"` 及固定标记 `3C C3 A5 5A` |
| **Fn 组合键配置表群** | `+0x02AD2` 起 | `0x00262AD2` 起（多副本） | 每表 10 条 × **15 字节**定长记录，对应不同区域/键盘布局的 Fn 组合动作（`tools/fn_tables2.py`） |
| **AI 键状态 B 处理器** | `+0x0FF00` | `0x0026FF00` | 字表 `FF 00` 指向的事件处理例程 |
| **AI 键状态 A 处理器** | `+0x0FF2A` | `0x0026FF2A` | 字表 `FF 2A` 指向的和弦处理例程（与 `+0xFF00` 共享同一代码模板，仅修饰键常量不同） |
| **`FF` 特殊键描述符区** | `+0x21100 – 0x22FE4` | `0x00281100 – 0x00282FE4` | 形如 `[FF][key][00]...`（`key` 位于 `0x40..0x7F`）的扩展按键属性记录（`tools/ffrec_hunt.py`） |
| **16 位字查找表（3 套）** | `+0x277C0` / `+0x278E4` / `+0x27994` | `0x002877C0` / `0x002878E4` / `0x00287994` | 按内部键码索引 2 字节处理器/动作字；键 `0x68` 分别映射为 `FF 2A`、`FF 00`、`FF 40` |
| **16×8 硬件扫描矩阵表** | `+0x28FE5 – 0x29064` | `0x00288FE5` / `0x002C1FE5` | 128 字节（16 行 × 8 列）；**Row 4, Col 7**（`fd 0x0028900C` / `0x002C200C`）即为 AI 键 `0x68` |

### 3.2 处理器模板、微控制器架构与校验标记结论

1. **双状态处理器差分验证（`tools/handler_diff.py` & `tools/template_hunt.py`）**：
   字表中键 `0x68` 的两项核心入口 `0xFF2A`（状态 A）与 `0xFF00`（状态 B）差值恰好为 `0x2A`（`LShift` 扫描码）。将 `bank1+0xFF2A` 与 `bank1+0xFF00` 平移 `0x2A` 字节做逐字节比对后确认：两者均采用统一的事件处理字节码模板（前缀 `46 00 01 00 00 10 02 00 5A 18 10 ...`），仅局部立即数（如 `0x2C`/`0x2D`、`0x89`/`0x75`）随状态变化。
2. **微控制器指令集与地址空间还原（详见 [`docs/EC_ARCHITECTURE.md`](EC_ARCHITECTURE.md)）**：
   不同于采用 8051 核的 `IT85xx`/`IT55xx` 或采用 RISC-V (`RV32IMC`) 的 `IT8xxx2`，**ITE IT8380DX**（`IT83xx` 系列）搭载 **32 位 AndesCore™ N8 (`nds32` / AndeStar™ V3m)** RISC 处理器核（数据小端存储、指令大端取指，因此上文模板前缀 `46 00 01 00` 实为合法的 AndeStar V3m 指令 `sethi $r0, 0x00100` → 指向片内 64 KB SRAM 基址 `0x00100000`）。物理 `eFlash 0x00000000` 精确对应 `bank + 0x00E30`（`fd 0x00260E30`，起始处即为 26 项 NDS32 异常向量表，复位入口 `_start` 位于 `eFlash 0x03800` / `bank + 0x04630`）。此前 `tools/ec_riscv.py` 未能解码出指令，原因正是 `RV32` 与 `nds32` 大端取指编码不一致。
3. **描述符 `0x5AA5C33C` 校验和排查（`tools/checksum_hunt.py` & `tools/checksum_sweep.py`）**：
   针对描述符尾部字段 `3C C3 A5 5A`（小端 `0x5AA5C33C`），在 15 种不同起止范围上遍历测试了 5 种 CRC-32 参数变体（`zlib`、`BZIP2`、`MPEG-2`、`POSIX`、`JAMCRC`）、2 种 CRC-16（`CCITT`、`MODBUS`）及 8/16/32 位累加和与异或校验，均不匹配；进一步对比发现相邻 `ITE5508` 固件块描述符（`fd 0x00258EE8`）在同一偏移处同样存放完全相同的 `0x5AA5C33C`（`5A`/`A5` 与 `C3`/`3C` 均为按位取反互补字节对），证明该字段为 **ITE 描述符固定同步标记**，而非覆盖整个 Bank 的 CRC-32 值。

### 3.3 理论 10 字节 EC 候选补丁表

在不考虑平台安全刷写签名限制的纯离线固件分析层面，将 Copilot 键从 `0x68` 调整为候选普通扩展键码 `0x5A` 并停用 `0x68` 和弦分发入口共涉及 **10 个字节**（完整偏移记录见 `patches/ec_patch_offsets.md`）：

| `.fd` 文件偏移 | 所属区域 | 原始字节 | 候选修改值 | 作用说明 |
|---|---|---|---|---|
| `0x0028900C` | `bank1` 16×8 矩阵 (Row 4, Col 7) | `68` | `5A` | 将 AI 键内部键码替换为右 Ctrl 候选键码 |
| `0x002C200C` | `bank2` 16×8 矩阵同步副本 | `68` | `5A` | 保持主备 Bank 矩阵一致 |
| `0x00287876 – 0x00287877` | `bank1` 字表 A (`key 0x68`) | `FF 2A` | `00 00` | 停用状态 A 和弦分发入口 |
| `0x00287946 – 0x00287947` | `bank1` 字表 B (`key 0x68`) | `FF 00` | `00 00` | 停用状态 B 和弦分发入口 |
| `0x002879F2 – 0x002879F3` | `bank1` 字表 C (`key 0x68`) | `FF 40` | `00 00` | 停用布局 C 和弦分发入口 |
| `0x002C0876 – 0x002C0877` | `bank2` 字表 A 同步副本 | `FF 2A` | `00 00` | 保持主备 Bank 字表一致 |

> **工程提示**：如下节所述，由于量产主板启用了 Insyde Secure Flash 的 RSA-2048 固件签名校验，直接修改 `.fd` 镜像无法通过官方刷写通道写入硬件，上表仅作为 EC 固件数据结构的归档记录。

---

## 四、固件签名校验与更新接口分析

为评估固件级补丁在零售设备上的可刷写性，本研究对 `.fd` 镜像的数字签名结构、Insyde 官方更新工具 `H2OFFT-W.exe` 的策略机制以及 `H2OFFT64.sys` 内核驱动接口进行了系统分析与受控验证。

### 4.1 PE Authenticode 摘要与 CMS RSA-2048 签名验证链

`WinSMCN20WW.fd` 本质上采用了带数字签名的 PE 封装格式（`tools/cms_digest.py`、`tools/rsa_keys.py`）：

1. **Authenticode 哈希算法还原与核验**：
   按照标准 PE Authenticode 规范，排除 PE Optional Header 中的 4 字节 `CheckSum` 字段与 8 字节 Certificate Table 数据目录项、并截除尾部证书区后计算 SHA-256，所得摘要与证书区内 `SPC_INDIRECT_DATA` 记录的值精确一致：
   `633d25d1affa88d439f78e24b6dff177b89c1a1354217ce9be974d86eac41de3`
2. **CMS / PKCS#7 数字签名保护边界**：
   在文件偏移 `0x021F60C8` 处的 CMS `signedData`（OID `1.2.840.113549.1.7.2`）结构中，`SignerInfo.signedAttributes` 包含上述内容摘要（`messageDigest` OID 位于 `0x021F6519`，摘要值 `247ccc4ff36a83d4130567a00df6a0b5e7b242f2db618ed34abc8c917db4a0d2`），并由 **2048 位 RSA 私钥**对 `DER(signedAttributes)` 生成数字签名。
3. **固件内置公钥**：
   在 BIOS 镜像偏移 `0x011E7F8E`、`0x011E83F3` 与 `0x011E89B7` 处提取到 3 把内嵌的 **RSA-2048 公钥**（256 字节模数）。BIOS SMM 在刷写前会使用内置公钥完整校验 RSA-2048 签名：
   - 若仅修改 EC 字节而不更新摘要，固件摘要比对立即失败（报告 `Checksum incorrect!` 或 `Invalid Firmware`）；
   - 若同步重算并修正镜像内的 SHA-256 摘要，则会破坏 `DER(signedAttributes)` 的 RSA-2048 签名有效性，在无 Lenovo 私钥重签名的情况下同样会被 BIOS 拒绝。

### 4.2 `H2OFFT-W.exe` 安全模式策略与 `UpdateEC` 强制覆写

刷写诊断日志 `H2OFFT.log` 揭示了平台状态与工具层面的双重约束：

```text
Platform [Secure]
BIOS Guard (PFAT) [NOT Support]
[UpdateEC] Flag=1 does not valid in secure flash mode, revised to 0
```

- 尽管平台报告不支持 Intel/AMD `BIOS Guard (PFAT)`，但主机运行于 **Insyde Secure Flash (`Platform [Secure]`)** 模式；
- 在 `Secure` 模式下，`H2OFFT-W.exe`（v6.7.3.0）程序内部硬编码了安全策略：即便外部配置文件或内嵌 `platform.ini` 显式设置 `UpdateEC=1`，工具也会在运行时强制将其重置为 `0`，禁止单独通过未签名的自定义配置刷写 EC 分区。

### 4.3 `H2OFFT64.sys` 驱动 IOCTL 接口与 IHISI SMI 协议分析

通过对 `H2OFFT64.sys` 进行 PE 静态解析与 Capstone x86-64 反汇编（`tools/drv_re.py`、`tools/drv_scan3.py`、`tools/drv_scan4.py`、`tools/disasm1.py`），梳理出其完整的 WDF 设备接口与 IHISI（Insyde H2O Internal System Interface）通信机制：

- **设备符号链接**：`\\.\{EC96C944-9351-4768-B44D-6720A449F849}`（生命周期与 `H2OFFT-W.exe` 进程绑定，仅在更新工具运行期间动态创建，退出后即卸载）。
- **IOCTL 分发表**：

| IOCTL 控制码 | 处理函数 VA | 接口功能说明 | 输入缓冲区格式 |
|---|---|---|---|
| `0x222280` | `0x21F0` | 标准 CMOS 读取（I/O 端口 `0x70` / `0x71`） | `[0]=offset, [1]=0` |
| `0x222284` | `0x2B0C` | 标准 CMOS 写入（I/O 端口 `0x70` / `0x71`） | `[0]=offset, [1]=value` |
| `0x222288` / `0x22229C` | `0x2278` | 扩展 CMOS 读取（I/O 端口 `0x72` / `0x73`） | `[0]=offset, [1]=0` |
| `0x22228C` | `0x2B98` | 扩展 CMOS 写入（I/O 端口 `0x72` / `0x73`） | `[0]=offset, [1]=value` |
| `0x222290` | `0x23BC` | PCI 配置空间读取 | 4 字节 PCI 地址编码 |
| `0x222298` | `0x2300` | 物理内存映射读写（限定地址 `>= 0xFE000000`，调用 `MmMapIoSpace`） | `[0..3]=phys_addr, [4..7]=size, [8..]=data` |
| `0x2222E4` / `E8` / `F0` | `0x2878` / `0x2B0C` / `0x2B98` | 辅助寄存器与端口访问接口 | 驱动内部辅助调用 |

- **IHISI SMI 触发机制（VA `0x1000`）**：
  驱动将上下文结构体中的 `EAX`（IHISI 功能码/返回值）、`EBX`、`ECX`、`EDX`（SMI 端口 `0xB2`）、`ESI`、`EDI` 装入对应寄存器后执行 `OUT DX, AL` 触发系统管理中断（SMI），由 BIOS SMM 处理程序读取共享缓冲区（UEFI 变量 `IhisiParamBuffer = 0xB8D81000`，GUID `92E59835-5F42-4E0B-9A84-47C7810EA806`，驱动侧映射窗口起始于 `0xFE000000`）。

### 4.4 受控固件更新验证实验汇总与硬件编程约束

在研究过程中共进行了 11 组受控验证实验，用以确认固件校验链路的完整性：

| 实验编号 | 测试配置 / 参数 | 验证结果 | 技术原因判定 |
|---|---|---|---|
| 1 | 修改字节的 `.fd` + 保留原始签名块 | 未通过 (`Checksum incorrect!`) | 内容变更导致 Authenticode SHA-256 摘要不匹配 |
| 2 | 修改字节的 `.fd` + 移除签名块 | 未通过 (`Invalid Firmware`) | 安全模式下拒绝无 CMS 签名的固件镜像 |
| 3 | 开启 `SkipSecureBootProtectionCheck` | 未通过 (`Invalid Firmware`) | `platform.ini` 标记无法跳过 SMM 侧 RSA 签名校验 |
| 4 | 开启 `SkipBootGuardVersionVerification` | 未通过 (`Invalid Firmware`) | 同上，SMM 独立验证 CMS 签名 |
| 5 | 命令行附加 `-mfg`（工厂模式参数） | 未通过 (`Invalid Firmware`) | 未持有合法签名的镜像仍被 SMM 拦截 |
| 6 | 修改内嵌 `platform.ini`（含 `UpdateEC=1`） | 未通过 (`Invalid Firmware`) | `H2OFFT-W.exe` 在 `Secure` 模式下强制将 `UpdateEC` 置 `0` 且校验签名 |
| 7 | 命令行 `-ecupdate:FILE` | 参数拒绝 (`Invalid parameters`) | 当前版本工具/平台策略禁用独立 EC 文件参数 |
| 8 | 命令行 `-ec` | 参数拒绝 (`Invalid parameters`) | 同上 |
| 9 | 命令行 `-ecp` | 无效 | 未触发 EC 分区写入 |
| 10 | 经 `IOCTL 0x222298` 探测 IHISI SMI 接口 | SMI 响应，未执行写入 | SMM 侧对 IHISI 会话令牌及缓冲区协议格式有严格校验 |
| 11 | **原始未修改 `.fd` 镜像（基线对照）** | **正常通过刷写** | 原厂 RSA-2048 签名完整有效，确认工具链与硬件状态正常 |

> **硬件外部编程器约束说明**：与传统外挂 SOP-8 SPI NOR Flash 的架构不同，**ITE IT8380DX** 的 176 KB×2 固件存储在**芯片内部集成 Flash** 中，常规 `CH341A` SPI 编程夹**无法**直接读写该 EC，必须拆机并通过键盘排线（FPC）接口配合支持 ITE eSPI/SMBus 专用协议的维修级编程器（如 Vertyanov / SVOD）操作，且一旦 EC 内部固件损坏将导致整机无法上电触发（No-Power Brick）。因此，在零售设备上采用 Windows 软件层重映射是最安全、可靠的工程方案。

---

## 五、Windows 平台实用重映射方案对比与配置指南

得益于 EC 发出的 `Win + Shift + F23` 是标准的非注入硬件扫描码和弦，Windows 输入子系统可以在应用层消费该快捷键之前将其干净地转换为 `Right Ctrl` (`VK_RCONTROL`)。

### 5.1 四种软件/系统层方案对比

| 方案 | 长按修饰键支持（如 `RCtrl+C` / 拖拽选择） | 响应延迟与兼容性 | 生效范围 | 适用推荐度 |
|---|---|---|---|---|
| **1. Kanata 状态机方案 (`remap/kanata.kbd`)** | **完美支持**（20 ms `defchordsv2` + `@f23_rctl` 回退，原生兼容预先按住 `LShift` 的 `Ctrl+Shift` 组合键） | 极佳；可选 `winIOv2`/`llhook` 或 `wintercept` 驱动后端 | 登录会话（配合计划任务支持高权限窗口；`wintercept` 支持游戏 RawInput） | **高阶无损首选** |
| **2. AutoHotkey v2 增强版 (`remap/copilot_rctrl_v2.ahk`)** | **完美支持**（修复早期 `patches/copilot_to_rctrl.ahk` 无条件释放物理 `LShift` 导致 `Ctrl+Shift+T/Esc` 失效的缺陷，并消除开始菜单闪烁） | 极佳，单脚本零依赖，非阻塞防连发 + 退出自动防卡键 | 登录会话（配合 `remap/register_startup_task.ps1` 支持管理员窗口） | **轻量脚本首选** |
| **3. PowerToys Keyboard Manager** | 完整支持日常修饰键，但在高权限窗口（未开管理员模式时）或部分 RawInput 场景受限 | 极佳，图形化配置简单 | Windows 登录后用户会话 | **免脚本图形化方案** |
| **4. Lenovo 官方自定义按键 (`FnHotkeyUtility`)** | 仅适合触发单次快捷动作或启动程序，不适合作为持续按住的 `Ctrl` 修饰键 | 官方原生集成（Legion Space / Vantage） | Windows 登录后用户会话 | 仅适合宏/启动应用 |
| **5. 注册表 `Scancode Map`** | **不适用**（无法消除前置的 `LWin` 与 `LShift`） | 内核 `kbdclass` 层无状态单码替换 | 系统全局（含登录界面） | **不可用于三键和弦** |

### 5.2 为什么注册表 `Scancode Map` 无法单独重映射 Copilot 键？

Windows 注册表 `HKLM\SYSTEM\CurrentControlSet\Control\Keyboard Layout\Scancode Map` 在内核 `kbdclass.sys` 层执行的是**无状态的单扫描码一对一替换**。由于物理按下 Copilot 键时 EC 依次发出了 `E0 5B` (`LWin`)、`2A` (`LShift`) 和 `6E` (`F23`) 三个独立扫描码：
- 若在 `Scancode Map` 中仅将 `0x6E` (`F23`) 映射为 `E0 1D` (`Right Ctrl`)，前两个硬件按下事件 `LWin` 与 `LShift` 仍会原样生效，最终系统收到的是 **`Win + Shift + Right Ctrl`** 而非纯净的 `Right Ctrl`；
- 若在 `Scancode Map` 中屏蔽 `LWin` 或 `LShift`，则会连带破坏键盘左侧真实的物理 `Win` 键和左 `Shift` 键。

因此，正确处理 Copilot 键必须使用支持**多键和弦消解（Chord Suppression）**的钩子层工具（PowerToys KBM 或 AutoHotkey v2）。

### 5.3 推荐配置步骤

#### 方案 A：Microsoft PowerToys Keyboard Manager（推荐）
1. 安装并打开 **Microsoft PowerToys**，进入 **Keyboard Manager（键盘管理器）** 并启用该模块。
2. 点击 **Remap a shortcut（重映射快捷键）** → **Add shortcut remapping**。
3. **Shortcut（原快捷键）**：点击录入框并按下物理 **Copilot 键**，界面将自动识别为 `Win + Shift + F23`（底层虚拟键规则表示为 `91;160;134`）。
4. **To（映射目标）**：在下拉框中选择 **`Ctrl (Right)`**（虚拟键码 `163` / `VK_RCONTROL`），点击 **OK** 保存即可立即生效。
5. **边界说明**：用户态低级钩子在 Windows 登录界面（`Winlogon` 安全桌面）及 UEFI BIOS Setup 内不加载；进入桌面会话后对所有常规窗口与终端完全生效（若需对以管理员权限运行的窗口生效，请在 PowerToys 常规设置中开启 **Always run as administrator**）。

#### 方案 B：Kanata 或增强版 AutoHotkey v2（详见 [`remap/README.md`](../remap/README.md)）
针对早期 14 行验证脚本 `patches/copilot_to_rctrl.ahk` 在预先按住物理 `LShift` 时（EC 走状态处理器 `0xFF00` 发送 `LWin + F23`）误把物理 `LShift` 释放、导致 `Ctrl + Shift + T` / `Ctrl + Shift + Esc` 失效的问题，本仓库在 [`remap/`](../remap/) 目录提供了生产级升级方案：

- **Kanata 配置**：[`remap/kanata.kbd`](../remap/kanata.kbd)（20 ms 超窄和弦窗口吞掉 `LWin`/`LShift` + `@f23_rctl` 状态 B 兜底，彻底无开始菜单闪烁）
- **AutoHotkey v2 增强版**：[`remap/copilot_rctrl_v2.ahk`](../remap/copilot_rctrl_v2.ahk)（`35 ms` 时间窗判定物理 `LShift`、`#MenuMaskKey vkE8` 抑制开始菜单、非阻塞重复抑制与 `OnExit` 防卡键）
- **高权限开机自启注册工具**：[`remap/register_startup_task.ps1`](../remap/register_startup_task.ps1)（支持 `-Tool Kanata|AutoHotkey`、`-WhatIf` 预览与 `-Uninstall`，解决管理员窗口 UIPI 隔离）

- **冲突提示**：启用 Kanata 或 AutoHotkey 脚本前，请先在 PowerToys Keyboard Manager 中停用 `Win + Shift + F23 → Right Ctrl` 规则，并在 Legion Space / Vantage 中关闭 AI 键启动快捷动作，避免多重钩子叠加处理。

---

## 六、仓库目录结构与参考索引

- [`README.md`](../README.md)：英文项目主文档与核心发现速览
- [`docs/EC_ARCHITECTURE.md`](EC_ARCHITECTURE.md)：ITE `IT8380DX` (`AndesCore™ N8` / `nds32`) 微控制器架构、`eFlash` 地址映射及 16×8 键盘矩阵/字表深度解析
- [`docs/ACPI_WMI_REFERENCE.md`](ACPI_WMI_REFERENCE.md)：ACPI DSDT / `WMAE` 57 项功能 ID 与内嵌 BMOF 35 个 Lenovo WMI 类完整参考手册
- [`remap/README.md`](../remap/README.md)：Kanata 与增强版 AutoHotkey v2 无损重映射配置套件及方案对比指南
- [`tools/README.md`](../tools/README.md)：`tools/` 目录下全部 **33 个 Python 分析与验证脚本** 的分类说明、输入依赖及迭代演进关系
- `analysis/`：从 `WinSMCN20WW.fd` 提取的静态分析产物
  - [`analysis/dsdt.dsl`](../analysis/dsdt.dsl)：完整反编译的 ACPI DSDT ASL 源码
  - [`analysis/wmae.dsl`](../analysis/wmae.dsl)：`LENOVO_OTHER_METHOD` (`WMAE`) 1,607 行方法定义
  - [`analysis/index.json`](../analysis/index.json)：UEFI Firmware Volume 解包提取的 763 个 FFS 模块索引
- `patches/`：重映射配置与离线偏移记录
  - [`patches/copilot_to_rctrl.ahk`](../patches/copilot_to_rctrl.ahk)：AutoHotkey v2 Copilot 键转右 Ctrl 脚本
  - [`patches/ec_patch_offsets.md`](../patches/ec_patch_offsets.md)：EC 扫描矩阵与字表 10 字节离线候选补丁偏移文档
