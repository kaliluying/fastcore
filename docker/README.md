# Docker Compose 部署指南

## 1. 准备环境变量

```bash
cp docker/.env.example docker/.env
```

修改 `docker/.env` 中的 `SECRET_KEY`（至少 32 位随机字符）、`MYSQL_ROOT_PASSWORD` 和 `REDIS_PASSWORD`。若部署在 HTTPS 域名下，将 `REFRESH_COOKIE_SECURE=true`。

（可选）如需启用公网 IP 离线归属地解析，先下载离线库：

```bash
cd backend && uv run python scripts/download_ip2region.py
```

## 2. 启动全栈服务

在仓库根目录执行：

```bash
./deploy.sh up
```

常用维护命令：

```bash
./deploy.sh status   # 查看容器状态
./deploy.sh logs     # 跟踪查看服务日志
./deploy.sh rebuild  # 重新构建镜像并启动
./deploy.sh down     # 停止并移除容器
```

启动后访问 `http://127.0.0.1:${WEB_PORT:-8080}`（默认账号见后端初始化种子输出或开发说明）。
