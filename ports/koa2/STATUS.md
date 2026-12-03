# 当前执行状态

English: [STATUS.en.md](STATUS.en.md)。流程见 [device-runbook.md](device-runbook.md)，
路线见 [ROADMAP.md](ROADMAP.md)。

## 一句话

2026-11-21，实机暂存测试通过（sealed_plan_valid），模块成功加载并卸载。
布局、FDT 改写和复制表审计通过；尚未启动新内核。
2026-11-22 跳转标记的写入已接上模块（`K2S_MARK`），不是跳转，也没打开跳转。
主机 26 项 KOA2 测试通过、0 项失败。
2026-11-23 读标记的脚本改用 `tr` 取文本并要求读取自证成功：原来用 `strings`，
这台机器没有该 applet 的证据，缺失时会误报成 `marker_absent`。
旧版套件和当时的操作单存档在[资料目录](materials/2026-11-23/README.md)。

2026-11-23 实机确认标记能跨正常重启；2026-11-24 原厂休眠验证通过（`stock_sleep_touch_observed`），USB 单项重载恢复读盘。同日完成回退与早期日志审计、实验内核 printk 缓冲 D-cache 回写、QEMU 双核 SELinux `policy30` enforcing + 多 context Binder 联测、统一 Android 4.1 内核完整构建、安全第一版 EPDC 辅助层（`epdc-v1`）ARM 编译与 `device/amazon/koa2/` 硬件契约；2026-11-24 真机套件已扩展至 5 项测试（12 项 SHA256），见 [2026-11-24 操作单](materials/2026-11-24/README.md)。

2026-11-28 两次 STAGE F 都在跳转前失败，原厂内核都没被替换。第一次：`exec-jump.sh` 打开了空跑模块的 `/dev/koa2-handoff-exec` 而非 `koa2-handoff-jump`，已修。第二次进了模块，但 `bx` 进控制页触发故障——模块进蹦床时 MMU 还开着，而那段低端内存被原厂映射成不可执行（`PMD_SECT_XN`）。`jump-live.c` 现在跳转前先清掉该段 XN 位（用 `flush_pmd_entry`，不引入核对不了的符号），并补了主机测试 `koa2-jump-xn`、`koa2-exec-jump`、`koa2-jump-check`。

2026-11-28 第三次跳转（XN 修复后）首次成功进入蹦床：`exec-jump` 报告停在
`stage=exec_jump` 无错误返回，说明模块接受了跳转。约 70 秒后看门狗复位回原厂——
这是硬件 WDOG 的 60 秒超时加 ~10 秒开机时间，说明新内核**没有到达 `imx2_wdt_probe`**。
`/proc/printkbuf` 全是不可辨认的字节（`refused_buffer_unreadable`），标记也不在。

2026-11-29 重复跳转并做 post-mortem 诊断。发现三件事：
1. **DRAM 内容在 WDOG_B 硬件复位后不保留**——ramoops 物理区域（0x9bf00000）全是 0x55
   衰退模式，printk 缓冲区同样。recovery.md 第二节关于 PRSTRT 保留 DRAM 的假设在
   本设备不成立。
2. **SNVS LPGPR 被原厂内核在启动时清零**——写入 `0xDEAD0001` 后正常重启，读回 0。
3. **OCRAM 和 SNVS 的 I/O 地址无法通过 `/dev/mem` 读取**（`Bad address`），
   原厂内核限制了非 RAM 地址。用内核模块 `ioremap` 才能读。

综合诊断：跳转本身成功（模块无错误返回、XN 修复有效），但蹦床在走多页复制表时
失败。**根因已定位并修复**：`jump.S` 的 `.Llink` 把页尾哨兵设在 `page_start + 4092`
（`sub r10, r10, #4`），而 `copylist_build` 把 LINK 恰好写在 word 1023（偏移 4092）。
蹦床的 `bhs .Lpage_end_bad` 在读 LINK 之前就触发，所以多页复制表永远无法跟随链接。
修复：去掉 `sub r10, r10, #4`，让 r10 = page_start + 4096，允许读全部 1024 个字。
QEMU Cortex-A7 裸机测试复现了此 bug 并验证了修复（新增 `multipage` 用例）。
主机 36 项 KOA2 测试通过、0 失败。

**2026-11-30 真机验证**：`-4` 修复后，`.Ldone` 喂狗循环测试确认蹦床**成功走完复制表**
（Kindle 卡住不重启）。但恢复正常 `bx lr` 跳到 0x80d00000 后仍是 ~70 秒看门狗超时——
**新内核在 zImage 解压器或 head.S 极早期死亡**。加上 per-page `flush_dcache_page`
（DCCMVAC，确保源页数据到 DDR）后结果相同。远程诊断手段已用尽，下一步需要串口
（UART `ttymxc0`，bootargs 已有 `console=ttymxc0,115200`）来获取早期启动日志。

此前在设备上做的 post-mortem 诊断发现三件事（仍然成立，但与蹦床 bug 无关）：
1. DRAM 内容在 WDOG_B 硬件复位后不保留（ramoops 和 printk 缓冲区均为 0x55 衰退模式）。
2. SNVS LPGPR 被原厂内核在启动时清零。
3. OCRAM 和 SNVS 的 I/O 地址无法通过 `/dev/mem` 读取，需内核模块 `ioremap`。

**更正**：此前提交的 STATUS.md 写了"新内核未到达 PID 1（FAT 标志文件不存在）"，
这个结论**不成立**。标志文件测试本身有缺陷：`mmcblk2p7` 的 FAT 位于分区内 8 KB
偏移处（由 `loop0` 大小比分区小 8 KB 可知），直接 `mount mmcblk2p7 vfat` 一定失败，
所以文件永远写不出来。smoke-init 里加的存储挂载代码也违反了该程序"不碰存储"的设计
规则，已撤回。实际情况是：所有真机跳转都因蹦床的 `-4` bug 而失败在复制表阶段，
新内核从未被启动过。

**2026-12-01 更正**：~70 秒复位不能区分“新内核早期死亡”和“新内核跑完 smoke-init 后按设定停喂复位”（hold 20 + wdt 30 + 开机）。已用 `hold=1 wdt=2` 重编跳转模块做区分实验，见 [worklog](worklog.md) 2026-12-01。

## 眼下的位置

| 问题 | 答案 |
|---|---|
| 下一步是什么 | **先用短看门狗套件判断新内核是否活着**（`koa2-kits/2026-12-01-short-wdt`，`koa2_smoke_hold=1 koa2_smoke_wdt=2`）。原 ~70 秒复位与“新内核正常跑完 smoke-init（hold 20 + wdt 30）”的耗时相同，不能证明早期死亡。复位 ~15–30 秒 = 活着；仍 ~70 秒 = 早期死亡，再接 UART `ttymxc0` 并开 `DEBUG_LL` |
| 实机结果 | 暂存 `sealed_plan_valid`；exec-dryrun `exec_dryrun_restored`；`-4` 修复后 `.Ldone` 喂狗测试卡住（**复制表走完**）；正常跳转 ~70 秒（**新内核未启动**）；XN 修复有效 |
| 什么在挡着 Android | 同前；蹦床已修好，新内核在极早期死亡（解压器或 head.S），需串口定位 |
| 有没有不可逆的操作 | 没有。所有跳转均由看门狗复位回原厂，未写分区 |
| 跳转失败能回来吗 | **已验证**：多次跳转全部由 WDOG_B 复位回原厂，设备正常 |

## 交接各件的状态

| 件 | 代码 | 测试 | 设备 |
|---|---|---|---|
| DTB/内存契约 | `boot/koa2/contract.c` | `koa2-contract` | 只读校验器跑过 |
| 布局校验 | `boot/koa2/plan.c` | `koa2-plan` | 实机暂存检查通过 |
| FDT 改写 | `boot/koa2/fdt-rewrite.c` | `koa2-fdt-rewrite` | 实机暂存检查通过 |
| 复制表与审计 | `boot/koa2/copylist.c` | `koa2-copylist` | 实机暂存检查通过 |
| 暂存模块（无跳转） | `boot/koa2/stage.c` | `koa2-stage` | 加载、封存、卸载成功 |
| 原厂 CRC 核对 | `ports/koa2/module-crcs.py` | `koa2-module-crcs`、`koa2-stock-abi` | 63 个原厂模块已离线核对：31 个导入全部一致 |
| 跳转前标记 | `boot/koa2/marker.c`、模块侧 `K2S_MARK` | `koa2-marker`、`koa2-marker-wiring`、`koa2-stage` | 实机放置后跨正常重启读回 |
| 跳转蹦床 | `boot/koa2/jump.S` | `koa2-jump-baremetal`、`koa2-exec-wiring`、`koa2-jump-xn`、`koa2-exec-jump` | XN 修复后成功进入蹦床；jump.S 增加了 OCRAM+SNVS 诊断里程碑写入 |
| 静止顺序 | `boot/koa2/quiesce.c`、`quiesce-verify.c` | `koa2-quiesce`、`koa2-quiesce-verify`、`koa2-quiesce-dryrun` | exec-dryrun 全部通过（`exec_dryrun_restored`） |
| 构建可复现性 | `ports/koa2/compare-kernel-build.py` | `koa2-compare-build` | 不适用 |

## 模块 ABI（2026-11-21 查明）

`insmod` 成功的原因已查清，见 [stock-module-abi.md](stock-module-abi.md)：modversions 跳过
release 字符串，而模块导入的 31 个符号 CRC 恰好与原厂一致。构建树与原厂在 1129 个共同符号上
有 12 个不一致——9 个是 framebuffer（面板关着，受 EPDC 缺口所限），3 个是
`CONFIG_FALCON_WRAPPER` 让 `kernel/sched/core.c` 多 include 一个头文件造成的。
现在模块针对新的 `out-module-abi` 树编译，那 3 个已与原厂一致；载荷仍是 `out-headless-smoke`。
`cpu_down` 没有原厂模块导入，核对不了，只能靠设备上 `insmod` 检验。

## 当前产物

| 产物 | 值 |
|---|---|
| 内核 release | `4.1.15-lab126-koa2-headless-smoke`，97 个模块 vermagic 匹配 |
| Image（build-id 清零） | `e2eba61b8420…`，换输出目录重建后相同 |
| zImage | `d2a93246…`（2026-11-24 含 printk 缓存回写重建；每次构建都会变，钉在 target-lock.h） |
| DTB | `fbbe9517…` |
| 新内核占用 | 页目录 0x80004000，解压到 0x80008000，_end 0x80c55a0c |
| 交接布局 | zImage 0x80d00000、FDT 0x81400000、initramfs 0x81500000 |

## 更早的记录

逐日的开发记录移到了 [worklog.md](worklog.md)。

[本次实机证据与换电脑继续的说明](reports/2026-11-21-stage-test/README.md)。

[换电脑继续](CONTINUE.md)：接下来的主机工作暂时不需要设备。
