# 浙师大行知学生手册自动化答题程序

Windows + 安卓手机学习辅助程序。免费提供、禁止商用；支持内置题库、本地可编辑题库、手机投屏和 DeepSeek 辅助判断。非学校官方产品。

**[下载 Windows 版本](https://xudaco.online/xingzhi-handbook/#download)** · **[零基础图文教程](https://xudaco.online/xingzhi-handbook/)** · **[DeepSeek 官方 API 平台](https://platform.deepseek.com/)**

![程序界面示意，题目和数据均为演示](docs/interface.png)

## 第一次使用

1. 在 Releases 下载 Windows ZIP，解压到单独文件夹，双击 `ExamAuto.exe`。请勿在压缩包中直接运行。
2. 安装 [Android Platform Tools](https://developer.android.com/tools/releases/platform-tools)，将解压后的 `platform-tools` 文件夹加入 Windows 用户 `Path`。
3. 手机打开开发者选项和 USB 调试，用数据线连接电脑，在手机上允许 USB 调试。
4. 打开学习通题目页面，在程序确认设备和画面。如需 AI，在“AI 设置”填写自己的 DeepSeek API Key，点击“自动识别”选择模型，再测试并保存。
5. 点击开始并留意界面提示。遇到无法判断的题目需要人工处理；末题停止，不自动提交。

Windows 程序免费；DeepSeek API 可能收费，价格以 [官方说明](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/) 为准。API Key 保存在本地配置中，不要将 `config.json`、日志或截图随意分享。AI 辅助时题目内容会发送至 DeepSeek。默认 AI 最低置信度为 0.3，可在设置中调整。

程序无法保证分数。题库可能存在缺漏，OCR 和 AI 也可能判断错误；请核对答案，遵守学校有关要求。学生手册和规定以学校最新版为准。

## 常见暂停原因

- **AI 空响应**：`deepseek-flash` / `deepseek-v4-pro` 无最终答案时会尝试非思考模式；仍无有效结果或不可用时等待人工处理。请检查余额、网络和 API Key。
- **题号未前进**：翻页后程序最多校验 12 次，不会反复点击“下一题”。题号无法确认加一或发生跳号时停止，请检查手机页面后再继续。
## 题库

默认题库内置于 EXE。首次运行会释放到 EXE 同目录的 `extract/out/bank.json`，作为可编辑的本地题库；之后默认保留本地已有文件，更新 EXE 不会自动覆盖它。注意备份此目录。不同选项集的同题干题目需要使用 `exam_gui/tools/add_bank_item.py` 入库。

## 从源码运行与构建

需 Windows、Python 3.12、ADB 及依赖：

```powershell
cd exam_gui
py -3.12 -m pip install -r requirements.txt
Copy-Item config.defaults.json config.json
py -3.12 main.py
```

构建包含 OCR 的 EXE：

```powershell
cd exam_gui
py -3.12 -m PyInstaller ExamAuto.spec --noconfirm --distpath dist_ui --workpath work\pi_ocr
```

机器上须有支持 PySide6、PyAV、ONNX Runtime 和 OpenCV 的 Python 环境。真实手机设备、系统版本和学习通页面可能影响功能。

离线检查：先在 `exam_gui` 目录复制 `config.defaults.json` 为 `config.json`，设置 `$env:QT_QPA_PLATFORM='offscreen'`，运行 `py -3.12 tools/ui_check.py`、`py -3.12 tools/dry_run.py`、`py -3.12 tools/test_variant.py`。OCR 回归可运行 `py -3.12 tools/test_a11y.py <本地题图.png>`，请勿上传包含个人信息的题图。

## 使用许可

项目自有代码按 [非商业使用许可](LICENSE) 免费提供，禁止商用。该限制不符合 OSI 开源定义，因此本仓库描述为“源码公开、非商业使用”。第三方组件按其各自许可使用，见 [第三方组件说明](THIRD_PARTY_NOTICES.md)；题目及学校资料的相关权利属于其权利人。
