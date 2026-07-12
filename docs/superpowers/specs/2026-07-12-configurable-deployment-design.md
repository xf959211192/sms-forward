# 可配置设备部署设计

## 目标

将当前写死的 USB 随身 WiFi 参数改为 Docker Compose 环境配置，并把 README 重写为新手可以按自己的 NAS、网卡和设备后台地址完成部署的教程。

## 配置接口

项目提供 `.env.example`，用户复制为 `.env` 后填写：

- `TARGET_MAC`：目标 USB 网卡 MAC，唯一的强识别依据。
- `TARGET_USB_ID`：可选 USB VID:PID，仅辅助核验。
- `DEVICE_IP`：随身 WiFi 管理后台 IPv4 地址。
- `NETNS_NAME`：隔离设备网络的命名空间名称。
- `NETNS_ADDRESS`：命名空间内目标网卡使用的 IPv4 CIDR。
- `WEB_PORT`：Web UI 监听端口。
- `TZ`：容器时区。

`.env` 不保存设备后台密码或 SMTP 授权码；这些秘密继续通过 Web UI 写入权限受限的 SQLite。`.gitignore` 必须忽略 `.env`。

## 配置加载与安全校验

`app/config.py` 提供可独立测试的运行配置加载器。启动时规范化 MAC 大小写，并校验 MAC、可选 USB ID、IPv4 地址、CIDR、命名空间名称和端口。`DEVICE_IP` 必须属于 `NETNS_ADDRESS` 对应网段，且不能是网络地址或广播地址。

允许的唯一路由根据 `NETNS_ADDRESS` 自动推导，设备读取、认证和发送 URL 根据 `DEVICE_IP` 自动生成。非法配置在应用启动阶段以中文错误终止，禁止在配置含糊时移动任何网卡。

## Compose 与运行方式

`compose.yaml` 使用 `${变量:-默认值}`，因此未创建 `.env` 时保持当前部署参数。Gunicorn 和健康检查均使用 `WEB_PORT`。容器继续使用 `privileged: true`、`network_mode: host`、可写 `/var/run/netns` 和只读 `/sys`，不配置 `ports`。

NAS 验收脚本读取相同环境配置，不再写死 MAC、命名空间地址、路由或 Web 端口。

## README 信息架构

README 按新手的真实操作顺序组织：适用范围、风险、准备清单、查找 MAC/USB ID/设备 IP、下载项目、填写 `.env`、Compose 部署、网页首次配置、收发验证、状态解释、更新备份卸载和常见故障。每个命令说明用途和预期结果。

文档明确兼容边界：参数化解决同类中兴 GoForm 设备的地址差异，不保证其他厂商或不同 API 协议的设备可直接使用。

## 测试与验收

- 单元测试覆盖默认配置、自定义配置、路由推导和所有非法输入。
- 现有网络命名空间、短信读取、发送和 Web 测试保持通过。
- Ruff、pytest、`docker compose config` 和 `git diff --check` 全部通过。
- 生产部署后检查容器健康、UI、目标 MAC 所在空间、命名空间地址、唯一直连路由和设备 API。
