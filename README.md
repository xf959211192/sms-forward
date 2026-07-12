# 飞牛 NAS 短信转发服务

这是一个可直接部署到飞牛 NAS 的 Docker Compose 项目。它会按你填写的
USB 随身 WiFi 网卡 MAC 地址精确识别设备，把网卡放入独立的 Linux 网络
命名空间，读取并解码短信，再通过 QQ 邮箱转发。网页同时提供状态查看、
邮箱配置、短信转发设置和受控的单条短信发送功能。

> 本项目不是只支持示例设备。第一次部署时，请务必把 `.env` 中的
> `TARGET_MAC` 改成你自己设备的 MAC 地址。

## 功能与安全边界

- 按 MAC 精确识别 USB 网卡，不依赖可能变化的 `enx...` 接口名。
- USB ID 只做辅助核验，设备拔出、重新插入或接口重新枚举后会自动恢复。
- 启动前处理 NetworkManager，防止 USB 网卡影响 NAS 默认路由。
- 设备请求只在 `sms-test` 网络命名空间执行；QQ SMTP 始终从 NAS 正常网络出口发送。
- `sms-test` 只有设备网段的直连路由，发现 `default` 或其他路由时会主动清理并暂停读取。
- Flask 关闭 debug 和 reloader，Gunicorn 只启动一个进程，确保只有一个后台工作线程。
- 首次读取只建立历史短信基线，不会把设备中已有短信全部转发出去。
- 单条短信发送默认关闭，带二次确认、一次性令牌和每分钟最多 3 条的限制。
- 页面没有登录功能，只适合可信局域网，禁止直接暴露到公网。

当前正式版本使用 `privileged: true` 和 `network_mode: host`，因为容器需要
移动物理网卡并维护网络命名空间。`/var/run/netns` 以可写方式挂载；host
网络模式下不配置 `ports` 映射。

## 一、准备工作

你需要：

1. 一台已安装 Docker 和 Docker Compose 的飞牛 NAS。
2. 一个能在浏览器中打开管理后台、并能正常收发短信的 USB 随身 WiFi。
3. 一个 QQ 邮箱，以及 QQ 邮箱生成的 SMTP 授权码。授权码不是 QQ 登录密码。
4. 能通过飞牛终端或 SSH 执行命令的 NAS 用户。

检查 Docker：

```bash
docker --version
docker compose version
```

两条命令都能显示版本号才可以继续。

## 二、找到自己设备的参数

### 1. 找到网卡 MAC

先把 USB 随身 WiFi 插到 NAS，在飞牛终端执行：

```bash
ip -o link show
```

找到新出现的 USB 网卡。接口名可能是 `enx...`、`usb0` 或其他名称。查看
指定接口的 MAC，例如接口名为 `enx123456789abc`：

```bash
cat /sys/class/net/enx123456789abc/address
```

输出会类似 `34:4b:50:00:00:00`。把实际输出填写到 `.env` 的
`TARGET_MAC`，不要照抄示例值。MAC 必须使用六组十六进制和英文冒号。

如果分不清哪一个是 USB 网卡，可以先执行一次 `ip -o link show`，插入
设备后再执行一次，对比新增接口。

### 2. 找到 USB ID（可选）

执行：

```bash
lsusb
```

输出中的 `ID 19d2:0581` 就是“厂商 ID:产品 ID”。把你设备的值填入
`TARGET_USB_ID`。不知道或系统没有 `lsusb` 时可以留空；识别设备仍以 MAC
为唯一依据。

### 3. 确认设备管理地址

浏览器进入随身 WiFi 管理后台时，地址常见为 `192.168.0.1`。这里只填写
IPv4 地址，不要填写 `http://`、端口或路径。若设备后台是 `192.168.8.1`，
后面的容器地址也要改成同网段，例如 `192.168.8.101/24`。

## 三、下载项目

推荐在 NAS 上使用 Git：

```bash
cd /vol1/1000
git clone https://github.com/xf959211192/sms-forward.git
cd sms-forward
```

如果 NAS 没有 Git，也可以在电脑下载仓库 ZIP，解压后把整个
`sms-forward` 文件夹上传到 `/vol1/1000/sms-forward`。

不要覆盖同级的 `sms-forward-test`，它是独立的测试目录。

## 四、创建并修改 `.env`

在项目目录执行：

```bash
cd /vol1/1000/sms-forward
cp .env.example .env
vi .env
```

按自己的设备修改。示例：

```dotenv
TARGET_MAC=34:4b:50:00:00:00
TARGET_USB_ID=19d2:0581
DEVICE_IP=192.168.0.1
NETNS_NAME=sms-test
NETNS_ADDRESS=192.168.0.101/24
WEB_PORT=18083
TZ=Asia/Shanghai
```

各项含义：

- `TARGET_MAC`：必改项，USB 网卡真实 MAC，用于唯一识别设备。
- `TARGET_USB_ID`：可选辅助校验；格式为 `1234:abcd`，不知道可留空。
- `DEVICE_IP`：随身 WiFi 管理后台 IPv4 地址，默认 `192.168.0.1`。
- `NETNS_NAME`：隔离网络空间名称，通常保持 `sms-test`。
- `NETNS_ADDRESS`：容器访问设备时使用的地址，必须与 `DEVICE_IP` 同网段，
  不能与设备或局域网内其他设备冲突。
- `WEB_PORT`：网页端口，默认 `18083`；被占用时可换成 1–65535 内的空闲端口。
- `TZ`：时区，中国大陆保持 `Asia/Shanghai`。

程序启动时会严格校验 MAC、USB ID、IP、网段和端口。配置错误时容器会
停止，并在日志中给出中文原因。`.env` 已被 Git 忽略，不会上传到 GitHub。

## 五、启动服务

```bash
cd /vol1/1000/sms-forward
mkdir -p data logs
chmod 700 data logs
docker compose config
docker compose up -d --build
docker compose ps
```

`docker compose ps` 中应只有一个 `sms-forward-app`，稍等后状态应为
`healthy`。查看启动日志：

```bash
docker compose logs --tail=200
```

在同一局域网的电脑或手机打开：

```text
http://你的NAS地址:18083
```

例如 NAS 地址为 `192.168.15.17`，则访问
`http://192.168.15.17:18083`。如果修改过 `WEB_PORT`，使用修改后的端口。

## 六、首次网页设置

1. 打开“短信设置”。如果随身 WiFi 后台需要登录，填写设备后台密码并保存。
2. 打开“邮箱设置”，填写发件 QQ 邮箱、QQ SMTP 授权码和收件邮箱。
3. 先使用页面中的测试功能确认 QQ SMTP 可用。
4. 回到“短信设置”，确认设备在线后启用自动转发。
5. 如需从网页发短信，再单独启用“允许发送短信”。

QQ 邮箱授权码需要在 QQ 邮箱网页的账号设置中开启 SMTP 服务后生成。不要
填写 QQ 登录密码。设备密码和 SMTP 授权码保存在权限受限的 SQLite 数据库
中，网页与状态接口不会回显明文。

## 七、验证部署

连接 USB 随身 WiFi 后运行自动验收：

```bash
cd /vol1/1000/sms-forward
sh scripts/validate-nas.sh
```

脚本会验证 Compose、构建和启动、单实例、Web UI、目标 MAC、网络空间、
地址、路由、短信接口、历史基线和持久化数据库。首次执行可能需要下载镜像。

也可以手工检查：

```bash
docker compose ps
docker compose logs --tail=200
docker compose exec -T sms-forward-app ip netns list
docker compose exec -T sms-forward-app ip netns exec sms-test ip -br address
docker compose exec -T sms-forward-app ip netns exec sms-test ip route
curl --fail http://127.0.0.1:18083/api/status
```

正常情况下，`sms-test` 内目标网卡只有你设置的地址，例如
`192.168.0.101/24`；路由只有 `192.168.0.0/24` 直连路由，绝不能出现
`default`。网页状态区会显示目标网卡所在空间、实际路由和 SMTP 当前出口。

## 八、收短信与发短信

新短信会被解码后写入 `data/sms-forward.db`，启用自动转发且邮箱配置正确时，
会通过 QQ SMTP 转发。设备中部署前已有的短信只标记为历史记录。

“发送短信”页面每次只允许一个号码和一条正文。发送前必须勾选二次确认，
每分钟最多发送 3 条。未知设备返回值会记录为失败且不自动重试。本项目不提供群发、
批量导入、联系人群组或定时发送。

## 九、更新、备份、停止和卸载

更新前建议备份数据：

```bash
cd /vol1/1000/sms-forward
tar -czf "../sms-forward-backup-$(date +%Y%m%d-%H%M%S).tar.gz" data logs .env
```

使用 Git 安装时更新：

```bash
cd /vol1/1000/sms-forward
git pull --ff-only
docker compose up -d --build
sh scripts/validate-nas.sh
```

停止或恢复：

```bash
docker compose stop
docker compose start
```

卸载容器但保留短信、设置和日志：

```bash
docker compose down
```

`docker compose down` 不会删除绑定挂载的 `data/`、`logs/` 和 `.env`。只有在
确认不再需要历史短信和配置、并已做好备份后，才手工删除项目目录。

## 十、常见问题排查

### 1. 网页打不开

确认容器和端口：

```bash
docker compose ps
ss -lntp | grep 18083
docker compose logs --tail=200
```

检查是否使用了正确的 NAS IP 和 `WEB_PORT`，以及飞牛防火墙是否允许局域网访问。

### 2. 容器反复重启

运行 `docker compose logs --tail=200`。最常见原因是 `.env` 中 MAC、USB ID、
IP、CIDR 或端口格式错误。修改后执行 `docker compose up -d --build`。

### 3. 页面显示“未发现目标网卡”

重新执行 `ip -o link show`，核对 `.env` 中 `TARGET_MAC`。不要把接口名或
设备管理地址当作 MAC。拔插设备后后台线程会自动重新识别，无需重启容器。

### 4. USB ID 不匹配

执行 `lsusb` 核对。如果系统无法提供 USB ID，可把 `TARGET_USB_ID=` 留空。
MAC 仍然必须正确。

### 5. 设备在线但管理后台无法访问

核对 `DEVICE_IP` 与 `NETNS_ADDRESS` 是否同网段且地址不冲突。例如设备为
`192.168.8.1` 时，可使用 `192.168.8.101/24`，不能继续使用
`192.168.0.101/24`。

### 6. `sms-test` 不存在或丢失

查看容器日志。后台会自动重建命名空间并重新移动网卡：

```bash
docker compose logs --tail=200
docker compose exec -T sms-forward-app ip netns list
```

### 7. 路由中出现 `default`

服务会删除不安全路由并暂停短信读取。检查是否有其他程序或 NetworkManager
持续管理该 USB 网卡，不要手工给 `sms-test` 添加默认路由。

### 8. 短信接口要求登录

在网页“短信设置”填写随身 WiFi 管理后台密码。保存后观察设备状态和日志。
留空保存不会清除已经保存的密码。

### 9. 收到短信但没有邮件

确认已启用自动转发，QQ SMTP 使用的是授权码，发件地址与授权码属于同一个
QQ 邮箱。页面状态中的 SMTP 出口应是 NAS 正常网络，而不是 `sms-test`。

### 10. 首次启动没有转发旧短信

这是安全设计。首次成功读取只建立历史基线，避免一次性发送设备中的全部旧
短信；基线完成后收到的新短信才会进入转发流程。

### 11. 网页发短信失败或对方收到空白

先确认已部署最新版本并重新构建镜像：

```bash
git pull --ff-only
docker compose up -d --build
docker compose logs --tail=200
```

然后用简短数字和中文各测试一次。当前版本会按设备接口要求编码正文，不应把
明文参数错误地当作空正文发送。

### 12. 端口 18083 被占用

把 `.env` 的 `WEB_PORT` 改成其他空闲端口，例如 `18084`，再执行：

```bash
docker compose up -d --build
```

host 网络模式下不要自行添加 `ports:` 映射。

## 本地开发

Windows PowerShell：

```powershell
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements-dev.txt
.venv/Scripts/python.exe -m pytest tests -q
.venv/Scripts/python.exe -m ruff check app tests
```

Linux：

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest tests -q
.venv/bin/python -m ruff check app tests
```

## 数据与隐私说明

- 短信正文、设备密码和邮箱授权码属于敏感数据，请保护 `data/`、`.env` 和备份。
- 不要把 `.env`、数据库、日志、授权码或私钥提交到 GitHub。
- 项目不会删除设备中的短信，也不会修改 IMEI 或固件。
- 项目不会创建 systemd、crontab 或其他 NAS 系统级定时任务。
- 若要提供日志排查问题，请先检查并遮盖手机号码、短信正文和邮箱信息。
