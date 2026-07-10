"""
HTTP 代理中继模块 (relay/http_relay.py)

职责：
    实现一个本地 HTTP 代理服务器，接收客户端的 HTTP 代理请求，
    通过上游代理（或直连）转发到目标服务器。

支持的请求类型：
    1. CONNECT 请求 — HTTPS 隧道（RFC 7231 Section 4.3.6）
    2. 普通 HTTP 请求 — GET/POST 等（解析绝对 URL 并重构为相对路径）

本地端特性：
    - 无需密码认证，任何支持 HTTP 代理的客户端均可连接

核心类：
    HTTPRelayServer — HTTP 代理中继服务器
"""

# ============================================================
# 标准库导入
# ============================================================
import asyncio
import logging
from typing import Optional
from urllib.parse import urlparse

# ============================================================
# 项目内部模块导入
# ============================================================
from relay.upstream import create_upstream_connection, UpstreamError

# ============================================================
# 日志配置
# ============================================================
logger = logging.getLogger("proxy-relay.http")


class HTTPRelayServer:
    """
    HTTP 代理中继服务器。

    监听本地端口，接收客户端的 HTTP 代理请求（CONNECT 或普通请求），
    通过上游代理建立连接并进行数据转发。

    Attributes:
        name: 中继名称，用于日志标识。
        listen_host: 本地监听地址。
        listen_port: 本地监听端口。
        upstream_config: 上游代理配置字典。
        buffer_size: 数据转发缓冲区大小（字节）。
        connect_timeout: 连接超时时间（秒）。
        max_clients: 最大并发连接数。
    """

    def __init__(self, config: dict, settings: dict) -> None:
        """
        初始化 HTTP 中继服务器。

        Args:
            config: 当前中继规则的配置字典。
            settings: 全局设置字典（buffer_size, connect_timeout 等）。
        """
        # 从配置中提取中继参数
        self.name: str = config.get("name", "HTTP-Relay")
        self.listen_host: str = config.get("listen_host", "0.0.0.0")
        self.listen_port: int = config.get("listen_port", 8080)
        self.upstream_config: dict = config.get("upstream", {"type": "direct"})

        # 从全局设置中提取转发参数
        self.buffer_size: int = settings.get("buffer_size", 65536)
        self.connect_timeout: int = settings.get("connect_timeout", 30)
        self.max_clients: int = settings.get("max_clients", 500)

        # 内部状态
        self._server: Optional[asyncio.AbstractServer] = None
        self._active_connections: int = 0

    # ================================================================
    # 服务器生命周期
    # ================================================================
    async def start(self) -> None:
        """
        启动 HTTP 代理服务器并开始监听客户端连接。

        使用 asyncio.start_server() 创建 TCP 服务器，
        每个客户端连接交由 _handle_client() 处理。
        """
        self._server = await asyncio.start_server(
            self._handle_client,
            self.listen_host,
            self.listen_port,
        )

        # 获取实际绑定的地址（处理端口为 0 的随机分配情况）
        addr = self._server.sockets[0].getsockname()
        logger.info(f"[{self.name}] HTTP 代理监听中: {addr[0]}:{addr[1]}")

        async with self._server:
            await self._server.serve_forever()

    # ================================================================
    # 客户端连接处理
    # ================================================================
    async def _handle_client(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        """
        处理单个客户端连接。

        流程：
            1. 检查是否超过最大连接数限制
            2. 读取请求行，判断请求类型（CONNECT / 普通 HTTP）
            3. 分发到对应的处理函数

        Args:
            reader: 客户端读取流。
            writer: 客户端写入流。
        """
        # 获取客户端地址信息
        client_addr = writer.get_extra_info("peername")
        client_str = (
            f"{client_addr[0]}:{client_addr[1]}" if client_addr else "unknown"
        )

        # 检查连接数限制
        if self._active_connections >= self.max_clients:
            logger.warning(
                f"[{self.name}] 达到最大连接数限制 ({self.max_clients})，"
                f"拒绝连接: {client_str}"
            )
            writer.close()
            return

        self._active_connections += 1
        logger.info(
            f"[{self.name}] 新连接: {client_str} "
            f"(当前连接数: {self._active_connections})"
        )

        try:
            # 读取 HTTP 请求行（带超时保护）
            request_line = await asyncio.wait_for(
                reader.readline(),
                timeout=self.connect_timeout,
            )
            if not request_line:
                # 客户端未发送任何数据就断开了
                return

            request_str = request_line.decode("utf-8", errors="replace").strip()
            logger.debug(f"[{self.name}] 请求行: {request_str}")

            # 根据请求方法分发处理
            if request_str.upper().startswith("CONNECT"):
                # HTTPS CONNECT 隧道请求
                await self._handle_connect(
                    reader, writer, request_str, client_str
                )
            else:
                # 普通 HTTP 代理请求（GET/POST/PUT/DELETE 等）
                await self._handle_http_request(
                    reader, writer, request_str, client_str
                )

        except asyncio.TimeoutError:
            logger.warning(f"[{self.name}] 客户端读取超时: {client_str}")
        except Exception as e:
            logger.error(f"[{self.name}] 处理客户端异常 {client_str}: {e}")
        finally:
            # 连接结束，清理资源
            self._active_connections -= 1
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass

    # ================================================================
    # CONNECT 隧道处理 (HTTPS)
    # ================================================================
    async def _handle_connect(
        self,
        client_reader: asyncio.StreamReader,
        client_writer: asyncio.StreamWriter,
        request_line: str,
        client_str: str,
    ) -> None:
        """
        处理 HTTPS CONNECT 隧道请求。

        流程：
            1. 解析目标 host:port
            2. 读取并丢弃 CONNECT 请求的头部
            3. 通过上游代理建立到目标的连接
            4. 回复客户端 200 Connection Established
            5. 启动双向数据转发（透明隧道）

        Args:
            client_reader: 客户端读取流。
            client_writer: 客户端写入流。
            request_line: CONNECT 请求行，如 "CONNECT example.com:443 HTTP/1.1"。
            client_str: 客户端地址字符串（用于日志）。
        """
        # ---- 解析目标地址 ----
        # 请求行格式: "CONNECT host:port HTTP/1.1"
        parts = request_line.split()
        if len(parts) < 2:
            client_writer.write(b"HTTP/1.1 400 Bad Request\r\n\r\n")
            await client_writer.drain()
            return

        target = parts[1]  # "host:port"

        # 分离 host 和 port
        if ":" in target:
            host, port_str = target.rsplit(":", 1)
            try:
                port = int(port_str)
            except ValueError:
                port = 443
        else:
            host = target
            port = 443  # HTTPS 默认端口

        # ---- 读取并丢弃 CONNECT 请求头 ----
        # CONNECT 请求可能携带额外的头部（如 Proxy-Authorization），需要读完
        while True:
            line = await asyncio.wait_for(
                client_reader.readline(),
                timeout=self.connect_timeout,
            )
            if line in (b"\r\n", b"\n", b""):
                break  # 空行表示头部结束

        try:
            # ---- 通过上游代理连接到目标 ----
            upstream_reader, upstream_writer = await create_upstream_connection(
                self.upstream_config, host, port, self.connect_timeout
            )

            # 通知客户端隧道已建立
            client_writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            await client_writer.drain()

            logger.info(
                f"[{self.name}] CONNECT 隧道建立: "
                f"{client_str} -> {host}:{port}"
            )

            # ---- 双向数据转发 ----
            await self._relay_data(
                client_reader, client_writer,
                upstream_reader, upstream_writer,
                client_str,
            )

        except UpstreamError as e:
            logger.error(
                f"[{self.name}] 上游连接失败 "
                f"({client_str} -> {host}:{port}): {e}"
            )
            client_writer.write(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
            await client_writer.drain()

    # ================================================================
    # 普通 HTTP 请求处理
    # ================================================================
    async def _handle_http_request(
        self,
        client_reader: asyncio.StreamReader,
        client_writer: asyncio.StreamWriter,
        request_line: str,
        client_str: str,
    ) -> None:
        """
        处理普通 HTTP 代理请求（GET/POST/PUT/DELETE 等）。

        流程：
            1. 解析请求行（METHOD URL HTTP/version）
            2. 从绝对 URL 中提取目标 host 和 port
            3. 读取请求头（移除敏感头字段）
            4. 读取请求体（如果有 Content-Length）
            5. 重构请求（绝对 URL → 相对路径）
            6. 通过上游代理发送请求
            7. 读取上游响应并转发给客户端

        Args:
            client_reader: 客户端读取流。
            client_writer: 客户端写入流。
            request_line: 请求行，如 "GET http://example.com/path HTTP/1.1"。
            client_str: 客户端地址字符串（用于日志）。
        """
        # ---- 解析请求行 ----
        # 格式: "METHOD http://host:port/path HTTP/1.1"
        parts = request_line.split()
        if len(parts) < 3:
            client_writer.write(b"HTTP/1.1 400 Bad Request\r\n\r\n")
            await client_writer.drain()
            return

        method, url, version = parts[0], parts[1], parts[2]

        # ---- 解析目标 URL ----
        parsed = urlparse(url)
        host = parsed.hostname or ""
        port = parsed.port or 80

        if not host:
            client_writer.write(b"HTTP/1.1 400 Bad Request\r\n\r\n")
            await client_writer.drain()
            return

        # ---- 读取请求头 ----
        headers_raw = b""
        while True:
            line = await asyncio.wait_for(
                client_reader.readline(),
                timeout=self.connect_timeout,
            )
            if line in (b"\r\n", b"\n", b""):
                break  # 空行表示头部结束

            # 移除 Proxy-Authorization 头，防止凭据泄露到目标服务器
            if not line.lower().startswith(b"proxy-authorization"):
                headers_raw += line

        # ---- 读取请求体（如果有 Content-Length） ----
        body = b""
        for header_line in headers_raw.decode("utf-8", errors="replace").split("\r\n"):
            if header_line.lower().startswith("content-length:"):
                content_length = int(header_line.split(":", 1)[1].strip())
                body = await asyncio.wait_for(
                    client_reader.readexactly(content_length),
                    timeout=self.connect_timeout,
                )
                break

        # ---- 重构请求 ----
        # 将绝对 URL 转换为相对路径: "http://host/path" → "/path"
        path = parsed.path or "/"
        if parsed.query:
            path += "?" + parsed.query
        new_request_line = f"{method} {path} {version}\r\n"

        # 过滤掉 Host 和 Proxy-Connection 头
        filtered_headers = b""
        for line in headers_raw.split(b"\r\n"):
            if line and not line.lower().startswith(b"host:"):
                filtered_headers += line + b"\r\n"

        # 生成新的 Host 头
        if port == 80:
            host_header = f"Host: {host}\r\n"
        else:
            host_header = f"Host: {host}:{port}\r\n"

        # 组装完整的转发请求
        request_data = (
            new_request_line.encode("utf-8")
            + host_header.encode("utf-8")
            + filtered_headers
            + b"Connection: close\r\n"
            + b"\r\n"
            + body
        )

        try:
            # ---- 通过上游代理连接到目标 ----
            upstream_reader, upstream_writer = await create_upstream_connection(
                self.upstream_config, host, port, self.connect_timeout
            )

            logger.info(
                f"[{self.name}] HTTP 请求转发: "
                f"{client_str} -> {host}:{port} {method} {path}"
            )

            # ---- 发送请求到上游 ----
            upstream_writer.write(request_data)
            await upstream_writer.drain()

            # ---- 读取上游响应并转发给客户端 ----
            await self._relay_response(client_writer, upstream_reader, client_str)

        except UpstreamError as e:
            logger.error(
                f"[{self.name}] 上游连接失败 "
                f"({client_str} -> {host}:{port}): {e}"
            )
            client_writer.write(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
            await client_writer.drain()
        except Exception as e:
            logger.error(
                f"[{self.name}] HTTP 请求转发失败 ({client_str}): {e}"
            )
            client_writer.write(b"HTTP/1.1 500 Internal Server Error\r\n\r\n")
            await client_writer.drain()

    # ================================================================
    # 响应转发
    # ================================================================
    async def _relay_response(
        self,
        client_writer: asyncio.StreamWriter,
        upstream_reader: asyncio.StreamReader,
        client_str: str,
    ) -> None:
        """
        读取上游 HTTP 响应并原样转发给客户端。

        以流式方式逐块读取和转发，不将整个响应加载到内存。

        Args:
            client_writer: 客户端写入流。
            upstream_reader: 上游读取流。
            client_str: 客户端地址字符串（用于日志）。
        """
        try:
            while True:
                data = await upstream_reader.read(self.buffer_size)
                if not data:
                    break  # 上游连接关闭
                client_writer.write(data)
                await client_writer.drain()
        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
            pass  # 客户端已断开
        except Exception as e:
            logger.debug(
                f"[{self.name}] 响应转发结束 ({client_str}): {e}"
            )

    # ================================================================
    # 双向数据中继（CONNECT 隧道）
    # ================================================================
    async def _relay_data(
        self,
        client_reader: asyncio.StreamReader,
        client_writer: asyncio.StreamWriter,
        upstream_reader: asyncio.StreamReader,
        upstream_writer: asyncio.StreamWriter,
        client_str: str,
    ) -> None:
        """
        双向数据中继，用于 CONNECT 隧道。

        同时启动两个方向的异步数据转发：
            - 客户端 → 上游（上行）
            - 上游 → 客户端（下行）

        任一方向的数据流结束时，关闭整个隧道。

        Args:
            client_reader: 客户端读取流。
            client_writer: 客户端写入流。
            upstream_reader: 上游读取流。
            upstream_writer: 上游写入流。
            client_str: 客户端地址字符串（用于日志）。
        """

        async def forward(
            src_reader: asyncio.StreamReader,
            dst_writer: asyncio.StreamWriter,
            direction: str,
        ) -> None:
            """
            单向数据转发协程。

            Args:
                src_reader: 源端读取流。
                dst_writer: 目标端写入流。
                direction: 转发方向描述（用于日志）。
            """
            try:
                while True:
                    data = await src_reader.read(self.buffer_size)
                    if not data:
                        break  # 源端关闭连接
                    dst_writer.write(data)
                    await dst_writer.drain()
            except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
                pass  # 对端已断开，属于正常情况
            except Exception as e:
                logger.debug(
                    f"[{self.name}] 数据转发异常 "
                    f"({client_str} {direction}): {e}"
                )
            finally:
                try:
                    dst_writer.close()
                except Exception:
                    pass

        # 并发启动双向转发
        await asyncio.gather(
            forward(client_reader, upstream_writer, "client→upstream"),
            forward(upstream_reader, client_writer, "upstream→client"),
            return_exceptions=True,
        )

        logger.debug(f"[{self.name}] CONNECT 隧道关闭: {client_str}")
