# Doubao ASR (GUI)

一个使用 wxPython 的简易 ASR 客户端，支持选择音频文件、实时输出识别结果，并通过 .env 管理密钥。

<img width="806" height="593" alt="image" src="https://github.com/user-attachments/assets/ed246fa0-54a8-469a-a329-2efb71dc76b0" />


[大模型流式语音识别API](https://www.volcengine.com/docs/6561/1354869)

---

> **接口地址**
>
> > * **双向流式模式**：`wss://openspeech.bytedance.com/api/v3/sauc/bigmodel`
> > * **流式输入模式**：`wss://openspeech.bytedance.com/api/v3/sauc/bigmodel_nostream`
> > * **双向流式模式（优化版）**：`wss://openspeech.bytedance.com/api/v3/sauc/bigmodel_async`
>
> **区别与特点**
>
> > * 双向流式模式：每输入一个包就返回一个包，尽快返回识别到的字符，速度快。
> > * 流式输入模式：在输入音频 **>15s** 或发送最后一包（负包）后返回结果，准确率更高。
> > * 优化版双向流式模式：仅在结果有变化时返回数据包，性能和延迟表现更佳。
>
> **分包建议**
>
> > * 单包建议 **100\~200ms** 音频
> > * 双向流式模式在 **200ms** 分包时性能最佳
> > * 包过大或过小都会影响性能
>
> **性能参考**
>
> > * 流式输入模式：平均音频时长 5s 时，300\~400ms 内可返回结果
> > * 双向流式模式（优化版）：首字、尾字延迟及实时系数（RTF）均有提升

---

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



