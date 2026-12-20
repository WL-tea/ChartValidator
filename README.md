# ChartValidator

ChartValidator 是面向 Arcaea 官壳的 Windows 单曲整理工具。它可以批量整理谱面、音频、曲绘、曲目信息和随包提供的背景，源文件始终留在原处。

## v1.0.3 更新内容

**单曲和曲包的 `songlist` 都会自动检查难度写法。** 无需开启额外选项。原来因格式错误而整理失败的曲目，可以直接用新版重新拖入。

| 遇到的情况 | 新版如何处理 |
| --- | --- |
| 难度写成 `"rating": 10+` | 拆成 `"rating": 10` 和 `"ratingPlus": true`。如果已有加号标记与等级冲突，会提示确认。 |
| 难度数组中某项直接从 `"ratingClass"` 开始 | 在能确定对象起点时补上缺失的左花括号 `{`。 |
| `rating` 冒号后留空 | 没有对应 AFF 的基础难度用 `0` 占位。有实际谱面的难度会提示补填，避免猜测等级。 |
| `side` 为 `4` | 保留原值，分侧校验现接受整数 `0` 至 `4`。 |

**找到了文件但解析失败时**，程序会指出文件名、原文件行号和具体原因，不再同时提示「缺少曲目信息」。例如，看到「第 12 行，冒号后缺少字段值」时，打开提示中的文件，检查第 12 行冒号后的内容。修改后重新拖入单曲，或重新选择曲包总表。

## 下载与使用

1. 打开 [GitHub Releases](https://github.com/WL-tea/ChartValidator/releases/latest)，下载文件名以 `windows-x64.zip` 结尾的发布包。解压后双击 `ChartValidator.exe`，无需安装 Python。
2. 选择输出目录和「文件夹」或「ZIP」。程序会记住上次选择的输出目录。首次使用或原目录已失效时，窗口会提示重新选择。
3. 如果需要从曲包补全信息，先按下方步骤选择总表。单曲已有独立的 `songlist` 时，可以直接拖入单曲文件夹或 ZIP。支持同时拖入多个，也可以用「添加文件」或「添加文件夹」。
4. 点击列表中的曲目查看详情。「待补信息」可在窗口中填写后重新整理。点击「查看输出」可打开生成的文件夹或定位 ZIP。

## 从曲包 songlist 补全单曲

**只处理你拖入的曲目。** 例如，总表里有 20 首歌，只拖入其中 3 个单曲文件夹，就只会产生 3 个整理任务。其余 17 首无需提供谱面、音频或曲绘，也不会因为缺少这些资源而报警。

### 操作步骤

1. 如果拿到的是整个曲包 ZIP，先解压，找到总表和每首歌各自的资源目录。
2. 点击「选择曲包 songlist」，打开总表文件。支持包含 `songs` 数组的 JSON 对象或直接保存的曲目数组，文件可以叫 `songlist`、`slst`，也可以带 `.txt` 或 `.json` 扩展名。加载后，窗口显示曲目数并自动勾选「从曲包 songlist 补全单曲」。
3. 拖入想导入的单曲文件夹或单曲 ZIP。每个输入只放一首歌，可以包含多个难度。同一份总表可以分多批使用。
4. 若显示「待选曲目」，双击该行或点击「选择曲目」。输入曲目 ID、任一语言的曲名或作曲者名称搜索，核对 BPM、难度等信息后点击「确认并整理」。取消选择会保留任务，稍后可以继续。

### 程序如何选曲

| 情况 | 处理方式 |
| --- | --- |
| 单曲自带可用的 `songlist` | 优先使用单曲文件，保留其原有的 `set` 和 `purchase`。 |
| 单曲缺少可用信息，且唯一匹配曲包 ID | 自动提取对应条目。程序会将文件夹名、ZIP 文件名（去掉扩展名）和编辑器工程中的 ID 与总表核对，忽略大小写。 |
| 只有近似匹配、存在重复 ID 或不同线索指向不同曲目 | 显示「待选曲目」。相似度仅用于排列候选顺序，确认前不会写入该曲目的文件。 |

从曲包生成的 `songlist.txt` 只包含选中曲目的 JSON 对象，`set` 设为 `"base"`，`purchase` 设为 `""`。原始总表和单曲文件保持不变。

取消勾选即可恢复普通单曲整理。更换或关闭曲包选项只影响之后添加的曲目，已添加的任务继续使用原来的总表。重启程序后需要重新选择总表。

## 输出文件

程序为每首歌生成 `<曲目 ID>/` 或 `<曲目 ID>.zip`。两种输出的目录结构相同。下面是一首仅含 Future 谱面的单曲输出示例。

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
| 曲目信息 | 识别 `songlist`、`songlist.txt`、`slst` 等常见命名。修复可确定的逗号、注释、编码和字段类型问题。未启用曲包补全且单曲缺少可用的 `songlist` 时，尝试从 `project.arcproj` 预填。必要信息无法确定时才提示补录。 |
| 难度 | 识别未加引号的 `10+` 等等级，补全难度数组中 `ratingClass` 前明确缺失的左花括号。没有对应谱面的基础难度可用 0 补齐空等级，有谱面但等级留空时会提示补填。 |
| 分侧 | `side` 接受 0–4 的整数。旧版官壳对新增分侧的支持情况可能不同。 |
| 音频与预览 | 主音频需为 Ogg Vorbis。有效的预览区间沿用，越界时按实际时长修正，缺失时优先使用工程信息，否则自动生成最多 15 秒的预览。 |
| 曲绘 | 接受 `.jpg`、`.jpeg` 和静态 PNG。输出固定为 `base.jpg` 和 `base_256.jpg`。只有一张可用时用它补齐另一张。 |

**音频格式提示**　v1.0.3 不含自动音频转码。如果 `base.ogg` 实际是 MP3，请先用音频工具转换为 Ogg Vorbis。仅修改扩展名无法改变编码。

整理完成后，请按你使用的官壳流程导入单曲。当前版本暂不支持直接拆分整包 ZIP，也未针对其他 AFF 播放器适配。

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
