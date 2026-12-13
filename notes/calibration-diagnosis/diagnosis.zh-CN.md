# Discratcher 光驱「无法刻录/标定」诊断报告

- 时间：2026-12-13 14:30 (GMT+8)
- 机器：银氨络合物 / Windows（Intel USB 3.20 + USB4）
- 光驱：HL-DT-ST DVDRAM GUD0N REV 1.00，`USB\VID_13FD&PID_0840`（Initio 桥接）→ 直连 USB 3.0 根集线器
- 应用：Discratcher 0.3.9，安装于 `D:\Discratcher`
- 盘片：DVD+R，`MCC 004`，2,295,104 扇区，已 finalised，可用 0 字节

## 一句话结论

**刻录没坏，坏的是「测量」。** 盘上那张 `DISCPROBE_RANDOM` 就是 Discratcher 自己刻出来的校准镜像（`iso9660.rs:13` 常量）。真正的死因是：**Initio USB 桥接芯片吞掉 FUA 位、且拒绝关闭读缓存，而 Windows 后端硬编码“FUA 一定有效”**，于是标定的计时全部落在缓存上，18 次全部判“转速不稳定”。

## 证据链

### 1. 18 次标定，同一种死法
`%APPDATA%\dev.popcornboom.discratcher\calibrations.json`：

| 字段 | 值 |
| --- | --- |
| status | `failed` ×18 |
| message | 「光驱转速一直不稳定，无法标定。请重试，或换一台光驱。」 |
| rungsMeasured | **0**（一根阶梯都没测到） |
| points | `[]` |
| reads / rungs | 24–40 / 36–72 |
| durationSeconds | 13.9 – 21.5 s |
| mediaId | `MCC 004` |
| driveModel | `HL-DT-ST DVDRAM GUD0N 1.00` |

失败点唯一：`calib/ladder.rs:251` 的 `s.settle(reference)?` —— 连“等转速稳”这一步都没迈过去。

判定尺度（`ladder.rs` 常量）：
- `SETTLE_READS = 16`、`SETTLE_ROUNDS = 30`
- `SETTLED_COHERENCE = 0.99`（相干度必须 > 0.99）
- `PERIOD_TOLERANCE = 2e-3`（连续两轮周期偏差 < 0.2%）

### 2. 现场实测（直连 SCSI 直通，Python/ctypes）

| 测试 | 结果 | 含义 |
| --- | --- | --- |
| `INQUIRY` | HL-DT-ST / DVDRAM GUD0N / 1.00 | 直通链路正常 |
| `GET CONFIGURATION` | profile `0x001B` = **DVD+R** | 一次性写介质 |
| `READ DISC INFORMATION` | status=2 **complete(finalised)** | 已封盘 |
| `READ CAPACITY` | 2,295,104 扇区 | 写满 |
| 读**新** LBA（首次） | **143 ms** | 真实寻道+等盘转 |
| 立刻**重读**同一 LBA | **1.7 ms** | 缓存直接返回 |
| 连读同一 LBA 间隔 | med **1.14 ms** | 约为 4x 一圈（11–26 ms）的 1/10 |
| 缓存模式页 | `DPOFUA=0  RCD=0  WCE=1` | FUA 未被启用 |
| `MODE SELECT` 置 DPOFUA / RCD | **全部拒绝** `05/26/00` | ILLEGAL REQUEST / INVALID FIELD |
| MMC 特性表 | 含 `DVD-R write`/`DVD+R write`/`DVD-RW write`/`CD-RW write` | 刻录能力完整 |

### 3. 代码层的假设缺口
- `drive/windows.rs:456` → `fn supports_fua(&self) -> bool { true }`（**硬编码**）
- `drive/linux.rs:91` → 同样 `true`
- `drive/macos.rs:170` → `matches!(self.t.as_ref(), Some(Transport::Scsi(_)))`，**USB 桥接时返回 false**，自动启用 `ladder.rs:122` 的 `far_lba` 冲刷兜底
- `windows.rs` 注释原话："SPTI carries FUA and SET CD SPEED, so a timed read is byte-for-byte the command macOS sends over IOKit." —— 假设在 Initio 桥前不成立

结论：同一硬件在 macOS 上大概率能跑（走兜底），在 Windows/Linux 上必挂。

## 为什么「刻录」也不成

- 这张 DVD+R 已封盘 + 0 字节可用，**DVD+R 不可擦写**（那是 DVD+RW）。
- Discratcher 的直刻 DAO 路径只服务「空白单层 DVD-R」（`windows.rs:824` 校验 `PROFILE_DVDR_SEQ` + `disc_status==0`）；DVD+R 走 IMAPI2，同样拒绝非空白盘。
- 因此**每刻一次要一张新盘**；标定（测量）本身不烧盘，所以 18 次只消耗了这一张。

## 出路（按代价排序）

1. **跳过标定**（零硬件成本）：应用 → 库 → 按盘内圈码搜 `MCC 004`，社区有 3 份现成标定：
   `issue-135`（百诗嫚 PR25014-P16）、`issue-101`（铼德）、`issue-78`（百诗嫚）。
   同盘码几何差异通常在可接受范围；先拿一张空白盘刻图看效果。
2. **换光驱**（最彻底）：用内置 SATA 5.25" 刻录机（绕开 USB 桥），或作者实测过的原生 USB 超薄 LG GUD1N。
3. **给上游提 issue**：建议把 `supports_fua()` 改成运行期探测（同一 LBA 连读两次，若间隔 ≪ 一圈则返回 false），回落到 `far_lba` 路径。附本报告数据即可。
4. **备盘**：买空白 **DVD-R**（走 DAO 直刻，作者实测 CMC MAG.AM3 最成熟）；空白 DVD+R 亦可（IMAPI2，实测 VR5F16-01294）。避开 CD-RW（明确不支持）与 DVD-RW（未验证）。

## 排除项

- 权限：句柄以 `GENERIC_READ|GENERIC_WRITE` 打开成功，`INQUIRY`/`READ DISC STRUCTURE` 均应答 → 不是“需要管理员”。
- 供电／拓扑：设备直连 USB 3.0 根集线器，无中间 Hub → 不是供电不足。
- 盘片识别：`MCC 004` 正常读出 → 不是脏盘/坏盘导致读不到。

## 复现脚本

- `D:\Temp\spti_probe.py`：INQUIRY / PROFILE / DISC INFO / CAPACITY / SET SPEED / FUA 计时
- `D:\Temp\spti_probe2.py`：缓存页读取、`MODE SELECT` 尝试、fresh vs repeat 对比
（纯 Python ctypes，不依赖 .NET/COM，无需管理员）
