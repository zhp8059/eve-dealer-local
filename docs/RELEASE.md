# 本地交付与回退

1. 核对版本号、标题、请求标识、README、迁移表和交接记录。按开发说明构建，再按测试规程复测。出现异常的版本只供本地诊断，在发布说明首行标记阻断项。
2. 检查 git diff --check，按文件明确暂存并提交。禁止整仓暂存。保留旧版 Python、工作流及无关修改。
3. 从该提交用 git archive 导出 native、app.ico、icons.pack、IconCoverage.json、LICENSE、AGENTS.md 和本次八份开发文档。不得递归打包工作区、输出目录、用户数据或日志。解压检查源码可用于还原项目。
4. outputs/csharp-版本/ 中的 EXE、源码 ZIP、使用说明、CHANGELOG、ReleaseNotes、TestReport、IconCoverage 和 LICENSE 逐一计算 SHA256，另存 SHA256SUMS.txt。仅这九项进入 outputs/EVE-Dealer-CSharp-版本-local.zip。核对 ZIP CRC、每个摘要、EXE 与测试文件一致性。即使输出目录已有 data 也不得包含。
5. 仅交付本地文件。发布由用户决定并手动操作。不得推送或触发 GitHub 工作流。

回退时关闭应用，保留原目录，另建目录解压前一版。先检查数据库与备份，恢复到新文件，确认兼容后再使用。缺少密钥、配置时不要用空文件覆盖原件。
