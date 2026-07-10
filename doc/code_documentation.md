# Proxy Relay 代码文档

> 本文档面向开发者，详细描述项目的架构设计、模块功能和代码实现。

---

## 目录

- [1. 项目概述](#1-项目概述)
- [2. 架构设计](#2-架构设计)
- [3. 目录结构](#3-目录结构)
- [4. 模块详解](#4-模块详解)
  - [4.1 main.py — 程序入口](#41-mainpy--程序入口)
  - [4.2 relay/upstream.py — 上游连接管理](#42-relayupstreampy--上游连接管理)
  - [4.3 relay/http_relay.py — HTTP 代理中继](#43-relayhttp_relaypy--http-代理中继)
  - [4.4 relay/socks5_relay.py — SOCKS5 代理中继](#44-relaysocks5_relaypy--socks5-代理中继)
  - [4.5 utils/logger.py — 日志工具](#45-utilsloggerpy--日志工具)
- [5. 数据流](#5-数据流)
- [6. 协议实现细节](#6-协议实现细节)
- [7. 错误处理机制](#7-错误处理机制)
- [8. 扩展开发指南](#8-扩展开发指南)

---

## 1. 项目概述

Proxy Relay 是一个基于 Python `asyncio` 的异步代理中转工具。它实现了一个通用的代理中继框架：

```
客户端 ──(HTTP/SOCKS5, 无密码)──> Proxy Relay ──(HTTP/SOCKS5/Direct, 有/无密码)──> 目标服务器
```

### 核心设计原则

- **本地端无认证**: 本地监听始终不需要密码，方便客户端连接
- **上游端灵活认证**: 支持 HTTP Basic Auth 和 SOCKS5 用户名/密码认证
- **协议解耦**: 本地协议和上游协议独立，支持任意组合
- **异步高并发**: 基于 asyncio，单线程处理大量并发连接

---

## 2. 架构设计

### 整体架构图

```
┌─────────────────────────────────────────────────────────────────┐
│                         main.py                                 │
│                    配置加载 & 服务编排                            │
└─────────────┬───────────────────────────────────┬───────────────┘
              │                                   │
    ┌─────────▼──────────┐             ┌──────────▼──────────┐
    │  HTTPRelayServer   │             │  SOCKS5RelayServer  │
    │  (http_relay.py)   │             │  (socks5_relay.py)  │
    │                    │             │                     │
    │  - HTTP 请求解析    │             │  - SOCKS5 握手      │
    │  - CONNECT 隧道    │             │  - 地址解析          │
    │  - 响应转发        │             │  - 连接请求          │
    └────────┬───────────┘             └──────────┬──────────┘
             │                                    │
             │    ┌──────────────────────┐        │
             └────▶   upstream.py        ◀────────┘
                  │  上游连接工厂        │
                  │                     │
                  │  - connect_direct() │
                  │  - connect_http()   │
                  │  - connect_socks5() │
                  └──────────┬──────────┘
                             │
                    ┌────────▼────────┐
                    │   目标服务器     │
                    │  (互联网资源)    │
                    └─────────────────┘
```

### 模块依赖关系

```
main.py
├── relay.http_relay.HTTPRelayServer
│   └── relay.upstream.create_upstream_connection()
├── relay.socks5_relay.SOCKS5RelayServer
│   └── relay.upstream.create_upstream_connection()
└── utils.logger.setup_logger()
```

---

## 3. 目录结构

```
proxy-relay/
├── main.py                  # 程序入口：命令行解析、配置加载、服务启动
├── config.yaml              # YAML 配置文件：定义中继规则和全局设置
├── requirements.txt         # Python 依赖清单
├── README.md                # 项目 README
│
├── doc/                     # 文档目录
│   ├── user_guide.md        # 用户文档
│   └── code_documentation.md # 代码文档（本文件）
│
├── relay/                   # 中继核心模块
│   ├── __init__.py          # 包初始化文件
│   ├── http_relay.py        # HTTP 代理中继服务器实现
│   ├── socks5_relay.py      # SOCKS5 代理中继服务器实现
│   └── upstream.py          # 上游代理连接工厂（直连/HTTP/SOCKS5）
│
└── utils/                   # 工具模块
    ├── __init__.py          # 包初始化文件
    └── logger.py            # 日志配置工具
```

---

## 4. 模块详解

### 4.1 main.py — 程序入口

#### 功能概述

程序的主入口文件，负责：
1. 解析命令行参数
2. 加载和验证 YAML 配置文件
3. 初始化日志系统
4. 根据配置创建中继服务器实例
5. 异步启动所有服务器

#### 关键函数

| 函数 | 签名 | 说明 |
|------|------|------|
| `load_config()` | `(config_path: str) -> dict` | 加载 YAML 配置文件并验证基本结构 |
| `create_relay_server()` | `(relay_config: dict, settings: dict) -> BaseRelay` | 根据 `listen_protocol` 创建 HTTP 或 SOCKS5 服务器实例 |
| `main()` | `(config_path: str) -> None` | 异步主函数，创建并启动所有中继服务器 |

#### 启动流程

```
命令行参数解析 → 加载配置文件 → 初始化日志 → 遍历 relays 配置
    → 为每条规则创建服务器实例 → 异步并发启动所有服务器
```

---

### 4.2 relay/upstream.py — 上游连接管理

#### 功能概述

上游连接工厂模块，是中继框架的核心组件。它负责根据上游代理配置，建立到目标服务器的连接。支持三种连接方式：

| 连接方式 | 函数 | 说明 |
|---------|------|------|
| 直连 | `connect_direct()` | 直接连接目标服务器 |
| HTTP 代理 | `connect_http_proxy()` | 通过 HTTP 代理的 CONNECT 隧道 |
| SOCKS5 代理 | `connect_socks5_proxy()` | 通过 SOCKS5 代理连接目标 |

#### 核心接口

```python
async def create_upstream_connection(
    upstream_config: dict,  # 上游配置字典
    target_host: str,       # 目标主机地址
    target_port: int,       # 目标端口
    timeout: float = 30     # 超时时间（秒）
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]
```

这是所有中继服务器调用的统一接口，返回一对 `(reader, writer)` 用于后续数据转发。

#### 直连模式 (`connect_direct`)

最简单的模式，直接使用 `asyncio.open_connection()` 连接到目标服务器。

#### HTTP 代理模式 (`connect_http_proxy`)

实现 HTTP CONNECT 隧道协议（RFC 7231）：

```
1. 连接到 HTTP 代理服务器
2. 发送 CONNECT 请求:
   CONNECT target_host:target_port HTTP/1.1
   Host: target_host:target_port
   Proxy-Authorization: Basic <credentials>  (可选)
3. 读取代理响应，检查状态码是否为 200
4. 若成功，返回隧道连接 (reader, writer)
```

认证使用 HTTP Basic Auth：将 `username:password` 进行 Base64 编码后放入 `Proxy-Authorization` 头。

#### SOCKS5 代理模式 (`connect_socks5_proxy`)

实现 SOCKS5 协议（RFC 1928）的客户端部分，包含三个阶段：

**阶段1 — 握手:**
```
客户端 → 服务器:  VER=5, NMETHODS, METHODS[]
服务器 → 客户端:  VER=5, METHOD
```
支持的认证方法：`0x00`（无认证）和 `0x02`（用户名/密码）。

**阶段2 — 认证（如果需要）:**
```
客户端 → 服务器:  VER=1, ULEN, UNAME, PLEN, PASSWD  (RFC 1929)
服务器 → 客户端:  VER=1, STATUS (0x00 = 成功)
```

**阶段3 — CONNECT 请求:**
```
客户端 → 服务器:  VER=5, CMD=CONNECT, RSV=0, ATYP, DST.ADDR, DST.PORT
服务器 → 客户端:  VER=5, REP, RSV=0, ATYP, BND.ADDR, BND.PORT
```

支持三种地址类型：IPv4 (`0x01`)、域名 (`0x03`)、IPv6 (`0x04`)。

#### 自定义异常

```python
class UpstreamError(Exception):
    """上游连接建立失败时抛出的异常"""
    pass
```

---

### 4.3 relay/http_relay.py — HTTP 代理中继

#### 功能概述

实现 HTTP 代理服务器，监听本地端口接收客户端请求，转发到上游。支持两种请求类型：

- **CONNECT 请求**: 用于 HTTPS 流量，建立双向隧道
- **普通 HTTP 请求**: GET/POST 等，解析后重新构造并转发

#### 类设计

```python
class HTTPRelayServer:
    def __init__(self, config: dict, settings: dict) -> None
    async def start(self) -> None
    async def _handle_client(self, reader, writer) -> None
    async def _handle_connect(self, ...) -> None      # CONNECT 隧道
    async def _handle_http_request(self, ...) -> None  # 普通 HTTP 请求
    async def _relay_data(self, ...) -> None           # 双向数据转发
    async def _relay_response(self, ...) -> None       # 响应转发
```

#### 请求处理流程

```
客户端连接
    │
    ├── 读取请求行
    │     │
    │     ├── 以 "CONNECT" 开头?
    │     │     ├── 是 → _handle_connect()
    │     │     │         ├── 解析目标 host:port
    │     │     │         ├── 通过上游建立连接
    │     │     │         ├── 回复 200 Connection Established
    │     │     │         └── 双向数据转发 (_relay_data)
    │     │     │
    │     │     └── 否 → _handle_http_request()
    │     │               ├── 解析 METHOD URL HTTP/version
    │     │               ├── 读取请求头（移除 Proxy-Authorization）
    │     │               ├── 读取请求体（如果有 Content-Length）
    │     │               ├── 重构请求（绝对URL → 相对路径）
    │     │               ├── 通过上游连接到目标
    │     │               ├── 发送重构后的请求
    │     │               └── 读取并转发响应 (_relay_response)
    │     │
    └── 连接结束
```

#### CONNECT 隧道处理

HTTPS 请求使用 CONNECT 方法建立隧道：
1. 客户端发送 `CONNECT host:port HTTP/1.1`
2. 中继解析目标地址和端口
3. 通过上游代理建立到目标的连接
4. 回复客户端 `HTTP/1.1 200 Connection Established`
5. 启动双向数据转发，中继成为透明管道

#### 普通 HTTP 请求处理

HTTP 代理请求与普通 HTTP 请求的区别在于请求行使用绝对 URL：
```
# HTTP 代理请求（绝对 URL）
GET http://example.com/path?query HTTP/1.1

# 普通请求（相对路径）
GET /path?query HTTP/1.1
```

中继需要将绝对 URL 转换为相对路径，并正确处理 `Host` 头。

#### 请求头处理

| 请求头 | 处理方式 | 原因 |
|--------|---------|------|
| `Proxy-Authorization` | 移除 | 防止泄露到目标服务器 |
| `Host` | 重新生成 | 从目标 URL 中提取 |
| `Proxy-Connection` | 移除 | 添加 `Connection: close` 代替 |

---

### 4.4 relay/socks5_relay.py — SOCKS5 代理中继

#### 功能概述

实现 SOCKS5 代理服务器（本地无认证），接收客户端的 SOCKS5 请求，转发到上游。

#### 类设计

```python
class SOCKS5RelayServer:
    def __init__(self, config: dict, settings: dict) -> None
    async def start(self) -> None
    async def _handle_client(self, reader, writer) -> None
    async def _parse_address(self, reader, addr_type) -> tuple
    async def _send_reply(self, writer, reply_code, ...) -> None
    async def _relay_data(self, ...) -> None
```

#### SOCKS5 协议交互流程

```
阶段1 — 握手:
  客户端 → 服务器:  VER=5, NMETHODS, METHODS[]
  服务器 → 客户端:  VER=5, METHOD=0x00 (无认证)

阶段2 — 请求:
  客户端 → 服务器:  VER=5, CMD=CONNECT, RSV=0, ATYP, DST.ADDR, DST.PORT
  (解析目标地址)

阶段3 — 连接上游:
  服务器调用 upstream.create_upstream_connection()

阶段4 — 响应:
  服务器 → 客户端:  VER=5, REP=0x00(成功), RSV=0, ATYP, BND.ADDR, BND.PORT

阶段5 — 数据转发:
  双向数据中继 (_relay_data)
```

#### 地址解析 (`_parse_address`)

支持 SOCKS5 定义的三种地址类型：

| ATYP 值 | 类型 | 地址长度 |
|---------|------|---------|
| `0x01` | IPv4 | 4 字节 |
| `0x03` | 域名 | 1字节长度 + N字节域名 |
| `0x04` | IPv6 | 16 字节 |

端口始终为 2 字节，网络字节序（big-endian）。

#### SOCKS5 响应码

| REP 值 | 含义 | 使用场景 |
|--------|------|---------|
| `0x00` | 成功 | 上游连接建立成功 |
| `0x05` | 连接被拒绝 | 上游连接失败 |
| `0x06` | TTL 过期 | 上游连接超时 |
| `0x07` | 命令不支持 | 非 CONNECT 命令 |
| `0x08` | 地址类型不支持 | 无法解析的地址类型 |

---

### 4.5 utils/logger.py — 日志工具

#### 功能概述

提供统一的日志配置功能，支持控制台输出和文件输出。

#### 接口

```python
def setup_logger(
    name: str,              # Logger 名称
    level: str = "INFO",    # 日志级别
    log_file: str = None    # 日志文件路径
) -> logging.Logger
```

#### 日志格式

```
2024-01-15 14:30:22 [INFO] [proxy-relay.http] [HTTP中继] 新连接: 192.168.1.100:54321
|__________________________| |____| |_______________| |_______________________________|
         时间戳               级别    Logger名称              日志内容
```

#### 使用的 Logger 名称

| Logger 名称 | 来源模块 |
|-------------|---------|
| `proxy-relay` | main.py（主日志） |
| `proxy-relay.http` | http_relay.py |
| `proxy-relay.socks5` | socks5_relay.py |
| `proxy-relay.upstream` | upstream.py |

---

## 5. 数据流

### 5.1 HTTP CONNECT 隧道数据流

```
客户端                    HTTPRelayServer                    上游代理                  目标服务器
  │                            │                              │                          │
  │── CONNECT host:port ──────▶│                              │                          │
  │                            │── CONNECT host:port ────────▶│                          │
  │                            │                              │── TCP连接 ──────────────▶│
  │                            │                              │◀── 连接建立 ─────────────│
  │                            │◀── 200 OK ───────────────────│                          │
  │◀── 200 Established ───────│                              │                          │
  │                            │                              │                          │
  │══ 双向加密数据隧道 ════════│══════════════════════════════│══════════════════════════│
  │                            │                              │                          │
```

### 5.2 HTTP 普通请求数据流

```
客户端                    HTTPRelayServer                    上游代理                  目标服务器
  │                            │                              │                          │
  │── GET http://host/path ───▶│                              │                          │
  │                            │── 解析请求, 重构 ──│          │                          │
  │                            │── CONNECT host:port ────────▶│                          │
  │                            │◀── 200 OK ───────────────────│                          │
  │                            │── GET /path ────────────────▶│── GET /path ────────────▶│
  │                            │                              │◀── 响应 ────────────────│
  │◀══ 响应数据 ═══════════════│◀═════════════════════════════│                          │
```

### 5.3 SOCKS5 数据流

```
客户端                    SOCKS5RelayServer                  上游代理                  目标服务器
  │                            │                              │                          │
  │── SOCKS5握手 ─────────────▶│                              │                          │
  │◀── NO AUTH ───────────────│                              │                          │
  │── CONNECT host:port ──────▶│                              │                          │
  │                            │── 上游连接请求 ─────────────▶│                          │
  │                            │◀── 连接建立 ────────────────│                          │
  │◀── SUCCESS ───────────────│                              │                          │
  │                            │                              │                          │
  │══ 双向数据流 ══════════════│══════════════════════════════│══════════════════════════│
```

---

## 6. 协议实现细节

### 6.1 HTTP CONNECT 隧道 (RFC 7231 Section 4.3.6)

- 客户端发送 `CONNECT host:port HTTP/1.1`
- 代理建立到目标的 TCP 连接
- 成功时回复 `HTTP/1.1 200 Connection Established`
- 之后代理作为透明 TCP 管道

### 6.2 HTTP Basic Authentication (RFC 7617)

- 格式: `Proxy-Authorization: Basic <base64(username:password)>`
- 用于 HTTP 代理认证

### 6.3 SOCKS5 协议 (RFC 1928)

- 版本: 5
- 支持的命令: CONNECT (`0x01`)
- 支持的地址类型: IPv4 (`0x01`), 域名 (`0x03`), IPv6 (`0x04`)

### 6.4 SOCKS5 用户名/密码认证 (RFC 1929)

- 子协商版本: 1
- 认证数据格式: `VER(1) | ULEN(1) | UNAME(var) | PLEN(1) | PASSWD(var)`

---

## 7. 错误处理机制

### 7.1 异常类型

| 异常 | 来源 | 处理方式 |
|------|------|---------|
| `UpstreamError` | upstream.py | 中继服务器捕获，返回错误响应给客户端 |
| `asyncio.TimeoutError` | 各模块 | 超时关闭连接，记录日志 |
| `ConnectionResetError` | 数据转发 | 静默处理（正常断开） |
| `ConnectionAbortedError` | 数据转发 | 静默处理（正常断开） |
| `BrokenPipeError` | 数据转发 | 静默处理（对端已关闭） |
| `asyncio.IncompleteReadError` | SOCKS5 解析 | 客户端异常断开，记录日志 |

### 7.2 错误响应

**HTTP 中继:**
- 上游连接失败 → `HTTP/1.1 502 Bad Gateway`
- 请求格式错误 → `HTTP/1.1 400 Bad Request`
- 内部错误 → `HTTP/1.1 500 Internal Server Error`

**SOCKS5 中继:**
- 上游连接失败 → `REP=0x05`（连接被拒绝）
- 连接超时 → `REP=0x06`（TTL 过期）
- 命令不支持 → `REP=0x07`
- 地址不支持 → `REP=0x08`

### 7.3 连接数限制

每个中继服务器维护 `_active_connections` 计数器，达到 `max_clients` 上限时拒绝新连接。

---

## 8. 扩展开发指南

### 8.1 添加新的上游代理类型

1. 在 `relay/upstream.py` 中添加新的连接函数：

```python
async def connect_xxx_proxy(
    proxy_host: str, proxy_port: int,
    target_host: str, target_port: int,
    username: str = None, password: str = None,
    timeout: float = 30
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    # 实现连接逻辑
    ...
    return reader, writer
```

2. 在 `create_upstream_connection()` 中添加对应的分支：

```python
elif upstream_type == "xxx":
    return await connect_xxx_proxy(...)
```

3. 在 `config.yaml` 中使用新的类型：

```yaml
upstream:
  type: "xxx"
  host: "..."
  port: ...
```

### 8.2 添加新的监听协议

1. 创建新文件 `relay/xxx_relay.py`，实现中继服务器类：

```python
class XXXRelayServer:
    def __init__(self, config: dict, settings: dict):
        ...

    async def start(self):
        self._server = await asyncio.start_server(
            self._handle_client, self.listen_host, self.listen_port
        )
        async with self._server:
            await self._server.serve_forever()

    async def _handle_client(self, reader, writer):
        # 实现协议解析和数据转发
        ...
```

2. 在 `main.py` 的 `create_relay_server()` 中添加分支：

```python
elif listen_protocol == "xxx":
    return XXXRelayServer(relay_config, settings)
```

### 8.3 添加本地认证

如果需要本地端也支持密码认证，可以：

1. 在配置中添加 `auth` 字段
2. 在 `_handle_client()` 中增加认证逻辑
3. HTTP: 检查 `Proxy-Authorization` 头
4. SOCKS5: 在握手阶段协商认证方法

### 8.4 性能优化建议

- 使用 `uvloop` 替代默认事件循环（Linux/macOS）
- 调整 `buffer_size` 适应不同的网络环境
- 使用连接池减少上游连接建立开销
- 添加 DNS 缓存减少域名解析延迟
