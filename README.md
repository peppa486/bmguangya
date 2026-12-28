# bmguangya

在 Bangumi 标记想看或在看的番，它会自动去 Mikan、动漫花园和 ACG.RIP 找资源，离线下载到光鸭云盘，再整理成整齐的文件夹。需要的话，还能直接在 Jellyfin 里播放。

所有操作都在网页里完成，电脑和手机都能用。

![总览页](docs/overview.jpg)

## 准备

- 一个 [Bangumi](https://bgm.tv) 账号
- 一个装好的 AList，并在里面添加了光鸭云盘
- 想在 Jellyfin 里播放的话，把本程序装在 Jellyfin 所在的机器上，它要往媒体库里写播放文件

## 安装

**Windows**：安装 [Python](https://www.python.org/downloads/) 3.11 或更新的版本，[下载本项目](https://github.com/peppa486/bmguangya/archive/refs/heads/master.zip)并解压，双击 `start.bat`。

**macOS 和 Linux**：下载后在文件夹里运行 `sh start.sh`。

**NAS 和服务器（Docker）**：

```bash
git clone https://github.com/peppa486/bmguangya.git
cd bmguangya
docker compose up -d --build
```

然后打开 `http://服务器地址:9988`。第一次要输入安装码，用 `docker compose logs` 查看。

## 第一次使用

打开网页后会带你走三步：

1. 填 Bangumi 令牌，网页里有获取链接。
2. 填 AList 地址和管理员令牌，选番剧文件夹。
3. 选要自动下载哪些收藏。

完成后会先预览一次，列出准备下载什么。预览不会改动云盘。确认没问题，再点“就按这个下载”，或打开自动下载。

## 全自动

在“设置”里把运行方式改成自动，之后每隔一段时间（默认一小时）会依次：

1. 扫描云盘，算出每部番缺哪几集。
2. 找资源，离线下载到光鸭。先看它的 Mikan 条目；没有条目或还缺集，再搜动漫花园、ACG.RIP 和整个 Mikan。
3. 把文件改名归位。番剧在 Bangumi 上换了收藏状态，文件夹也会跟着移动。
4. 更新 Jellyfin 的播放文件并刷新媒体库（需要先在设置里接入 Jellyfin）。

同一个账号只在一台机器上运行，两边同时跑会互相干扰。

## 日常使用

| 页面 | 能做什么 |
| --- | --- |
| 总览 | 看进度，开始或停止运行 |
| 番剧 | 看每部番缺哪几集，补缺集，自己挑资源，或设为不再下载。挑资源时会同时搜几个资源站，“第二季”“第2季”这类不同写法会自动都搜一遍 |
| 待处理 | 程序拿不准的事，比如片名对不上、有同名文件夹，点一下就能解决 |
| 记录 | 下载记录和运行日志 |
| 设置 | 运行间隔、字幕组和画质偏好、账号、Jellyfin、访问密码 |

关掉网页不影响运行，但程序本身要一直开着。

## 用手机访问

Docker 方式直接用手机打开服务器地址。其他方式先在“设置”里设好访问密码，再加上参数启动：

```bash
start.bat --host 0.0.0.0
```

macOS 和 Linux 用 `sh start.sh --host 0.0.0.0`。要从外网访问，请放在 HTTPS 反向代理后面。

## 它会怎么动你的云盘

- 不删除文件，也不覆盖已有文件。
- 会把视频改成 `EP01`、`EP02` 这样的名字，并按收藏状态移动番剧文件夹。可以在设置里关掉。
- 拿不准的文件不动，放进“待处理”等你决定。比如文件名里写着别的标题，又不是本程序下载的，就保留原名，免得把放错的文件改得看不出来。
- 网络中断时，先核对上次的操作有没有成功，不会重复提交。

## 常见问题

**连不上 AList**：填的地址要能从运行程序的机器打开。Docker 里访问同一台机器上的 AList，用 `http://host.docker.internal:5244`，不要用 `localhost`。

**提示光鸭“操作过于频繁”**：程序已经放慢了请求，遇到时会自己等一会儿再试。还是出现的话，看看有没有别的程序在用同一个光鸭账号。

**种子提示“已经提交过”**：自动运行不会重复下载同一个种子。文件删掉后想重新下，打开这部番自己选一次资源。

**提示“Bangumi 暂时连不上”**：等它恢复就好。断线不到一天时，会用最后一次读到的收藏照常下载、整理和更新播放文件；超过一天才会停下来等。

**下载显示“太久没下完”**：光鸭超过 24 小时还没下完，多半是种子没人做种，程序会换别的资源（可能是别的字幕组）。原来的任务不会取消，万一后来又下完了，同一集会有两个文件，在“待处理”里能看到，删掉一个就行。

**某部番一直没下载**：先看“待处理”。没有的话，打开这部番点“选资源”，看看有没有符合偏好的。默认先找简体字幕；已播完的番实在没有，再依次用简体外挂、繁体、繁体外挂，可以在设置里关掉。搜其他资源站比较慢，每次运行最多搜 10 部，每部一天一次，刚加进来的老番可能要等几轮。标题看不准是不是它、或有同名番的，不会自动下载。

**忘了访问密码**：先停止程序，运行 `start.bat --reset-password`（macOS 和 Linux 用 `sh start.sh --reset-password`），再重新启动。Docker 用 `docker compose stop`，再运行 `docker compose run --rm bmguangya python bmguangya.py --reset-password`。

**从旧的 systemd 版本升级**：先停掉旧的定时器和监控页，再用原来的配置启动，下载记录会保留：

```bash
sudo systemctl disable --now bmguangya-pipeline.timer bmguangya-monitor.service
sudo .venv/bin/python bmguangya.py --no-browser --config /etc/bmguangya/config.json --data /var/lib/bmguangya-web
```

**在 Linux 上开机自动运行**：把项目放在 `/opt/bmguangya` 并装好 `.venv`，再安装 [systemd/bmguangya.service](systemd/bmguangya.service)。从旧版本升级的，在里面加上同样的 `--config`。

```bash
sudo cp systemd/bmguangya.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now bmguangya
```

## 数据和隐私

令牌、密码和记录都存在本机的 `data` 文件夹里，不会进入 Git。不要把这个文件夹发给别人。

## 开发

```bash
python -m pip install -r requirements.txt
python -m unittest discover -s tests
```

不用真实账号也能试界面：先运行 `python tests/fake_services.py`，再另开一个窗口运行 `python bmguangya.py --data work/demo`。

各阶段的处理规则和命令行用法见 [docs/advanced.md](docs/advanced.md)。

[MIT License](LICENSE)
