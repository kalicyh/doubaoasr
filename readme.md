# Doubao ASR (GUI)

一个使用 wxPython 的简易 ASR 客户端，支持选择音频文件、实时输出识别结果，并通过 .env 管理密钥。

## 安装与运行（uv）

要求：
- Windows（已测试），Python 3.13（pyproject 要求）
- 已安装命令行工具 uv（https://github.com/astral-sh/uv）

步骤：

1) 在项目根目录创建 .env（可复制 `.env.example`）

```
APP_KEY=your_app_key_here
ACCESS_KEY=your_access_key_here
```

2) 安装依赖并运行 GUI

```
uv venv .venv
uv pip install -e .
uv run python -m pip install --upgrade pip  # 可选
uv run python -c "import wx; print(wx.version())"  # 可选，验证 wxPython
uv run python main.py
```

或使用脚本入口：

```
uv run doubaoasr
```

## 使用说明

1) 打开界面后，点击“选择文件…”挑选音频（wav/mp3/m4a/flac 等）。
2) 确保 .env 中已设置 APP_KEY 与 ACCESS_KEY。
3) 点击“开始识别”，在下方输出区域查看响应。

默认服务地址：
```
wss://openspeech.bytedance.com/api/v3/sauc/bigmodel_nostream
```

你也可以在界面上覆盖 URL 与分段时长（ms）。



