# KOA2 下一次上机操作单（2026-11-28：重跑 STAGE F 真跳转）

在 Kindle 上按顺序做。English: [README.en.md](README.en.md)。

前两次都没跳成。第一次（`20261127-175944-10852`）设备名写错，客户端 `open` 失败。第二次
（`20261127-190906-10964`）进了模块但 `bx` 进控制页触发内核 Oops：模块进蹦床时 MMU 还开着，
而那段低端内存被原厂映射成不可执行（`PMD_SECT_XN`）。`jump-live.c` 已修，跳转前先清掉该段 XN 位。

**这一轮必须先在 WSL 重编跳转模块再上机。** `jump-live.c` 变了，Kindle 上现有的
`koa2_handoff_jump.ko` 是旧的。在 WSL 里跑 `build-jump-module.sh`（过三道门禁，尤其 Gate 3 的
CRC），再 `build-stage-test-kit.sh` 重打套件，把新的 `koa2_handoff_jump.ko` 和 `SHA256SUMS`
拷到 Kindle 的 `extensions/readom-koa2-stage-test`。设备脚本（`exec-jump.sh`、`menu.json`、
`jump-check.sh`）本轮没动，不用再换。

| # | KUAL 菜单项 | 做什么 | 会改动什么 |
|---|---|---|---|
| 1 | **STAGE F LIVE JUMP: boot headless-smoke (watchdog returns in ~50s)** | 静止外设，加载 `koa2_handoff_jump.ko`，写标记、喂狗、关缓存，跳到 `headless-smoke` 内核 | 原厂内核被替换，约 50 秒后看门狗复位回原厂；不写分区 |
| 2 | **Jump check: read previous boot (read-only, run first after a jump)** | 读上一次启动的 `/proc/printkbuf`，判断新内核走到了哪 | 不改动任何东西，只写 `koa2-jump-check/` 报告 |

## 0. 先确认

Oasis 2、固件 5.16.2.1.1、电量 50% 以上。**先确认 Kindle 上的 `koa2_handoff_jump.ko` 是 WSL
刚重编的那个**（否则这一轮会重复第二次的 Oops）。在 Kindle 盘上校验套件（盘符按实际改）：

```bash
cd /d/extensions/readom-koa2-stage-test && sha256sum -c SHA256SUMS
```

19 行都要是 `OK`。旧的 `koa2-exec-jump/`、`koa2-jump-check/` 报告目录已拷到电脑，可以从
Kindle 删掉；留着也没关系，新脚本会自动清除上一次启动留下的 `.running` 锁。

## 1. 跳转

**安全弹出并拔掉 USB 线**，关掉 Wi-Fi，停在原厂界面、屏幕亮着，不要按电源键。
KUAL → **Readom KOA2 Stage Test** → **STAGE F LIVE JUMP**。

屏幕会停在最后一帧（没有显示驱动），这是预期。**等，不要动**：

| 看到什么 | 说明 | 怎么做 |
|---|---|---|
| 约 15 秒后桌面回来 | 模块拒绝了，没跳 | 报告末行 `result=exec_jump_refused_restored`，带回 `koa2-exec-jump/` |
| 1–2 分钟内自己重启回原厂 | 跳了，看门狗把它带回来 | 做第 2 步 |
| 3 分钟仍没重启 | 新内核可能活着但没接管看门狗 | 按住电源键约 40 秒，然后做第 2 步 |

## 2. 回到原厂后，第一件事

**不要再重启，也先不要插 USB。** `/proc/printkbuf` 只保存上一次启动，再重启一次就没了。
KUAL → **Jump check: read previous boot (read-only, run first after a jump)**。

| result | 含义 |
|---|---|
| `jump_smoke_pass` | **想要的结果**：新内核起来了，`smoke-init` 打印了 `KOA2_SMOKE PASS released_watchdog` |
| `jump_smoke_userspace_no_pass` | 进了用户空间，但没走到放狗那一步 |
| `jump_new_kernel_panic` | 新内核的日志里有 panic/Oops |
| `jump_new_kernel_log_no_userspace` | 有新内核的日志，没进用户空间 |
| `jump_marker_only_new_kernel_died_before_printk` | 只剩跳转前的标记：跳过去了，但新内核在 printk 初始化前就死了 |
| `jump_not_seen_stock_log` | 缓冲里只有原厂日志，看不出跳过 |
| `refused_buffer_unreadable` | 缓冲读不出来，不能下结论 |

注意：跳转成功时标记**反而会消失**，因为新内核启动时会把这半段复制走并清零。
所以旧菜单 "Marker test: check after restart" 报 `marker_absent` 不代表没跳，以 Jump check 为准。

## 3. 带回报告

插上 USB，把 `koa2-exec-jump/` 和 `koa2-jump-check/` 拷到电脑：

```bash
cp -r /d/koa2-exec-jump /d/koa2-jump-check ~/koa2-evidence/2026-11-28-exec-jump-attempt2/
```

跳转发生时，`koa2-exec-jump/<run>/report.txt` 应该停在 `stage=exec_jump`，后面没有 `result=`。
原始报告只留本地，不提交 Git。

## 4. 本次改动的来源

主机测试 `koa2-exec-jump`（用模拟 Kindle 跑 `exec-jump.sh`，客户端替身只认跳转设备）、
`koa2-jump-check`（8 种缓冲内容）、`koa2-jump-xn`（从源码守住跳转前清 XN 的不变量）。
第二次失败的 XN 修复在 `jump-live.c`。细节见 [worklog.md](../../worklog.md) 2026-11-28。
