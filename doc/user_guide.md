# Proxy Relay 用户文档

> **代理中转工具** — 将有/无密码的 HTTP/SOCKS5 代理中转为无密码的 HTTP/SOCKS5 代理

---

## 目录

- [1. 简介](#1-简介)
- [2. 环境要求](#2-环境要求)
- [3. 安装](#3-安装)
- [4. 快速开始](#4-快速开始)
- [5. 配置文件详解](#5-配置文件详解)
- [6. 使用场景与配置示例](#6-使用场景与配置示例)
- [7. 运行与管理](#7-运行与管理)
- [8. 常见问题](#8-常见问题)

---

## 1. 简介

Proxy Relay 是一个轻量级的代理中转工具，它的核心功能是：

- **接收** 客户端的 HTTP 或 SOCKS5 代理请求（本地无需密码）
- **转发** 到上游的 HTTP 或 SOCKS5 代理（支持有密码/无密码认证）
- **支持** HTTPS CONNECT 隧道和普通 HTTP 代理请求

### 典型应用场景

| 场景 | 说明 |
|------|------|
| 去除代理密码 | 上游代理需要密码，中转后对客户端无需密码 |
| 协议转换 | 客户端只支持 HTTP，但上游是 SOCKS5（反之亦可） |
| 统一代理入口 | 多个上游代理，统一到一个本地端口 |
| 本地代理共享 | 将本机运行的代理工具（Clash/V2Ray）共享给局域网 |

---

## 2. 环境要求

- **Python**: 3.8 或更高版本
- **操作系统**: Windows / Linux / macOS
- **依赖**: PyYAML >= 6.0

---

## 3. 安装

### 3.1 下载项目

```bash
# 如果你已经 clone 或下载了项目，进入项目目录
cd D:\Projects\Python\proxy-relay
```

### 3.2 安装依赖

```bash
pip install -r requirements.txt
```

> `requirements.txt` 中只包含 `PyYAML>=6.0` 一个依赖。

---

## 4. 快速开始

### 步骤1: 编辑配置文件

打开项目根目录下的 `config.yaml`，根据你的需要修改中继规则。

最简单的配置示例（将一个有密码的 HTTP 代理转为无密码）：

```yaml
relays:
  - name: "我的代理中继"
    listen_host: "127.0.0.1"
    listen_port: 8080
    listen_protocol: "http"
    upstream:
      type: "http"
      host: "proxy.example.com"
      port: 3128
      username: "user"
      password: "pass"
```

### 步骤2: 启动服务

```bash
python main.py
```

### 步骤3: 使用代理

在你的应用（浏览器、curl 等）中设置代理为 `127.0.0.1:8080`（HTTP 代理，无需密码），即可通过上游代理上网。

```bash
# 测试
curl -x http://127.0.0.1:8080 https://httpbin.org/ip
```

---

## 5. 配置文件详解

配置文件 `config.yaml` 分为三个部分：`relays`（中继规则）、`logging`（日志设置）、`settings`（全局设置）。

### 5.1 中继规则 (`relays`)

`relays` 是一个列表，每个元素定义一条中转规则：

```yaml
relays:
  - name: "中继名称"                    # 名称，用于日志标识
    listen_host: "0.0.0.0"             # 本地监听地址
    listen_port: 8080                  # 本地监听端口
    listen_protocol: "http"            # 本地协议: http 或 socks5
    upstream:                          # 上游代理配置
      type: "http"                     # 上游类型: http / socks5 / direct
      host: "proxy.example.com"        # 上游地址（direct 时不需要）
      port: 3128                       # 上游端口（direct 时不需要）
      username: "user"                 # 上游用户名（可选）
      password: "pass"                 # 上游密码（可选）
```

#### 字段说明

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `name` | 字符串 | 否 | 中继名称，显示在日志中，默认 "unnamed" |
| `listen_host` | 字符串 | 否 | 本地监听地址，默认 `0.0.0.0`（监听所有网卡） |
| `listen_port` | 整数 | 是 | 本地监听端口号 |
| `listen_protocol` | 字符串 | 否 | 本地协议，`http` 或 `socks5`，默认 `http` |
| `upstream.type` | 字符串 | 否 | 上游类型：`http` / `socks5` / `direct`，默认 `direct` |
| `upstream.host` | 字符串 | 条件 | 上游代理地址（type 为 http/socks5 时必填） |
| `upstream.port` | 整数 | 条件 | 上游代理端口（type 为 http/socks5 时必填） |
| `upstream.username` | 字符串 | 否 | 上游认证用户名 |
| `upstream.password` | 字符串 | 否 | 上游认证密码 |

> **提示**: `listen_host` 设为 `0.0.0.0` 表示监听所有网卡（局域网可访问），设为 `127.0.0.1` 表示仅本机可访问。

### 5.2 日志设置 (`logging`)

```yaml
logging:
  level: "INFO"            # 日志级别: DEBUG / INFO / WARNING / ERROR
  file: "proxy_relay.log"  # 日志文件路径（留空或不写则仅输出到控制台）
```

| 级别 | 说明 |
|------|------|
| `DEBUG` | 显示所有调试信息，包括每个请求的详细内容 |
| `INFO` | 显示连接建立/断开等关键信息（推荐） |
| `WARNING` | 仅显示警告和错误 |
| `ERROR` | 仅显示错误信息 |

### 5.3 全局设置 (`settings`)

```yaml
settings:
  buffer_size: 65536       # 数据转发缓冲区大小（字节），默认 65536 (64KB)
  connect_timeout: 30      # 连接超时时间（秒），默认 30
  max_clients: 500         # 每个中继的最大并发连接数，默认 500
```

---

## 6. 使用场景与配置示例

### 6.1 将有密码 HTTP 代理转为无密码 HTTP 代理

**场景**: 公司/学校的 HTTP 代理需要账号密码，你希望其他应用无需每次输入密码。

```yaml
relays:
  - name: "公司HTTP代理去密码"
    listen_host: "127.0.0.1"
    listen_port: 8080
    listen_protocol: "http"
    upstream:
      type: "http"
      host: "proxy.company.com"
      port: 8888
      username: "zhangsan"
      password: "mypassword"
```

客户端设置 HTTP 代理为 `127.0.0.1:8080`，无需密码。

### 6.2 将有密码 SOCKS5 代理转为无密码 HTTP 代理

**场景**: 你有一个 SOCKS5 代理，但某些应用只支持 HTTP 代理。

```yaml
relays:
  - name: "SOCKS5转HTTP"
    listen_host: "127.0.0.1"
    listen_port: 8081
    listen_protocol: "http"
    upstream:
      type: "socks5"
      host: "socks.example.com"
      port: 1080
      username: "admin"
      password: "secret"
```

### 6.3 将本地 Clash/V2Ray 共享给局域网

**场景**: 本机运行了 Clash（HTTP 端口 7890），你想让手机/平板也能用。

```yaml
relays:
  - name: "共享Clash到局域网(HTTP)"
    listen_host: "0.0.0.0"
    listen_port: 8080
    listen_protocol: "http"
    upstream:
      type: "http"
      host: "127.0.0.1"
      port: 7890

  - name: "共享Clash到局域网(SOCKS5)"
    listen_host: "0.0.0.0"
    listen_port: 1080
    listen_protocol: "socks5"
    upstream:
      type: "socks5"
      host: "127.0.0.1"
      port: 7891
```

其他设备使用 `你的电脑IP:8080`（HTTP）或 `你的电脑IP:1080`（SOCKS5）即可上网。

### 6.4 同时运行多个中继

```yaml
relays:
  # 中继A: HTTP -> 上游HTTP代理
  - name: "中继A"
    listen_port: 8080
    listen_protocol: "http"
    upstream:
      type: "http"
      host: "proxy-a.example.com"
      port: 3128
      username: "user_a"
      password: "pass_a"

  # 中继B: SOCKS5 -> 上游SOCKS5代理
  - name: "中继B"
    listen_port: 1080
    listen_protocol: "socks5"
    upstream:
      type: "socks5"
      host: "socks-b.example.com"
      port: 1080
      username: "user_b"
      password: "pass_b"

  # 中继C: HTTP -> 直连（不走代理）
  - name: "直连中继"
    listen_port: 8082
    listen_protocol: "http"
    upstream:
      type: "direct"
```

> **注意**: 每个中继必须使用不同的 `listen_port`。

### 6.5 直连模式（不使用上游代理）

```yaml
relays:
  - name: "纯HTTP代理（直连）"
    listen_port: 8080
    listen_protocol: "http"
    upstream:
      type: "direct"
```

这会在本地建立一个 HTTP 代理，直接连接目标服务器，不经过任何上游代理。可用于在局域网内提供代理上网服务。

---

## 7. 运行与管理

### 7.1 启动命令

```bash
# 使用默认配置文件 config.yaml
python main.py

# 指定配置文件
python main.py -c /path/to/my_config.yaml
```

### 7.2 命令行参数

| 参数 | 说明 | 默认值 |
|------|------|--------|
| `-c`, `--config` | 配置文件路径 | `config.yaml`（程序同目录下） |

### 7.3 后台运行

**Linux / macOS:**
```bash
nohup python main.py > /dev/null 2>&1 &
```

**Windows (PowerShell):**
```powershell
Start-Process -NoNewWindow python -ArgumentList "main.py"
```

### 7.4 停止服务

- **前台运行**: 按 `Ctrl + C` 停止
- **后台运行**: 查找进程并 kill
  ```bash
  # Linux
  ps aux | grep main.py
  kill <PID>
  ```

---

## 8. 常见问题

### Q: 启动后报错 "配置文件不存在"

**A**: 确认配置文件路径是否正确。如果使用默认配置，确保 `config.yaml` 和 `main.py` 在同一目录下。

### Q: 报错 "Address already in use"

**A**: 端口被其他程序占用，换一个 `listen_port`，或关闭占用该端口的程序。

```bash
# 查看端口占用（Linux/macOS）
lsof -i :8080

# 查看端口占用（Windows）
netstat -ano | findstr :8080
```

### Q: 客户端连上代理后无法上网

**A**: 排查步骤：
1. 确认 `listen_protocol` 与客户端设置的代理类型一致
2. 确认上游代理 `host` 和 `port` 是否正确
3. 确认上游代理的 `username` 和 `password` 是否正确
4. 将 `logging.level` 改为 `DEBUG` 查看详细日志

### Q: 上游代理无需密码，怎么配置？

**A**: 删除或不填 `username` 和 `password` 字段即可：

```yaml
upstream:
  type: "http"
  host: "proxy.example.com"
  port: 3128
  # 不写 username 和 password
```

### Q: 如何让局域网内其他设备也能用？

**A**: 将 `listen_host` 设为 `0.0.0.0`，然后在其他设备上使用你电脑的局域网 IP 地址连接。

### Q: 支持 UDP 转发吗？

**A**: 当前不支持。仅支持 TCP 连接（HTTP 请求和 HTTPS CONNECT 隧道）。

### Q: 上游代理地址可以是 IP 吗？

**A**: 可以，`upstream.host` 支持 IP 地址和域名。

### Q: 配置文件可以用中文名称吗？

**A**: 可以。`name` 字段支持任意 UTF-8 字符串。
