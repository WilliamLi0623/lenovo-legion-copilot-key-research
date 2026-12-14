# Copilot Key → Right Ctrl Remapping Guide / Copilot 键映射右 Ctrl 完整指南

**[English Guide](#english-guide) | [简体中文指南](#中文指南)**

Directory contents / 目录文件说明:

| File / 文件 | Purpose / 用途 |
|---|---|
| `kanata.kbd` | Kanata configuration (`defchordsv2` + pre-held `LShift` fallback) converting `LWin + LShift + F23` → `RCtrl` / Kanata 低延迟配置文件 |
| `copilot_rctrl_v2.ahk` | Improved AutoHotkey v2 script preserving intentional `LShift`, masking Start Menu (`vkE8`), and suppressing `F23` key-repeats / 改进版 AutoHotkey v2 脚本 |
| `register_startup_task.ps1` | Opt-in PowerShell helper to register/remove an At-Logon `RunLevel Highest` Scheduled Task (`-WhatIf` & `-Uninstall` supported) / 可选的管理员登录自启计划任务脚本 |

---

<a id="english-guide"></a>

## English Guide

### 1. Hardware Background (Lenovo Legion Pro 7 16AFR10H)

On the **Lenovo Legion Pro 7 16AFR10H** (EC: ITE IT8380DX V1.43, BIOS: SMCN20WW), the physical Copilot key (matrix row 4, col 7, internal code `0x68`) is hardcoded in EC firmware to emit a PS/2 keyboard chord rather than a dedicated single scancode:

- **Standard press (`LShift` not held, EC handler `0xFF2A`)**: emits `Left Win (E0 5B)` + `Left Shift (2A)` + `F23 (6E)` within `< 5 ms` (`injected = 0`).
- **Pre-held `LShift` + Copilot (EC handler `0xFF00`)**: omits redundant `0x2A` and emits `Left Win (E0 5B)` + `F23 (6E)` while keeping physical `Left Shift` asserted.
- Because Lenovo Secure Flash enforces RSA-2048 signature verification and locks out unsigned EC updates, OS/driver-level interception is the safest, zero-brick-risk way to convert the Copilot key into a true **Right Ctrl (`RCtrl`)**.

#### Why the Basic 14-Line `*F23::` Script (`patches\copilot_to_rctrl.ahk`) Falls Short

1. **Breaks `Ctrl + Shift` combos**: Unconditionally sending `{LShift up}` whenever `F23` arrives wipes out your physical `Left Shift` state if you were holding `LShift` intentionally (breaking `Ctrl + Shift + Esc`, `Ctrl + Shift + T`, `Ctrl + Shift + Arrow`, etc.), and omitting `{Blind}` causes AutoHotkey to manipulate modifier states behind your back.
2. **Start Menu leaks & thread blocking**: Relying on AutoHotkey's default `Ctrl` menu mask key without `#MenuMaskKey vkE8` and blocking inside `KeyWait("F23")` can leak Start Menu activations on rapid solo taps or interfere with modifier tracking during typematic `F23` repeats.
3. **Elevated windows & RawInput**: Standard user-mode hooks running at Medium integrity are blocked by Windows UIPI inside Administrator windows (elevated PowerShell, Task Manager, Registry Editor) and sit above kernel `kbdclass` (affecting some RawInput/DirectInput games).

---

### 2. Backend Comparison Matrix

| Dimension | PowerToys Keyboard Manager | AutoHotkey v2 (`copilot_rctrl_v2.ahk`) | Kanata (`winIOv2` / `llhook`) | Kanata (`wintercept` / Interception) |
|---|---|---|---|---|
| **Interception Layer** | User-mode `WH_KEYBOARD_LL` hook | User-mode `WH_KEYBOARD_LL` hook | User-mode `WH_KEYBOARD_LL` + `SendInput` | Kernel upper filter driver (`interception.sys` below Win32 hooks) |
| **Transient `LWin`/`LShift` Leak** | Brief `LWin` + `LShift` down reaches hook chain before cancellation | Brief `< 5 ms` `LWin` down masked cleanly via `vkE8` | **Zero leak** — `defchordsv2` buffers the 20 ms chord before OS sees `LWin`/`LShift` | **Zero leak** at kernel filter level before Windows/apps see any key |
| **`Ctrl + Shift` Chord Accuracy** | Good for `Copilot + Shift`; occasional edge glitches on rapid rolls | **Excellent** — preserves pre-held `LShift` (> 35 ms) AND allows `Copilot → LShift → Key` & `RShift` | **Very Good** — `LShift → Copilot + Key` and `Copilot → RShift + Key` work cleanly (`Copilot → LShift` should press `LShift` first) | **Very Good** — same chord engine as Kanata `winIOv2`, enforced at kernel driver level |
| **Elevated / Admin Windows** | Works when PowerToys runs as Administrator | Works when launched as Admin (e.g. via `register_startup_task.ps1`) | Works when launched as Admin (e.g. via `register_startup_task.ps1`) | **Works natively** across standard & elevated apps (still run task at logon) |
| **UAC Prompt (Secure Desktop)** | ❌ Blocked on `Winlogon` Secure Desktop | ❌ Blocked on Secure Desktop | ❌ Blocked on Secure Desktop | ⚠️ Input reaches kernel filter, though user-mode `kanata.exe` scheduling may pause briefly depending on policy |
| **Games / RawInput / DirectInput** | ⚠️ `SendInput` works in most Win32 games; RawInput sees brief chord keys | ⚠️ `SendInput` works in most games; RawInput apps still see raw hardware `Win+Shift+F23` | ⚠️ `SendInput` works in most games; true RawInput reads unbuffered device input | ✅ **Best for RawInput/DirectInput** — translates scancodes inside kernel input stack (`⚠️` Note: some kernel anti-cheats such as Vanguard / FACEIT block `interception.sys`) |
| **Lock Screen (`Win + L`) / Pre-Logon** | ❌ Inactive on `Winlogon` desktop | ❌ Inactive on `Winlogon` desktop | ❌ Inactive on `Winlogon` desktop | ⚠️ Kernel filter remains attached while process runs, but should not be relied upon pre-logon |
| **Extra Driver Required?** | No (heavy background suite) | No (single ~2 MB runtime) | **No** (single portable `.exe`) | **Yes** (`interception.sys` + reboot; max 10 keyboard devices limit) |

#### Which One Should You Choose?

- **Recommended daily driver (No kernel drivers, anti-cheat safe, zero `LWin` leak)**: **Kanata (`winIOv2`)** with `kanata.kbd` + `register_startup_task.ps1`.
- **Best if you frequently press `Copilot` *before* `Left Shift` (`Copilot → LShift → T`) and already use AHK**: **AutoHotkey v2 (`copilot_rctrl_v2.ahk`)** + `register_startup_task.ps1`.
- **Best for offline games using strict RawInput / DirectInput**: **Kanata (`wintercept`)** with the Interception driver (avoid if you play competitive games with Vanguard / FACEIT anti-cheat).

---

### 3. Step-by-Step Setup Instructions

#### Step 0: Disable Conflicting Remappers (Important!)

Never run two Copilot-key remappers at the same time:
1. **PowerToys**: Open **PowerToys → Keyboard Manager → Remap a shortcut**, and delete or disable any `Win + Shift + F23 → Right Ctrl` rule.
2. **Lenovo Hotkeys / Vantage**: Because the EC also emits an ACPI WMI event (`Notify(WMIU, 0xD0)` handled by `FnHotkeyUtility.exe`), open **Lenovo Vantage / Lenovo Hotkeys** and set any custom AI / Copilot key launch action to **Disabled / Default** if Lenovo software pops up an overlay.

---

#### Option A: Kanata (`kanata.kbd`) — Recommended

1. **Download Kanata**:
   - Go to [jtroo/kanata Releases](https://github.com/jtroo/kanata/releases) and download `windows-binaries-x64.zip`.
   - Extract the archive to a permanent folder, e.g., `C:\Tools\kanata\`.
   - Binary guide inside the archive:
     - `kanata_windows_gui_winIOv2_x64.exe` — **Recommended**: silent background mode (no console window), no kernel driver needed.
     - `kanata_windows_tty_winIOv2_x64.exe` — Console mode for interactive testing and `--check` validation.
     - `kanata_windows_gui_wintercept_x64.exe` — Background mode using the Interception kernel driver (only after installing [Interception](https://github.com/oblitum/Interception) via `install-interception.exe /install` as Admin + rebooting).
2. **Validate configuration syntax**:
   ```powershell
   C:\Tools\kanata\kanata_windows_tty_winIOv2_x64.exe --check --cfg .\kanata.kbd
   ```
3. **Test interactively first** (press `Ctrl+C` in the terminal or close the window to stop):
   ```powershell
   C:\Tools\kanata\kanata_windows_tty_winIOv2_x64.exe --cfg .\kanata.kbd
   ```
4. **Register elevated startup at logon** (optional, enables remapping inside Administrator windows — see [Section 4](#en-startup-task)).

---

#### Option B: AutoHotkey v2 (`copilot_rctrl_v2.ahk`)

1. **Install AutoHotkey v2**:
   - Download and install from [autohotkey.com](https://www.autohotkey.com/) (or via `winget install AutoHotkey.AutoHotkey`).
2. **Test the script**:
   - Double-click `copilot_rctrl_v2.ahk` (or run `& "C:\Program Files\AutoHotkey\v2\AutoHotkey64.exe" .\copilot_rctrl_v2.ahk`).
3. **Register elevated startup at logon** (optional — see [Section 4](#en-startup-task)).

---

<a id="en-startup-task"></a>

### 4. Registering Elevated At-Logon Startup (`register_startup_task.ps1`)

To make `RCtrl` work seamlessly inside Administrator terminals, Task Manager, and other elevated apps without a UAC prompt at every boot, run `register_startup_task.ps1` **manually from an Administrator PowerShell prompt**:

```powershell
# 1. Dry-run preview first (-WhatIf makes zero changes to your system):
.\register_startup_task.ps1 -Tool Kanata -ExecutablePath "C:\Tools\kanata\kanata_windows_gui_winIOv2_x64.exe" -WhatIf

# 2a. Register & start Kanata at logon with Highest privileges:
.\register_startup_task.ps1 -Tool Kanata -ExecutablePath "C:\Tools\kanata\kanata_windows_gui_winIOv2_x64.exe" -StartNow

# 2b. OR register & start AutoHotkey v2 instead (auto-detects AutoHotkey64.exe):
.\register_startup_task.ps1 -Tool AutoHotkey -StartNow

# 3. Uninstall / remove the Scheduled Task at any time:
.\register_startup_task.ps1 -Tool Kanata -Uninstall
.\register_startup_task.ps1 -Tool AutoHotkey -Uninstall
```

> **Laptop Power Note**: `register_startup_task.ps1` explicitly enables `AllowStartIfOnBatteries`, `DontStopIfGoingOnBatteries`, and `ExecutionTimeLimit = 0` (unlimited) so Windows Task Scheduler never kills your `Right Ctrl` remap when unplugging AC power or after 72 hours of uptime.

---

### 5. Verification Checklist

After starting either Kanata or AutoHotkey v2, verify these 5 cases:

1. **Basic modifier hold**: `Copilot + C` / `Copilot + V` copies and pastes text cleanly.
2. **Solo tap test**: Tap and release `Copilot` alone — neither Windows Copilot nor the Start Menu pops up.
3. **`Ctrl + Shift` combo**: Hold physical `Left Shift`, then press `Copilot + T` (reopens closed browser tab) or `Copilot + Esc` (opens Task Manager).
4. **Normal `LWin` & `LShift` shortcuts**: `LWin + D` (show desktop), `LWin + LShift + S` (Snipping Tool), and `LShift + Click` work without noticeable lag.
5. **Elevated window test**: Open an **Administrator PowerShell** window or **Task Manager** and confirm `Copilot + C` works inside it (requires `register_startup_task.ps1` or launching the tool as Admin).

---

<a id="中文指南"></a>

## 简体中文指南

### 1. 硬件背景（联想拯救者 Legion Pro 7 16AFR10H）

在 **Lenovo Legion Pro 7 16AFR10H**（EC：ITE IT8380DX V1.43，BIOS：SMCN20WW）上，物理 Copilot 键（键盘矩阵第 4 行第 7 列，内部键码 `0x68`）并非发送单一按键扫描码，而是由 EC 固件直接在硬件层合成 PS/2 组合键序列（`< 5 ms` 极速发出，`injected = 0`）：

- **常规按下（未预先按住左 Shift，EC 状态处理器 `0xFF2A`）**：依次发出 `Left Win (E0 5B)` + `Left Shift (2A)` + `F23 (6E)`。
- **预先按住左 Shift 再按 Copilot（EC 状态处理器 `0xFF00`）**：EC 省略重复的 `0x2A`，仅发出 `Left Win (E0 5B)` + `F23 (6E)`，同时保持物理 `Left Shift` 按下状态。
- 由于联想 Secure Flash 强制校验 RSA-2048 签名且锁死未签名 EC 刷写，在系统/驱动层拦截并转换为**右 Ctrl (`RCtrl`)** 是零变砖风险的最佳工程方案。

#### 为什么旧版 14 行脚本（`patches\copilot_to_rctrl.ahk`）存在缺陷？

1. **破坏 `Ctrl + Shift` 组合键**：旧脚本只要收到 `F23` 就无条件发送 `{LShift up}` 且未使用 `{Blind}`。当你故意先按住物理 `Left Shift` 想按 `Ctrl + Shift + Esc`（任务管理器）或 `Ctrl + Shift + T`（恢复标签页）时，你的 `LShift` 会被脚本强行抬起导致快捷键失效。
2. **开始菜单误触发与线程阻塞**：未设置 `#MenuMaskKey vkE8` 且使用 `KeyWait("F23")` 阻塞热键线程，在单点 Copilot 键或长按触发 PS/2 `F23` 自动连发（Typematic Repeat）时容易出现修饰键串扰或弹出开始菜单。
3. **管理员窗口与游戏 RawInput 局限**：普通用户权限（Medium Integrity）钩子受 Windows UIPI 隔离限制，在管理员终端、任务管理器、注册表编辑器中完全失效；同时用户态钩子位于 `kbdclass` 之上，对直接读取原始设备的 RawInput 游戏覆盖不如底层方案。

---

### 2. 四种重映射方案全方位对比

| 对比维度 | PowerToys Keyboard Manager | AutoHotkey v2 (`copilot_rctrl_v2.ahk`) | Kanata (`winIOv2` / `llhook`) | Kanata (`wintercept` / Interception 驱动) |
|---|---|---|---|---|
| **拦截层级** | 用户态 `WH_KEYBOARD_LL` 钩子 | 用户态 `WH_KEYBOARD_LL` 钩子 | 用户态 `WH_KEYBOARD_LL` + `SendInput` | 内核态键盘过滤驱动（`interception.sys`，位于 Win32 钩子之下） |
| **瞬态 `LWin`/`LShift` 泄漏** | 取消前会有极短暂 `LWin`+`LShift` 进入钩子链 | 极短 `< 5 ms` `LWin` 被 `vkE8` 干净屏蔽，不弹开始菜单 | **零泄漏** — `defchordsv2` 在 20 ms 窗口内缓冲并吞掉原始三键，系统完全看不到 `LWin`/`LShift` | **内核级零泄漏** — 在进入 Win32 子系统前即完成扫描码替换 |
| **`Ctrl + Shift` 组合键准确度** | 较好，快速滚键偶有修饰键残留 | **极佳** — 通过 35 ms 时间戳窗口精准保留预按住的 `LShift`，且同时支持 `LShift → Copilot` 与 `Copilot → LShift` 两种按键顺序 | **优秀** — 完美支持 `先按住 LShift → 再按 Copilot + 键` 以及任意顺序 `Copilot + RShift`（若配左 Shift 建议先按 `LShift`） | **优秀** — 与 Kanata `winIOv2` 共享同一套和弦状态机，并在内核层生效 |
| **管理员 / 提权窗口** | PowerToys 以管理员运行时生效 | 以管理员身份启动时生效（推荐用 `register_startup_task.ps1`） | 以管理员身份启动时生效（推荐用 `register_startup_task.ps1`） | **原生生效**（仍建议配合计划任务开机自启） |
| **UAC 弹窗（安全桌面）** | ❌ 在 `Winlogon` 安全桌面上失效 | ❌ 在安全桌面上失效 | ❌ 在安全桌面上失效 | ⚠️ 内核过滤仍在底层，但用户态进程可能受安全桌面切换影响 |
| **游戏 / RawInput / DirectInput** | ⚠️ 普通游戏可用；纯 RawInput 仍能读到原始 `Win+Shift+F23` | ⚠️ `SendInput` 兼容绝大多数游戏；纯 RawInput 仍能读到硬件原始三键 | ⚠️ 同左，`SendInput` 无法欺骗直接读 HID/键盘设备的 RawInput | ✅ **RawInput / DirectInput 表现最佳** — 在内核输入栈改写按键（`⚠️` 注意：Vanguard / FACEIT 等内核反作弊可能会拦截或拒载 `interception.sys`） |
| **锁屏界面 (`Win + L`) / 登录前** | ❌ `Winlogon` 锁屏桌面下不生效 | ❌ 锁屏桌面下不生效 | ❌ 锁屏桌面下不生效 | ⚠️ 登录前进程未启动时不生效；锁屏时不依赖组合键 |
| **是否需要安装内核驱动？** | 否（但后台常驻组件较重） | 否（单进程极轻量） | **否**（单文件绿色 `.exe`） | **是**（需安装 `interception.sys` 并重启；驱动有最多 10 个键盘设备上限） |

#### 选型建议

- **主力推荐（免装驱动、不触发游戏反作弊、零 `LWin` 信号泄漏）**：**Kanata (`winIOv2`)** + `kanata.kbd` + `register_startup_task.ps1`。
- **如果你习惯“先按住 Copilot 再去按左 Shift”（`Copilot → LShift → T`）或已经是 AHK 用户**：**AutoHotkey v2 (`copilot_rctrl_v2.ahk`)** + `register_startup_task.ps1`。
- **如果你玩重度依赖底层 RawInput / DirectInput 的单机游戏**：**Kanata (`wintercept`)**（若玩无畏契约 Valorant / CS2 FACEIT 等带严格内核反作弊的竞技游戏，请勿安装 Interception 驱动，改用 `winIOv2` 或 AHK v2）。

---

### 3. 分步安装与配置教程

#### 第 0 步：停用冲突规则（必做！）

切勿同时开启多个 Copilot 键重映射工具，否则会发生双重转换：
1. **PowerToys**：打开 **PowerToys → 键盘管理器 (Keyboard Manager) → 重映射快捷键**，删除或禁用 `Win + Shift + F23 → Right Ctrl` 规则。
2. **联想热键 / Lenovo Vantage**：由于 EC 按下 Copilot 时还会同时发送 ACPI WMI 事件（`Notify(WMIU, 0xD0)`，由 `FnHotkeyUtility.exe` 监听），如果按下后仍会弹出联想小天/AI 助手，请在 **Lenovo Hotkeys / 联想电脑管家 / Vantage** 中将 AI 键自定义动作设为关闭或默认。

---

#### 方案 A：使用 Kanata（`kanata.kbd`，推荐）

1. **下载 Kanata**：
   - 前往 [jtroo/kanata Releases](https://github.com/jtroo/kanata/releases) 下载 `windows-binaries-x64.zip`。
   - 解压到固定目录，例如 `C:\Tools\kanata\`。
   - 压缩包内可执行文件说明：
     - `kanata_windows_gui_winIOv2_x64.exe` — **日常首选**：后台静默运行（无黑框窗口）、免装任何内核驱动。
     - `kanata_windows_tty_winIOv2_x64.exe` — 终端调试版：带命令行日志输出，适合首次测试与 `--check` 语法检查。
     - `kanata_windows_gui_wintercept_x64.exe` — Interception 驱动后台版（需先以管理员执行 [Interception](https://github.com/oblitum/Interception) 的 `install-interception.exe /install` 并重启系统后方可使用）。
2. **检查配置文件语法**：
   ```powershell
   C:\Tools\kanata\kanata_windows_tty_winIOv2_x64.exe --check --cfg .\kanata.kbd
   ```
3. **前台试运行验证**（确认无误后在终端按 `Ctrl+C` 或关闭窗口即可退出）：
   ```powershell
   C:\Tools\kanata\kanata_windows_tty_winIOv2_x64.exe --cfg .\kanata.kbd
   ```
4. **注册开机最高权限自启**（可选，解决管理员窗口内失效问题 — 见[第 4 节](#zh-startup-task)）。

---

#### 方案 B：使用 AutoHotkey v2（`copilot_rctrl_v2.ahk`）

1. **安装 AutoHotkey v2**：
   - 从 [autohotkey.com](https://www.autohotkey.com/) 下载安装 v2.0+（或执行 `winget install AutoHotkey.AutoHotkey`）。
2. **直接试运行**：
   - 双击 `copilot_rctrl_v2.ahk`（或运行 `& "C:\Program Files\AutoHotkey\v2\AutoHotkey64.exe" .\copilot_rctrl_v2.ahk`）。
3. **注册开机最高权限自启**（可选 — 见[第 4 节](#zh-startup-task)）。

---

<a id="zh-startup-task"></a>

### 4. 注册管理员级开机自启计划任务（`register_startup_task.ps1`）

为了让重映射在**管理员 PowerShell、任务管理器、注册表编辑器**等高权限窗口中同样生效，同时避免每次开机弹出 UAC 确认框，请手动打开**管理员 PowerShell**，进入本 `remap` 目录后按需执行：

```powershell
# 1. 先用 -WhatIf 预览将要创建的任务配置（不会对系统做任何修改）：
.\register_startup_task.ps1 -Tool Kanata -ExecutablePath "C:\Tools\kanata\kanata_windows_gui_winIOv2_x64.exe" -WhatIf

# 2a. 注册并立即启动 Kanata 登录自启任务（最高权限 RunLevel Highest）：
.\register_startup_task.ps1 -Tool Kanata -ExecutablePath "C:\Tools\kanata\kanata_windows_gui_winIOv2_x64.exe" -StartNow

# 2b. 或者注册并立即启动 AutoHotkey v2（自动探测 AutoHotkey64.exe 路径）：
.\register_startup_task.ps1 -Tool AutoHotkey -StartNow

# 3. 随时卸载并停止计划任务：
.\register_startup_task.ps1 -Tool Kanata -Uninstall
.\register_startup_task.ps1 -Tool AutoHotkey -Uninstall
```

> **笔记本电源策略细节**：Windows 计划任务默认会在“使用电池供电时不启动 / 拔掉电源时强杀任务 / 运行满 72 小时自动终止”。`register_startup_task.ps1` 已显式配置 `AllowStartIfOnBatteries`、`DontStopIfGoingOnBatteries` 以及无时间上限（`ExecutionTimeLimit = 0`），拔掉充电器或长时间待机后右 Ctrl 绝不会失效。

---

### 5. 功能验收清单

启用 Kanata 或 AutoHotkey v2 后，建议依次测试以下 5 项：

1. **基础长按修饰**：按住 `Copilot` 再按 `C` / `V`，正常执行复制与粘贴。
2. **单点防误触**：单独轻按并松开 `Copilot` 键，不会弹出 Windows Copilot，也不会弹出开始菜单。
3. **`Ctrl + Shift` 组合键**：先按住物理 `Left Shift`，再按 `Copilot + T`（浏览器恢复刚关闭的标签页）或 `Copilot + Esc`（直接呼出任务管理器）。
4. **原生 `Win` / `Shift` 无感延迟**：测试 `LWin + D`（显示桌面）、`LWin + LShift + S`（系统截图）与 `LShift + 鼠标点击`，响应无延迟。
5. **管理员窗口测试**：打开**管理员 PowerShell** 或焦点停留在**任务管理器**窗口，测试 `Copilot + C` 等快捷键正常生效（需通过管理员权限或 `register_startup_task.ps1` 启动）。
