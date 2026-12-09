# Music Tag Editor · 自托管音乐标签编辑器

一个可 Docker 自托管的音乐元数据工作台。在浏览器中编辑歌曲标题、专辑、艺术家、歌词、专辑封面等完整音频标签，支持全格式批量编辑、多源刮削、智能修复与目录整理。

## 功能特性

- **全格式元数据读写** — 基于 mutagen，统一抽象 24 种音频扩展名
- **可视化标签编辑** — 标题、艺术家、专辑艺术家、专辑、年份、流派、曲目号、碟号、作曲、评论、LRC 歌词、封面
- **封面管理** — 本地上传、按 URL 抓取、移除；自动识别 PNG/JPEG/GIF/WebP
- **多源刮削** — 网易云音乐 / QQ音乐 / 酷狗音乐 / 酷我音乐并发搜索，按完整度去重排序
- **多渠道兜底** — 单个来源缺失歌词或封面时，自动从其他平台补全
- **批量编辑** — 一次性更新多首歌曲的共同字段，可选「仅填充空字段」
- **智能修复** — 检测缺失标签，自动抓取并回填，不覆盖已有值
- **目录整理** — 按 `{artist}/{album}/{track:02d} - {title}` 等模板规范化音乐库，支持预览模式
- **批量自动匹配** — 根据文件名/已有标签生成搜索关键词，自动匹配最佳结果
- **登录与用户管理** — 本地账号登录，管理员可创建/删除用户、分配角色、重置密码
- **深浅主题** — 内置明暗两套主题，自动记忆偏好

## 支持的格式

| 类型 | 扩展名 |
|------|--------|
| 有损 | `.mp3` `.ogg` `.oga` `.opus` `.mpc` `.mpp` `.mp+` `.wma` `.asf` |
| 无损 | `.flac` `.ape` `.wav` `.wave` `.aiff` `.aif` `.aifc` `.wv` `.tta` `.dsf` `.dff` |
| 容器 | `.mp4` `.m4a` `.m4b` `.m4p` |

## 快速开始

### Docker Compose（推荐）

```bash
# 1. 进入项目目录
cd music-tag-editor

# 2. 准备环境变量（设置管理员密码与音乐库路径）
cp .env.example .env
# 编辑 .env，把 ADMIN_PASSWORD 改成你自己的强密码

# 3. 准备音乐目录（或在 .env 中设置 MUSIC_PATH 指向你的音乐库）
mkdir -p music

# 4. 启动（默认拉取 Docker Hub 预构建镜像，支持 amd64 / arm64，无需本地编译）
docker compose up -d

# 如需用本地源码构建，见下方「docker compose 构建方法」

# 5. 打开浏览器并登录
open http://localhost:8000
```

首次启动会自动跳转到登录页，默认账号为 `admin` / `change-me-123456`（仅当未设置 `ADMIN_USER` / `ADMIN_PASSWORD` 时生效）。请**务必在 `.env` 中修改 `ADMIN_PASSWORD`**，或在登录后立即修改默认密码。登录后点击右上角用户名可修改自己的密码；管理员可通过顶栏的用户管理按钮创建其他账号。账号保存在 `config/users.json`，密码使用 PBKDF2 加盐哈希，不会明文存储。

挂载你自己的音乐库：在 `.env` 中设置 `MUSIC_PATH` 为宿主机路径即可，例如：

```bash
MUSIC_PATH=/path/to/your/music
```

对应 `docker-compose.yml` 中的卷映射：

```yaml
volumes:
  - ${MUSIC_PATH:-./music}:/music   # 左侧是宿主机路径
  - ./config:/config
```

完整的 `docker-compose.yml` 示例（项目已提供，默认拉取预构建镜像）：

```yaml
services:
  music-tag-editor:
    image: dh1510/music-tag-editor:latest   # 支持 amd64 / arm64
    container_name: music-tag-editor
    restart: unless-stopped
    ports:
      - "8000:8000"
    volumes:
      - ${MUSIC_PATH:-./music}:/music       # 音乐库
      - ./config:/config                    # 用户与设置持久化
    environment:
      - MUSIC_ROOT=/music
      - CONFIG_DIR=/config
      - TZ=Asia/Shanghai
      - PUID=${PUID:-0}                     # 宿主机 UID，避免挂载权限问题
      - PGID=${PGID:-0}
      - SCRAPER_SOURCES=netease,qq,kugou,kuwo
      - ADMIN_USER=${ADMIN_USER:-admin}
      - ADMIN_PASSWORD=${ADMIN_PASSWORD:-change-me-123456}   # 务必修改
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://localhost:8000/api/health', timeout=3)"]
      interval: 30s
      timeout: 5s
      retries: 3
      start_period: 10s
```

把上面内容保存为 `docker-compose.yml`，与 `.env` 放在同一目录，执行 `docker compose up -d` 即可。

### 环境变量

| 变量 | 默认值 | 说明 |
|------|--------|------|
| `MUSIC_PATH` | `./music` | 宿主机音乐库路径，挂载到容器 `/music`（在 `.env` 中设置） |
| `MUSIC_ROOT` | `/music` | 容器内音乐库根目录 |
| `CONFIG_DIR` | `/config` | 配置与缓存目录 |
| `SCRAPER_SOURCES` | `netease,qq,kugou,kuwo` | 可用的刮削源白名单，逗号分隔（可在「设置」中勾选实际启用哪些） |
| `PUID` / `PGID` | `0` | 容器内运行进程的用户/组 ID，避免挂载目录权限问题；设为宿主机的 `id -u` / `id -g` |
| `ADMIN_USER` | `admin` | 首次启动时创建的管理员用户名（已有 `users.json` 时不生效） |
| `ADMIN_PASSWORD` | `change-me-123456` | 首次启动时创建的管理员密码，**务必在 `.env` 中修改** |
| `HTTP_PROXY` / `HTTPS_PROXY` | — | 网络代理（海外服务器访问国内音乐服务时使用） |
| `TZ` | `Asia/Shanghai` | 时区 |

> 权限提示：默认以 root（PUID/PGID=0）运行。若编辑标签时提示无写入权限，在 `.env` 中设置 `PUID`/`PGID` 为你的宿主机用户 ID（`id -u` / `id -g`），然后 `docker compose up -d` 重建容器即可。刮削源的勾选保存在 `config/settings.json`，重启后保持。

### 本地开发（无 Docker）

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 把音乐放到 ./music 目录（不存在时会自动创建）
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

> 项目内 `music/` 目录附带了 8 个不同格式的示例音频（无声正弦波），可直接用于体验界面功能。

## Docker Hub 镜像

项目已配置 GitHub Actions，push 到 `main` 或打 `v*` 标签时会自动构建 **amd64 + arm64 双架构**镜像并推送到 Docker Hub。

### 使用已发布的镜像（推荐）

预构建镜像 `dh1510/music-tag-editor:latest` 同时支持 **amd64**（x86_64/Intel/AMD）和 **arm64**（Apple Silicon/ARM 服务器），拉取时会自动选择匹配当前机器的架构。

用 Docker Compose 启动（默认即拉取该镜像，无需本地编译）：

```bash
cp .env.example .env      # 设置管理员密码与音乐库路径
docker compose up -d
```

或直接用 `docker run`：

```bash
docker run -d --name music-tag-editor \
  -p 8000:8000 \
  -v /path/to/your/music:/music \
  -v ./config:/config \
  -e ADMIN_USER=admin \
  -e ADMIN_PASSWORD=你的强密码 \
  dh1510/music-tag-editor:latest
```

### docker compose 构建方法

本项目提供两种 Compose 配置，按需选择：

| 方式 | 配置文件 | 说明 | 命令 |
|------|----------|------|------|
| 拉取镜像（默认） | `docker-compose.yml` | 使用 Docker Hub 预构建镜像，最快 | `docker compose up -d` |
| 本地构建 | 上面文件 + `docker-compose.build.yml` | 用当前源码本地编译，离线可用 | `docker compose -f docker-compose.yml -f docker-compose.build.yml up -d --build` |

本地构建生成的镜像名为 `music-tag-editor:local`，不会覆盖 Docker Hub 镜像。修改源码后想立即生效，用第二条命令重建即可：

```bash
# 首次或源码变更后本地构建并启动
docker compose -f docker-compose.yml -f docker-compose.build.yml up -d --build

# 仅重新构建镜像（不重启容器）
docker compose -f docker-compose.yml -f docker-compose.build.yml build

# 查看构建日志
docker compose -f docker-compose.yml -f docker-compose.build.yml logs -f
```

> 提示：`docker compose up -d --build`（只用主文件）不会构建，因为主文件已移除 `build` 段。本地构建务必带上 `-f docker-compose.build.yml` 覆盖文件。

### 本地手动构建多架构镜像

```bash
# 一次性注册 QEMU（arm64 模拟）并创建 builder
docker run --privileged --rm tonistiigi/binfmt --install arm64
docker buildx create --name multiarch --driver docker-container --use
docker buildx inspect --bootstrap

# 构建并推送（先 docker login）
docker login
docker buildx build --platform linux/amd64,linux/arm64 \
  -t dh1510/music-tag-editor:latest --push .

# 只想在本地看结果（不推送）可改用 --load，但 --load 一次仅支持单一架构
docker buildx build --platform linux/amd64 -t music-tag-editor:local --load .
```

验证镜像架构：

```bash
docker buildx imagetools inspect dh1510/music-tag-editor:latest
```

## 使用指南

1. **浏览音乐库** — 左侧目录树点击文件夹，中间列表显示该目录下的音频文件
2. **编辑标签** — 点击任意歌曲，右侧面板显示可编辑字段；修改后点「保存标签」
3. **更换封面** — 点击「更换封面」上传本地图片，或「从链接获取」粘贴图片 URL；保存时写入文件
4. **刮削匹配** — 点「刮削曲库」全局搜索，或在编辑器中点「自动匹配」针对当前歌曲搜索；选中结果点「应用」
5. **刮削歌词** — 编辑器歌词栏右上角「刮削歌词」，仅载入歌词到表单，确认后保存
6. **批量操作** — 勾选多首歌曲后使用「批量编辑」「智能修复」「整理归档」
7. **整理归档** — 支持变量 `{artist}` `{albumartist}` `{album}` `{title}` `{track:02d}` `{year}` `{genre}`；勾选预览模式可先看目标路径

## API 接口

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/health` | 健康检查 |
| GET | `/api/config` | 配置与支持的格式 |
| GET | `/api/browse?path=` | 浏览目录 |
| GET | `/api/files?path=&recursive=` | 扫描音频文件及标签摘要 |
| GET | `/api/tags?path=` | 读取完整标签 |
| POST | `/api/tags` | 写入标签与封面 |
| POST | `/api/tags/batch` | 批量写入 |
| GET | `/api/cover?path=` | 读取内嵌封面 |
| GET | `/api/proxy-image?url=` | 代理远程图片 |
| POST | `/api/scrape/search` | 多源并发搜索 |
| POST | `/api/scrape/match` | 自动匹配文件 |
| POST | `/api/scrape/apply` | 应用刮削结果到文件 |
| POST | `/api/repair` | 批量智能修复 |
| POST | `/api/organize` | 目录整理 |

## 刮削源说明

| 来源 | 搜索 | 歌词 | 封面 | 备注 |
|------|------|------|------|------|
| 网易云音乐 | ✅ | ✅ | ✅（详情接口补全） | 搜索接口不返回封面，兜底逻辑会拉取详情 |
| QQ音乐 | ✅ | ✅ | ✅ | 封面使用 albummid 拼接 |
| 酷狗音乐 | ✅ | ✅ | ✅ | 歌词需二次请求（搜索候选 → 下载 LRC） |
| 酷我音乐 | ✅ | ⚠️ | ⚠️ | 新版 Web API 需签名；使用公开旧版搜索接口，其余字段由多源兜底补齐 |

所有接口均为公开非官方接口，可能随平台调整而变化。项目采用多源兜底设计，单一来源失效不会导致整体不可用。

## 技术架构

```
music-tag-editor/
├── app/
│   ├── main.py              # FastAPI 路由与业务编排
│   ├── metadata.py          # 全格式标签统一读写（mutagen）
│   ├── scanner.py           # 目录扫描与文件整理
│   ├── config.py            # 环境变量配置
│   ├── scrapers/
│   │   ├── base.py          # 统一数据模型与 HTTP 基类
│   │   ├── netease.py / qq.py / kugou.py / kuwo.py
│   │   └── manager.py       # 并发调度、去重、兜底补全
│   └── static/              # 原生 JS 前端（无构建步骤）
├── Dockerfile
├── docker-compose.yml            # 默认：拉取 Docker Hub 预构建镜像
├── docker-compose.build.yml      # 覆盖：本地源码构建
├── .github/workflows/
│   └── docker-publish.yml        # CI：amd64 + arm64 自动构建推送
└── requirements.txt
```

## 安全说明

- 所有文件路径均限制在音乐库根目录内，防止目录穿越
- 标签写入直接作用于原始文件，建议先备份重要曲库
- 应用内置账号登录（PBKDF2 加盐哈希）；首次启动务必修改默认管理员密码，外网访问仍建议前置反向代理与 HTTPS

## 许可证

MIT
