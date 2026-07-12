# 单条短信发送功能实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在现有飞牛短信转发服务中增加默认关闭、可审计、防重复且限频的单条短信发送页面。

**Architecture:** `sms_sender.py` 封装号码/正文校验和设备 `SEND_SMS` 调用；SQLite 保存一次性令牌与发送状态；现有唯一后台线程每轮串行领取至多一个任务。Flask 仅创建任务和展示状态，不在请求线程直接调用设备。

**Tech Stack:** Python 3.12、Flask、SQLite、curl/ip netns、pytest、Docker Compose。

---

### Task 1：发送数据模型与防重复

**Files:**
- Modify: `app/database.py`
- Modify: `app/config.py`
- Modify: `tests/test_core.py`

- [ ] 写失败测试：创建任务、令牌唯一、事务领取、成功/失败状态和 60 秒最多 3 次。
- [ ] 运行 `python -m pytest tests/test_core.py -q`，确认因发送仓储接口缺失而失败。
- [ ] 创建 `outbound_messages` 表，实现 `create_outbound()`、`claim_outbound()`、`mark_outbound_sent()`、`mark_outbound_failed()`、`list_outbound()`、`get_outbound()` 和 `outbound_attempts_last_minute()`。
- [ ] 运行目标测试和 Ruff，确认通过。

### Task 2：设备单条发送客户端

**Files:**
- Create: `app/sms_sender.py`
- Modify: `app/sms_reader.py`
- Modify: `tests/test_core.py`

- [ ] 写失败测试：号码/正文边界、命名空间 POST 参数、认证、成功码和未知响应失败。
- [ ] 运行目标测试，确认 `SmsSender` 尚不存在。
- [ ] 提取可复用的设备认证客户端，并实现 `SmsSender.send(recipient, content)`；只允许 `SEND_SMS`，不自动重试未知结果。
- [ ] 运行目标测试与全量核心测试。

### Task 3：后台串行发送与频率限制

**Files:**
- Modify: `app/worker.py`
- Modify: `app/app.py`
- Modify: `tests/test_core.py`

- [ ] 写失败测试：默认关闭不领取、启用后每轮至多一条、限频后不发送、成功/失败状态和脱敏日志。
- [ ] 运行测试确认失败。
- [ ] 在现有 `Worker.run_once()` 完成读取后调用 `_process_one_outbound()`；设备离线或网络不安全时不领取。
- [ ] 运行 worker 测试与完整核心测试。

### Task 4：发送页面与二次确认

**Files:**
- Modify: `app/app.py`
- Modify: `app/templates/base.html`
- Modify: `app/templates/sms_settings.html`
- Create: `app/templates/send_sms.html`
- Create: `app/templates/outbound_detail.html`
- Modify: `app/static/app.js`
- Modify: `tests/test_web_and_deploy.py`

- [ ] 写失败测试：页面 200、默认关闭、CSRF、确认复选框、一次性令牌、刷新不重复、详情和秘密不回显。
- [ ] 运行 Web 测试确认路由和模板缺失。
- [ ] 实现 `/send`、`/outbound/<id>` 和设置开关，提交只创建任务并重定向详情。
- [ ] 运行 Web 测试、全量测试和静态检查。

### Task 5：文档、容器构建与飞牛部署

**Files:**
- Modify: `README.md`
- Modify: `scripts/validate-nas.sh`
- Modify: `tests/test_web_and_deploy.py`

- [ ] 写失败测试：README 安全说明和验收脚本包含发送表结构检查但不实际发短信。
- [ ] 更新文档与验收脚本；明确验收不会自动向真实号码发送。
- [ ] 运行 Python 编译、Ruff、pytest、Shell 语法和 Git 差异检查。
- [ ] 提交代码，使用 `git archive` 同步到 `/vol1/1000/sms-forward`。
- [ ] 在飞牛执行 Compose 构建、重建、HTTP 200、数据库迁移和日志脱敏验收。
- [ ] 用户未提供测试号码时不执行真实外发，仅验证发送功能默认关闭和设备接口调用模拟测试。

## 自检

- Task 1 覆盖持久状态、幂等和限频。
- Task 2 覆盖设备认证、命名空间和唯一写接口。
- Task 3 覆盖单后台线程串行执行及未知结果不重试。
- Task 4 覆盖默认关闭、二次确认、CSRF 和页面隐私。
- Task 5 覆盖文档、部署和不主动发送真实短信的安全边界。
