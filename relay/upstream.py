"""
上游代理连接模块 (relay/upstream.py)

职责：
    根据上游代理配置，建立到目标服务器的 TCP 连接。
    支持三种连接方式：
        1. direct  — 直接连接目标服务器（不经过代理）
        2. http    — 通过 HTTP 代理的 CONNECT 隧道（支持 Basic Auth 认证）
        3. socks5  — 通过 SOCKS5 代理连接目标（支持用户名/密码认证，RFC 1928/1929）

对外接口：
    create_upstream_connection()  — 统一的连接工厂函数

自定义异常：
    UpstreamError  — 上游连接建立失败时抛出
"""

# ============================================================
# 标准库导入
# ============================================================
import asyncio
import base64
import logging
import socket
import struct
from typing import Optional, Tuple

# ============================================================
# 日志配置
# ============================================================
logger = logging.getLogger("proxy-relay.upstream")


# ============================================================
# 自定义异常
# ============================================================
class UpstreamError(Exception):
    """上游连接建立失败时抛出的异常。"""

    pass


# ============================================================
# 类型别名
# ============================================================
# asyncio 连接返回的 (StreamReader, StreamWriter) 元组
ConnectionPair = Tuple[asyncio.StreamReader, asyncio.StreamWriter]


# ============================================================
# 直连模式
# ============================================================
async def connect_direct(
    host: str,
    port: int,
    timeout: float = 30,
) -> ConnectionPair:
    """
    直接连接目标服务器（不经过任何代理）。

    Args:
        host: 目标主机地址（IP 或域名）。
        port: 目标端口号。
        timeout: 连接超时时间（秒）。

    Returns:
        (StreamReader, StreamWriter) 元组。

    Raises:
        asyncio.TimeoutError: 连接超时。
        OSError: 网络连接失败。
    """
    logger.debug(f"直连目标: {host}:{port}")
    reader, writer = await asyncio.wait_for(
        asyncio.open_connection(host, port),
        timeout=timeout,
    )
    logger.info(f"直连成功: {host}:{port}")
    return reader, writer


# ============================================================
# HTTP 代理模式 (CONNECT 隧道)
# ============================================================
async def connect_http_proxy(
    proxy_host: str,
    proxy_port: int,
    target_host: str,
    target_port: int,
    username: Optional[str] = None,
    password: Optional[str] = None,
    timeout: float = 30,
) -> ConnectionPair:
    """
    通过 HTTP 代理建立 CONNECT 隧道到目标服务器。

    协议流程:
        1. TCP 连接到 HTTP 代理服务器
        2. 发送 CONNECT 请求（携带可选的 Basic Auth 凭据）
        3. 读取代理响应，检查状态码是否为 200
        4. 成功后返回隧道连接

    Args:
        proxy_host: HTTP 代理服务器地址。
        proxy_port: HTTP 代理服务器端口。
        target_host: 最终目标主机地址。
        target_port: 最终目标端口。
        username: 代理认证用户名（可选）。
        password: 代理认证密码（可选）。
        timeout: 超时时间（秒）。

    Returns:
        (StreamReader, StreamWriter) 元组。

    Raises:
        UpstreamError: 代理连接失败或认证失败。
    """
    # ---- Step 1: 连接到 HTTP 代理服务器 ----
    logger.debug(f"连接 HTTP 代理: {proxy_host}:{proxy_port}")
    reader, writer = await asyncio.wait_for(
        asyncio.open_connection(proxy_host, proxy_port),
        timeout=timeout,
    )

    # ---- Step 2: 构造并发送 CONNECT 请求 ----
    connect_request = (
        f"CONNECT {target_host}:{target_port} HTTP/1.1\r\n"
        f"Host: {target_host}:{target_port}\r\n"
    )

    # 如果提供了凭据，添加 Basic Auth 头
    if username is not None:
        credentials = base64.b64encode(
            f"{username}:{password}".encode("utf-8")
        ).decode("ascii")
        connect_request += f"Proxy-Authorization: Basic {credentials}\r\n"

    connect_request += "Proxy-Connection: Keep-Alive\r\n\r\n"

    writer.write(connect_request.encode("utf-8"))
    await writer.drain()

    # ---- Step 3: 读取代理响应状态行 ----
    response_line = await asyncio.wait_for(reader.readline(), timeout=timeout)
    if not response_line:
        writer.close()
        raise UpstreamError("HTTP 代理无响应")

    response_str = response_line.decode("utf-8", errors="replace").strip()
    logger.debug(f"HTTP 代理响应: {response_str}")

    # 解析状态码: "HTTP/1.1 200 Connection Established"
    parts = response_str.split(" ", 2)
    if len(parts) < 2:
        writer.close()
        raise UpstreamError(f"无效的 HTTP 代理响应: {response_str}")

    status_code = int(parts[1])

    # ---- Step 4: 读取并丢弃剩余的响应头 ----
    while True:
        line = await asyncio.wait_for(reader.readline(), timeout=timeout)
        if line in (b"\r\n", b"\n", b""):
            break

    # ---- Step 5: 判断连接是否成功 ----
    if status_code == 200:
        logger.info(
            f"HTTP 代理隧道建立成功: "
            f"{proxy_host}:{proxy_port} -> {target_host}:{target_port}"
        )
        return reader, writer
    else:
        writer.close()
        raise UpstreamError(
            f"HTTP 代理 CONNECT 失败, 状态码: {status_code}, 响应: {response_str}"
        )


# ============================================================
# SOCKS5 代理模式
# ============================================================
async def connect_socks5_proxy(
    proxy_host: str,
    proxy_port: int,
    target_host: str,
    target_port: int,
    username: Optional[str] = None,
    password: Optional[str] = None,
    timeout: float = 30,
) -> ConnectionPair:
    """
    通过 SOCKS5 代理建立到目标服务器的连接。

    协议流程 (RFC 1928):
        1. 握手 — 协商认证方法
        2. 认证 — 用户名/密码认证 (RFC 1929，可选)
        3. CONNECT — 请求代理连接到目标
        4. 成功后返回连接

    Args:
        proxy_host: SOCKS5 代理服务器地址。
        proxy_port: SOCKS5 代理服务器端口。
        target_host: 最终目标主机地址。
        target_port: 最终目标端口。
        username: 代理认证用户名（可选）。
        password: 代理认证密码（可选）。
        timeout: 超时时间（秒）。

    Returns:
        (StreamReader, StreamWriter) 元组。

    Raises:
        UpstreamError: 握手失败、认证失败或连接被拒绝。
    """
    # ---- Step 1: TCP 连接到 SOCKS5 代理 ----
    logger.debug(f"连接 SOCKS5 代理: {proxy_host}:{proxy_port}")
    reader, writer = await asyncio.wait_for(
        asyncio.open_connection(proxy_host, proxy_port),
        timeout=timeout,
    )

    # ================================================================
    # 阶段1: 握手 — 发送支持的认证方法列表
    # ================================================================
    if username and password:
        # 同时支持 "无认证" 和 "用户名/密码" 两种方法
        greeting = bytes([
            0x05,       # SOCKS 版本号: 5
            0x02,       # 支持的方法数量: 2
            0x00,       # 方法1: 无认证 (NO AUTHENTICATION REQUIRED)
            0x02,       # 方法2: 用户名/密码 (USERNAME/PASSWORD)
        ])
    else:
        # 仅支持 "无认证"
        greeting = bytes([
            0x05,       # SOCKS 版本号: 5
            0x01,       # 支持的方法数量: 1
            0x00,       # 方法: 无认证
        ])

    writer.write(greeting)
    await writer.drain()

    # 读取服务器选择的认证方法
    auth_response = await asyncio.wait_for(
        reader.readexactly(2), timeout=timeout
    )
    if auth_response[0] != 0x05:
        writer.close()
        raise UpstreamError(f"无效的 SOCKS5 响应版本: {auth_response[0]}")

    auth_method = auth_response[1]

    # ================================================================
    # 阶段2: 认证处理
    # ================================================================
    if auth_method == 0x02:
        # ---- 服务器选择了用户名/密码认证 (RFC 1929) ----
        if not username or not password:
            writer.close()
            raise UpstreamError("SOCKS5 代理要求认证，但未提供凭据")

        # 构造认证请求: VER(1) | ULEN(1) | UNAME(var) | PLEN(1) | PASSWD(var)
        uname_bytes = username.encode("utf-8")
        passwd_bytes = password.encode("utf-8")
        auth_data = (
            bytes([0x01, len(uname_bytes)])
            + uname_bytes
            + bytes([len(passwd_bytes)])
            + passwd_bytes
        )

        writer.write(auth_data)
        await writer.drain()

        # 读取认证结果
        auth_result = await asyncio.wait_for(
            reader.readexactly(2), timeout=timeout
        )
        if auth_result[0] != 0x01 or auth_result[1] != 0x00:
            writer.close()
            raise UpstreamError(f"SOCKS5 认证失败: {auth_result.hex()}")

        logger.debug("SOCKS5 认证成功")

    elif auth_method == 0xFF:
        # ---- 服务器拒绝了所有认证方法 ----
        writer.close()
        raise UpstreamError("SOCKS5 代理拒绝了所有认证方法")

    elif auth_method != 0x00:
        # ---- 服务器选择了不支持的认证方法 ----
        writer.close()
        raise UpstreamError(f"SOCKS5 不支持的认证方法: 0x{auth_method:02x}")

    # auth_method == 0x00: 无认证，直接继续

    # ================================================================
    # 阶段3: 发送 CONNECT 请求
    # ================================================================

    # 确定目标地址类型并编码
    addr_type: int
    addr_bytes: bytes

    try:
        # 尝试解析为 IPv4 地址
        socket.inet_aton(target_host)
        addr_type = 0x01  # IPv4
        addr_bytes = socket.inet_aton(target_host)
    except socket.error:
        try:
            # 尝试解析为 IPv6 地址
            socket.inet_pton(socket.AF_INET6, target_host)
            addr_type = 0x04  # IPv6
            addr_bytes = socket.inet_pton(socket.AF_INET6, target_host)
        except socket.error:
            # 作为域名处理
            addr_type = 0x03  # 域名
            host_bytes = target_host.encode("utf-8")
            addr_bytes = bytes([len(host_bytes)]) + host_bytes

    # 构造 CONNECT 请求: VER | CMD | RSV | ATYP | DST.ADDR | DST.PORT
    connect_request = (
        bytes([0x05, 0x01, 0x00, addr_type])  # VER=5, CMD=CONNECT, RSV=0, ATYP
        + addr_bytes                            # 目标地址
        + struct.pack("!H", target_port)        # 目标端口（网络字节序）
    )

    writer.write(connect_request)
    await writer.drain()

    # ================================================================
    # 阶段4: 读取 CONNECT 响应
    # ================================================================

    # 先读取响应头（4字节）: VER | REP | RSV | ATYP
    response_header = await asyncio.wait_for(
        reader.readexactly(4), timeout=timeout
    )
    if response_header[0] != 0x05:
        writer.close()
        raise UpstreamError(f"无效的 SOCKS5 响应版本: {response_header[0]}")

    reply_code = response_header[1]

    # 检查连接结果
    if reply_code != 0x00:
        writer.close()
        # SOCKS5 错误码映射表（RFC 1928）
        reply_messages = {
            0x01: "一般性 SOCKS 服务器故障",
            0x02: "规则不允许的连接",
            0x03: "网络不可达",
            0x04: "主机不可达",
            0x05: "连接被拒绝",
            0x06: "TTL 过期",
            0x07: "不支持的命令",
            0x08: "不支持的地址类型",
        }
        msg = reply_messages.get(reply_code, f"未知错误(0x{reply_code:02x})")
        raise UpstreamError(f"SOCKS5 连接失败: {msg}")

    # 读取并丢弃绑定地址 (BND.ADDR + BND.PORT)，这些信息我们不需要
    bound_addr_type = response_header[3]
    if bound_addr_type == 0x01:
        # IPv4: 4字节地址 + 2字节端口
        await asyncio.wait_for(reader.readexactly(4 + 2), timeout=timeout)
    elif bound_addr_type == 0x03:
        # 域名: 1字节长度 + N字节域名 + 2字节端口
        domain_len_data = await asyncio.wait_for(
            reader.readexactly(1), timeout=timeout
        )
        await asyncio.wait_for(
            reader.readexactly(domain_len_data[0] + 2), timeout=timeout
        )
    elif bound_addr_type == 0x04:
        # IPv6: 16字节地址 + 2字节端口
        await asyncio.wait_for(reader.readexactly(16 + 2), timeout=timeout)
    else:
        logger.warning(f"未知的 SOCKS5 绑定地址类型: 0x{bound_addr_type:02x}")

    logger.info(
        f"SOCKS5 代理连接成功: "
        f"{proxy_host}:{proxy_port} -> {target_host}:{target_port}"
    )
    return reader, writer


# ============================================================
# 统一连接工厂
# ============================================================
async def create_upstream_connection(
    upstream_config: dict,
    target_host: str,
    target_port: int,
    timeout: float = 30,
) -> ConnectionPair:
    """
    根据上游配置建立到目标服务器的连接。

    这是所有中继服务器调用的统一接口，根据 upstream_config['type']
    分发到不同的连接实现。

    Args:
        upstream_config: 上游代理配置字典，包含以下字段：
            - type (str): 'direct' | 'http' | 'socks5'
            - host (str): 代理地址（direct 时不需要）
            - port (int): 代理端口（direct 时不需要）
            - username (str, optional): 认证用户名
            - password (str, optional): 认证密码
        target_host: 最终目标主机地址。
        target_port: 最终目标端口。
        timeout: 连接超时时间（秒）。

    Returns:
        (StreamReader, StreamWriter) 元组，用于后续数据转发。

    Raises:
        UpstreamError: 连接建立失败。
    """
    upstream_type = upstream_config.get("type", "direct").lower()
    username = upstream_config.get("username")
    password = upstream_config.get("password")

    if upstream_type == "direct":
        # 直连模式：不经过代理，直接连接目标
        return await connect_direct(target_host, target_port, timeout)

    elif upstream_type == "http":
        # HTTP 代理模式：通过 HTTP CONNECT 隧道
        return await connect_http_proxy(
            proxy_host=upstream_config["host"],
            proxy_port=upstream_config["port"],
            target_host=target_host,
            target_port=target_port,
            username=username,
            password=password,
            timeout=timeout,
        )

    elif upstream_type == "socks5":
        # SOCKS5 代理模式：通过 SOCKS5 协议连接
        return await connect_socks5_proxy(
            proxy_host=upstream_config["host"],
            proxy_port=upstream_config["port"],
            target_host=target_host,
            target_port=target_port,
            username=username,
            password=password,
            timeout=timeout,
        )

    else:
        raise UpstreamError(f"不支持的上游代理类型: '{upstream_type}'")
