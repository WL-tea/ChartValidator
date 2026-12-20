# ChartValidator

ChartValidator 是面向 Arcaea 官壳的 Windows 单曲整理工具。它可以批量接收 ZIP 或已解压的曲目文件夹，整理其中的谱面、音频、曲绘、曲目信息和随包提供的背景。源 ZIP 和文件夹始终留在原处。

## 下载与使用

1. 从 [GitHub Releases](https://github.com/WL-tea/ChartValidator/releases/latest) 下载并解压 Windows x64 发布包。下文介绍当前源码的功能，已发布版本的功能以对应版本说明为准。
2. 双击 `ChartValidator.exe`，选择输出目录和「文件夹」或「ZIP」。程序会记住上次选择的输出目录。首次使用或原目录已失效时，窗口会提示重新选择。
3. 把一个或多个 ZIP 或曲目文件夹拖进窗口，也可以用「添加文件」或「添加文件夹」。每个输入对应一首曲目。
4. 点击结果查看处理详情。「待补信息」可以在窗口中补齐后重新整理这一首。通过「查看输出」可在资源管理器里打开生成的文件夹或定位 ZIP。

每首输出为 `<曲目 ID>/` 或 `<曲目 ID>.zip`。ZIP 解压后的目录结构与文件夹输出一致。以仅含 Future 谱面的曲目为例：

~~~text
song_id/
├── 2.aff
├── base.ogg
├── base.jpg
├── base_256.jpg
└── songlist.txt
~~~

谱师随包提供的背景图按原文件名放进曲目目录。如果输出位置已有同名产物，程序会提示冲突。

输出目录记录保存在当前用户的 `%LOCALAPPDATA%\ChartValidator\settings.json` 中。删除该文件可以清除记录。

## 程序会检查和修复什么

| 项目 | 处理方式 |
| --- | --- |
| 谱面 | 检查 AFF 结构并按难度编号输出。Beyond 和 Eternal 谱面同时存在时，这首会报错，其余输入继续处理。 |
| 自定义音效 | 检查每个难度的 Arc 音效字段。比如 `bell_wav` 对应 `bell.wav`，文件会复制到曲目目录。缺少音效时仍会输出，并在详情中列出受影响的谱面与文件名。请在导入前补齐。 |
| 版本 | 曲目和难度的 `version` 接受任意字符串并原样保留，包括空字符串。数字仍会转成字符串。 |
| 曲目信息 | 识别 `songlist`、`songlist.txt`、`slst` 等常见命名。修复可确定的逗号、注释、编码和字段类型问题。缺少可用的 `songlist` 时，尝试从 `project.arcproj` 预填。必要信息无法确定时才提示补录。 |
| 音频与预览 | 音频使用 Ogg Vorbis。有效的预览区间沿用，越界时按实际时长修正，缺失时优先使用工程信息，否则自动生成最多 15 秒的预览。 |
| 曲绘 | 接受 `.jpg`、`.jpeg` 和静态 PNG。输出固定为 `base.jpg` 和 `base_256.jpg`。只有一张可用时用它补齐另一张。 |

第一版面向官壳的单曲目录。整理后仍按你当前使用的官壳流程导入。曲包处理和其他 AFF 播放器的兼容性属于后续功能。

## 从源码运行

在 Windows PowerShell 中进入项目目录，使用带 Tk 的 Python 3.14。

~~~powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe run_chartvalidator.py
~~~

## 测试与构建

~~~powershell
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm --onefile --windowed --name ChartValidator run_chartvalidator.py
~~~

构建产物位于 `dist/ChartValidator.exe`。第三方组件说明见 [THIRD_PARTY_NOTICES.txt](THIRD_PARTY_NOTICES.txt)。
