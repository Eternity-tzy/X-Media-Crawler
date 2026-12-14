# X 媒体采集器

用关键词搜索 X（Twitter）上的推文，将图片和视频按推文 ID 保存到本地。可以在中文桌面界面里预览图片、打开视频、查看原帖，也可以从命令行运行同一套采集逻辑。

本项目基于 [d60/twikit](https://github.com/d60/twikit) 二次开发，使用仓库内随附的 Twikit 源码。桌面界面、命令行工具和本文档面向这个修改版。项目与 X 官方无隶属关系。

## 快速开始

以下命令适用于 Windows PowerShell。已在 Windows、Python 3.15 和 Tk 9 环境下验证。其他系统和版本尚未完整测试。

### 1. 安装依赖

下载并解压仓库，或用 Git 克隆仓库。在包含 `requirements.txt` 的项目根目录打开终端，执行以下命令。

```powershell
py -3.15 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

- 桌面界面需要 Tkinter 和 Pillow。安装 Python 时请包含 Tcl/Tk 组件。
- 下载图片和直接提供的 MP4 无需 FFmpeg。遇到只提供 HLS 播放列表的视频，请安装 [FFmpeg](https://ffmpeg.org/download.html)，将其加入 PATH，并用 `ffmpeg -version` 验证。
- Python 3.15 使用 QuickJS，依赖文件已根据 Python 版本选择 JavaScript 引擎。

### 2. 配置自己的登录会话

在项目根目录创建本地文件 `cookies.json`，使用 UTF-8 编码。文件应为一个 JSON 对象，将下面的占位符替换为本人已登录 X 会话中对应的值。

```json
{
  "auth_token": "YOUR_AUTH_TOKEN",
  "ct0": "YOUR_CT0"
}
```

> [!WARNING]
> 登录 Cookie 可用于访问你的账号。请只在本机保存，不要提交到 Git，也不要把真实值发到 Issue、截图或日志中。如有泄露，请立即在 X 中撤销相关会话。

### 3. 启动桌面界面

```powershell
.\.venv\Scripts\python.exe -m examples.crawl_tweets_gui
```

在 PyCharm 中也可以打开项目根目录，选择刚才创建的虚拟环境作为解释器，运行 [crawl_tweets_gui.py](examples/crawl_tweets_gui.py)。

第一次使用时，可以输入 `海边日落，山间日出`，将最多条数设为 `5`，勾选 **仅图片和视频**，点击 **开始采集**。点击左侧结果可查看详情，点击 **打开下载目录** 可查看文件。停止任务后，已保存的内容仍保留在本地。

## 搜索和保存规则

| 设置 | 行为 |
| --- | --- |
| 多关键词 | 桌面界面支持逗号、顿号或换行分隔。多个关键词按 OR 合并，匹配其中任意一个即可。 |
| 最多条数 | 限制本次保存的不同推文总数。桌面默认 20 条，命令行默认 100 条。一条推文可以包含多个文件。 |
| 仅图片和视频 | 跳过没有媒体附件的推文，新生成的索引不含正文。仍会保存作者、时间、原帖链接和媒体信息。 |
| 搜索间隔 | 两次搜索请求的最小间隔，默认 30 秒，可设为 1 到 3600 秒。下载媒体所花的时间计入间隔。 |
| 视频选择 | 优先选择可用 MP4 中码率最高的版本，只有 HLS 时调用 FFmpeg。 |

### 命令行示例

只保存带媒体的推文，两个关键词合计最多 20 条，搜索间隔为 60 秒。

```powershell
.\.venv\Scripts\python.exe -m examples.crawl_tweets "海边日落" "山间日出" --media-only --limit 20 --interval 60
```

保存正文和媒体，并指定输出目录。

```powershell
.\.venv\Scripts\python.exe -m examples.crawl_tweets "城市摄影" --limit 10 --output downloads/city
```

用 `--cookies` 指定其他会话文件路径。运行 `python -m examples.crawl_tweets --help` 可查看所有参数，请使用已安装依赖的解释器。

### 文件结构

```text
downloads/
├── 1234567890/
│   ├── media.json
│   ├── 111.jpg
│   └── 112.mp4
└── 1234567891/
    ├── tweet.json
    └── 113.jpg
```

- `media.json` 是仅媒体模式的索引，`tweet.json` 还包含推文正文。切换模式不会删除以前保存的正文。
- 已存在的同名非空媒体文件会被复用。下载失败的附件会在索引中记录 `error`，因此保存的推文条数可能与成功下载的文件数不同。
- 桌面界面启动时读取项目根目录下的 `downloads/<推文 ID>/`。命令行自定义目录中的结果需前往对应目录查看。

## 常见问题

**为什么出现 HTTP 429？**

X 对请求进行了限流。当前任务会结束，程序会在会话文件旁记录下次允许尝试的时间。重新点击开始后，若仍在冷却期，界面会显示倒计时。X 未提供恢复时间时，程序默认等待 15 分钟。冷却结束后仍可能被限流。

**为什么保存了 0 条？**

先查看窗口底部的提示。确认会话有效，并尝试更宽泛的关键词。仅媒体模式会过滤没有附件的结果。若提示找不到 transaction 脚本或索引，可能是 X 页面结构发生变化，需检查当前版本的兼容性。

**如何反馈问题？**

请提供操作系统、Python 版本、运行方式和脱敏后的报错。请勿附上完整请求头、会话文件或含有个人信息的下载目录。

## 使用范围与许可

请遵守 X 的使用规则，仅采集和使用你有权访问及保存的内容。发布或转发下载的媒体前，请确认已取得相应授权。

本项目沿用上游 [Twikit](https://github.com/d60/twikit) 的 [MIT 许可证](LICENSE)，保留原作者 d60 的版权声明。代码许可证不授予对第三方推文、图片或视频的使用权。
