# 拾知部署

## 单用户应用

应用使用 SQLite，学习记录保存在 `state/study.sqlite3`。运行应用只需 `app.compose.yaml`，下方的 PostgreSQL、Valkey 和 Garage 是可选的独立服务。

在安装了 Docker Compose、Node.js 和 npm 的 Linux 主机上，从项目根目录准备首次部署。

~~~bash
(cd web && npm ci && npm run build)
install -d -m 0700 config state
cp -n .env.example config/app.env
~~~

按需编辑 `config/app.env`。为网页登录设置用户名和随机密码，用户名不能包含英文冒号。将 `用户名:密码` 按 UTF-8 编码，不附加换行，将 SHA-256 摘要的十六进制文本写入 `config/web.sha256`。请用密码管理器保存随机密码，不要将明文或摘要提交到 Git。

容器以用户 10001 运行。让它能写入 `state/`，并能只读访问两个配置文件。首次部署可执行以下命令。

~~~bash
sudo chown 10001:10001 state config/app.env config/web.sha256
sudo chmod 0400 config/app.env config/web.sha256
docker compose -f deploy/app.compose.yaml up -d --build --wait
docker compose -f deploy/app.compose.yaml ps
~~~

应用仅监听宿主机的 `127.0.0.1:18741`。在主机上打开 <http://127.0.0.1:18741/> 登录。远程访问可以通过 SSH 转发本地端口，也可以在自己的 HTTPS 站点中引入 [Nginx 配置](shizhi.nginx.conf)，从 `/shizhi/` 访问。请勿直接对外开放开发服务器。

登录会话由单个进程管理，有效期为七天，退出或应用重启后失效。HTTPS 站点的 Cookie 路径为 `/shizhi/`，本机 HTTP 访问的路径为 `/`。

更新配置后，执行 `docker compose -f deploy/app.compose.yaml up -d --force-recreate --wait` 重新挂载文件。升级应用时重新构建前端和镜像，并保留 `config/` 和 `state/`。

## 可选基础服务

单机 Docker Compose 项目名为 `shizhi`。三个常驻服务仅接入 `shizhi_private` 内部网络，均使用独立命名卷，无宿主机端口映射。应用接入时可在同一份编排中给 Python 服务连接内部网络和单独的出站网络。仅让 Python 服务访问数据，浏览器通过 HTTP 和 SSE 访问应用。

| 服务 | 编排内地址 | 应用配置 |
| --- | --- | --- |
| PostgreSQL + pgvector | `postgres:5432` | 数据库 `shizhi`，模式 `app`，运行账号 `shizhi_app`，迁移账号 `shizhi_migrator` |
| Valkey | `valkey:6379` | 默认账号，128 MiB 数据上限，启用 AOF，内存满时拒绝新写入 |
| Garage S3 | `http://garage:3900` | 区域 `garage`，路径式访问，私有桶 `shizhi-materials`，配额 10 GiB |

## 启动与复查

在装有 Docker Engine、现代 Compose 插件、Bash 和 OpenSSL 的 Linux 服务器上，以 root 身份将本目录的配置和脚本放到权限为 0700 的专用目录。不要覆盖已有的 secrets 目录。确认项目名和卷名没有被其他项目使用。然后运行以下命令。

~~~bash
cd /opt/shizhi
bash bootstrap.sh
docker compose -p shizhi ps
bash verify.sh
~~~

首次运行会生成随机口令，创建数据库角色、向量扩展和对象存储桶。后续运行会沿用已有密钥并检查服务状态。初始化 SQL 只在新数据库卷上执行。应用应仅读取 `pg_app`、`valkey_password`、`s3_access_key`、`s3_secret_key` 四个文件。迁移进程单独使用 `pg_migrator`。不要将整个密钥目录挂载到应用中。更新镜像时需核对服务用户 UID 与数据目录。

验证脚本检查账号权限，在回滚事务内演示带知识库过滤和防环的两跳先修查询，读写一个短时缓存键，并通过一次性检查容器验证私有桶读写及匿名访问拒绝。示例使用合成向量，未接入真实资料、模型或生产租户策略。

## 运维边界

仅在本目录操作 `docker compose -p shizhi`。暂停时使用 `docker compose -p shizhi stop`。删除卷会丢失数据。PostgreSQL 数据、Valkey AOF、Garage 元数据和对象分别保存在 `shizhi_pgdata`、`shizhi_cache`、`shizhi_objects` 三个卷中。桶配额仅限制对象逻辑大小，另需监控宿主机剩余空间、容器内存和 AOF 重写状态。

生产接入前要完成用户鉴权、租户隔离与应用迁移，并安排加密异机备份和恢复演练。备份应覆盖数据库、对象和元数据、密钥与编排配置。单机单副本无法抵御整机故障。
