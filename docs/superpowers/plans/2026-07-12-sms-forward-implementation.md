# 飞牛 NAS 短信转发服务实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 构建一个可由飞牛 Docker UI 独立管理的短信读取、持久化、QQ 邮件转发和 Web 管理服务。

**Architecture:** 单个 privileged、host-network Compose 容器运行一个无 reloader 的 Flask 进程和一个后台工作线程。网络管理器按目标 MAC 维护 `sms-test`，短信命令仅在该命名空间执行，而 SMTP 始终在默认网络空间执行；SQLite 唯一约束和事务提供持久防重。

**Tech Stack:** Python 3.12、Flask、SQLite、标准库 smtplib、HTML/CSS/原生 JavaScript、pytest、ruff、Docker Compose。

---

## 文件结构

- `compose.yaml`：飞牛 Compose 服务、权限、host 网络和绑定挂载。
- `Dockerfile`：Python 3.12 slim 镜像、iproute2/curl/USB 工具和非敏感运行依赖。
- `.dockerignore`、`.gitignore`：排除运行数据、日志、缓存和秘密。
- `pyproject.toml`、`requirements.txt`：运行与开发依赖、pytest/ruff 配置。
- `app/app.py`：Flask 工厂、页面/API 路由、单 worker 生命周期。
- `app/config.py`：固定参数、配置校验和敏感值掩码。
- `app/database.py`：连接、迁移、事务、设置和短信仓储。
- `app/namespace_manager.py`：MAC 扫描、NetworkManager 处理、netns 与路由收敛。
- `app/sms_reader.py`：命名空间内 HTTP 读取、UCS2 解码、日期转换。
- `app/mailer.py`：默认空间 SMTP、邮件构建、出口探测。
- `app/worker.py`：单线程状态机、首次基线、轮询与重试。
- `app/templates/*.html`、`app/static/*`：五个管理页面。
- `scripts/entrypoint.sh`：目录权限、数据库文件和单进程启动。
- `tests/`：按模块组织单元测试和 Flask 集成测试。
- `README.md`：权限解释、飞牛部署、验证和卸载。

### Task 1：项目骨架与可重复测试环境

**Files:**
- Create: `pyproject.toml`
- Create: `requirements.txt`
- Create: `.gitignore`
- Create: `.dockerignore`
- Create: `app/__init__.py`
- Create: `tests/conftest.py`

- [ ] **Step 1：写入测试配置和应用导入冒烟测试**

```python
# tests/test_smoke.py
def test_app_package_can_be_imported():
    import app
    assert app.__name__ == "app"
```

- [ ] **Step 2：运行测试并确认因包尚未建立而失败**

Run: `python -m pytest tests/test_smoke.py -v`
Expected: FAIL，错误包含 `ModuleNotFoundError: No module named 'app'`。

- [ ] **Step 3：建立最小包和工具配置**

```toml
# pyproject.toml
[tool.pytest.ini_options]
testpaths = ["tests"]
addopts = "-q"

[tool.ruff]
line-length = 100
target-version = "py312"

[tool.ruff.lint]
select = ["E", "F", "I", "B", "UP", "S"]
```

```text
# requirements.txt
Flask==3.1.1
pytest==8.4.1
ruff==0.12.3
```

创建空的 `app/__init__.py`，并在 `.gitignore`/`.dockerignore` 排除 `data/*`、`logs/*`、`*.db*`、`__pycache__`、`.pytest_cache`、`.ruff_cache`，但保留两个目录的 `.gitkeep`。

- [ ] **Step 4：安装依赖并验证冒烟测试与静态检查**

Run: `python -m pip install -r requirements.txt && python -m pytest tests/test_smoke.py -v && python -m ruff check .`
Expected: 测试 PASS，ruff 输出 `All checks passed!`。

- [ ] **Step 5：获得用户提交授权后提交骨架**

Run: `git add . && git commit -m "chore: 初始化短信转发项目"`
Expected: 新提交成功，运行数据未被跟踪。

### Task 2：SQLite 模式、配置与短信状态

**Files:**
- Create: `app/database.py`
- Create: `app/config.py`
- Create: `tests/test_database.py`
- Create: `tests/test_config.py`

- [ ] **Step 1：写失败测试，定义唯一 ID、基线事务和授权码保留语义**

```python
def test_baseline_is_atomic_and_sms_id_is_unique(db):
    db.import_baseline([{"id": "24", "number": "1069", "content": "欢迎",
                         "raw_content": "6B228FCE", "raw_date": "26,07,12,14,00,31,+32",
                         "local_date": "2026-07-12 14:00:31", "tag": "0"}])
    db.import_baseline([])
    assert db.get_state("baseline_complete") == "1"
    assert db.count_messages() == 1
    assert db.get_message("24")["status"] == "historical"

def test_blank_secret_keeps_previous_value(db):
    db.save_mail_settings({"sender": "a@qq.com", "smtp_secret": "secret"})
    db.save_mail_settings({"sender": "b@qq.com", "smtp_secret": ""})
    assert db.get_secret_for_mailer() == "secret"
    assert "smtp_secret" not in db.get_public_mail_settings()
```

- [ ] **Step 2：运行测试并确认缺少 Database 而失败**

Run: `python -m pytest tests/test_database.py tests/test_config.py -v`
Expected: FAIL，错误指向尚未定义的数据库接口。

- [ ] **Step 3：实现 Database 和校验函数**

实现 `Database(path)`，每连接启用 `PRAGMA journal_mode=WAL`、`foreign_keys=ON`、`busy_timeout=5000`；创建 `messages(id TEXT PRIMARY KEY, number, raw_content, content, raw_date, local_date, timezone_raw, tag, kind, status, attempts, mail_sent_at, last_error, created_at, updated_at)`、`settings(key PRIMARY KEY, value)`、`runtime_state(key PRIMARY KEY, value)` 和 `mail_attempts`。`import_baseline()` 使用 `BEGIN IMMEDIATE`、`INSERT OR IGNORE`，最后在同一事务设置基线标志。`save_mail_settings()` 对空授权码不覆盖；公开配置只返回 `secret_configured: bool`。

- [ ] **Step 4：验证数据库测试、权限和静态检查**

Run: `python -m pytest tests/test_database.py tests/test_config.py -v && python -m ruff check app/database.py app/config.py tests`
Expected: 全部 PASS；临时数据库模式为 `0600`。

- [ ] **Step 5：获得授权后提交存储层**

Run: `git add app/database.py app/config.py tests && git commit -m "feat: 添加短信状态与安全配置存储"`

### Task 3：短信读取、解码与日期转换

**Files:**
- Create: `app/sms_reader.py`
- Create: `tests/test_sms_reader.py`

- [ ] **Step 1：写失败测试覆盖正常、坏编码和命名空间命令**

```python
def test_decode_and_parse_date():
    assert decode_ucs2("30107F51661330116B228FCE4F7F7528") == "【网易】欢迎使用"
    parsed = parse_sms_date("26,07,12,14,00,31,+32")
    assert parsed.local == "2026-07-12 14:00:31"
    assert parsed.timezone_raw == "+32"

def test_reader_always_executes_inside_sms_test(fake_runner):
    reader = SmsReader(fake_runner)
    reader.fetch()
    assert fake_runner.argv[:4] == ["ip", "netns", "exec", "sms-test"]
    assert fake_runner.shell is False
```

- [ ] **Step 2：运行并确认失败**

Run: `python -m pytest tests/test_sms_reader.py -v`
Expected: FAIL，`decode_ucs2`、`parse_sms_date` 和 `SmsReader` 尚不存在。

- [ ] **Step 3：实现纯函数和只读 reader**

`decode_ucs2(value)` 使用 `bytes.fromhex(value).decode("utf-16-be")`；`parse_sms_date()` 严格校验 7 段并单独保留时区原文。`SmsReader.fetch()` 参数化执行 `ip netns exec sms-test curl --fail --silent --show-error --location --max-time 8 <固定只读 URL>`，校验 JSON 中 `messages` 为列表，并让单条解码错误转换为可保存的错误字段而不丢弃整批。

- [ ] **Step 4：运行模块测试和静态检查**

Run: `python -m pytest tests/test_sms_reader.py -v && python -m ruff check app/sms_reader.py tests/test_sms_reader.py`
Expected: 全部 PASS。

- [ ] **Step 5：获得授权后提交 reader**

Run: `git add app/sms_reader.py tests/test_sms_reader.py && git commit -m "feat: 添加命名空间短信读取与 UCS2 解码"`

### Task 4：网络接口识别和命名空间收敛

**Files:**
- Create: `app/namespace_manager.py`
- Create: `tests/test_namespace_manager.py`

- [ ] **Step 1：写失败测试覆盖安全边界**

```python
def test_selects_only_exact_mac(manager, runner):
    runner.host_links = [{"ifname": "enx9", "address": "34:4b:50:00:00:00"},
                         {"ifname": "enx10", "address": "00:11:22:33:44:55"}]
    assert manager.detect().ifname == "enx9"

def test_ambiguous_target_never_moves_interface(manager, runner):
    runner.host_links = [{"ifname": "a", "address": TARGET_MAC},
                         {"ifname": "b", "address": TARGET_MAC}]
    assert manager.reconcile().safe is False
    assert not runner.contains(["ip", "link", "set", "a", "netns", "sms-test"])

def test_removes_default_route_before_reader_is_safe(manager, runner):
    runner.netns_routes = ["default via 192.168.0.1 dev enx9",
                           "192.168.0.0/24 dev enx9 scope link"]
    result = manager.reconcile()
    assert runner.contains(["ip", "netns", "exec", "sms-test", "ip", "route", "del", "default"])
    assert result.safe is True
```

- [ ] **Step 2：运行并确认失败**

Run: `python -m pytest tests/test_namespace_manager.py -v`
Expected: FAIL，`NamespaceManager` 尚不存在。

- [ ] **Step 3：实现参数化 CommandRunner 与状态机**

通过 `ip -j link show` 和 `ip netns exec sms-test ip -j link show` 扫描两空间，以标准化 MAC 精确匹配。接口名仅接受内核返回值且作为独立 argv 参数。创建 netns 后处理 loopback；移动前若 `nmcli` 存在则执行 `nmcli device set <ifname> managed no` 和安全断开。收敛时清空目标接口地址，添加唯一地址，删除全部非 `192.168.0.0/24 dev <ifname> scope link` 路由，显式确认无 default。USB ID 从 `/sys/class/net/<ifname>/device` 解析父级 `idVendor`/`idProduct`，仅记录辅助校验。

- [ ] **Step 4：加入拔插、改名和 netns 丢失测试并运行**

Run: `python -m pytest tests/test_namespace_manager.py -v && python -m ruff check app/namespace_manager.py tests/test_namespace_manager.py`
Expected: 设备不存在返回 offline；重新枚举后按 MAC 恢复；netns 丢失后重建；所有测试 PASS。

- [ ] **Step 5：获得授权后提交网络管理器**

Run: `git add app/namespace_manager.py tests/test_namespace_manager.py && git commit -m "feat: 安全维护 USB 短信网络命名空间"`

### Task 5：默认空间 SMTP 与出口探测

**Files:**
- Create: `app/mailer.py`
- Create: `tests/test_mailer.py`

- [ ] **Step 1：写失败测试验证邮件内容、凭据与空间隔离**

```python
def test_send_uses_smtplib_directly_and_utf8(fake_smtp):
    Mailer(fake_smtp.factory).send(settings(), message())
    assert fake_smtp.host == "smtp.qq.com"
    assert fake_smtp.port == 465
    assert "【网易】欢迎使用" in fake_smtp.message
    assert "ip netns exec" not in fake_smtp.calls

def test_probe_route_runs_in_default_namespace(fake_runner):
    probe_smtp_egress("smtp.qq.com", fake_runner)
    assert fake_runner.argv[:3] == ["ip", "route", "get"]
```

- [ ] **Step 2：运行并确认失败**

Run: `python -m pytest tests/test_mailer.py -v`
Expected: FAIL，Mailer 尚未定义。

- [ ] **Step 3：实现 SMTP_SSL、UTF-8 邮件和无凭据探测**

用 `EmailMessage` 生成主题和正文，使用 `smtplib.SMTP_SSL(host, port, timeout=15)` 登录和发送。异常文本经 `redact(text, [secret])` 后才能进入状态或日志。`probe_smtp_egress()` 只做 `socket.getaddrinfo` 和参数化 `ip route get <ip>`，返回解析 IP、出口接口、源地址、下一跳和错误。

- [ ] **Step 4：运行测试和静态检查**

Run: `python -m pytest tests/test_mailer.py tests/test_config.py -v && python -m ruff check app/mailer.py tests/test_mailer.py`
Expected: 全部 PASS，断言日志中不存在测试授权码。

- [ ] **Step 5：获得授权后提交邮件模块**

Run: `git add app/mailer.py tests/test_mailer.py && git commit -m "feat: 添加默认空间 QQ SMTP 转发"`

### Task 6：单后台线程、首次基线和重试状态机

**Files:**
- Create: `app/worker.py`
- Create: `tests/test_worker.py`

- [ ] **Step 1：写失败测试定义核心不变量**

```python
def test_first_successful_fetch_is_history_and_sends_nothing(worker, db, mailer):
    worker.run_once()
    assert db.get_message("24")["status"] == "historical"
    assert db.get_state("baseline_complete") == "1"
    assert mailer.sent == []

def test_failed_fetch_does_not_complete_baseline(worker, db, reader):
    reader.error = TimeoutError("接口超时")
    worker.run_once()
    assert db.get_state("baseline_complete") is None

def test_restart_never_resends_sent_message(worker_factory, db, mailer):
    worker_factory().run_once()
    worker_factory().run_once()
    assert len(mailer.sent) == 1
```

- [ ] **Step 2：运行并确认失败**

Run: `python -m pytest tests/test_worker.py -v`
Expected: FAIL，Worker 尚不存在。

- [ ] **Step 3：实现 Worker 与单实例锁**

`Worker.run_once()` 先调用 `namespace_manager.reconcile()`，仅在 `safe=True` 时读取。首次成功抓取调用原子基线；后续 `upsert_new_messages()` 后按状态领取待发送项。领取使用事务将状态置为 `sending` 并设置租约，成功置 `forwarded`，失败增加 attempts 并按配置决定 `pending` 或 `failed`。进程启动时恢复过期租约。定时轮询与手动触发共用非阻塞 `threading.Lock`，保证同时只有一次运行。

- [ ] **Step 4：运行状态机、重启和重试测试**

Run: `python -m pytest tests/test_worker.py tests/test_database.py -v && python -m ruff check app/worker.py tests/test_worker.py`
Expected: 基线不发信、接口错误不完成基线、重启不重发、失败次数准确，全部 PASS。

- [ ] **Step 5：获得授权后提交 worker**

Run: `git add app/worker.py tests/test_worker.py && git commit -m "feat: 添加防重复短信轮询与重试状态机"`

### Task 7：Flask API、CSRF 与单 worker 生命周期

**Files:**
- Create: `app/app.py`
- Create: `tests/test_app.py`

- [ ] **Step 1：写失败测试验证安全 API 和单线程**

```python
def test_mail_settings_never_return_secret(client, configured_db):
    response = client.get("/api/settings/mail")
    assert response.status_code == 200
    assert response.json["secret_configured"] is True
    assert "secret" not in response.get_data(as_text=True)

def test_state_change_requires_csrf(client):
    assert client.post("/api/worker/start").status_code == 400

def test_worker_started_exactly_once(app_factory, fake_worker):
    app_factory(start_worker=True)
    assert fake_worker.start_count == 1
```

- [ ] **Step 2：运行并确认失败**

Run: `python -m pytest tests/test_app.py -v`
Expected: FAIL，`create_app` 尚不存在。

- [ ] **Step 3：实现工厂、路由和启动守卫**

`create_app(database_path, start_worker=True)` 注册页面和 JSON API；授权码字段永不序列化。所有修改请求验证 session CSRF 与 Origin/Host。应用模块只在显式生产入口创建 worker，测试工厂默认关闭。使用模块级锁和 app.extensions 标志阻止重复启动；Gunicorn 使用 `--workers 1 --threads 4 --bind 0.0.0.0:18083`，并通过一次性的 `post_worker_init` 钩子启动后台线程。

- [ ] **Step 4：运行 Flask 测试与全量单测**

Run: `python -m pytest tests/test_app.py -v && python -m pytest`
Expected: API、CSRF、单 worker 和全部既有测试 PASS。

- [ ] **Step 5：获得授权后提交 Web 后端**

Run: `git add app/app.py tests/test_app.py && git commit -m "feat: 添加安全管理 API 与单 worker 生命周期"`

### Task 8：五页 Web UI 与日志展示

**Files:**
- Create: `app/templates/base.html`
- Create: `app/templates/status.html`
- Create: `app/templates/mail_settings.html`
- Create: `app/templates/sms_settings.html`
- Create: `app/templates/messages.html`
- Create: `app/templates/logs.html`
- Create: `app/templates/message_detail.html`
- Create: `app/static/app.css`
- Create: `app/static/app.js`
- Modify: `tests/test_app.py`

- [ ] **Step 1：补充失败测试覆盖页面、遮罩和分页**

```python
def test_pages_render_and_secret_is_not_present(client, configured_db):
    for path in ["/", "/settings/mail", "/settings/sms", "/messages", "/logs"]:
        body = client.get(path).get_data(as_text=True)
        assert "超级秘密授权码" not in body

def test_message_search_and_masking(client, db):
    response = client.get("/messages?q=网易&page=1")
    assert response.status_code == 200
    assert "1069****9792" in response.get_data(as_text=True)
```

- [ ] **Step 2：运行并确认模板缺失导致失败**

Run: `python -m pytest tests/test_app.py -v`
Expected: FAIL，包含 `TemplateNotFound` 或页面 404。

- [ ] **Step 3：实现响应式模板和少量原生脚本**

状态页呈现接口空间、路由、异常 default、SMTP 出口和全部统计；表单授权码使用 `type="password"` 且空值表示保留。短信列表提供服务端搜索、分页、详情、允许时的历史手动转发和失败重试。JS 只负责确认、按钮 loading 和定时状态刷新；所有状态动作仍为带 CSRF 的 POST。

- [ ] **Step 4：运行 UI 测试并检查静态资源**

Run: `python -m pytest tests/test_app.py -v && python -m ruff check app tests`
Expected: 五页返回 200，秘密不出现，搜索/分页/号码遮罩测试 PASS。

- [ ] **Step 5：获得授权后提交 UI**

Run: `git add app/templates app/static app/app.py tests/test_app.py && git commit -m "feat: 添加短信转发管理界面"`

### Task 9：Docker、入口脚本与运行日志

**Files:**
- Create: `Dockerfile`
- Create: `compose.yaml`
- Create: `scripts/entrypoint.sh`
- Create: `data/.gitkeep`
- Create: `logs/.gitkeep`
- Create: `tests/test_compose.py`

- [ ] **Step 1：写失败测试锁定 Compose 安全约束**

```python
def test_compose_contract():
    text = Path("compose.yaml").read_text(encoding="utf-8")
    assert "privileged: true" in text
    assert "network_mode: host" in text
    assert "ports:" not in text
    assert "/var/run/netns:/var/run/netns" in text
    assert "./data:/app/data" in text
    assert "./logs:/app/logs" in text
```

- [ ] **Step 2：运行并确认 compose 尚不存在**

Run: `python -m pytest tests/test_compose.py -v`
Expected: FAIL，`compose.yaml` 不存在。

- [ ] **Step 3：实现镜像、Compose 和入口脚本**

Dockerfile 基于 `python:3.12-slim`，安装 `iproute2 curl usbutils network-manager` 的命令行支持和 Python 依赖，复制应用，以 `tini` 作为 PID 1。Compose 仅定义 `sms-forward-app`，使用 `container_name: sms-forward-app`、`restart: unless-stopped`、`privileged: true`、`network_mode: host`，可写 netns/data/logs 挂载和必要的只读 `/sys:/sys:ro`。入口脚本设置 umask 077、确保目录和数据库权限，然后 `exec gunicorn --workers 1 --threads 4 --bind 0.0.0.0:18083 --config app/gunicorn.conf.py 'app.app:create_app()'`。

- [ ] **Step 4：执行语法、静态、Compose 和镜像验证**

Run: `python -m compileall app tests && python -m ruff check . && docker compose config -q && docker build -t sms-forward:test .`
Expected: 所有命令退出码 0；Compose 展开结果无 ports、匿名卷和自定义网络。

- [ ] **Step 5：获得授权后提交容器化文件**

Run: `git add Dockerfile compose.yaml scripts data logs tests/test_compose.py && git commit -m "build: 添加飞牛 Compose 部署配置"`

### Task 10：README、全量验收与 NAS 部署

**Files:**
- Create: `README.md`
- Modify: `docs/superpowers/plans/2026-07-12-sms-forward-implementation.md`

- [ ] **Step 1：编写 README 验收清单测试**

```python
def test_readme_contains_operational_guidance():
    text = Path("README.md").read_text(encoding="utf-8")
    for required in ["privileged", "network_mode: host", "/var/run/netns",
                     "192.168.15.17:18083", "docker compose logs",
                     "docker compose down", "SMTP 授权码"]:
        assert required in text
```

- [ ] **Step 2：运行并确认 README 缺失导致失败**

Run: `python -m pytest tests/test_readme.py -v`
Expected: FAIL，`README.md` 不存在。

- [ ] **Step 3：完成 README**

记录架构、目录、权限原因、安全边界、飞牛 Docker UI 导入方式、CLI 部署方式、首次历史基线、网页填写 SMTP、查看日志、备份数据库、停止和删除项目。明确删除 Compose 后不会残留 systemd/cron，且不得把 18083 暴露到公网。

- [ ] **Step 4：执行本地最终验证**

Run: `python -m compileall app tests && python -m ruff check . && python -m pytest -v && docker compose config -q && docker build -t sms-forward:test .`
Expected: 语法、静态检查、全部测试、Compose 验证和镜像构建均成功；每条命令不超过 60 秒，超时则单独诊断。

- [ ] **Step 5：获得明确授权后初始化 Git、创建远程仓库并推送**

Run: `git init && git branch -M main && git add . && git commit -m "feat: 完成飞牛短信转发服务"`
Expected: 工作树干净，data/logs 运行内容未提交。随后根据用户指定的仓库平台和可用认证创建私有仓库、添加 remote 并执行 `git push -u origin main`。

- [ ] **Step 6：获得明确授权和 NAS 登录方式后部署**

将仓库内容同步至 `/vol1/1000/sms-forward`，不删除 `/vol1/1000/sms-forward-test`，不写其他系统目录；在目标目录运行 `docker compose build` 与 `docker compose up -d`。

- [ ] **Step 7：执行 NAS 验收**

Run: `curl --fail http://127.0.0.1:18083/`；检查 `docker compose ps`、`docker compose logs --tail=200`、UI 状态 API、目标接口空间、`ip netns exec sms-test ip addr` 和 `ip netns exec sms-test ip route`。
Expected: UI HTTP 200；目标 MAC 位于 `sms-test`；仅有 `192.168.0.101/24` 和 `192.168.0.0/24` 直连路由，无 default；短信接口正常；历史短信导入但邮件尝试数为 0；SMTP 未配置时不连接。

- [ ] **Step 8：报告交付结果**

输出完整项目文件列表、容器名 `sms-forward-app`、UI 地址 `http://192.168.15.17:18083`、设备检测状态、历史短信数量，以及 `docker compose logs -f`、`docker compose stop`、`docker compose down` 命令。

## 最终自检

- 设计中的设备识别、NetworkManager、防默认路由、拔插恢复和接口重新枚举由 Task 4、6 覆盖。
- 首次基线、去重、重试、重启不重发由 Task 2、6 覆盖。
- 默认网络空间 SMTP 和出口状态由 Task 5、8 覆盖。
- 单进程、单后台线程、无 debug/reloader 和 host 端口由 Task 7、9 覆盖。
- UI、授权码保护、日志脱敏、部署文档和 NAS 验收由 Task 7 至 10 覆盖。
- 计划无 TBD、TODO、“稍后实现”或未定义的验收步骤；后续实施必须逐步勾选，并在每次成功验证后记录结果。
