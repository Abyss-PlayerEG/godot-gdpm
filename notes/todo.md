# GDPM Todo

## 已完成 ✅

- [x] Phase 1-4: 核心功能（init, add, remove, sync, lock, list, search, info, update, status, export）
- [x] Phase 5: 本地插件管理（add --local, tag.gdpm, hash 检测）
- [x] Phase 6: 代码重构（公共模块提取）
- [x] [全局缓存](done/全局缓存.md)
- [x] [Godot 引擎版本管理](done/Godot引擎版本管理.md)
- [x] [gdpm create](done/gdpm-create.md)
- [x] [默认引擎配置](done/默认引擎配置.md)
- [x] [GitHub Token](done/github-token.md)
- [x] [Godot 自定义引擎](done/Godot自定义引擎.md)
- [x] [Godot 移除命令](done/godot-remove.md)
- [x] [安装类型检测](done/安装类型检测.md)
- [x] [GitHub API → 官方 API 迁移](done/官方API迁移.md) — 最终落地为自建镜像唯一通道（versions.json + 下载中转）
- [x] [帮助系统重构与多语言](done/帮助系统重构与多语言.md) — 纯函数渲染器 + 数据驱动 + help i18n
- [x] [CLI 目录结构重构](done/cli目录结构重构.md) — `commands/` 收拢 + `base.py` 拆基类
- [x] [下载优化](done/下载优化.md) — 并行下载 + 分片下载
- [x] [测试覆盖度提升](done/测试覆盖度提升.md) — 总覆盖 43% → 58%（291 例）；version/zip/path/platform/manager/add 补测 + zip-slip 修复 + coverage gate 45%
- [x] [引擎查找与创建命令修复](done/引擎查找与创建命令修复.md) — find_engine_binary 三平台统一 + create 平台查找/版本排序/匹配修复
- [x] 官方主页 — Vue + Vite 产品宣传页（**gdpm-website 仓库**，已上线 `OFFICIAL_SITE_URL` = gdpm.playereg.top；版本列表页、下载页、文档站同仓，见其 `notes/todo/docs-rendering.md`）

## 发布前应修（P1/P2）

- [ ] [插件命令可用性改进](todo/插件命令可用性.md) — ✅ **P0/P1 已修**（`2932b20`：search 示例 `--sort downloads` → `updated_desc` + 根组下钻防复发测试；主 help 公共选项框补 `--completion`）；**剩** P2（`info` 补 `--json`、"查过期"三入口分工文档——考古已结案：`list --outdated` 系 `14aaebd` 有意移除）+ P3（短别名清理 / search 分页 / `add --git` 立项 / 插件类型标注方案A）。强项清单与 2 项已闭环回归（remove tag 身份 `cf1ea65`、godot open 回显 `1bcf270`）见详情页
- [ ] [引擎下载哈希校验](todo/引擎下载哈希校验.md) — **P0-1 已修复 ✅**（发版说明 4 处虚假声明已移除，改为中英导语披露"alpha2 提供"）；P1 = worker 下发 `x-gdpm-sha256` header（**设计已定**，注入点 `relayResponse`、复用 `fetchRelease` 缓存、零额外往返，**满足 P0-2 的"同源哈希"重接入条件**），P2 = 客户端比对。⚠️ 非"恢复"：旧实现是死代码且经 **P0-2（2026-11-07）决策主动移除**。**待拍板 4 项见详情页**
- [ ] [质量与安全加固](todo/质量与安全加固.md) — 剩余：错误处理规范化（P1-1）、依赖解析器（P1-2）；低覆盖文件已清零 ✅（2026-12-04：92% / 542 例、gate 85）（`verify=False` 已闭环 ✅）（P0 主体见 [done/安全加固P0闭环](done/安全加固P0闭环.md)）

## 待开发

- [ ] [Agent 就绪与多源安装](todo/Agent就绪与多源安装.md) — 外部 a2 建议整理（2026-12-18）：①Agent 接口（`--no-input`/写命令 `--json`/结构化错误码/幂等回滚——`--yes` 五命令已挂、`--json` 已有三命令）②多源安装（`--git`/`--release`/`--path`，展开[插件命令可用性](todo/插件命令可用性.md) P3 的 `add --git`）③锁文件操作日志（来源/哈希/时间/会话 ID + 格式稳定承诺）④依赖解析渐进策略（策略层归入[质量与安全加固](todo/质量与安全加固.md) P1-2）——**待拍板**
- [ ] [API 查询并发化](todo/API查询并发化.md) — lock/status/update 串行查询改 gather（目标 10 依赖 lock <3s）
- [ ] [远程版本列表缓存](todo/远程版本列表缓存.md) — `godot list -r` 结果缓存到 `cache/metadata/godot_versions.json`（fetched_at/body/url + 24h TTL + 离线降级）（**设计已定，待实现**）
- [ ] tests/ 纳入 mypy — 163 个未标注的测试函数参数（24 个文件），需逐个补 fixture 类型（`pytest.MonkeyPatch`、`Path` 等）；测试现由 ruff/format/pytest/pylint 覆盖
- [ ] [引擎设置播种](todo/引擎设置播种.md) — Godot 4 按**主.次**隔离 `editor_settings-X.Y.tres`（本机实测 4.3/4.7 两文件独立；Godot 3 只按大版本；**官方无迁移、文档只写目录不写文件名**）；方案A = `godot install` 时播种（提示 + 配置键 `godot_settings_seed`），方案B = `gdpm godot settings` 子命令——**方案已定，3 个决策点待拍板**
- [ ] [链接模式（类 Maven 共享 store）](todo/链接模式.md) — `~/.gdpm/store/<slug>@<版本>` 解压一次 + 项目 symlink/junction 引用：磁盘去重/安装秒级/多版本并存；lock/tag/sync 全复用、**opt-in `--link` 不改默认**；三堵墙、污染黑名单、Windows junction 实测见详情页——**设计草案，待拍板**
- [ ] 配置管理借鉴 uv — ① `GDPM_*` 环境变量**临时覆盖层**（不落盘，CI/排查用）② `--no-config` / `--config-file`（排查与可复现）③ 从实体 schema **生成** settings 文档（现在 help/commands.md/详情页三处手写防漂移）④ 数组型配置（多注册表/多索引）先定"覆盖 vs 拼接"语义——uv 官方配置文档见 `docs.astral.sh/uv/concepts/configuration-files/`
- [ ] [其他待开发功能](todo/其他待开发功能.md)
- [ ] [Godot Asset Library 支持](todo/asset-library.md)
- [ ] 加载动画（Rich spinner，解决 console.status 与 console.print 冲突问题）
- [ ] [CI 工作流优化](todo/CI工作流优化.md) — ✅ **已完成**：A1–A5、B1–B2（发版 gate + 全 job `timeout-minutes`）、C1/C-a（zizmor 进 `check.py`，8 项门禁）、build `fail-fast: false`；**剩** A6、C-b（SHA 锁定）、D1–D4 与两个可选项（SARIF 上传、分支保护必检）——**已定项勿重复讨论**，余项见详情页
