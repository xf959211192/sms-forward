# 可配置设备部署实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让新手通过 `.env` 填写自己的设备参数完成飞牛 NAS 部署，并获得完整、可验证的中文教程。

**Architecture:** 使用不可变 `RuntimeConfig` 集中解析和校验环境变量，再导出当前模块所需常量以保持组件边界稳定。Compose、Gunicorn、设备 API 和 NAS 验收脚本消费同一组配置，README 以 `.env.example` 为唯一配置说明来源。

**Tech Stack:** Python 3.12、Flask、pytest、Docker Compose、POSIX shell、Linux network namespace。

---

### Task 1: 运行配置测试

**Files:**
- Modify: `tests/test_core.py`
- Modify: `tests/test_web_and_deploy.py`

- [ ] 编写默认值、自定义值、路由推导、非法 MAC、非法 USB ID、非法设备 IP、网段不匹配、非法命名空间和非法端口测试。
- [ ] 运行新增测试，确认因缺少配置加载器或仍使用硬编码而失败。

### Task 2: 集中配置加载

**Files:**
- Modify: `app/config.py`
- Modify: `app/sms_reader.py`
- Modify: `app/sms_sender.py`

- [ ] 新增 `RuntimeConfig` 和 `load_runtime_config()`，使用 `ipaddress`、正则和范围检查校验输入。
- [ ] 从 `DEVICE_IP` 生成读取、登录、状态、发送 URL 与 Referer。
- [ ] 运行配置与设备客户端相关测试，确认通过。

### Task 3: Compose 与验收脚本参数化

**Files:**
- Create: `.env.example`
- Modify: `.gitignore`
- Modify: `compose.yaml`
- Modify: `scripts/entrypoint.sh`
- Modify: `scripts/validate-nas.sh`
- Modify: `Dockerfile`

- [ ] 在 Compose 中声明带安全默认值的环境变量。
- [ ] 使用 `WEB_PORT` 启动 Gunicorn并执行健康检查。
- [ ] 让验收脚本从环境读取 MAC、命名空间、地址、路由、设备 IP 和端口。
- [ ] 运行部署结构测试与 `docker compose config`。

### Task 4: 新手 README

**Files:**
- Modify: `README.md`

- [ ] 按准备、识别设备、配置、部署、首次设置、验证、维护和排错顺序重写。
- [ ] 明确每项配置如何获得、哪些不能随意修改、命令的预期结果和兼容范围。
- [ ] 检查 README 示例与 `.env.example`、Compose 和程序默认值一致。

### Task 5: 全量验证与交付

**Files:**
- Modify: `docs/superpowers/plans/2026-07-12-configurable-deployment-implementation.md`

- [ ] 运行 Ruff、完整 pytest（60 秒内）、`docker compose config` 和 `git diff --check`。
- [ ] 搜索差异，确认没有密码、授权码、令牌或私钥。
- [ ] 提交全部变更；存在 GitHub 远程时推送当前分支。
- [ ] 同步到 `/vol1/1000/sms-forward`，保留生产 `.env`/数据/日志，重建容器并执行 NAS 验收。
