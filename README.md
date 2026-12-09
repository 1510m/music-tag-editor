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

## 安装与运行

预构建镜像 `dh1510/music-tag-editor:latest` 同时支持 **amd64**（x86_64/Intel/AMD）和 **arm64**（Apple Silicon/ARM 服务器），拉取时自动选择匹配当前机器的架构。

### Docker Compose（推荐）

```bash
# 1. 进入项目目录
cd music-tag-editor

# 2. 准备环境变量（设置管理员密码与音乐库路径）
cp .env.example .env
# 编辑 .env，把 ADMIN_PASSWORD 改成你自己的强密码

# 3. 启动（默认拉取 Docker Hub 预构建镜像，无需本地编译）
docker compose up -d

# 4. 打开浏览器并登录
open http://localhost:8000
```

首次启动会跳转到登录页，默认账号 `admin` / `change-me-123456`（仅在未设置 `ADMIN_USER` / `ADMIN_PASSWORD` 时生效）。**务必在 `.env` 中修改 `ADMIN_PASSWORD`**，或在登录后立即修改。账号保存在 `config/users.json`，密码使用 PBKDF2 加盐哈希，不会明文存储。

完整的 `docker-compose.yml` 示例（项目已提供）：

```yaml
services:
  music-tag-editor:
    image: dh1510/music-tag-editor:latest   # 支持 amd64 / arm64
    container_name: music-tag-editor
    restart: unless-stopped
    ports:
      - "8000:8000"
    volumes:
      - ${MUSIC_PATH:-./music}:/music       # 音乐库（左侧为宿主机路径）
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

挂载自己的音乐库：在 `.env` 中设置 `MUSIC_PATH=/path/to/your/music` 即可。

### 环境变量

| 变量 | 默认值 | 说明 |
|------|--------|------|
| `MUSIC_PATH` | `./music` | 宿主机音乐库路径，挂载到容器 `/music`（在 `.env` 中设置） |
| `MUSIC_ROOT` | `/music` | 容器内音乐库根目录 |
| `CONFIG_DIR` | `/config` | 配置与缓存目录 |
| `SCRAPER_SOURCES` | `netease,qq,kugou,kuwo` | 可用的刮削源白名单，逗号分隔 |
| `PUID` / `PGID` | `0` | 容器内运行进程的用户/组 ID，避免挂载目录权限问题；设为宿主机的 `id -u` / `id -g` |
| `ADMIN_USER` | `admin` | 首次启动时创建的管理员用户名（已有 `users.json` 时不生效） |
| `ADMIN_PASSWORD` | `change-me-123456` | 首次启动时创建的管理员密码，**务必在 `.env` 中修改** |
| `HTTP_PROXY` / `HTTPS_PROXY` | — | 网络代理（海外服务器访问国内音乐服务时使用） |
| `TZ` | `Asia/Shanghai` | 时区 |

> 权限提示：默认以 root 运行。若编辑标签时提示无写入权限，在 `.env` 中设置 `PUID`/`PGID` 为宿主机用户 ID（`id -u` / `id -g`）后重建容器。

### 其他运行方式

不用 Docker Compose，直接用 `docker run`：

```bash
docker run -d --name music-tag-editor \
  -p 8000:8000 \
  -v /path/to/your/music:/music \
  -v ./config:/config \
  -e ADMIN_USER=admin \
  -e ADMIN_PASSWORD=你的强密码 \
  dh1510/music-tag-editor:latest
```

用本地源码构建镜像（镜像名 `music-tag-editor:local`，不覆盖 Docker Hub 镜像）：

```bash
docker compose -f docker-compose.yml -f docker-compose.build.yml up -d --build
```

不用 Docker，直接运行源码：

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

## 注意事项

- 标签写入直接作用于原始文件，建议先备份重要曲库。
- 首次启动务必修改默认管理员密码；外网访问建议前置反向代理与 HTTPS。

## 许可证

MIT
