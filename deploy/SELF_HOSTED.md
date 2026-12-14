# Daylight V2 自托管

Daylight 将项目、任务、日历和创意工作室放在同一个浏览器工作台里。这个发布包用于独立运行个人实例。首次启动会创建空工作台并生成私有登录密码。

## 首次启动

1. 安装并启动支持 Linux 容器的 Docker Engine 28 或更新版本，以及支持 `up --wait` 的 Docker Compose。Windows 和 macOS 可以使用 Docker Desktop，Linux 可以使用 Docker Engine 和 Compose 插件。[Docker 回环端口规则](https://docs.docker.com/engine/network/port-publishing/)
2. 解压到固定目录，在含 `compose.yaml` 的目录打开终端。首次构建需要联网下载 Python、Node 基础镜像和依赖。

   ```sh
   docker compose up -d --build --wait
   docker compose exec -T daylight python -m deploy.selfhost password
   ```

3. 打开 [http://localhost:8765/](http://localhost:8765/)，使用终端显示的密码登录。在工作台新建项目或进入「创意工作室」。

默认端口仅绑定本机回环地址。如果 8765 被占用，复制 `selfhost.env.example` 到同一目录的 `.env`，修改 `DAYLIGHT_PORT` 后重新启动，并在浏览器使用新端口。工作台按 `DAYLIGHT_TIMEZONE` 显示日期。

在远程服务器上运行时，可以通过 SSH 将服务器的 8765 转到你电脑的 8765，再打开同一个本机地址。使用 HTTPS 反向代理时，把代理上游指向服务器的 `127.0.0.1:8765`，将 `DAYLIGHT_APP_ORIGIN` 设为用户实际访问的 HTTPS URL，`DAYLIGHT_ALLOWED_HOSTS` 包含对应域名和 `127.0.0.1`，并启用 `DAYLIGHT_SESSION_SECURE=true`。

## 停止、重启和升级

```sh
docker compose stop
docker compose up -d --wait
```

项目、任务、Studio 文件、附件和历史版本由 Docker 的 `workspace` 命名卷持久化。密码也由该卷保存。普通 `docker compose down` 保留数据卷，`docker compose down -v` 会删除它。升级前先备份，保留原 Compose 项目名（默认由目录名决定）和 `.env`，在原项目目录更新发布文件，再执行 `docker compose up -d --build --wait`。跨目录迁移时可使用下方恢复流程。

## 备份到电脑

让 Daylight 保持运行。下例使用 `first` 作为备份名，每次备份可换一个名称。命令在 ZIP 解压目录内执行。

```sh
docker compose exec -T daylight python -m deploy.selfhost backup first
docker compose cp daylight:/var/lib/daylight/.transfer/daylight-backup-first ./daylight-backup-first
```

确认电脑上生成的 `daylight-backup-first/` 含 `manifest.json` 和 `workspace.sqlite`。备份包含私人业务数据，将它保存在你控制的存储中。工作台的登录密码另存在数据卷中。

## 恢复备份

把备份文件夹放到发布包目录。下例把它恢复到全新的 `recovered` 数据目录，当前工作台仍可查看。每次恢复使用一个新名字。

```sh
docker compose cp ./daylight-backup-first daylight:/var/lib/daylight/.transfer/daylight-import-recovered
docker compose exec -T --user root daylight python -m deploy.selfhost restore recovered
```

恢复工具核对清单哈希与数据库完整性。确认命令成功后，在 `.env` 中设置 `DAYLIGHT_DATA_SLOT=recovered`。没有 `.env` 时，先从 `selfhost.env.example` 复制一份。执行：

```sh
docker compose up -d --wait
```

使用目标实例的工作台密码重新登录。检查项目和 Studio 文件后继续使用恢复后的工作台。需要回到原工作台时，将 `DAYLIGHT_DATA_SLOT` 改回原值（首次安装通常是 `workspace`），再执行同一条启动命令。

## 功能范围

发布包启动浏览器工作台和 Studio。MCP、OAuth、远程客户端和站点发布可作为单独部署接入。本包的备份流程覆盖工作台数据库。
