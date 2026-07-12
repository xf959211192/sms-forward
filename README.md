# 飞牛 NAS 短信转发服务

这是一个独立 Docker Compose 项目：精确识别 MAC 为 `34:4b:50:00:00:00` 的 USB 随身 WiFi，在 `sms-test` 网络命名空间中只读短信接口，解码 UCS2/UTF-16BE，保存到 SQLite，并通过默认网络空间中的 QQ SMTP 转发新短信。

## 安全边界

- 仅按目标 MAC 匹配；`19d2:0581` 只作辅助校验，不匹配所有 `enx*`。
- `sms-test` 仅允许 `192.168.0.101/24` 和 `192.168.0.0/24` 直连路由，发现 default 或其他路由会删除并暂停读取至状态安全。
- 短信请求仅通过 `ip netns exec sms-test`；SMTP 不进入该命名空间。
- 不删除或修改设备短信，不发送短信，不修改 IMEI、固件、Docker 网络或宿主机默认路由。
- 不创建 systemd、crontab、青龙任务，不写 `/etc`、`/usr/local/bin`。
- UI 无登录，仅允许局域网访问，切勿通过端口转发、反向代理或 Tunnel 暴露公网。

## 为什么需要高权限

首个正式版本使用 `privileged: true` 和 `network_mode: host`。前者用于创建网络命名空间并移动物理 USB 网卡；后者让 Web UI 和 QQ SMTP 使用 NAS 的正常网络空间，同时避开已有 Docker 网桥与随身 WiFi 同为 `192.168.0.1` 的冲突。`/var/run/netns` 必须可写；完整 `/sys` 以只读方式挂载，确保接口 sysfs 符号链接可解析并支持 USB 辅助识别。host 模式不配置 `ports`。

## 部署到飞牛

将整个项目复制到 `/vol1/1000/sms-forward`，不要删除现有 `sms-forward-test`。在飞牛终端执行：

```bash
cd /vol1/1000/sms-forward
mkdir -p data logs
chmod 700 data logs
docker compose config
docker compose build
docker compose up -d
curl --fail http://127.0.0.1:18083/api/status
```

连接随身 WiFi 后，可运行完整自动验收（会构建并启动项目，不删除任何数据）：

```bash
cd /vol1/1000/sms-forward
sh scripts/validate-nas.sh
```

也可在飞牛 Docker UI 中选择该目录的 `compose.yaml` 创建独立项目。容器名为 `sms-forward-app`，访问地址为 `http://192.168.15.17:18083`。

首次成功读取会把设备现有短信全部标记为历史短信且不发邮件；数据库建立基线后才把新 ID 作为待转发。如果随身 WiFi 后台启用了登录，请先在“短信设置”填写设备后台密码；密码只保存在权限受限的 SQLite 中，留空保存会保留旧值，页面和 API 不回显。随后在“邮箱设置”填写发件 QQ 邮箱、SMTP 授权码和收件邮箱，再到“短信设置”启用自动转发。

## 飞牛端真实网络验收

```bash
docker compose ps
docker compose logs --tail=200
ip netns list
ip netns exec sms-test ip -br address
ip netns exec sms-test ip route
ip netns exec sms-test curl --fail --silent --show-error 'http://192.168.0.1/goform/goform_get_cmd_process?cmd=sms_data_total&page=0&data_per_page=500&mem_store=1&tags=10&order_by=order+by+id+desc&hide=Young'
```

验收时路由输出只能包含 `192.168.0.0/24 dev <目标接口> scope link`，绝不能包含 `default`。SMTP 未配置时日志不应出现 SMTP 连接尝试。

## 日志、停止与卸载

```bash
cd /vol1/1000/sms-forward
docker compose logs -f
docker compose stop
docker compose down
```

`docker compose down` 不会删除 `data/` 和 `logs/` 绑定目录。确认不再需要历史数据后可自行备份并删除项目目录；服务不会在系统中留下定时任务或守护服务。

## 单条短信发送

“发送短信”页面提供受控的单条短信发送能力。该功能默认关闭，必须先在“短信设置”中显式启用。每次只能填写一个号码和一条正文，提交前必须勾选二次确认；系统使用一次性令牌防止刷新重复创建，并限制每分钟最多 3 条。

本项目不提供群发、批量导入、联系人群组或定时发送。发送任务由唯一后台线程串行处理，未知设备结果按失败记录且不自动重试。Docker 日志只记录任务 ID、遮罩号码和正文长度，不打印完整正文或设备认证信息。

## 本地开发与排错

```bash
python -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -v
.venv/bin/python -m ruff check .
```

常见问题：设备离线时检查 MAC 和 USB 连接；命名空间不安全时查看 UI 路由及容器日志；邮件失败时确认 QQ 邮箱已开启 SMTP、使用授权码而非登录密码，并检查 UI 显示的 SMTP 当前出口。
