# 2026-12-02-engineering：素材报告与开发规范

状态：已完成；分支 main，保留已有审计脚本及其他未提交修改。

完成条件：
- [x] 审计结果加入公共 v1 字段，Markdown 从同一 JSON 生成，并可离线重建。
- [x] 新日志使用独立时间／样本指纹文件名并追加索引，保留已有版本日志。
- [x] 明确公开索引与 URL 对比不代表 CDN 内容校验；未核对范围不描述为无变动。
- [x] 增加编辑器、源码格式和报告测试约定，接入 CI。
- [x] 最终素材校验及测试通过并记录结果。

取舍：保留所有历史审计、日志和素材；新生成器默认不批量转换历史。原始素材与来源快照不参与格式化或 Git 换行转换。

验证：已完成，实际命令和结果见文末。

后续：远端 CI 待推送；本次没有素材内容变动，不更新素材版本日志或应用素材固定提交。

## Final verification (2026-12-02)

`make check-assets`

PASS: 8 Python tests; formatting, 2899 files, 929 catalog items and 552 aliases. JSON-to-Markdown round-trip, legacy input, append-only index and permanent archive with explicit temporary export passed.

Remote CI awaits committing and pushing. No commits, worktrees, deployments or releases were created.
