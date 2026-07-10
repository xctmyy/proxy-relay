# Proxy Relay - 代理中转工具

将 **有/无密码** 的 HTTP/SOCKS5 代理中转为 **无密码** 的 HTTP/SOCKS5 代理。

## 功能特性

- ✅ 支持 HTTP 和 SOCKS5 两种协议的中转
- ✅ 上游代理支持有密码和无密码认证
- ✅ 本地服务始终无需密码认证
- ✅ 支持 HTTPS CONNECT 隧道
- ✅ 支持 HTTP 普通代理请求（GET/POST等）
- ✅ 异步架构，高并发性能
- ✅ YAML 配置文件，灵活管理多个中转规则
- ✅ 完善的日志系统

## 支持的中转组合

| 本地协议 | 上游代理类型 | 上游认证 | 说明 |
|---------|------------|---------|------|
| HTTP    | HTTP       | 有/无   | HTTP → HTTP 中转 |
| HTTP    | SOCKS5     | 有/无   | HTTP → SOCKS5 中转 |
| SOCKS5  | HTTP       | 有/无   | SOCKS5 → HTTP 中转 |
| SOCKS5  | SOCKS5     | 有/无   | SOCKS5 → SOCKS5 中转 |
| HTTP    | Direct     | -       | HTTP 直连中转 |
| SOCKS5  | Direct     | -       | SOCKS5 直连中转 |

## 快速开始

### 1. 安装依赖

```bash
pip install -r requirements.txt
```

### 2. 编辑配置文件

编辑 `config.yaml`，根据你的需要修改中转规则：

```yaml
relays:
  - name: "我的HTTP中继"
    listen_host: "0.0.0.0"
    listen_port: 8080
    listen_protocol: "http"
    upstream:
      type: "http"
      host: "upstream-proxy.example.com"
      port: 3128
      username: "user"      # 可选
      password: "pass"      # 可选
```

### 3. 启动服务

```bash
# 使用默认配置文件
python main.py

# 指定配置文件
python main.py -c /path/to/my_config.yaml
```

## 配置说明

### 中继规则 (`relays`)

| 字段 | 说明 | 可选值 |
|------|------|--------|
| `name` | 中继名称，用于日志标识 | 任意字符串 |
| `listen_host` | 本地监听地址 | `0.0.0.0` / `127.0.0.1` 等 |
| `listen_port` | 本地监听端口 | 端口号 |
| `listen_protocol` | 本地监听协议 | `http` / `socks5` |
| `upstream.type` | 上游代理类型 | `http` / `socks5` / `direct` |
| `upstream.host` | 上游代理地址 | IP或域名 |
| `upstream.port` | 上游代理端口 | 端口号 |
| `upstream.username` | 上游代理用户名 | 可选 |
| `upstream.password` | 上游代理密码 | 可选 |

### 全局设置 (`settings`)

| 字段 | 说明 | 默认值 |
|------|------|--------|
| `buffer_size` | 缓冲区大小（字节） | 65536 |
| `connect_timeout` | 连接超时（秒） | 30 |
| `max_clients` | 最大并发连接数 | 500 |

### 日志设置 (`logging`)

| 字段 | 说明 | 默认值 |
|------|------|--------|
| `level` | 日志级别 | INFO |
| `file` | 日志文件路径 | 无（仅控制台输出） |

## 使用示例

### 示例1: 将有密码的HTTP代理转为无密码HTTP代理

```yaml
relays:
  - name: "公司代理中继"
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

启动后，本地应用连接 `127.0.0.1:8080`（无需密码），实际通过公司代理上网。

### 示例2: 将有密码的SOCKS5代理转为无密码HTTP代理

```yaml
relays:
  - name: "SOCKS5转HTTP"
    listen_host: "0.0.0.0"
    listen_port: 8081
    listen_protocol: "http"
    upstream:
      type: "socks5"
      host: "socks-server.example.com"
      port: 1080
      username: "admin"
      password: "secret123"
```

### 示例3: 多个中继同时运行

```yaml
relays:
  - name: "HTTP中继-A"
    listen_port: 8080
    listen_protocol: "http"
    upstream:
      type: "http"
      host: "proxy-a.example.com"
      port: 3128

  - name: "SOCKS5中继-B"
    listen_port: 1080
    listen_protocol: "socks5"
    upstream:
      type: "socks5"
      host: "socks-b.example.com"
      port: 1080
      username: "user"
      password: "pass"
```

## 项目结构

```
proxy-relay/
├── main.py              # 程序入口
├── config.yaml          # 配置文件
├── requirements.txt     # 依赖列表
├── README.md            # 项目文档
├── relay/               # 中继模块
│   ├── __init__.py
│   ├── http_relay.py    # HTTP代理中继实现
│   ├── socks5_relay.py  # SOCKS5代理中继实现
│   └── upstream.py      # 上游连接管理
└── utils/               # 工具模块
    ├── __init__.py
    └── logger.py        # 日志工具
```

## 注意事项

1. 本地服务**不提供认证**，请注意网络安全，建议仅监听 `127.0.0.1`
2. 上游代理的密码以明文存储在配置文件中，注意保护配置文件权限
3. `direct` 类型表示不使用上游代理，直接连接目标
4. 多个中继可以共用同一个端口（需要不同协议），或使用不同端口
