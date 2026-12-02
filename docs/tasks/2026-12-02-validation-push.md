# 2026-12-02-validation-push：素材工具验证与推送

状态：本地验证通过；用户授权测试通过后提交并推送 main。

范围：新增素材审计与版本化报告、历史日志追加归档、格式检查、报告测试和 PR CI。原始素材、来源快照和既有日志不变。

完成条件：
- [x] 素材校验通过：2,899 个文件、929 项图鉴和 552 个别名。
- [x] 8 项 Python 测试及源码格式检查通过。
- [x] make check-full 中图鉴生产构建通过，工作流通过 actionlint。
- [x] 无真实通知、生产状态或新素材变动。

验证命令：make check-full；python3 scripts/check-style.py；python3 -m unittest discover -s tests -p 'test_*.py'。

提交后由应用仓库更新 dependencies.lock.json 中的完整素材提交，再执行跨仓库检查。推送后的远端检查结果在工作区同任务记录汇总；本次不发布应用。
