# 配置容器部署

`docker-compose.prod.yml` 包含后端、前端、Nginx、PostgreSQL、Redis 和证书续期服务。它使用独立项目名和数据库卷，数据库端口不映射到宿主机。执行前需具备域名、可签发证书的主机和 Docker Compose。

1. 将 `deploy/.env.production.example` 复制为 `deploy/.env.production`。设置 `POSTGRES_PASSWORD`、模型配置和凭证。
2. 将 `deploy/nginx/offerpilot.conf` 中的示例域名替换为实际域名。配置保存为 UTF-8 无 BOM。
3. 首次启动 Nginx 前签发证书。替换命令中的域名和邮箱：

```sh
docker compose -f docker-compose.prod.yml run --rm --entrypoint "" certbot certonly --standalone -d <域名> --agree-tos -m <邮箱>
```

4. 构建并启动服务：

```sh
docker compose -f docker-compose.prod.yml up -d --build
docker compose -f docker-compose.prod.yml logs -f backend
```

后端入口执行 `alembic upgrade head`。部署完成后验证 `/health`、面试请求、Trace 查询和通过 Nginx 的 SSE。

## 验证 Nginx 修改

修改配置后运行：

```sh
docker compose -f docker-compose.prod.yml run --rm nginx nginx -t
```

API 的 Nginx 配置关闭代理缓冲和 gzip，并设置长读取超时。打开缓冲会延迟 SSE，造成页面一次显示完整响应。`Connection ""` 保留上游 keepalive。

这些文件提供部署步骤，不表示已经在某个服务器上线。容器构建、证书签发和目标环境流式响应需分别验收。
