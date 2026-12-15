# AltVoice

在 Apple Silicon Mac 上使用本地歌声转换。导入一首歌和一段有权使用的参考人声，先试听同一段的原唱和换声效果，再转换整首。界面为简体中文，无需训练。

![AltVoice 歌曲换声界面](docs/altvoice.png)

## 日常使用

1. 环境配置好后，双击 `启动 AltVoice.command`，浏览器打开 [本机界面](http://127.0.0.1:7863/)。关闭网页可继续处理，退出终端中的服务可停止应用。
2. 导入原唱。支持未加密的 MP3、WAV、M4A、FLAC 等，单文件上限 250 MiB，时长 3 秒至 12 分钟。原文件保持原样，应用另存一份标准 WAV。
3. 从音色库选择一段，或添加参考。可选带伴奏的歌曲或纯人声。自动选段参考人声的能量、连续性及伴奏占比，不识别演唱者，合唱或多歌手歌曲建议指定起点。
4. 在「自动选段」菜单里选「指定起点」，也可直接拖动波形。点击「试听 20 秒」后可在同一时间点切换原唱和换声版。手选起点以秒计，尾段不足 20 秒时只取剩余部分。波形旁的播放按钮用于预听原曲，自动模式下播放开头，转换时再由分离出的人声决定试听位置。
5. 对比同一首原曲的不同音色时，打开一条历史试听，换一个音色再试听。原曲、起点和时长相同的版本可直接切换。点击「转换整首」使用当前选中的音色。导出双声道 WAV 时，文件名包含音色、片段和版本标识。
6. 任务串行运行，进度条表示当前阶段，时间根据历史速度粗估。移除历史作品会将对比文件夹移到 macOS 废纸篓，需要系统提供 `/usr/bin/trash`。已导出的文件、歌曲和音色保留。新版生成的作品包含恢复索引，放回原位置并重启后可重新识别。
7. 在「我的音色」中按歌手查找、收藏或修改本机显示名称。别名和收藏仅在本机生效。上传确认框显示实际提交的原始名称。仅本机音色可以移入废纸篓，已同步音色可释放本机空间。点击「存储管理」可查看音频文件占用、打开数据目录或清理带应用标记的中断任务。

当前参数为 44.1 kHz、30 步、0 半音。混音会尽量匹配原唱响度并保留伴奏声道。分离残留、合唱、混响、音域差异都会影响结果。

## Mac 环境

首版面向 Apple Silicon 的 Metal / MPS。使用 Python 3.11，需 FFmpeg、[audio-separator](https://github.com/karaokenerds/python-audio-separator) 和 [YingMusic-SVC](https://github.com/GiantAILab/YingMusic-SVC)。模型和引擎代码单独获取，仓库中不包含权重。已具备下列环境时可直接运行。命令示例在项目根目录下执行，依赖管理使用 [uv](https://docs.astral.sh/uv/)。

```sh
export ALTVOICE_ENGINE="$HOME/Library/Application Support/CodexAudio/YingMusic-SVC"
export ALTVOICE_SHARED="$HOME/Library/Application Support/CodexAudio/SeedVC/models"
export ALTVOICE_UVR="$HOME/Library/Application Support/AudioSeparator/models"

# 新建独立引擎环境。已有可用引擎时跳过这四行。
git clone https://github.com/GiantAILab/YingMusic-SVC.git "$ALTVOICE_ENGINE"
git -C "$ALTVOICE_ENGINE" switch --detach 4974a80c6044c4557059548409379f6365129f88
uv venv --python 3.11 "$ALTVOICE_ENGINE/.venv"
uv pip install --python "$ALTVOICE_ENGINE/.venv/bin/python" -r requirements-mps.txt

# 仅在没有现成分离器时安装。另需确保 ffmpeg 可在 PATH 或 ~/.local/bin 找到。
uv tool install --python 3.11 'audio-separator[cpu]==0.48.0'
mkdir -p "$ALTVOICE_UVR"
audio-separator --model_filename UVR_MDXNET_KARA_2.onnx --model_file_dir "$ALTVOICE_UVR" --download_model_only
```

按各模型的许可从原始来源取得文件。目录和文件名须与下表一致。已有一套共享权重时可指定 `ALTVOICE_SHARED`，无需安装 Seed-VC 应用。

| 根目录 | 文件 | 来源 |
| --- | --- | --- |
| ALTVOICE_ENGINE | `models/YingMusic-SVC-full.pt` | [GiantAILab](https://huggingface.co/GiantAILab/YingMusic-SVC) |
| ALTVOICE_SHARED | `whisper/config.json`、`whisper/preprocessor_config.json`、`whisper/model.safetensors` | [Whisper Small](https://huggingface.co/openai/whisper-small) |
| ALTVOICE_SHARED | `bigvgan/config.json`、`bigvgan/bigvgan_generator.pt` | [BigVGAN](https://huggingface.co/nvidia/bigvgan_v2_44khz_128band_512x) |
| ALTVOICE_SHARED | `campplus/campplus_cn_common.bin` | [CAMPPlus](https://huggingface.co/funasr/campplus) |
| ALTVOICE_SHARED | `rmvpe/rmvpe.pt` | [RMVPE](https://huggingface.co/lj1995/VoiceConversionWebUI) |
| ALTVOICE_UVR | `UVR_MDXNET_KARA_2.onnx` 及分离器的索引 | [audio-separator](https://github.com/karaokenerds/python-audio-separator) |

从终端运行 `./启动\ AltVoice.command` 时可沿用当前环境变量。Finder 双击使用默认路径。引擎 Python 环境也可运行网页服务。使用独立的网页环境时，在项目根目录新建 `.venv` 并安装 `requirements.txt`。点击「本机就绪」或「环境待检查」可查看引擎状态和缺失的文件。服务只绑定本机 IPv4 回环地址，未提供网络访问或多用户权限隔离。

## 音色库

本地功能不要求 GitHub 账号。默认数据目录为 `~/Desktop/AltVoice/个人数据`，可通过 `ALTVOICE_DATA` 指定代码仓库以外的目录。新目录不存在或为空时，程序会沿用旧版 `~/Desktop/工作区/AltVoice/个人数据` 中已有的数据库。若默认目录位于代码仓库内，程序改用 `~/Library/Application Support/AltVoice/个人数据`。迁移前请先退出程序，整体移动个人数据目录。数据库为 SQLite，音频以文件保存。macOS 如果启用了 iCloud 桌面同步，该位置可能随系统同步，需要只在本机保存时可选用其他位置。

可选的第二个仓库由个人账号持有，名称固定为 **AltVoice-Voices**，必须保持私有且非 Fork。先用 [GitHub CLI](https://cli.github.com/) 登录 github.com。个人账号首次使用时新建空私库并初始化主分支，已有目录时请跳过以下命令。

```sh
gh repo create AltVoice-Voices --private
owner="$(gh api user --jq .login)"
gh api -X PUT "repos/$owner/AltVoice-Voices/contents/manifest.json" -f message='Initialize catalog' -f content="$(printf '%s' '{"version":1,"clips":[]}' | base64)"
```

在每台 Mac 上首次绑定时执行以下命令，再打开「我的音色」并刷新私库。默认分支必须是 `main`。

```sh
"$ALTVOICE_ENGINE/.venv/bin/python" -m altvoice.bind
```

- 刷新只读取仓库身份及 `manifest.json`。点击「下载并使用」或对仅存私库的音色进行转换时，才下载对应的 `clips/<sha256>.wav`。不会克隆整个音色仓库。
- 每段参考为单声道 PCM16 WAV，长 3 至 15 秒，最多约 1.32 MB。相同内容按 SHA-256 去重。每个歌手可以保存多段参考，单次使用其中一段。
- 上传前需确认。名称、片段标签、大小、摘要和参考 WAV 通过 GitHub CLI 一次性提交。原曲、作品、SQLite 和身份绑定文件留在工作区。应用从不索取或保存 GitHub 令牌。
- 更新前检查账号、仓库 ID、权限和可见性，避免覆盖并发修改。释放本机空间前会重新读取并校验私库副本。仅本机音色受保护。私有仓库不提供端到端加密，Git 历史可能长期保留已提交的片段。
- 没有自动上传、远端删除或静默更新。请勿将私库转为公开仓库。备份时保留整个个人数据目录，避免单独搬动内部文件。

## 开发验证

```sh
python -m unittest discover -s tests -v
ruff check .
node --check altvoice/static/app.js
node --check altvoice/static/controls.js
```

单元测试使用临时数据和模拟的 GitHub 响应，无需上传个人素材。完整推理需在具备模型和 FFmpeg 的 Mac 上进行。

## 许可

AltVoice 自有代码使用 [MIT 许可](LICENSE)。图标来自 [Lucide](https://lucide.dev/)，许可见 [图标声明](altvoice/static/LUCIDE-LICENSE.txt)。界面在本机加载 [Outfit](altvoice/static/outfit-LICENSE.txt) 与 [DM Mono](altvoice/static/dm-mono-LICENSE.txt) 字体，二者使用 SIL Open Font License 1.1。外部程序和模型适用各自许可，[YingMusic-SVC 权重](https://huggingface.co/GiantAILab/YingMusic-SVC) 标注为 CC BY-NC 4.0。请使用自有或已获许可的歌曲和声音，遵守录音、词曲、表演及声音权益要求。代码许可不授予任何歌手、录音或模型的使用权。
